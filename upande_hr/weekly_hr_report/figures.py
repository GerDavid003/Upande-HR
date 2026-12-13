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
	"Toolbox talks",
	"Welfare matters outstanding",
	"LTI days",
	"Sick days",
)
RAG_AREAS = ("Workforce", "Productivity", "Labour Cost", "Emp. Relations", "Health & Safety", "Compliance")

SETTINGS_SNAPSHOT = (
	"bed_making_task",
	"daily_bed_target",
	"bed_length_m",
	"target_cost_per_metre",
	"default_ot_rate",
	"default_daily_wage",
	"weekly_casual_wage_budget",
	"weekly_ot_budget",
	"weekly_canteen_budget",
)

# (label, fieldname, kind) for the Trend table. kind: int, pct, money, num
TREND = (
	("Own staff", "own_total", "int"),
	("Total workforce", "workforce_total", "int"),
	("Attendance rate", "att_rate", "pct"),
	("Exits", "exits_total", "int"),
	("Cumulative exits", "cumulative_exits", "int"),
	("Beds achievement", "beds_achievement", "pct"),
	("Metres delivered", "metres_actual", "num"),
	("Total labour cost (KSh)", "total_labour_cost", "money"),
	("Cost per metre (KSh)", "cost_per_metre", "money"),
	("OT hours", "ot_total_hours", "num"),
	("Disciplinary outstanding", "disc_outstanding", "int"),
	("Warnings issued", "warnings_issued", "int"),
)


def has_doctype(doctype: str) -> bool:
	return bool(frappe.db.exists("DocType", doctype))


def has_column(doctype: str, column: str) -> bool:
	return has_doctype(doctype) and frappe.db.has_column(doctype, column)


def pct(part, whole) -> float:
	return flt(part) * 100.0 / flt(whole) if flt(whole) else 0.0


# ------------------------------------------------------------------------------ fetch


def fetch(doc) -> None:
	"""Recompute every auto field of `doc` (not saved here)."""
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
	doc.figures_fetched_on = now_datetime()


class Context:
	"""The week, the employees and their exit dates, shared by every section."""

	def __init__(self, doc, settings):
		self.company = doc.company
		self.start = getdate(doc.week_start)
		self.end = add_days(self.start, 6)
		self.dates = [add_days(self.start, i) for i in range(7)]
		self.rules = list(settings.category_map or [])
		self.excluded = {r.employee for r in settings.excluded_employees or [] if r.employee}
		self.cumulative_from = (
			getdate(settings.cumulative_exits_from) if settings.cumulative_exits_from else None
		)
		self.employees = [e for e in get_employees(self.company) if e.name not in self.excluded]
		self.by_name = {e.name: e for e in self.employees}
		self.exits = get_exit_dates(self.employees)
		for e in self.employees:
			e.category = categorise(e, self.rules)

	def in_post(self, employee, date) -> bool:
		return in_post(employee, date, self.exits)

	def in_post_on_end(self) -> list:
		return [e for e in self.employees if self.in_post(e, self.end)]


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
			rows.append(movement_row("Exit", e, exit_.date, exit_.source))
		if exit_.date <= ctx.end and (not ctx.cumulative_from or exit_.date >= ctx.cumulative_from):
			cumulative += 1

	doc.joiners = joiners
	doc.exits_mgmt = exits_by_cat[MANAGEMENT]
	doc.exits_casual = exits_by_cat[CASUAL]
	doc.exits_other = exits_by_cat[OTHER]
	doc.exits_total = sum(exits_by_cat.values())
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

	holidays = HolidayDates()
	working = set()
	for e in ctx.employees:
		for date in ctx.dates:
			if ctx.in_post(e, date) and not holidays.is_holiday(e.name, date, shifts.get((e.name, date))):
				working.add((e.name, date))

	exempt = set(get_exempt_employees())
	leave = get_approved_leave(names, ctx.start, ctx.end)
	suspect, suspect_rows = set(), []
	for key, status in sorted(attendance.items()):
		if status != "Absent":
			continue
		employee, date = key
		e = ctx.by_name[employee]
		if not ctx.in_post(e, date):
			reason = _("Not in post")
		elif key not in working:
			reason = _("Holiday or week-off")
		elif key in leave:
			reason = _("Approved leave {0}").format(leave[key])
		elif employee in exempt:
			reason = _("On the absence-deduction exempt list")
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


