"""Shift & Attendance section data for the HR Manager dashboard."""

from collections import defaultdict
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, getdate

from upande_hr.api.attendance_rollcall import punch_date_sql, roll_call
from upande_hr.api.hr_dashboard import _company_conditions, check_hr_manager
from upande_hr.api.hr_dashboard_employees import _like_term, effective_shifts

NO_SHIFT = "__no_shift__"
EXCEPTION_KINDS = (
	"no_clock_in",
	"no_clock_out",
	"late",
	"left_early",
	"absent",
	"no_shift",
	"day_off_clock_in",
	"week_off",
	"on_leave",
)
PRESENT_STATUSES = ("Present", "Work From Home", "Half Day")
EMPLOYEE_FIELDS = [
	"name",
	"employee_name",
	"company",
	"custom_farm",
	"department",
	"designation",
	"default_shift",
	"holiday_list",
]
SEARCH_FIELDS = ("name", "employee_name")

# Predicates over (roll-call record) for each exceptions tab.
KIND_TESTS = {
	"no_clock_in": lambda r: r["bucket"] == "expected" and not r["clocked_in"],
	"no_clock_out": lambda r: r["clocked_in"] and not r["clocked_out"],
	"late": lambda r: bool(r["attendance"] and r["attendance"]["late_entry"]),
	"left_early": lambda r: bool(r["attendance"] and r["attendance"]["early_exit"]),
	"absent": lambda r: bool(r["attendance"] and r["attendance"]["status"] == "Absent"),
	"no_shift": lambda r: not r["shift"],
	"day_off_clock_in": lambda r: r["clocked_in"] and r["bucket"] != "expected",
	"week_off": lambda r: r["bucket"] == "week_off",
	"on_leave": lambda r: r["bucket"] == "on_leave",
}


def _day(date):
	"""None/empty -> today; anything unparseable is a ValidationError."""
	if not date:
		return getdate()
	try:
		return getdate(date)
	except Exception:
		frappe.throw(_("Invalid date: {0}").format(date), frappe.ValidationError)


def _hhmm(value):
	if value is None:
		return None
	if not isinstance(value, timedelta):
		return str(value)[:5]
	seconds = int(value.total_seconds()) % 86400
	return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def _shift_types(names):
	names = [n for n in set(names) if n]
	if not names:
		return {}
	rows = frappe.get_all(
		"Shift Type",
		filters={"name": ["in", names]},
		fields=["name", "start_time", "end_time", "late_entry_grace_period", "early_exit_grace_period"],
		limit=0,
	)
	return {r.name: r for r in rows}


def _employee_rows(company, day=None, extra=None, search=None):
	"""Active employees (joined by `day` when given) visible to this user."""
	filters = _company_conditions([["status", "=", "Active"]], company)
	if day:
		filters.append(["date_of_joining", "<=", day])
	filters.extend(extra or [])
	or_filters = [[f, "like", _like_term(search)] for f in SEARCH_FIELDS] if search else None
	return frappe.get_list(
		"Employee", filters=filters, or_filters=or_filters, fields=EMPLOYEE_FIELDS, limit=0
	)


def _population(day, company, farm, department, designation, shift, search):
	"""(employees, roll_call) for the filtered population on `day`.
	The shift filter is applied after roll_call, on the effective shift."""
	extra = [
		[fieldname, "=", value]
		for fieldname, value in (
			("custom_farm", farm),
			("department", department),
			("designation", designation),
		)
		if value
	]
	employees = _employee_rows(company, day, extra, search)
	rc = roll_call(employees, day)
	if shift:
		wanted = None if shift == NO_SHIFT else shift
		employees = [e for e in employees if rc[e["name"]]["shift"] == wanted]
		rc = {e["name"]: rc[e["name"]] for e in employees}
	return employees, rc


