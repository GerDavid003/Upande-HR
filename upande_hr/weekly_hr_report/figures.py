# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""System figures for the Weekly HR Report.

fetch(doc) recomputes the auto fields of a Weekly HR Report from the site's data; it never
touches the manual sections, and it keeps the manual columns of the bed-making rows (matched
by date). compute_totals(doc) derives every total and ratio from what is stored on the doc
(auto and manual alike); the controller runs it on every save, so a manual edit flows into
the totals without a new Fetch.

Other apps' tables (work_management, upande_ta, site-level Disciplinary doctypes) are read
only, and every such read is guarded by has_doctype(), so the report still works where an
app is absent: its figures are then simply zero.

Only APIs present in both Frappe 16.55 and 16.65 (and HRMS 16.53 / 16.60) are used:
frappe.get_all, frappe.db.sql/count/exists/has_column, and the absence deduction's holiday
lookup (hrms get_holiday_list_for_employee with as_on).
"""

import json
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate, now_datetime

from upande_hr.attendance.absence_settings import get_exempt_employees
from upande_hr.attendance.absent_deduction import HolidayDates

SETTINGS = "Weekly HR Report Settings"
REPORT = "Weekly HR Report"

MANAGEMENT, CASUAL, OTHER = "Management", "Casual", "Other"
RULE_FIELDS = {"Designation": "designation", "Employment Type": "employment_type", "Grade": "grade"}

RELIEVING_DATE = "Relieving Date"
VERSION_LOG = "Set Inactive (Version log)"
NEVER_ACTIVE = "Never active (no status change logged)"

HS_ITEMS = (
	"Clinic cases",
	"Workplace accidents",
	"Near misses",
	"PPE / safety inspections",
	"Safety training / toolbox talks",
	"Welfare matters outstanding",
	"LTI days",
)
# H&S rows that print on the ER and H&S page; the others print on the action tracker page.
HS_TABLE_ITEMS = HS_ITEMS[:6]
WORKPLACE_ACCIDENTS = "Workplace accidents"
RAG_AREAS = ("Workforce", "Productivity", "Labour Cost", "Emp. Relations", "Health & Safety", "Compliance")
CANTEEN_MEALS = ("Lunch", "Uji")

ENTERED = "Entered"
ENTERED_BY_HR = "entered by HR"
NOT_RECORDED = "Not recorded"
OTHER_REASON = "Other"
RATE_NOT_SET = "rate not set"

WM_SETTINGS = "Work Management Settings"
WM_PLANNER = "Work Management Planner"

SETTINGS_SNAPSHOT = ("bed_making_task", "bed_length_m")


def tr(label, fields, render, formula_key=None):
	return frappe._dict(label=label, fields=fields, render=render, formula_key=formula_key)


def _pct_of(value, whole):
	return pct_text(value) if flt(whole) else "—"


# The deck's trend rows, read from each week's saved report. {rate} is this week's OT rate label.
TREND = (
	tr(
		"Establishment (expected workforce)",
		("establishment", "establishment_short"),
		lambda r: "\u2014" if cint(r.establishment_short) else str(cint(r.establishment)),
		"establishment",
	),
	tr(
		"Actual headcount in post",
		("workforce_total",),
		lambda r: str(cint(r.workforce_total)),
		"workforce_total",
	),
	tr("Attendance rate (%) (working days only)", ("att_rate",), lambda r: pct_text(r.att_rate), "att_rate"),
	tr(
		"Employee exits (% of {basis})",
		("exits_total", "exits_pct_establishment", "establishment", "workforce_total"),
		lambda r: f"{cint(r.exits_total)} ({_pct_of(r.exits_pct_establishment, cint(r.establishment) or cint(r.workforce_total))})",
		"exits_pct_establishment",
	),
	tr(
		"Bed-making target achievement (%)",
		("beds_achievement",),
		lambda r: pct_text(r.beds_achievement),
		"beds_achievement",
	),
	tr(
		"Labour cost per metre \u2013 actual vs target (KSh)",
		("cost_per_metre", "target_cost_per_metre"),
		lambda r: f"{money(r.cost_per_metre)} / {money(r.target_cost_per_metre)}",
		"cost_per_metre",
	),
	tr(
		"Total labour cost \u2013 wages, OT & canteen (KSh)",
		("total_labour_cost",),
		lambda r: money(r.total_labour_cost),
		"total_labour_cost",
	),
	tr(
		"Overtime hours & cost \u2013 Altura ({rate})",
		("ot_altura_hours", "ot_altura_cost"),
		lambda r: f"{number(r.ot_altura_hours)} h / {money(r.ot_altura_cost)}",
		"ot_altura_cost",
	),
	tr(
		"Overtime hours \u2013 Mutara",
		("ot_mutara_hours",),
		lambda r: f"{number(r.ot_mutara_hours)} h",
		"ot_mutara_hours",
	),
	tr(
		"Weekly canteen cost \u2013 lunch & uji (KSh)",
		("canteen_total",),
		lambda r: money(r.canteen_total),
		"canteen_total",
	),
	tr(
		"Disciplinary / Warnings / Safety incidents",
		("disc_opened", "warnings_issued", "safety_incidents"),
		lambda r: f"{cint(r.disc_opened)} / {cint(r.warnings_issued)} / {cint(r.safety_incidents)}",
		"er_trend",
	),
)


def has_doctype(doctype: str) -> bool:
	return bool(frappe.db.exists("DocType", doctype))


def has_column(doctype: str, column: str) -> bool:
	return has_doctype(doctype) and frappe.db.has_column(doctype, column)


def pct(part, whole) -> float:
	return flt(part) * 100.0 / flt(whole) if flt(whole) else 0.0


def money(value) -> str:
	return f"{flt(value):,.2f}"


def number(value) -> str:
	"""1,234.5 / 400 / 0.25: two decimals at most, trailing zeros dropped."""
	text = f"{flt(value):,.2f}"
	return text.rstrip("0").rstrip(".") if "." in text else text


def pct_text(value) -> str:
	return f"{flt(value):.2f}%"


def week_text(start, end) -> str:
	start, end = getdate(start), getdate(end)
	if start.month == end.month:
		return f"{start.day}\u2013{end.day} {end.strftime('%b')}"
	return f"{start.day} {start.strftime('%b')}\u2013{end.day} {end.strftime('%b')}"


def dq(issue_text, detail, employee=None, employee_name=None, date=None) -> dict:
	return issue(employee, employee_name, date, issue_text, detail)


# ------------------------------------------------------------------------------ fetch


def fetch(doc) -> None:
	"""Recompute every system figure of `doc` (not saved here). Entered values are kept."""
	settings = frappe.get_single(SETTINGS)
	for fieldname in SETTINGS_SNAPSHOT:
		doc.set(fieldname, settings.get(fieldname))

	ctx = Context(doc, settings)
	set_establishment(doc, ctx)
	set_movement(doc, ctx)
	set_attendance(doc, ctx)
	set_recruitment(doc, ctx)
	work = get_work_actuals(ctx.start, ctx.end)
	set_bed_making(doc, ctx, work)
	set_deployment(doc, ctx)
	set_labour_cost(doc, ctx, work)
	set_employee_relations(doc, ctx)
	doc.set("data_quality", ctx.data_quality)
	doc.formulas = json.dumps(ctx.formulas, ensure_ascii=False, sort_keys=True)
	doc.figures_fetched_on = now_datetime()


class Context:
	"""The week, the employees and their exit dates, shared by every section. Sections add
	the captions of figures only Fetch knows how to build (`formulas`) and source gaps
	(`data_quality`)."""

	def __init__(self, doc, settings):
		self.company = doc.company
		self.start = getdate(doc.week_start)
		self.end = add_days(self.start, 6)
		self.dates = [add_days(self.start, i) for i in range(7)]
		self.week = week_text(self.start, self.end)
		self.rules = list(settings.category_map or [])
		self.excluded = {r.employee for r in settings.excluded_employees or [] if r.employee}
		self.cumulative_from = (
			getdate(settings.cumulative_exits_from) if settings.cumulative_exits_from else None
		)
		self.reason_map = {
			(r.reason_for_leaving or "").strip().lower(): (r.report_as or "").strip()
			for r in settings.get("exit_reason_map") or []
			if (r.reason_for_leaving or "").strip() and (r.report_as or "").strip()
		}
		self.reason_labels = list(
			dict.fromkeys(
				(r.report_as or "").strip()
				for r in settings.get("exit_reason_map") or []
				if (r.report_as or "").strip()
			)
		)
		self.sick_types = [r.leave_type for r in settings.get("sick_leave_types") or [] if r.leave_type]
		self.employees = [e for e in get_employees(self.company) if e.name not in self.excluded]
		self.by_name = {e.name: e for e in self.employees}
		self.exits = get_exit_dates(self.employees)
		for e in self.employees:
			e.category = categorise(e, self.rules)
		self.formulas = {}
		self.data_quality = []

	def in_post(self, employee, date) -> bool:
		return in_post(employee, date, self.exits)

	def in_post_on_end(self) -> list:
		return [e for e in self.employees if self.in_post(e, self.end)]

	def note(self, issue_text, detail, **kw):
		self.data_quality.append(dq(issue_text, detail, **kw))


def employee_filters(company: str) -> dict:
	"""Which employees the report covers. Tests patch this to scope to their own records."""
	return {"company": company}


def get_employees(company: str) -> list:
	fields = [
		"name",
		"employee_name",
		"gender",
		"status",
		"designation",
		"grade",
		"employment_type",
		"date_of_joining",
		"relieving_date",
		"reason_for_leaving",
		"reports_to",
	]
	for optional in ("custom_crew_group", "custom_daily_wage"):
		if has_column("Employee", optional):
			fields.append(optional)
	return frappe.get_all("Employee", filters=employee_filters(company), fields=fields, order_by="name")


def categorise(employee, rules) -> str:
	"""First matching rule wins; no match is Other."""
	for rule in rules:
		if rule.match_field == "Any":
			return rule.category
		field = RULE_FIELDS.get(rule.match_field)
		if not field:
			continue
		value = (employee.get(field) or "").strip().lower()
		if value and value == (rule.match_value or "").strip().lower():
			return rule.category
	return OTHER


def get_exit_dates(employees) -> dict:
	"""{employee: _dict(date, source)} for everyone who has exited.

	Relieving Date when set. An Inactive or Left employee without one exits on the date the
	Version log last shows their status set to Inactive/Left (a later switch back to Active
	cancels it). One with no such change was created Inactive and never active: they exit on
	their joining date, so they are never in post, and they are not counted as an exit.
	"""
	exits = {}
	missing = []
	for e in employees:
		if e.relieving_date:
			exits[e.name] = frappe._dict(date=getdate(e.relieving_date), source=RELIEVING_DATE)
		elif e.status in ("Inactive", "Left"):
			missing.append(e.name)
	if not missing:
		return exits

	set_inactive = {}
	versions = frappe.get_all(
		"Version",
		filters={"ref_doctype": "Employee", "docname": ("in", missing), "data": ("like", '%"status"%')},
		fields=["docname", "creation", "data"],
		order_by="creation asc",
	)
	for version in versions:
		try:
			changed = json.loads(version.data or "{}").get("changed") or []
		except ValueError:
			continue
		for change in changed:
			if len(change) != 3 or change[0] != "status":
				continue
			if change[2] in ("Inactive", "Left"):
				set_inactive[version.docname] = getdate(version.creation)
			elif change[2] == "Active":
				set_inactive.pop(version.docname, None)

	by_name = {e.name: e for e in employees}
	for name in missing:
		if name in set_inactive:
			exits[name] = frappe._dict(date=set_inactive[name], source=VERSION_LOG)
		else:
			joined = by_name[name].date_of_joining
			exits[name] = frappe._dict(date=getdate(joined) if joined else None, source=NEVER_ACTIVE)
	return exits


def in_post(employee, date, exits) -> bool:
	"""Joined on or before `date` and not exited by it (exit date on or before `date`)."""
	date = getdate(date)
	if not employee.date_of_joining or getdate(employee.date_of_joining) > date:
		return False
	exit_ = exits.get(employee.name)
	if exit_ and (exit_.date is None or exit_.date <= date):
		return False
	return True


def issue(employee=None, employee_name=None, date=None, issue=None, detail=None) -> dict:
	return {
		"employee": employee,
		"employee_name": employee_name,
		"date": date,
		"issue": issue,
		"detail": detail,
	}


# ------------------------------------------------------------------------------ establishment


def count_establishment(employees) -> dict:
	"""{category_gender: n} plus per-category and own totals, for in-post employees."""
	counts = defaultdict(int)
	for e in employees:
		key = {MANAGEMENT: "mgmt", CASUAL: "casual"}.get(e.category, "other")
		gender = (e.gender or "").lower()
		if gender in ("male", "female"):
			counts[f"{key}_{gender}"] += 1
			counts[f"own_{gender}"] += 1
		counts[f"{key}_total"] += 1
		counts["own_total"] += 1
	return counts


def set_establishment(doc, ctx: Context) -> None:
	staff = ctx.in_post_on_end()
	counts = count_establishment(staff)
	for key in ("mgmt", "casual", "other"):
		for part in ("male", "female", "total"):
			doc.set(f"{key}_{part}", counts.get(f"{key}_{part}", 0))
	for part in ("male", "female", "total"):
		doc.set(f"own_{part}", counts.get(f"own_{part}", 0))
	doc.set(
		"uncategorised",
		[
			issue(
				e.name,
				e.employee_name,
				None,
				_("No category rule matches"),
				", ".join(x for x in (e.designation, e.grade, e.employment_type) if x)
				or _("No designation, grade or employment type"),
			)
			for e in staff
			if e.category == OTHER
		],
	)

	doc.establishment, plans = get_establishment(ctx.company, ctx.end)
	if plans:
		ctx.formulas["establishment_plans"] = (
			" + ".join(f"{name}: {cint(n)}" for name, n in plans) + " positions"
		)
	else:
		ctx.formulas["establishment_plans"] = _("no submitted Staffing Plan covers {0}").format(
			ctx.end.strftime("%d %b")
		)
		ctx.note(
			_("No establishment"),
			_("No submitted Staffing Plan of {0} covers {1}.").format(ctx.company, ctx.end),
		)
	headcount = cint(doc.own_total) + sum(cint(r.male) + cint(r.female) for r in doc.get("outsourced") or [])
	if plans and cint(doc.establishment) < headcount:
		ctx.note(
			_("Establishment below headcount"),
			_(
				"Staffing Plan positions ({0}) are fewer than the actual headcount in post ({1}): the plan may list only new positions. Establishment prints as \u2014 and exits % uses the headcount."
			).format(cint(doc.establishment), headcount),
		)


def get_establishment(company: str, date) -> tuple:
	"""(positions, [(plan, positions)]) over submitted Staffing Plans covering `date`."""
	if not (has_doctype("Staffing Plan") and has_doctype("Staffing Plan Detail")):
		return 0, []
	plans = frappe.db.sql(
		"""select sp.name, sum(d.number_of_positions) as n
		from `tabStaffing Plan` sp
		join `tabStaffing Plan Detail` d on d.parent = sp.name and d.parenttype = 'Staffing Plan'
		where sp.docstatus = 1 and sp.company = %s and sp.from_date <= %s and sp.to_date >= %s
		group by sp.name order by sp.from_date, sp.name""",
		(company, date, date),
		as_list=True,
	)
	return sum(cint(n) for _name, n in plans), [(name, cint(n)) for name, n in plans]


# ------------------------------------------------------------------------------ movement


def set_movement(doc, ctx: Context) -> None:
	rows, exits_by_cat = [], defaultdict(int)
	joiners = 0
	for e in ctx.employees:
		if e.date_of_joining and ctx.start <= getdate(e.date_of_joining) <= ctx.end:
			joiners += 1
			rows.append(movement_row("Joiner", e, getdate(e.date_of_joining)))

	cumulative = 0
	for name, exit_ in ctx.exits.items():
		if exit_.source == NEVER_ACTIVE or not exit_.date:
			continue
		e = ctx.by_name[name]
		if ctx.start <= exit_.date <= ctx.end:
			exits_by_cat[e.category] += 1
			row = movement_row("Exit", e, exit_.date, exit_.source)
			row["reason_group"] = reason_group(row["reason"], ctx.reason_map)
			rows.append(row)
		if exit_.date <= ctx.end and (not ctx.cumulative_from or exit_.date >= ctx.cumulative_from):
			cumulative += 1

	doc.joiners = joiners
	doc.exits_mgmt = exits_by_cat[MANAGEMENT]
	doc.exits_casual = exits_by_cat[CASUAL]
	doc.exits_other = exits_by_cat[OTHER]
	doc.exits_total = sum(exits_by_cat.values())
	doc.exit_reason_labels = "\n".join(ctx.reason_labels)
	ctx.formulas["exits_total"] = _("exit date {0}: Relieving Date, else when set Inactive").format(ctx.week)
	ctx.formulas["cumulative_exits"] = (
		_("exits {0} to {1}").format(ctx.cumulative_from.strftime("%d %b %Y"), ctx.end.strftime("%d %b"))
		if ctx.cumulative_from
		else _("all exits to {0}").format(ctx.end.strftime("%d %b"))
	)
	ctx.formulas["joiners"] = _("Date of Joining {0}").format(ctx.week)
	doc.cumulative_exits = cumulative
	doc.cumulative_from = ctx.cumulative_from
	doc.set("movements", sorted(rows, key=lambda r: (r["movement"], str(r["date"]), r["employee"])))
	doc.set(
		"exit_date_issues",
		[
			issue(
				name,
				ctx.by_name[name].employee_name,
				exit_.date,
				exit_.source,
				_("Status {0} with no Relieving Date").format(ctx.by_name[name].status),
			)
			for name, exit_ in sorted(ctx.exits.items())
			if exit_.source != RELIEVING_DATE and (exit_.date is None or exit_.date <= ctx.end)
		],
	)


def reason_group(reason, reason_map) -> str:
	"""The report's exit reason for an Employee Reason for Leaving (Other when unmapped)."""
	reason = (reason or "").strip()
	if not reason:
		return NOT_RECORDED
	return reason_map.get(reason.lower()) or OTHER_REASON


