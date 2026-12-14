"""Shift & Attendance section data for the HR Manager dashboard."""

from collections import defaultdict
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate

from upande_hr.api.attendance_rollcall import (
	_chunks,
	_holiday_map,
	bucket_series,
	punch_date_sql,
	roll_call,
)
from upande_hr.api.hr_dashboard import _employee_conditions, check_hr_manager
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
	"branch",
	"department",
	"designation",
	"default_shift",
	"holiday_list",
	"date_of_joining",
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


def _employee_rows(company, day=None, extra=None, search=None, branch=None):
	"""Active employees (joined by `day` when given) visible to this user.

	This is the only place the population is scoped (Company and Branch). Attendance,
	Employee Checkin, Leave Application and Attendance Request rows are then kept only
	for these employees, so their queries keep Kaitet's index plans (attendance_date,
	time, employee) rather than joining tabEmployee."""
	filters = _employee_conditions([["status", "=", "Active"]], company, branch)
	if day:
		filters.append(["date_of_joining", "<=", day])
	filters.extend(extra or [])
	or_filters = [[f, "like", _like_term(search)] for f in SEARCH_FIELDS] if search else None
	return frappe.get_list(
		"Employee", filters=filters, or_filters=or_filters, fields=EMPLOYEE_FIELDS, limit=0
	)


def _scope_filters(farm, department, designation):
	return [
		[fieldname, "=", value]
		for fieldname, value in (
			("custom_farm", farm),
			("department", department),
			("designation", designation),
		)
		if value
	]


def _population_window(day, company, farm, department, designation, shift, search, back=0, branch=None):
	"""(employees, roll_call, holidays): `_population` plus the holiday map for
	day-back..day, resolved once so a trend over that window can reuse it."""
	employees = _employee_rows(company, day, _scope_filters(farm, department, designation), search, branch)
	holidays = _holiday_map(employees, add_days(day, -back), day) if employees else {}
	rc = roll_call(employees, day, holidays=holidays)
	if shift:
		wanted = None if shift == NO_SHIFT else shift
		employees = [e for e in employees if rc[e["name"]]["shift"] == wanted]
		rc = {e["name"]: rc[e["name"]] for e in employees}
	return employees, rc, holidays


def _population(day, company, farm, department, designation, shift, search, branch=None):
	"""(employees, roll_call) for the filtered population on `day`.
	The shift filter is applied after roll_call, on the effective shift."""
	employees, rc, _holidays = _population_window(
		day, company, farm, department, designation, shift, search, branch=branch
	)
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
		"branches": distinct("branch", rows),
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


TREND_DAYS = 30
BUCKET_MINUTES = 30
MARKER_SHIFTS = 3
DEPARTMENT_TOP = 15
NO_DEVICE = "(No device)"


def _bar_label(value, empty="(None)"):
	return value or empty


def _slot(moment):
	"""Minutes since midnight of the 30-minute bucket holding `moment`."""
	minutes = moment.hour * 60 + moment.minute
	return minutes - minutes % BUCKET_MINUTES


def _slot_label(minutes):
	return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _arrival_chart(records, coverage):
	counts = defaultdict(int)
	for r in records:
		if r["clocked_in"] and r["first_in"]:
			counts[_slot(r["first_in"])] += 1
	if not counts:
		return {"points": [], "markers": []}
	first, last = min(counts), max(counts)
	slots = range(first, last + BUCKET_MINUTES, BUCKET_MINUTES)
	points = [{"label": _slot_label(m), "value": counts.get(m, 0)} for m in slots]
	labels = {p["label"] for p in points}
	# the 3 largest shifts (coverage is sorted by assigned people); one outside the
	# arrival range is dropped, never replaced by a smaller shift
	top = [c for c in coverage if c["shift"] != NO_SHIFT][:MARKER_SHIFTS]
	by_slot = defaultdict(list)
	for c in top:
		if not c["start"]:
			continue
		hour, minute = (int(x) for x in c["start"].split(":"))
		minutes = hour * 60 + minute
		by_slot[_slot_label(minutes - minutes % BUCKET_MINUTES)].append(c)
	markers = [
		{"at": at, "label": f"{' / '.join(c['shift'] for c in group)} {min(c['start'] for c in group)}"}
		for at, group in sorted(by_slot.items())
		if at in labels
	]
	return {"points": points, "markers": markers}