@frappe.whitelist()
def get_attendance_filter_options(company=None):
	check_hr_manager()
	all_rows = _employee_rows(None)
	rows = _employee_rows(company) if company else all_rows

	def distinct(fieldname, source):
		return sorted({r[fieldname] for r in source if r.get(fieldname)})

	shifts = {s for s, _default in effective_shifts(rows).values() if s}
	return {
		"companies": distinct("company", all_rows),
		"farms": distinct("custom_farm", rows),
		"departments": distinct("department", rows),
		"designations": distinct("designation", rows),
		"shifts": [{"value": NO_SHIFT, "label": "No shift"}]
		+ [{"value": s, "label": s} for s in sorted(shifts)],
	}


def _is_present(rec):
	return bool(rec["attendance"] and rec["attendance"]["status"] in PRESENT_STATUSES)


def _is_absent(rec):
	return bool(rec["attendance"] and rec["attendance"]["status"] == "Absent")


def _rate(part, whole, marked):
	return round(100 * part / whole, 1) if marked and whole else None


def _tally(records, marked):
	"""Counts shared by the cards and each coverage row."""
	count = defaultdict(int)
	for r in records:
		count["active"] += 1
		count[r["bucket"]] += 1
		expected = r["bucket"] == "expected"
		present = _is_present(r)
		if r["clocked_in"]:
			count["clocked_in"] += 1
			if not expected:
				count["day_off_clock_in"] += 1
			if not r["clocked_out"]:
				count["no_clock_out"] += 1
		if r["clocked_out"]:
			count["clocked_out"] += 1
		if expected and not r["clocked_in"]:
			count["no_clock_in"] += 1
		if present:
			count["present"] += 1
			if not expected:
				count["present_day_off"] += 1
			else:
				count["present_expected"] += 1
			status = r["attendance"]["status"]
			if status == "Work From Home":
				count["present_wfh"] += 1
			elif status == "Half Day":
				count["present_half_day"] += 1
		if _is_absent(r):
			count["absent"] += 1
			if expected:
				count["absent_expected"] += 1
		if KIND_TESTS["late"](r):
			count["late"] += 1
		if KIND_TESTS["left_early"](r):
			count["left_early"] += 1
		if not r["shift"]:
			count["no_shift"] += 1
	return count


@frappe.whitelist()
def get_attendance_summary(
	date=None, company=None, farm=None, department=None, designation=None, shift=None, search=None
):
	check_hr_manager()
	day = _day(date)
	_employees, rc = _population(day, company, farm, department, designation, shift, search)
	records = list(rc.values())
	marked = any(r["attendance"] and r["attendance"]["status"] != "On Leave" for r in records)
	t = _tally(records, marked)
	expected = t["expected"]

	cards = {
		key: t[key]
		for key in (
			"active",
			"on_leave",
			"week_off",
			"holiday",
			"expected",
			"clocked_in",
			"clocked_out",
			"no_clock_in",
			"no_clock_out",
			"day_off_clock_in",
			"present",
			"present_wfh",
			"present_half_day",
			"present_day_off",
			"absent",
			"late",
			"left_early",
			"no_shift",
		)
	}
	cards["attendance_rate"] = _rate(t["present_expected"], expected, marked)
	cards["absence_rate"] = _rate(t["absent_expected"], expected, marked)

	groups = defaultdict(list)
	for r in records:
		groups[r["shift"] or NO_SHIFT].append(r)
	types = _shift_types(groups)
	coverage = []
	for name, group in groups.items():
		g = _tally(group, marked)
		st = types.get(name)
		coverage.append(
			{
				"shift": name,
				"start": _hhmm(st.start_time) if st else None,
				"end": _hhmm(st.end_time) if st else None,
				"assigned": g["active"],
				"away": g["on_leave"] + g["week_off"] + g["holiday"],
				"on_leave": g["on_leave"],
				"week_off": g["week_off"],
				"holiday": g["holiday"],
				"expected": g["expected"],
				"clocked_in": g["clocked_in"],
				"no_clock_in": g["no_clock_in"],
				"present": g["present"],
				"absent": g["absent"],
				"late": g["late"],
				"attendance_rate": _rate(g["present_expected"], g["expected"], marked),
			}
		)
	coverage.sort(key=lambda c: (-c["assigned"], c["shift"]))

	return {
		"date": str(day),
		"is_today": day == getdate(),
		"marked": marked,
		"cards": cards,
		"coverage": coverage,
		"charts": {},
	}