def movement_row(kind, employee, date, source=None) -> dict:
	return {
		"movement": kind,
		"employee": employee.name,
		"employee_name": employee.employee_name,
		"category": employee.category,
		"date": date,
		"reason": (employee.reason_for_leaving or "").strip() if kind == "Exit" else None,
		"date_source": source or ("Date of Joining" if kind == "Joiner" else None),
	}


# ------------------------------------------------------------------------------ attendance


def attendance_counts(days, attendance, suspect_keys) -> dict:
	"""Pure tally for the attendance section.

	days: [(employee, date)] working days of in-post employees.
	attendance: {(employee, date): status} of submitted Attendance.
	suspect_keys: (employee, date) Absent rows to leave out of the rate.
	"""
	c = defaultdict(float)
	c["working"] = len(days)
	for key in days:
		status = attendance.get(key)
		if status is None:
			c["no_record"] += 1
		elif status in ("Present", "Work From Home"):
			c["present"] += 1
			c["wfh"] += status == "Work From Home"
		elif status == "Half Day":
			c["present"] += 0.5
			c["half_day"] += 1
		elif status == "On Leave":
			c["on_leave"] += 1
		elif status == "Absent":
			if key in suspect_keys:
				c["suspect_in_days"] += 1
			else:
				c["absent"] += 1
	c["expected"] = c["working"] - c["suspect_in_days"]
	c["rate"] = pct(c["present"], c["expected"])
	return c