def _trend_chart(day, employees, holidays):
	"""Attendance rate for D-29..D with the same bucket rules per day. The population is
	D's (current status, joined on or before each day), not each day's own."""
	start = add_days(day, -(TREND_DAYS - 1))
	buckets = bucket_series(employees, start, day, holidays=holidays)
	joined = {e["name"]: getdate(e["date_of_joining"]) if e.get("date_of_joining") else None for e in employees}
	status = {}
	# one window query filtered in Python: chunked `employee IN` re-scans the window per chunk
	for r in frappe.db.sql(
		"""SELECT employee, attendance_date, status FROM `tabAttendance`
		WHERE docstatus = 1 AND attendance_date BETWEEN %(from)s AND %(to)s ORDER BY creation""",
		{"from": start, "to": day},
		as_dict=True,
	):
		if r.employee in joined:
			status[(r.employee, getdate(r.attendance_date))] = r.status
	points, skipped = [], []
	for d, per_employee in buckets.items():
		expected = present = 0
		marked = False
		for n, bucket in per_employee.items():
			if joined[n] and joined[n] > d:
				continue
			st = status.get((n, d))
			if st and st != "On Leave":
				marked = True
			if bucket == "expected":
				expected += 1
				present += st in PRESENT_STATUSES
		rate = _rate(present, expected, marked)
		if rate is None:
			skipped.append(str(d))
		else:
			points.append({"label": d.strftime("%d-%m"), "date": str(d), "value": rate})
	return {"from": str(start), "to": str(day), "skipped_days": skipped, "points": points}


def _rate_bars(pairs, marked, top=None):
	"""[{label, value}] absence rate among expected per group, descending."""
	if not marked:
		return []
	groups = defaultdict(lambda: [0, 0])  # label -> [absent among expected, expected]
	for label, r in pairs:
		if r["bucket"] != "expected":
			continue
		g = groups[_bar_label(label)]
		g[1] += 1
		g[0] += _is_absent(r)
	rows = sorted(
		((label, a, e) for label, (a, e) in groups.items()), key=lambda x: (-(x[1] / x[2]), x[0])
	)
	if top and len(rows) > top:
		rest = rows[top:]
		rows = rows[:top] + [("Other", sum(a for _l, a, _e in rest), sum(e for _l, _a, e in rest))]
	return [{"label": label, "value": _rate(a, e, True)} for label, a, e in rows]


def _count_bars(pairs, empty="(None)"):
	totals = defaultdict(int)
	for label, n in pairs:
		totals[_bar_label(label, empty)] += n
	return [
		{"label": label, "value": value}
		for label, value in sorted(totals.items(), key=lambda x: (-x[1], x[0]))
		if value
	]


def _hours_bars(records):
	sums = defaultdict(lambda: [0.0, 0])
	for r in records:
		if _is_present(r) and flt(r["attendance"]["working_hours"]) > 0:
			g = sums[r["shift"] or "(No shift)"]
			g[0] += flt(r["attendance"]["working_hours"])
			g[1] += 1
	rows = [(label, round(total / n, 2)) for label, (total, n) in sums.items()]
	return [{"label": label, "value": v} for label, v in sorted(rows, key=lambda x: (-x[1], x[0]))]


def _device_bars(names, day):
	lo, hi = day - timedelta(days=1), day + timedelta(days=2)
	totals = defaultdict(int)
	for chunk in _chunks(names):
		for r in frappe.db.sql(
			f"""SELECT COALESCE(NULLIF(c.device_id, ''), %(none)s) AS device, COUNT(*) AS n
			FROM `tabEmployee Checkin` c
			WHERE c.employee IN %(emps)s AND c.time >= %(lo)s AND c.time < %(hi)s
				AND {punch_date_sql("c")} = %(day)s
			GROUP BY device""",
			{"none": NO_DEVICE, "emps": chunk, "lo": lo, "hi": hi, "day": day},
			as_dict=True,
		):
			totals[r.device] += r.n
	return _count_bars(totals.items())


def _charts(day, employees, rc, records, marked, coverage, holidays):
	names = [e["name"] for e in employees]
	farms = [(e.get("custom_farm"), rc[e["name"]]) for e in employees]
	departments = [(e.get("department"), rc[e["name"]]) for e in employees]
	return {
		"arrival": _arrival_chart(records, coverage),
		"trend": _trend_chart(day, employees, holidays),
		"absence_by_farm": _rate_bars(farms, marked),
		"absence_by_department": _rate_bars(departments, marked, DEPARTMENT_TOP),
		"late_by_shift": _count_bars(
			((r["shift"], 1) for r in records if KIND_TESTS["late"](r)), "(No shift)"
		),
		"early_by_shift": _count_bars(
			((r["shift"], 1) for r in records if KIND_TESTS["left_early"](r)), "(No shift)"
		),
		"hours_by_shift": _hours_bars(records),
		"punches_by_device": _device_bars(names, day),
	}