def set_bed_making(doc, ctx: Context, work) -> None:
	task = doc.bed_making_task
	beds, reasons = defaultdict(float), defaultdict(set)
	for w in work:
		if task and w.task == task:
			date = getdate(w.work_date)
			beds[date] += flt(w.actual_quantity)
			if w.short_reason:
				reasons[date].add(w.short_reason.strip())

	manual = {getdate(r.date): r for r in doc.get("bed_days") or [] if r.date}
	rows = []
	for date in ctx.dates:
		if date.weekday() == 6 and not beds.get(date):
			continue
		kept = manual.get(date)
		system_reason = "; ".join(sorted(reasons.get(date, ())))
		rows.append(
			{
				"date": date,
				"day": date.strftime("%a"),
				"target_beds": cint(doc.daily_bed_target),
				"expected_override": cint(kept.expected_override) if kept else 0,
				"non_working": cint(kept.non_working) if kept else 0,
				"actual_beds": beds.get(date, 0),
				"reason": (kept.reason if kept and kept.reason else system_reason) or None,
				"system_reason": system_reason or None,
			}
		)
	doc.set("bed_days", rows)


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


def set_labour_cost(doc, ctx: Context, work) -> None:
	paid = [w for w in work if cint(w.count_in_payroll)]
	doc.casual_wages = sum(flt(w.amount) for w in paid)
	doc.casual_wage_days = len(paid)
	doc.bed_maker_wages = sum(
		flt(w.amount) for w in paid if doc.bed_making_task and w.task == doc.bed_making_task
	)

	worked = {w.employee for w in paid}
	rest_day = [e for e in ctx.employees if e.name in worked and e.category == CASUAL]
	doc.rest_day_casuals = len(rest_day)
	# Every casual's paid rest day is at the flat current daily wage, whatever their own
	# rate (e.g. the electrician's 2,300 applies only to days actually worked).
	doc.rest_day_amount = len(rest_day) * flt(doc.default_daily_wage)

	doc.ot_altura_hours, doc.ot_altura_cost = get_overtime(ctx, flt(doc.default_ot_rate))
	set_canteen(doc, ctx)


def get_overtime(ctx: Context, default_rate: float) -> tuple:
	if not (has_doctype("Bulk Overtime") and has_doctype("Bulk Overtime Entry")):
		return 0.0, 0.0
	rows = frappe.db.sql(
		"""select e.employee, e.approved_hours, e.overtime_type
		from `tabBulk Overtime Entry` e join `tabBulk Overtime` b on b.name = e.parent
		where b.docstatus = 1 and b.company = %s and e.overtime_date between %s and %s""",
		(ctx.company, ctx.start, ctx.end),
		as_dict=True,
	)
	rates = {}
	if has_column("Overtime Type", "hourly_rate"):
		rates = dict(frappe.get_all("Overtime Type", fields=["name", "hourly_rate"], as_list=True))
	hours = cost = 0.0
	for r in rows:
		if r.employee in ctx.excluded:
			continue
		h = flt(r.approved_hours)
		hours += h
		cost += h * (flt(rates.get(r.overtime_type)) or default_rate)
	return flt(hours, 2), flt(cost, 2)


def set_canteen(doc, ctx: Context) -> None:
	"""Daily Meal Cost x Meal Checkin pax when the week has Daily Meal Cost; else manual rows stay."""
	meals = []
	if has_doctype("Daily Meal Cost") and has_doctype("Daily Meal Cost Item"):
		meals = frappe.db.sql(
			"""select m.date, i.meal_type, i.cost_per_meal
			from `tabDaily Meal Cost` m join `tabDaily Meal Cost Item` i on i.parent = m.name
			where m.docstatus < 2 and m.company = %s and m.date between %s and %s""",
			(ctx.company, ctx.start, ctx.end),
			as_dict=True,
		)
	if not meals:
		doc.canteen_source = _("Manual")
		return

	pax = defaultdict(int)
	if has_doctype("Meal Checkin"):
		for r in frappe.db.sql(
			"""select date(time) as d, log_type, count(*) as n from `tabMeal Checkin`
			where time between %s and %s group by date(time), log_type""",
			(f"{ctx.start} 00:00:00", f"{ctx.end} 23:59:59"),
			as_dict=True,
		):
			pax[(getdate(r.d), r.log_type)] = cint(r.n)

	totals = defaultdict(lambda: {"pax": 0, "days": set(), "amount": 0.0})
	for m in meals:
		n = pax.get((getdate(m.date), m.meal_type), 0)
		t = totals[m.meal_type]
		t["pax"] += n
		t["days"].add(getdate(m.date))
		t["amount"] += n * flt(m.cost_per_meal)

	rows = [r for r in doc.get("canteen") or [] if not r.is_auto]
	for meal, t in sorted(totals.items()):
		days = len(t["days"])
		rows.append(
			{
				"meal": meal,
				"pax_per_day": flt(t["pax"] / days, 2) if days else 0,
				"days": days,
				"cost_per_pax": flt(t["amount"] / t["pax"], 2) if t["pax"] else 0,
				"amount": flt(t["amount"], 2),
				"is_auto": 1,
			}
		)
	doc.set("canteen", rows)
	doc.canteen_source = _("Daily Meal Cost x Meal Checkin")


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

	doc.warnings_auto = 0
	if has_doctype("Disciplinary Warning") and has_column("Disciplinary Warning", "issue_date"):
		filters = {"issue_date": ("between", [start, end]), "docstatus": ("<", 2)}
		if ctx.excluded and has_column("Disciplinary Warning", "employee"):
			filters["employee"] = ("not in", list(ctx.excluded))
		doc.warnings_auto = frappe.db.count("Disciplinary Warning", filters)