def set_attendance(doc, ctx: Context) -> None:
	names = [e.name for e in ctx.employees]
	rows = (
		frappe.get_all(
			"Attendance",
			filters={
				"employee": ("in", names),
				"attendance_date": ("between", [ctx.start, ctx.end]),
				"docstatus": 1,
			},
			fields=["employee", "attendance_date", "status", "shift"],
		)
		if names
		else []
	)
	attendance, shifts = {}, {}
	for r in rows:
		key = (r.employee, getdate(r.attendance_date))
		attendance[key] = r.status
		shifts[key] = r.shift

	# The absence deduction's exempt list (HR Settings -> Upande), read through its own helper:
	# exempt staff are left out of every attendance figure, but stay in headcount.
	exempt = set(get_exempt_employees())
	exempt_in_post = [
		e for e in ctx.employees if e.name in exempt and any(ctx.in_post(e, d) for d in ctx.dates)
	]
	doc.att_exempt = len(exempt_in_post)
	doc.set(
		"exempt_from_attendance",
		[
			issue(
				e.name,
				e.employee_name,
				None,
				_("Exempt from attendance"),
				e.designation or _("No designation"),
			)
			for e in exempt_in_post
		],
	)

	holidays = HolidayDates()
	working = set()
	for e in ctx.employees:
		if e.name in exempt:
			continue
		for date in ctx.dates:
			if ctx.in_post(e, date) and not holidays.is_holiday(e.name, date, shifts.get((e.name, date))):
				working.add((e.name, date))

	leave = get_approved_leave(names, ctx.start, ctx.end)
	suspect, suspect_rows = set(), []
	for key, status in sorted(attendance.items()):
		if status != "Absent":
			continue
		employee, date = key
		if employee in exempt:
			continue
		e = ctx.by_name[employee]
		if not ctx.in_post(e, date):
			reason = _("Not in post")
		elif key not in working:
			reason = _("Holiday or week-off")
		elif key in leave:
			reason = _("Approved leave {0}").format(leave[key])
		else:
			continue
		suspect.add(key)
		suspect_rows.append(issue(employee, e.employee_name, date, _("Suspect absence"), reason))

	counts = attendance_counts(sorted(working), attendance, suspect)
	doc.att_working_days = cint(counts["working"])
	doc.att_expected = cint(counts["expected"])
	doc.att_present = counts["present"]
	doc.att_absent = cint(counts["absent"])
	doc.att_on_leave = cint(counts["on_leave"])
	doc.att_half_day = cint(counts["half_day"])
	doc.att_wfh = cint(counts["wfh"])
	doc.att_suspect = len(suspect_rows)
	doc.att_no_record = cint(counts["no_record"])
	set_sick_days(doc, ctx, holidays, shifts)
	doc.set("suspect_absences", suspect_rows)
	doc.set(
		"missing_attendance",
		[
			issue(
				emp,
				ctx.by_name[emp].employee_name,
				date,
				_("No attendance"),
				_("Working day with no submitted Attendance"),
			)
			for emp, date in sorted(working)
			if (emp, date) not in attendance
		],
	)


def set_sick_days(doc, ctx: Context, holidays, shifts) -> None:
	"""Days of approved, submitted Leave Applications of the sick leave types in the week, on
	each employee's working days (holiday list as for attendance). A half day counts 0.5."""
	doc.sick_days = 0
	types = ", ".join(ctx.sick_types) or _("sick leave (no type set)")
	ctx.formulas["sick_days"] = _("Approved {0} applications, {1}").format(types, ctx.week)
	if not ctx.sick_types:
		ctx.note(_("No sick leave type"), _("Set Sick Leave Types in Weekly HR Report Settings."))
		return
	names = [e.name for e in ctx.employees]
	if not names:
		return
	days = 0.0
	for la in frappe.get_all(
		"Leave Application",
		filters={
			"employee": ("in", names),
			"leave_type": ("in", ctx.sick_types),
			"docstatus": 1,
			"status": "Approved",
			"from_date": ("<=", ctx.end),
			"to_date": (">=", ctx.start),
		},
		fields=["employee", "from_date", "to_date", "half_day", "half_day_date"],
	):
		e = ctx.by_name[la.employee]
		half = getdate(la.half_day_date or la.from_date) if cint(la.half_day) else None
		for i in range(date_diff(la.to_date, la.from_date) + 1):
			date = getdate(add_days(la.from_date, i))
			if not (ctx.start <= date <= ctx.end) or not ctx.in_post(e, date):
				continue
			if holidays.is_holiday(e.name, date, shifts.get((e.name, date))):
				continue
			days += 0.5 if date == half else 1
	doc.sick_days = days