def _shape_row(employee, rec, types):
	st = types.get(rec["shift"])
	att = rec["attendance"]
	return {
		"employee": employee["name"],
		"employee_name": employee["employee_name"],
		"shift": rec["shift"],
		"shift_is_default": rec["shift_is_default"],
		"shift_start": _hhmm(st.start_time) if st else None,
		"shift_end": _hhmm(st.end_time) if st else None,
		"farm": employee.get("custom_farm"),
		"department": employee.get("department"),
		"designation": employee.get("designation"),
		"first_in": rec["first_in"],
		"last_out": rec["last_out"],
		"attendance_status": att["status"] if att else None,
		"half_day_leave": rec["half_day_leave"],
		"leave_type": rec["leave_type"],
	}


@frappe.whitelist()
def get_attendance_exceptions(
	kind,
	date=None,
	company=None,
	farm=None,
	department=None,
	designation=None,
	shift=None,
	search=None,
	start=0,
	page_length=50,
):
	check_hr_manager()
	if kind not in EXCEPTION_KINDS:
		frappe.throw(_("Unknown exception kind: {0}").format(kind), frappe.ValidationError)
	day = _day(date)
	start = max(cint(start), 0)
	page_length = min(max(cint(page_length), 0), 500)

	employees, rc = _population(day, company, farm, department, designation, shift, search)
	test = KIND_TESTS[kind]
	matched = sorted(
		(e for e in employees if test(rc[e["name"]])), key=lambda e: (e["employee_name"] or "", e["name"])
	)
	page = matched[start : start + page_length]
	types = _shift_types(rc[e["name"]]["shift"] for e in page)
	return {"rows": [_shape_row(e, rc[e["name"]], types) for e in page], "total": len(matched)}


@frappe.whitelist()
def get_employee_day(employee, date=None):
	check_hr_manager()
	day = _day(date)
	rows = frappe.get_list(
		"Employee",
		filters=_company_conditions([["name", "=", employee]], None),
		fields=EMPLOYEE_FIELDS,
		limit=1,
	)
	if not rows:
		frappe.throw(_("Not permitted to view this employee."), frappe.PermissionError)
	emp = rows[0]
	rec = roll_call([emp], day)[emp["name"]]

	st = _shift_types([rec["shift"]]).get(rec["shift"])
	lo, hi = day - timedelta(days=1), day + timedelta(days=2)
	punches = frappe.db.sql(
		f"""SELECT c.time, c.log_type, c.device_id, c.shift, c.attendance
		FROM `tabEmployee Checkin` c
		WHERE c.employee = %(emp)s AND c.time >= %(lo)s AND c.time < %(hi)s
			AND {punch_date_sql("c")} = %(day)s
		ORDER BY c.time, c.creation""",
		{"emp": employee, "lo": lo, "hi": hi, "day": day},
		as_dict=True,
	)
	return {
		"employee": {
			"name": emp["name"],
			"employee_name": emp["employee_name"],
			"company": emp["company"],
			"farm": emp.get("custom_farm"),
			"department": emp.get("department"),
			"designation": emp.get("designation"),
		},
		"date": str(day),
		"bucket": rec["bucket"],
		"half_day_leave": rec["half_day_leave"],
		"leave_type": rec["leave_type"],
		"shift": {
			"name": rec["shift"],
			"is_default": rec["shift_is_default"],
			"start_time": _hhmm(st.start_time),
			"end_time": _hhmm(st.end_time),
			"late_entry_grace_period": st.late_entry_grace_period,
			"early_exit_grace_period": st.early_exit_grace_period,
		}
		if st
		else None,
		"punches": punches,
		"attendance": rec["attendance"],
	}