# ------------------------------------------------------------------------------ totals (every save)


def compute_totals(doc) -> None:
	"""Derive totals and ratios from the stored auto and manual values."""
	# Workforce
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

	# Attendance
	doc.att_rate = pct(doc.att_present, doc.att_expected)

	# Bed making
	expected = actual = 0.0
	for r in doc.get("bed_days") or []:
		r.expected_beds = 0 if cint(r.non_working) else (cint(r.expected_override) or cint(r.target_beds))
		r.deficit = flt(r.expected_beds) - flt(r.actual_beds)
		expected += cint(r.expected_beds)
		actual += flt(r.actual_beds)
	doc.beds_expected = cint(expected)
	doc.beds_actual = actual
	doc.beds_deficit = expected - actual
	doc.metres_expected = flt(expected * flt(doc.bed_length_m), 2)
	doc.metres_actual = flt(actual * flt(doc.bed_length_m), 2)
	doc.beds_achievement = pct(actual, expected)

	# Labour cost
	doc.total_casual_wages = flt(doc.casual_wages) + flt(doc.rest_day_amount)
	doc.cost_per_metre = flt(doc.bed_maker_wages) / flt(doc.metres_actual) if flt(doc.metres_actual) else 0
	doc.cost_per_metre_variance = (
		flt(doc.cost_per_metre) - flt(doc.target_cost_per_metre) if flt(doc.cost_per_metre) else 0
	)
	doc.ot_total_hours = flt(doc.ot_altura_hours) + flt(doc.ot_mutara_hours)
	doc.ot_total_cost = flt(doc.ot_altura_cost) + flt(doc.ot_mutara_cost)
	canteen = 0.0
	for r in doc.get("canteen") or []:
		if not r.is_auto and flt(r.pax_per_day) and cint(r.days) and flt(r.cost_per_pax):
			r.amount = flt(r.pax_per_day) * cint(r.days) * flt(r.cost_per_pax)
		canteen += flt(r.amount)
	doc.canteen_total = canteen
	doc.total_labour_cost = flt(doc.total_casual_wages) + flt(doc.ot_total_cost) + canteen
	doc.labour_budget = (
		flt(doc.weekly_casual_wage_budget) + flt(doc.weekly_ot_budget) + flt(doc.weekly_canteen_budget)
	)
	doc.budget_variance = flt(doc.total_labour_cost) - flt(doc.labour_budget) if doc.labour_budget else 0

	# ER
	doc.warnings_issued = (
		cint(doc.warnings_manual) if cint(doc.override_warnings) else cint(doc.warnings_auto)
	)


# ------------------------------------------------------------------------------ trend


def set_trend(doc) -> None:
	"""Weeks n-2, n-1, n, n+1 from saved reports (this doc for week n)."""
	start = getdate(doc.week_start)
	weeks = [add_days(start, 7 * k) for k in (-2, -1, 0, 1)]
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
			fields=["week_start", "docstatus", *[t[1] for t in TREND]],
			order_by="docstatus desc, modified desc",
		):
			saved.setdefault(getdate(r.week_start), r)
	saved[start] = doc

	for i, week in enumerate(weeks, start=1):
		_year, number, _weekday = week.isocalendar()
		doc.set(f"trend_label_{i}", f"Wk {number}")
	rows = []
	for label, fieldname, kind in TREND:
		row = {"indicator": label}
		for i, week in enumerate(weeks, start=1):
			source = saved.get(week)
			row[f"week_{i}"] = format_value(source.get(fieldname), kind) if source else "—"
		rows.append(row)
	doc.set("trend", rows)


def format_value(value, kind) -> str:
	if kind == "pct":
		return f"{flt(value):.2f}%"
	if kind == "money":
		return f"{flt(value):,.2f}"
	if kind == "num":
		return f"{flt(value):,.2f}".rstrip("0").rstrip(".")
	return str(cint(value))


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
	"""Fixed H&S and RAG rows on a new report."""
	if not doc.get("hs_items"):
		for item in HS_ITEMS:
			doc.append("hs_items", {"item": item})
	if not doc.get("rag"):
		for area in RAG_AREAS:
			doc.append("rag", {"area": area})