def get_approved_leave(employees, start, end) -> dict:
	"""{(employee, date): leave application} for approved, submitted leave in the week."""
	if not employees:
		return {}
	out = {}
	for la in frappe.get_all(
		"Leave Application",
		filters={
			"employee": ("in", employees),
			"docstatus": 1,
			"status": "Approved",
			"from_date": ("<=", end),
			"to_date": (">=", start),
		},
		fields=["name", "employee", "from_date", "to_date"],
	):
		for i in range(date_diff(la.to_date, la.from_date) + 1):
			out[(la.employee, getdate(add_days(la.from_date, i)))] = la.name
	return out


# ------------------------------------------------------------------------------ recruitment


def set_recruitment(doc, ctx: Context) -> None:
	start, end = ctx.start, ctx.end
	vacancies = []
	open_designations = set()
	if has_doctype("Job Opening"):
		openings = frappe.get_all(
			"Job Opening",
			filters={"company": ctx.company, "status": "Open", "posted_on": ("<=", f"{end} 23:59:59")},
			fields=["name", "job_title", "designation", "vacancies", "planned_vacancies", "closes_on"],
			order_by="posted_on",
		)
		for o in openings:
			open_designations.add(o.designation)
			vacancies.append(
				{
					"position": o.job_title or o.designation,
					"required": cint(o.vacancies) or cint(o.planned_vacancies) or 1,
					"expected_date": o.closes_on,
					"stage": opening_stage(o.name),
					"source": _("Job Opening {0}").format(o.name),
				}
			)
	if has_doctype("Staffing Plan"):
		for d in frappe.db.sql(
			"""select sp.name, sp.to_date, d.designation, d.vacancies
			from `tabStaffing Plan` sp join `tabStaffing Plan Detail` d on d.parent = sp.name
			where sp.docstatus = 1 and sp.company = %s and sp.from_date <= %s and sp.to_date >= %s
			and d.vacancies > 0 order by sp.from_date, d.idx""",
			(ctx.company, end, end),
			as_dict=True,
		):
			if d.designation in open_designations:
				continue
			vacancies.append(
				{
					"position": d.designation,
					"required": cint(d.vacancies),
					"expected_date": d.to_date,
					"stage": _("Planned (no Job Opening)"),
					"source": _("Staffing Plan {0}").format(d.name),
				}
			)
	doc.set("vacancies", vacancies)

	day_range = [f"{start} 00:00:00", f"{end} 23:59:59"]
	doc.applications_received = (
		frappe.db.count("Job Applicant", {"creation": ("between", day_range)})
		if has_doctype("Job Applicant")
		else 0
	)
	doc.interviews_held = (
		frappe.db.count(
			"Interview", {"scheduled_on": ("between", [start, end]), "status": ("!=", "Cancelled")}
		)
		if has_doctype("Interview")
		else 0
	)
	if has_doctype("Job Offer"):
		offers = frappe.get_all(
			"Job Offer",
			filters={"offer_date": ("between", [start, end]), "docstatus": ("<", 2)},
			fields=["status"],
		)
		doc.offers_made = len(offers)
		doc.offers_accepted = sum(1 for o in offers if o.status == "Accepted")
	else:
		doc.offers_made = doc.offers_accepted = 0

	doc.avg_days_to_fill, doc.days_to_fill_basis = 0, None
	if has_doctype("Job Opening"):
		closed = frappe.get_all(
			"Job Opening",
			filters={
				"company": ctx.company,
				"closed_on": ("between", [add_days(end, -365), end]),
				"posted_on": ("is", "set"),
			},
			fields=["posted_on", "closed_on"],
		)
		spans = [date_diff(c.closed_on, getdate(c.posted_on)) for c in closed]
		spans = [s for s in spans if s >= 0]
		if spans:
			doc.avg_days_to_fill = flt(sum(spans) / len(spans), 1)
			doc.days_to_fill_basis = _("{0} opening(s) closed in the 12 months to the week end").format(
				len(spans)
			)
		else:
			doc.days_to_fill_basis = _("No opening closed in the 12 months to the week end")

	week = ctx.week
	ctx.formulas.update(
		{
			"applications_received": _("Job Applicant created {0}").format(week),
			"interviews_held": _("Interview scheduled {0}, not cancelled").format(week),
			"offers": _("Job Offer dated {0}; accepted = now Accepted").format(week),
			"avg_days_to_fill": _(
				"Closed On \u2212 Posted On, Job Openings closed in the 12 months to {0}"
			).format(end.strftime("%d %b")),
			"vacancies": _("open Job Openings + Staffing Plan vacancies covering {0}").format(
				end.strftime("%d %b")
			),
		}
	)


def opening_stage(opening: str) -> str:
	offers = 0
	applicants = (
		frappe.get_all("Job Applicant", filters={"job_title": opening}, pluck="name")
		if has_doctype("Job Applicant")
		else []
	)
	if applicants and has_doctype("Job Offer"):
		offers = frappe.db.count("Job Offer", {"job_applicant": ("in", applicants), "docstatus": ("<", 2)})
	if offers:
		return _("Offer made")
	if has_doctype("Interview") and frappe.db.count("Interview", {"job_opening": opening}):
		return _("Interviewing")
	if applicants:
		return _("Screening ({0} applicants)").format(len(applicants))
	return _("Advertised")


# ------------------------------------------------------------------------------ work actuals


def get_work_actuals(start, end) -> list:
	"""Rows of submitted Work Management Actuals by work date; [] without work_management."""
	if not (has_doctype("Work Management Actuals") and has_doctype("Work Actuals Employee")):
		return []
	reason = (
		"a.custom_short_reason" if has_column("Work Management Actuals", "custom_short_reason") else "null"
	)
	return frappe.db.sql(
		f"""select e.employee, e.work_date, e.actual_quantity, e.amount, e.count_in_payroll,
			a.task, a.name as actuals, {reason} as short_reason
		from `tabWork Actuals Employee` e
		join `tabWork Management Actuals` a on a.name = e.parent
		where e.parenttype = 'Work Management Actuals' and a.docstatus = 1
		and e.work_date between %s and %s""",
		(start, end),
		as_dict=True,
	)


def get_planned_beds(company, task, dates) -> tuple:
	"""({date: planned beds}, total quantity, total mandays) from submitted Work Management
	Planners for `task` that touch `dates`.

	A one-day planner plans its Quantity on that day. A planner over several days spreads its
	Quantity evenly over its Working Days (every day of the range, or Mon-Sat first when the
	range has more days than Working Days). The quantity and mandays totals cover only the
	planners' share in the week and give the planned beds per person per day.
	"""
	planned = defaultdict(float)
	if not (task and has_doctype(WM_PLANNER)):
		return planned, 0.0, 0.0
	start, end = dates[0], dates[-1]
	filters = {"task": task, "docstatus": 1, "from_date": ("<=", end), "to_date": (">=", start)}
	if has_column(WM_PLANNER, "company"):
		filters["company"] = company
	quantity = mandays = 0.0
	for p in frappe.get_all(
		WM_PLANNER,
		filters=filters,
		fields=["from_date", "to_date", "working_days", "quantity", "people_per_day", "person_days"],
	):
		span = [add_days(p.from_date, i) for i in range(date_diff(p.to_date, p.from_date) + 1)]
		working = cint(p.working_days) or len(span)
		if working < len(span):
			span = ([d for d in span if d.weekday() != 6] + [d for d in span if d.weekday() == 6])[:working]
		per_day = flt(p.quantity) / len(span) if span else 0
		people = flt(p.person_days) / len(span) if flt(p.person_days) and span else flt(p.people_per_day)
		for date in span:
			date = getdate(date)
			if start <= date <= end:
				planned[date] += per_day
				quantity += per_day
				mandays += people
	return planned, quantity, mandays