@frappe.whitelist()
def get_attendance_summary(
	date=None, company=None, farm=None, department=None, designation=None, shift=None, search=None,
	branch=None,
):
	check_hr_manager()
	day = _day(date)
	employees, rc, holidays = _population_window(
		day, company, farm, department, designation, shift, search, back=TREND_DAYS - 1, branch=branch
	)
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
		"is_future": day > getdate(),
		"marked": marked,
		"cards": cards,
		"coverage": coverage,
		"charts": _charts(day, employees, rc, records, marked, coverage, holidays),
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
	branch=None,
):
	check_hr_manager()
	if kind not in EXCEPTION_KINDS:
		frappe.throw(_("Unknown exception kind: {0}").format(kind), frappe.ValidationError)
	day = _day(date)
	start = max(cint(start), 0)
	page_length = min(max(cint(page_length), 0), 500)

	employees, rc = _population(day, company, farm, department, designation, shift, search, branch)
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
		filters=_employee_conditions([["name", "=", employee]], None),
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


ABSENTEE_MIN = 3
ABSENTEE_LIMIT = 50
REASON_LIMIT = 100


@frappe.whitelist()
def get_attendance_watchlists(
	date=None,
	company=None,
	farm=None,
	department=None,
	designation=None,
	shift=None,
	search=None,
	absentee_start=0,
	absentee_length=ABSENTEE_LIMIT,
	branch=None,
):
	"""Watch lists for the filtered population. `absentees` is one page of the full
	list (`absentee_start`, `absentee_length` clamped to 1..ABSENTEE_LIMIT*10), with the
	complete count in `absentees_total`."""
	check_hr_manager()
	day = _day(date)
	employees = _employee_rows(company, day, _scope_filters(farm, department, designation), search, branch)
	if shift:  # only the effective shift is needed, not the whole roll-call
		wanted = None if shift == NO_SHIFT else shift
		shifts = effective_shifts(employees, on_date=day)
		employees = [e for e in employees if shifts[e["name"]][0] == wanted]
	by_name = {e["name"]: e for e in employees}
	start = add_days(day, -(TREND_DAYS - 1))
	today = getdate()
	absentee_start = max(cint(absentee_start), 0)
	absentee_length = min(max(cint(absentee_length), 1), ABSENTEE_LIMIT * 10)

	# one query over the window each, filtered in Python: chunked `employee IN`
	# re-scans the window per chunk and is several times slower
	absentees = [
		r
		for r in frappe.db.sql(
			"""SELECT employee, COUNT(*) AS count, MAX(attendance_date) AS last_absent
			FROM `tabAttendance`
			WHERE docstatus = 1 AND status = 'Absent'
				AND attendance_date BETWEEN %(from)s AND %(to)s
			GROUP BY employee HAVING COUNT(*) >= %(min)s""",
			{"from": start, "to": day, "min": ABSENTEE_MIN},
			as_dict=True,
		)
		if r.employee in by_name
	]
	reasons = [
		r
		for r in frappe.db.sql(
			"""SELECT employee, employee_name, attendance_date AS date, status,
				custom_marking_reason AS reason
			FROM `tabAttendance`
			WHERE docstatus = 1 AND attendance_date BETWEEN %(from)s AND %(to)s
				AND IFNULL(custom_marking_reason, '') != ''""",
			{"from": start, "to": day},
			as_dict=True,
		)
		if r.employee in by_name
	]
	requests = []
	for chunk in _chunks(by_name):
		requests += frappe.db.sql(
			"""SELECT name, employee, employee_name, reason, from_date, to_date, workflow_state,
				custom_approver_name AS approver, creation
			FROM `tabAttendance Request`
			WHERE docstatus = 0 AND from_date <= %(to)s AND to_date >= %(from)s
				AND employee IN %(emps)s""",
			{"from": start, "to": add_days(day, 7), "emps": chunk},
			as_dict=True,
		)

	absentees.sort(key=lambda r: (-r["count"], r["employee"]))
	page = absentees[absentee_start : absentee_start + absentee_length]
	for r in page:
		e = by_name[r["employee"]]
		r["employee_name"] = e["employee_name"]
		r["farm"] = e.get("custom_farm")
		r["department"] = e.get("department")
	reasons.sort(key=lambda r: (r["date"], r["employee"]), reverse=True)
	requests.sort(key=lambda r: (r["creation"], r["name"]))
	for r in requests:
		r["days_waiting"] = (today - getdate(r.pop("creation"))).days
	return {
		"absentees": [
			{k: r[k] for k in ("employee", "employee_name", "farm", "department", "count", "last_absent")}
			for r in page
		],
		"absentees_total": len(absentees),
		"requests": requests,
		"reasons": reasons[:REASON_LIMIT],
	}