def set_bed_making(doc, ctx: Context, work) -> None:
	task = doc.bed_making_task
	beds, reasons = defaultdict(float), defaultdict(set)
	for w in work:
		if task and w.task == task:
			date = getdate(w.work_date)
			beds[date] += flt(w.actual_quantity)
			if w.short_reason:
				reasons[date].add(w.short_reason.strip())
	planned, quantity, mandays = get_planned_beds(ctx.company, task, ctx.dates)
	doc.bed_daily_target = flt(quantity / mandays, 2) if mandays else 0
	ctx.formulas["bed_daily_target"] = (
		f"{number(quantity)} planned beds ÷ {number(mandays)} mandays" if mandays else _("no Planner")
	)

	kept = {getdate(r.date): r for r in doc.get("bed_days") or [] if r.date}
	rows = []
	for date in ctx.dates:
		if date.weekday() == 6 and not beds.get(date) and not planned.get(date):
			continue
		row = kept.get(date)
		system_reason = "; ".join(sorted(reasons.get(date, ())))
		rows.append(
			{
				"date": date,
				"day": date.strftime("%a"),
				"expected_beds": flt(planned.get(date, 0), 2),
				"actual_beds": beds.get(date, 0),
				"reason": (row.reason if row and row.reason else system_reason) or None,
				"system_reason": system_reason or None,
			}
		)
	doc.set("bed_days", rows)

	if not task:
		ctx.note(_("No bed-making Task"), _("Set the Bed-making Task in Weekly HR Report Settings."))
		return
	worked = [r for r in rows if r["expected_beds"] or r["actual_beds"]]
	if not any(r["expected_beds"] for r in rows):
		ctx.note(
			_("No bed-making plan"),
			_("No submitted Work Management Planner for {0} in the week.").format(task),
		)
	elif worked and all(flt(r["expected_beds"]) == flt(r["actual_beds"]) for r in worked):
		ctx.note(
			_("Plan equals actual every day"),
			_(
				"Planner Quantity equals the beds on Actuals on every bed-making day: achievement is 100% by construction."
			),
		)
	for r in rows:
		if r["actual_beds"] and not r["expected_beds"]:
			ctx.note(
				_("Beds made without a plan"),
				_("{0} beds on Actuals, no Planner.").format(number(r["actual_beds"])),
				date=r["date"],
			)


def set_deployment(doc, ctx: Context) -> None:
	names = {e.name: e.employee_name for e in ctx.employees}
	missing = {e.reports_to for e in ctx.employees if e.reports_to and e.reports_to not in names}
	if missing:
		names.update(
			dict(
				frappe.get_all(
					"Employee",
					filters={"name": ("in", list(missing))},
					fields=["name", "employee_name"],
					as_list=True,
				)
			)
		)
	groups = defaultdict(int)
	for e in ctx.in_post_on_end():
		if e.category != CASUAL:
			continue
		crew = e.get("custom_crew_group") or _("No crew group")
		lead = names.get(e.reports_to) if e.reports_to else None
		groups[(crew, lead or _("No lead set"))] += 1
	doc.set(
		"deployment",
		[
			{"crew_group": crew, "lead": lead, "headcount": n}
			for (crew, lead), n in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))
		],
	)


# ------------------------------------------------------------------------------ labour cost


def get_wm_settings() -> frappe._dict:
	"""The Work Management Settings values the report reads (zeros without work_management)."""
	out = frappe._dict(current_daily_wage=0, pay_weekly_off_on_full_attendance=0, weekly_off_bonus_amount=0)
	if not has_doctype(WM_SETTINGS):
		return out
	meta = frappe.get_meta(WM_SETTINGS)
	for fieldname in out:
		if meta.has_field(fieldname):
			out[fieldname] = frappe.db.get_single_value(WM_SETTINGS, fieldname) or 0
	return out


def rate_breakdown(counts: dict) -> str:
	"""{rate: n} -> "(50 x 400) + (1 x 2,300)", highest count first."""
	parts = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
	return " + ".join(f"({n} \u00d7 {number(rate)})" for rate, n in parts)


def set_labour_cost(doc, ctx: Context, work) -> None:
	wm = get_wm_settings()
	casuals = [e for e in ctx.in_post_on_end() if e.category == CASUAL]
	wages = {e.name: flt(e.get("custom_daily_wage")) for e in ctx.employees}

	# Daily casual baseline: each casual in post at their own Employee Daily Wage.
	by_rate = defaultdict(int)
	for e in casuals:
		by_rate[wages[e.name]] += 1
		if not wages[e.name]:
			ctx.note(
				_("No daily wage"),
				_("Casual in post with no Daily Wage on the Employee."),
				employee=e.name,
				employee_name=e.employee_name,
			)
	doc.casual_daily_baseline = sum(rate * n for rate, n in by_rate.items())
	doc.week_estimate = flt(doc.casual_daily_baseline) * 7
	doc.month_estimate = flt(doc.casual_daily_baseline) * 30
	ctx.formulas["casual_daily_baseline"] = rate_breakdown(by_rate) or _("no casuals in post")

	# The daily wage the target cost per metre is built on.
	if flt(wm.current_daily_wage):
		doc.daily_wage = flt(wm.current_daily_wage)
		doc.daily_wage_source = _("Work Management Settings Current Daily Wage")
	else:
		common = sorted(((n, rate) for rate, n in by_rate.items() if rate), reverse=True)
		doc.daily_wage = common[0][1] if common else 0
		doc.daily_wage_source = _("Most common Employee Daily Wage of casuals in post ({0} of {1})").format(
			common[0][0] if common else 0, len(casuals)
		)
		if has_doctype(WM_SETTINGS):
			ctx.note(
				_("WM daily wage not set"),
				_(
					"Work Management Settings Current Daily Wage is 0 (no Work Task Rate has a Daily Wage Basis); used the most common casual Daily Wage, {0}."
				).format(number(doc.daily_wage)),
			)

	# Actual wages: Work Management Actuals rows counted in payroll.
	paid = [w for w in work if cint(w.count_in_payroll)]
	doc.casual_wages = sum(flt(w.amount) for w in paid)
	days = {(w.employee, getdate(w.work_date)) for w in paid}
	doc.casual_wage_days = len(days)
	doc.bed_maker_wages = sum(
		flt(w.amount) for w in paid if doc.bed_making_task and w.task == doc.bed_making_task
	)
	days_by_rate = defaultdict(int)
	for employee, _date in days:
		days_by_rate[wages.get(employee, 0)] += 1

	# Paid rest day: WM pays one off day per casual who worked in the week, at a flat amount.
	worked = {w.employee for w in paid}
	rest_day = [e for e in ctx.employees if e.name in worked and e.category == CASUAL]
	pays_off_day = cint(wm.pay_weekly_off_on_full_attendance)
	doc.rest_day_casuals = len(rest_day) if pays_off_day else 0
	doc.rest_day_rate = flt(wm.weekly_off_bonus_amount) if pays_off_day else 0
	doc.rest_day_amount = doc.rest_day_casuals * flt(doc.rest_day_rate)
	work_part = " + ".join(
		f"{n} days @ {number(rate)}" for rate, n in sorted(days_by_rate.items(), key=lambda kv: -kv[1])
	)
	ctx.formulas["wage_days"] = work_part
	ctx.formulas["rest_days"] = (
		f"{doc.rest_day_casuals} rest days @ {number(doc.rest_day_rate)} (WM weekly off-day amount)"
		if pays_off_day
		else _("WM does not pay the weekly off day")
	)

	set_overtime(doc, ctx)
	set_canteen(doc, ctx)


def set_overtime(doc, ctx: Context) -> None:
	"""Approved hours on submitted Bulk Overtime, priced as HRMS prices a Fixed Hourly Rate
	Overtime Type: hours x hourly rate x standard multiplier. A type with no hourly rate is
	priced at 0 and reported, never given a default."""
	doc.ot_altura_hours = doc.ot_altura_cost = doc.ot_altura_rate = 0
	doc.ot_rate_label = _("no overtime this week")
	if not (has_doctype("Bulk Overtime") and has_doctype("Bulk Overtime Entry")):
		ctx.formulas["ot_altura_cost"] = doc.ot_rate_label
		return
	rows = frappe.db.sql(
		"""select e.employee, e.approved_hours, e.overtime_type
		from `tabBulk Overtime Entry` e join `tabBulk Overtime` b on b.name = e.parent
		where b.docstatus = 1 and b.company = %s and e.overtime_date between %s and %s""",
		(ctx.company, ctx.start, ctx.end),
		as_dict=True,
	)
	types = {}
	if has_doctype("Overtime Type"):
		meta = frappe.get_meta("Overtime Type")
		fields = ["name"] + [
			f
			for f in ("hourly_rate", "standard_multiplier", "overtime_calculation_method")
			if meta.has_field(f)
		]
		types = {t.name: t for t in frappe.get_all("Overtime Type", fields=fields)}

	hours_by_type = defaultdict(float)
	cost = 0.0
	for r in rows:
		if r.employee in ctx.excluded:
			continue
		h = flt(r.approved_hours)
		t = types.get(r.overtime_type) or frappe._dict()
		hours_by_type[r.overtime_type] += h
		cost += h * flt(t.hourly_rate) * (flt(t.standard_multiplier) or 1)
	doc.ot_altura_hours = flt(sum(hours_by_type.values()), 2)
	doc.ot_altura_cost = flt(cost, 2)
	if not hours_by_type:
		ctx.formulas["ot_altura_cost"] = doc.ot_rate_label
		return

	main = max(hours_by_type, key=hours_by_type.get)
	t = types.get(main) or frappe._dict()
	multiplier = flt(t.standard_multiplier) or 1
	doc.ot_altura_rate = flt(t.hourly_rate) * multiplier
	doc.ot_rate_label = (
		f"{number(multiplier)}\u00d7 @ KSh {money(doc.ot_altura_rate)}/hr"
		if doc.ot_altura_rate
		else f"{number(multiplier)}\u00d7 @ {RATE_NOT_SET}"
	)
	ctx.formulas["ot_altura_cost"] = " + ".join(
		f"{number(h)} h \u00d7 "
		+ (
			f"KSh {money(types[name].hourly_rate)} \u00d7 {number(flt(types[name].standard_multiplier) or 1)}"
			if name in types and flt(types[name].hourly_rate)
			else f"({name or _('no type')}: {RATE_NOT_SET})"
		)
		for name, h in sorted(hours_by_type.items())
	)
	for name, h in sorted(hours_by_type.items()):
		if not (name in types and flt(types[name].hourly_rate)):
			ctx.note(
				_("OT rate not set"),
				_(
					"Overtime Type {0} has no Hourly Rate: {1} h priced at 0. Set its Hourly Rate (Fixed Hourly Rate); HRMS pays hours \u00d7 Hourly Rate \u00d7 Standard Multiplier."
				).format(name or _("(none)"), number(h)),
			)


def set_canteen(doc, ctx: Context) -> None:
	"""Fill each canteen row from Daily Meal Cost (cost per pax) and Meal Checkin (pax per day,
	days) when they hold the week, matching the row's meal to their meal type by name. A row
	the system has nothing for keeps what HR entered."""
	costs = defaultdict(list)  # meal -> [(date, cost)]
	if has_doctype("Daily Meal Cost") and has_doctype("Daily Meal Cost Item"):
		company = "and m.company = %(company)s" if has_column("Daily Meal Cost", "company") else ""
		for m in frappe.db.sql(
			f"""select m.date, i.meal_type, i.cost_per_meal
			from `tabDaily Meal Cost` m join `tabDaily Meal Cost Item` i on i.parent = m.name
			where m.docstatus < 2 and m.date between %(start)s and %(end)s {company}""",
			{"company": ctx.company, "start": ctx.start, "end": ctx.end},
			as_dict=True,
		):
			costs[(m.meal_type or "").strip().lower()].append((getdate(m.date), flt(m.cost_per_meal)))
	pax = defaultdict(dict)  # meal -> {date: n}
	if has_doctype("Meal Checkin"):
		for r in frappe.db.sql(
			"""select date(time) as d, log_type, count(*) as n from `tabMeal Checkin`
			where time between %s and %s group by date(time), log_type""",
			(f"{ctx.start} 00:00:00", f"{ctx.end} 23:59:59"),
			as_dict=True,
		):
			pax[(r.log_type or "").strip().lower()][getdate(r.d)] = cint(r.n)

	rows = {(r.meal_type or "").strip().lower(): r for r in doc.get("canteen") or []}
	for meal in sorted(set(costs) | set(pax)):
		if meal and meal not in rows:
			rows[meal] = doc.append("canteen", {"meal_type": meal.title()})
	for meal, row in rows.items():
		sources = []
		counts = pax.get(meal) or {}
		if counts:
			row.days = len(counts)
			row.pax_per_day = flt(sum(counts.values()) / len(counts), 2)
			sources.append("Meal Checkin")
		if costs.get(meal):
			by_date = costs[meal]
			if counts:
				# Each day's checkins at that day's cost; days with no cost record at the average.
				average = sum(c for _d, c in by_date) / len(by_date)
				day_cost = dict(by_date)
				row.total_cost = flt(sum(n * day_cost.get(d, average) for d, n in counts.items()), 2)
			else:
				row.total_cost = flt(
					sum(c for _d, c in by_date) / len(by_date) * flt(row.pax_per_day) * cint(row.days), 2
				)
			sources.append("Daily Meal Cost")
		row.source = " / ".join(sources) if sources else ENTERED
	unsourced = [m for m in CANTEEN_MEALS if m.lower() not in costs and m.lower() not in pax]
	if unsourced:
		ctx.note(
			_("Canteen entered by HR"),
			_("No Meal Checkin or Daily Meal Cost for {0} in the week.").format(", ".join(unsourced)),
		)


# ------------------------------------------------------------------------------ employee relations


def set_employee_relations(doc, ctx: Context) -> None:
	start, end = ctx.start, ctx.end
	doc.disc_opened = doc.disc_closed = doc.disc_outstanding = 0
	cases = []
	if has_doctype("Disciplinary Case") and has_column("Disciplinary Case", "date_reported"):
		state = "workflow_state" if has_column("Disciplinary Case", "workflow_state") else "null"
		closed_on = "closed_on" if has_column("Disciplinary Case", "closed_on") else "null"
		category = "category" if has_column("Disciplinary Case", "category") else "null"
		for c in frappe.db.sql(
			f"""select name, employee, employee_name, {category} as category, {state} as state,
				date_reported, {closed_on} as closed_on
			from `tabDisciplinary Case` where docstatus < 2 and date_reported <= %s order by date_reported""",
			(end,),
			as_dict=True,
		):
			if c.employee in ctx.excluded:
				continue
			reported = getdate(c.date_reported)
			closed = getdate(c.closed_on) if c.closed_on else None
			event = None
			if start <= reported:
				doc.disc_opened += 1
				event = _("Opened")
			if closed and start <= closed <= end:
				doc.disc_closed += 1
				event = _("Closed")
			# A case set Closed without a Closed On date is treated as closed, not outstanding.
			if not (closed and closed <= end) and c.state != "Closed":
				doc.disc_outstanding += 1
				event = event or _("Outstanding")
			if event:
				cases.append(
					{
						"event": event,
						"case_id": c.name,
						"employee_name": c.employee_name,
						"category": c.category,
						"state": c.state,
						"date_reported": reported,
						"closed_on": closed,
					}
				)
	doc.set("cases", cases)

	doc.grievances_received = doc.grievances_resolved = 0
	if has_doctype("Employee Grievance"):
		doc.grievances_received = frappe.db.count(
			"Employee Grievance", {"date": ("between", [start, end]), "docstatus": ("<", 2)}
		)
		if has_column("Employee Grievance", "resolution_date"):
			doc.grievances_resolved = frappe.db.count(
				"Employee Grievance", {"resolution_date": ("between", [start, end]), "docstatus": ("<", 2)}
			)

	doc.warnings_issued = 0
	if has_doctype("Disciplinary Warning") and has_column("Disciplinary Warning", "issue_date"):
		filters = {"issue_date": ("between", [start, end]), "docstatus": ("<", 2)}
		if ctx.excluded and has_column("Disciplinary Warning", "employee"):
			filters["employee"] = ("not in", list(ctx.excluded))
		doc.warnings_issued = frappe.db.count("Disciplinary Warning", filters)

	doc.show_cause_letters = 0
	if has_doctype("Show Cause Letter"):
		filters = {"issue_date": ("between", [start, end]), "docstatus": 1}
		if ctx.excluded:
			filters["employee"] = ("not in", list(ctx.excluded))
		doc.show_cause_letters = frappe.db.count("Show Cause Letter", filters)

	week = ctx.week
	ctx.formulas.update(
		{
			"show_cause_letters": _("Show Cause Letter, issue date {0}").format(week),
			"disc_opened": _("Disciplinary Case: date reported / closed on {0}").format(week),
			"disc_outstanding": _("Disciplinary Case reported by {0}, not closed").format(
				end.strftime("%d %b")
			),
			"grievances": _("Employee Grievance: date / resolution date {0}").format(week),
			"warnings_issued": _("Disciplinary Warning, issue date {0}").format(week),
		}
	)


# ------------------------------------------------------------------------------ totals (every save)


def compute_totals(doc) -> None:
	"""Derive totals, ratios and their print captions from the stored system and entered values."""
	# Headcount
	out_m = out_f = 0
	for r in doc.get("outsourced") or []:
		r.total = cint(r.male) + cint(r.female)
		out_m += cint(r.male)
		out_f += cint(r.female)
	doc.outsourced_male, doc.outsourced_female, doc.outsourced_total = out_m, out_f, out_m + out_f
	doc.workforce_male = cint(doc.own_male) + out_m
	doc.workforce_female = cint(doc.own_female) + out_f
	doc.workforce_total = cint(doc.own_total) + out_m + out_f
	doc.male_share = pct(doc.workforce_male, doc.workforce_total)
	doc.female_share = pct(doc.workforce_female, doc.workforce_total)
	doc.mgmt_share = pct(doc.mgmt_total, doc.workforce_total)
	doc.casual_share = pct(doc.casual_total, doc.workforce_total)

	# Movement
	doc.weekly_turnover = pct(doc.exits_total, doc.workforce_total)
	doc.cumulative_turnover = pct(doc.cumulative_exits, doc.workforce_total)
	# A Staffing Plan below the headcount (it lists only new positions) or missing is no
	# establishment: it prints as a dash and exits % uses the headcount in post.
	doc.establishment_short = cint(
		cint(doc.establishment) < cint(doc.workforce_total) or not cint(doc.establishment)
	)
	doc.exits_pct_establishment = pct(
		doc.exits_total, doc.workforce_total if doc.establishment_short else doc.establishment
	)

	# Attendance
	doc.att_rate = pct(doc.att_present, doc.att_expected)

	# Bed making
	planned = actual = 0.0
	for r in doc.get("bed_days") or []:
		r.deficit = flt(r.expected_beds) - flt(r.actual_beds)
		planned += flt(r.expected_beds)
		actual += flt(r.actual_beds)
	doc.beds_expected = flt(planned, 2)
	doc.beds_actual = actual
	doc.beds_deficit = planned - actual
	doc.metres_expected = flt(planned * flt(doc.bed_length_m), 2)
	doc.metres_actual = flt(actual * flt(doc.bed_length_m), 2)
	doc.beds_achievement = pct(actual, planned)

	# Labour cost
	doc.total_casual_wages = flt(doc.casual_wages) + flt(doc.rest_day_amount)
	doc.casual_wage_budget = flt(doc.week_estimate)
	doc.casual_wage_variance = flt(doc.casual_wage_budget) - flt(doc.total_casual_wages)
	doc.cost_per_metre = flt(doc.bed_maker_wages) / flt(doc.metres_actual) if flt(doc.metres_actual) else 0
	per_person_metres = flt(doc.bed_daily_target) * flt(doc.bed_length_m)
	doc.target_cost_per_metre = flt(doc.daily_wage) / per_person_metres if per_person_metres else 0
	doc.cost_per_metre_variance = (
		flt(doc.cost_per_metre) - flt(doc.target_cost_per_metre) if flt(doc.cost_per_metre) else 0
	)
	doc.ot_total_hours = flt(doc.ot_altura_hours) + flt(doc.ot_mutara_hours)
	doc.ot_total_cost = flt(doc.ot_altura_cost) + flt(doc.ot_mutara_cost)
	canteen = daily = 0.0
	for r in doc.get("canteen") or []:
		r.total_pax = flt(r.pax_per_day) * cint(r.days)
		r.cost_per_pax = flt(flt(r.total_cost) / flt(r.total_pax), 2) if flt(r.total_pax) else 0
		r.source = r.source or ENTERED
		canteen += flt(r.total_cost)
		daily += flt(r.cost_per_pax)
	doc.canteen_total = canteen
	doc.canteen_daily_cost = daily
	doc.total_labour_cost = flt(doc.total_casual_wages) + flt(doc.ot_total_cost) + canteen
	# No OT or canteen budget exists in the system: as in the deck, their budget = actual.
	doc.labour_budget = flt(doc.casual_wage_budget) + flt(doc.ot_total_cost) + canteen
	doc.budget_variance = flt(doc.labour_budget) - flt(doc.total_labour_cost)

	# ER and H&S
	doc.safety_incidents = hs_count(doc, WORKPLACE_ACCIDENTS)

	set_formulas(doc)


def hs_count(doc, item) -> int:
	return sum(cint(r.count) for r in doc.get("hs_items") or [] if (r.item or "").strip() == item)


def canteen_formula(row) -> str:
	return (
		f"KSh {money(row.total_cost)} \u00f7 {number(row.total_pax)} pax"
		f" ({number(row.pax_per_day)} \u00d7 {cint(row.days)} days)"
	)


def exits_basis(doc) -> str:
	return "headcount" if cint(doc.establishment_short) else "establishment"


def establishment_note(doc) -> str:
	if not cint(doc.establishment):
		return _("No Staffing Plan covers the week; % of headcount")
	return _("Staffing Plan covers only {0} positions; % of headcount").format(cint(doc.establishment))


def set_formulas(doc) -> None:
	"""The caption printed under each figure: the calculation with this week's numbers.
	Fetch stores the captions only it can build; the derived ones are rebuilt here."""
	try:
		f = json.loads(doc.formulas) if doc.formulas else {}
	except ValueError:
		f = {}
	length = number(doc.bed_length_m)
	parts = [f"{cint(doc.mgmt_total)} mgmt", f"{cint(doc.casual_total)} casuals"]
	if cint(doc.other_total):
		parts.append(f"{cint(doc.other_total)} other")
	parts.append(f"{cint(doc.outsourced_total)} outsourced")
	canteen_rows = [r for r in doc.get("canteen") or [] if flt(r.total_cost) or flt(r.pax_per_day)]
	canteen_sources = {r.source or ENTERED for r in canteen_rows}
	canteen_by = ENTERED_BY_HR if canteen_sources <= {ENTERED} else " / ".join(sorted(canteen_sources))
	f.update(
		{
			"workforce_total": " + ".join(parts),
			"own_total": f"{cint(doc.mgmt_total)} mgmt + {cint(doc.casual_total)} casuals"
			+ (f" + {cint(doc.other_total)} other" if cint(doc.other_total) else ""),
			"outsourced_total": f"{ENTERED_BY_HR}: {cint(doc.outsourced_male)} M + {cint(doc.outsourced_female)} F"
			if cint(doc.outsourced_total)
			else ENTERED_BY_HR,
			"att_rate": f"{number(doc.att_present)} present \u00f7 {cint(doc.att_expected)} expected working days"
			+ (f" \u00b7 {cint(doc.att_exempt)} exempt staff excluded" if cint(doc.att_exempt) else ""),
			"weekly_turnover": f"{cint(doc.exits_total)} exits ÷ {cint(doc.workforce_total)} headcount",
			"exits_pct_establishment": f"{cint(doc.exits_total)} exits \u00f7 {cint(doc.workforce_total)} headcount \u00b7 "
			+ establishment_note(doc)
			if cint(doc.establishment_short)
			else f"{cint(doc.exits_total)} exits \u00f7 {cint(doc.establishment)} establishment",
			"cumulative_turnover": f"{cint(doc.cumulative_exits)} exits ÷ {cint(doc.workforce_total)} headcount",
			"beds_achievement": f"{number(doc.beds_actual)} actual ÷ {number(doc.beds_expected)} planned beds",
			"beds_deficit": f"{number(doc.beds_expected)} planned \u2212 {number(doc.beds_actual)} actual",
			"metres_actual": f"{number(doc.beds_actual)} beds \u00d7 {length} m",
			"metres_expected": f"{number(doc.beds_expected)} beds \u00d7 {length} m",
			"cost_per_metre": f"KSh {money(doc.bed_maker_wages)} bed-maker wages ÷ {number(doc.metres_actual)} m ({number(doc.beds_actual)} beds \u00d7 {length} m)",
			"target_cost_per_metre": f"KSh {number(doc.daily_wage)} daily wage ÷ ({number(doc.bed_daily_target)} bed/person/day \u00d7 {length} m)",
			"week_estimate": f"{money(doc.casual_daily_baseline)} \u00d7 7",
			"month_estimate": f"{money(doc.casual_daily_baseline)} \u00d7 30",
			"total_casual_wages": f"{money(doc.casual_wages)} work actuals + {money(doc.rest_day_amount)} rest days",
			"casual_wage_variance": f"{money(doc.casual_wage_budget)} budget \u2212 {money(doc.total_casual_wages)} actual",
			"ot_mutara_hours": ENTERED_BY_HR,
			"ot_mutara_cost": ENTERED_BY_HR,
			"ot_total_cost": f"{money(doc.ot_altura_cost)} Altura + {money(doc.ot_mutara_cost)} Mutara",
			"canteen_total": " + ".join(f"{r.meal_type} {money(r.total_cost)}" for r in canteen_rows)
			+ f" ({canteen_by})"
			if canteen_rows
			else _("nothing entered"),
			"canteen_daily_cost": " + ".join(
				f"1 {r.meal_type} (KSh {money(r.cost_per_pax)})" for r in canteen_rows if flt(r.cost_per_pax)
			)
			or _("nothing entered"),
			"total_labour_cost": f"{money(doc.total_casual_wages)} wages + {money(doc.ot_total_cost)} OT + {money(doc.canteen_total)} canteen",
			"labour_budget": f"{money(doc.casual_wage_budget)} 7-day estimate + {money(doc.ot_total_cost)} OT + {money(doc.canteen_total)} canteen; budget for OT and canteen = actual",
			"budget_variance": f"{money(doc.labour_budget)} budget \u2212 {money(doc.total_labour_cost)} actual",
			"hs": ENTERED_BY_HR,
			"safety_incidents": f"{WORKPLACE_ACCIDENTS.lower()}, {ENTERED_BY_HR}",
			"er_trend": f"{cint(doc.disc_opened)} cases opened / {cint(doc.warnings_issued)} warnings / {cint(doc.safety_incidents)} workplace accidents",
		}
	)
	for r in doc.get("canteen") or []:
		f[f"canteen:{r.meal_type}"] = canteen_formula(r) + (
			f" ({ENTERED_BY_HR})" if (r.source or ENTERED) == ENTERED else f" ({r.source})"
		)
	f["establishment"] = (
		establishment_note(doc) if cint(doc.establishment_short) else f.get("establishment_plans")
	)
	rest = f.get("rest_days") if cint(doc.rest_day_casuals) else None
	f["net_days"] = " + ".join(x for x in (f.get("wage_days"), rest) if x)
	doc.formulas = json.dumps(f, ensure_ascii=False, sort_keys=True)


# ------------------------------------------------------------------------------ trend


def set_trend(doc) -> None:
	"""Weeks n-2, n-1, n, n+1 from saved reports (this doc for week n). Only this week's
	column carries a formula."""
	start = getdate(doc.week_start)
	weeks = [add_days(start, 7 * k) for k in (-2, -1, 0, 1)]
	fields = sorted({f for t in TREND for f in t.fields} | {"ot_rate_label"})
	saved = {}
	others = [w for w in weeks if w != start]
	if doc.company:
		for r in frappe.get_all(
			REPORT,
			filters={
				"company": doc.company,
				"week_start": ("in", others),
				"docstatus": ("<", 2),
				"name": ("!=", doc.name or ""),
			},
			fields=["week_start", "docstatus", *fields],
			order_by="docstatus desc, modified desc",
		):
			saved.setdefault(getdate(r.week_start), r)
	current = frappe._dict({f: doc.get(f) for f in fields})
	saved[start] = current

	for i, week in enumerate(weeks, start=1):
		_year, number_, _weekday = week.isocalendar()
		doc.set(f"trend_label_{i}", f"Wk {number_}")
	try:
		formulas = json.loads(doc.formulas) if doc.formulas else {}
	except ValueError:
		formulas = {}
	# The OT rate in the label: this week's, or the latest shown week's that had overtime.
	rate = doc.ot_rate_label or RATE_NOT_SET
	if not flt(doc.ot_altura_hours):
		for week in reversed(weeks[:2]):
			r = saved.get(week)
			if r and flt(r.ot_altura_hours) and r.ot_rate_label:
				rate = r.ot_rate_label
				break
	rows = []
	for t in TREND:
		row = {"indicator": t.label.format(rate=rate, basis=exits_basis(doc))}
		for i, week in enumerate(weeks, start=1):
			source = saved.get(week)
			row[f"week_{i}"] = t.render(source) if source else "—"
		row["formula"] = formulas.get(t.formula_key) if t.formula_key else None
		rows.append(row)
	doc.set("trend", rows)


# ------------------------------------------------------------------------------ actions


def copy_open_actions(doc) -> int:
	"""Append the previous week's not-done actions that this report does not already hold."""
	previous = frappe.get_all(
		REPORT,
		filters={
			"company": doc.company,
			"week_start": add_days(getdate(doc.week_start), -7),
			"docstatus": ("<", 2),
		},
		pluck="name",
		order_by="docstatus desc, modified desc",
		limit=1,
	)
	if not previous:
		frappe.throw(_("There is no Weekly HR Report for the previous week of {0}.").format(doc.company))
	have = {((a.area or "").strip(), (a.highlight or "").strip()) for a in doc.get("actions") or []}
	copied = 0
	for a in frappe.get_doc(REPORT, previous[0]).get("actions") or []:
		key = ((a.area or "").strip(), (a.highlight or "").strip())
		if cint(a.done) or key in have:
			continue
		doc.append(
			"actions",
			{
				"area": a.area,
				"highlight": a.highlight,
				"status": a.status,
				"status_note": a.status_note,
				"action_owner": a.action_owner,
				"due_date": a.due_date,
			},
		)
		have.add(key)
		copied += 1
	return copied


def seed_manual_rows(doc) -> None:
	"""Fixed H&S, RAG and canteen rows on a new report."""
	if not doc.get("hs_items"):
		for item in HS_ITEMS:
			doc.append("hs_items", {"item": item})
	if not doc.get("rag"):
		for area in RAG_AREAS:
			doc.append("rag", {"area": area})
	if not doc.get("canteen"):
		for meal in CANTEEN_MEALS:
			doc.append("canteen", {"meal_type": meal, "source": ENTERED})
