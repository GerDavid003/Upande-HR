# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Monthly Absent -> Annual Leave deduction.

On the Deduction Cut-off Day of each month (default the 25th, just before payroll) each
Attendance marked Absent in the period that has just closed (the previous month's cut-off
day to yesterday), plus Catch-up Days before it and never before Deduct From, is checked
against the ways an absence can be excused. An unexcused day is covered by a one-day
Annual Leave Application, created and submitted directly at Approved with
custom_auto_deducted = 1. Each employee gets one email listing all their deducted days,
and HR gets one summary of the days that need them.

Opt-in per site through HR Settings.custom_enable_absent_al_deduction.

Attendance is the only source. A day is deducted only when it has a submitted Attendance
with status Absent; Present, Half Day, Work From Home, On Leave and every other status are
never deducted. Employee Checkin is not read at all: how many scans make a day Present,
Half Day or Absent is the shift's auto-attendance decision, and HR corrects the result in
Attendance (Attendance Requests, leave, manual edits), so the deduction follows Attendance.
A working day with no submitted Attendance at all is not deducted either; it is listed as
"No attendance marked" in the run's result, the HR summary and the preview, for HR to chase.

Altura additions (settings in absence_settings.py, all on the HR Settings Upande tab):

- Only active employees whose grade is in custom_absence_deduction_grades (empty =
  everyone), never anyone in custom_absence_deduction_exempt_employees, only on or after
  custom_absence_deduction_start_date and the employee's date_of_joining.
- Outage guard, per date, over the in-scope active employees for whom the date is a
  working day (not a holiday or weekly off on their list): when more than OUTAGE_SHARE of
  them are Absent, or more than OUTAGE_SHARE have no submitted Attendance at all, nobody is
  deducted for that date. Its Absent days are Flagged and go to HR in the summary, and the
  real run writes one Error Log per date. Many Absent is a device failure auto-attendance
  has turned into Absent marks; many missing is a sync or marking job that has not run.
- Excuses for an Absent day: a pending Leave Application (draft or submitted, not Rejected
  or Cancelled, any leave type), a pending Attendance Request (draft, and no active
  workflow, an empty workflow state or a state with an outgoing transition), an approved
  Gate Pass, or a holiday. A submitted Attendance Request
  does not excuse: on submit HRMS rewrites the day's Attendance itself, so an Absent left
  standing afterwards is HR's correction.
- Every employee-date handled is written to Absence Leave Deduction, whose name is
  employee + date: a day is deducted at most once, ever. Cancelling the Leave
  Application marks the row Reversed and the day is never deducted again.
- Balance below one day: the insufficient-balance setting decides. Leave Without Pay books
  the day against the LWP Leave Type instead, even when the deduction Leave Type allows a
  negative balance (HR's choice for Altura, Dec 2026). Skip and flag deducts anyway when
  the Leave Type allows a negative balance (TSH parity) and otherwise Flags the row with
  nothing deducted. This only steers the automatic deduction: a Leave Application someone
  files by hand is never looked at here.
- run_absence_deduction() runs any date range, with a dry run that writes nothing. Within a
  dry run each planned Annual Leave deduction lowers the balance the employee's next day is
  planned against, the way the real run's booked Leave Applications do, so the actions and
  balances it reports are the ones the real run would produce (see PendingDeductions). The
  scheduled run, the dry run and the preview (deduction_preview.py) all go through _run().
- Schedule (run_daily, every day at 01:00): the deduction runs on the cut-off day, or on the
  first day after it that the job runs at all, for the last closed period (get_period); the
  period run last is kept in frappe.defaults so it never runs twice. The preview is made the
  same way from the Preview Day until the next cut-off day. Every period's window starts
  Catch-up Days before the period (get_window_start), which picks up Attendance marked
  after the previous run: HRMS marks a day with no check-ins a day late, so the 24th's
  no-shows are not Absent yet at 01:00 on the 25th. The log's employee + date name keeps
  a re-covered day from being deducted twice; a day already Flagged to HR is left for HR
  rather than re-flagged every run.
- Holidays are read exactly as auto-attendance reads them (get_holiday_list): the shift's
  own Holiday List if it has one, else the employee's assignment on that date. MOD Roster
  lists (mod_roster.py) reach this through the assignment, so a MOD's OFF duty day is
  excused and a missed WD day is deducted.

Notes on the Leave Application that gets created:

- Leave Application runs the "Leave Approval Workflow", which only allows Draft as an
  entry state. The deduction is not a request anyone approves, so the workflow check is
  skipped for these documents only, by a subclass of whatever controller the site
  resolves for Leave Application (so a later override_doctype_class is still honoured).
  The same subclass skips "Leave Approver is mandatory" when neither the employee nor
  their department has a leave approver.
- Annual Leave has allow_negative set on TSH and on Altura, so an exhausted balance only
  warns and the debt carries forward. The "Annual Leave Negative Limit" Server Script fires on
  "Awaiting..." states only and does not see these.
- On submit HRMS flips the day's Attendance from Absent to On Leave, so a re-run of the
  same period finds nothing left to deduct. The Absence Leave Deduction row keeps the link
  to that Attendance, which is how the day stays identifiable as an absence.
"""

import frappe
from frappe import _
from frappe.model.base_document import get_controller
from frappe.utils import (
	add_days,
	add_months,
	cint,
	date_diff,
	flt,
	formatdate,
	getdate,
	today,
)
from hrms.hr.doctype.leave_application.leave_application import (
	get_employee_leave_approver,
	get_leave_allocation_records,
	get_leave_balance_on,
)
from hrms.utils.holiday_list import get_holiday_list_for_employee

from upande_hr.attendance.absence_email_templates import (
	EMPLOYEE_TEMPLATE,
	HR_SUMMARY_TEMPLATE,
	render,
)
from upande_hr.attendance.absence_settings import LEAVE_WITHOUT_PAY, get_settings
from upande_hr.upande_hr.doctype.absence_leave_deduction.absence_leave_deduction import make_name

SETTINGS_FLAG = "custom_enable_absent_al_deduction"
AUTO_FLAG = "custom_auto_deducted"
LEAVE_TYPE = "Annual Leave"
APPROVED = "Approved"
LOG = "Absence Leave Deduction"

# Absence Leave Deduction.status
DEDUCTED = "Deducted"
FLAGGED = "Flagged"
REVERSED = "Reversed"
ERROR = "Error"

# Actions reported per employee-date (dry run and real run alike)
ACTION_DEDUCT = "Deduct"
ACTION_LWP = "Leave Without Pay"
ACTION_FLAG = "Flag"
ACTION_EXCUSED = "Excused"
ACTION_DONE = "Already processed"

# A day with no submitted Attendance: never deducted, listed for HR (key in "counts").
NO_ATTENDANCE = "No attendance marked"
DRAFT_ATTENDANCE = "Attendance saved but not submitted"

# Why a deducted day was not excused (the reason and the Leave Application's description).
NO_EXCUSE = "no approved leave, attendance request or gate pass on record"

# Outage guard: more than this share of the in-scope employees working on a date Absent, or
# with no Attendance at all, means the attendance itself is suspect, so nobody is deducted
# for that date.
OUTAGE_SHARE = 0.5
OUTAGE_ABSENT = "Absent"
OUTAGE_MISSING = "with no attendance"
# The last days of a window are not checked for missing Attendance: HRMS marks a day with
# no check-ins a day late, so at 01:00 on the cut-off day most of the day before is still
# unmarked. Those days are listed as no attendance marked, their Absents are deducted, and
# catch-up re-checks the unmarked ones next period. The Absent leg still applies.
MISSING_GRACE_DAYS = 2

# frappe.defaults keys: the end date of the last period deducted / previewed by run_daily.
LAST_RUN_KEY = "upande_hr_absence_deduction_last_period_end"
LAST_PREVIEW_KEY = "upande_hr_absence_deduction_last_preview_period_end"


def run_daily(as_of=None):
	"""Scheduler entry point - cron 0 1 * * *. Gated on the deduction checkbox.

	Deducts the last closed period once it is due and has not run, then makes the preview
	of the open period once it is due and has not been made. Neither depends on the job
	running on the exact day: a day the scheduler misses is made up the next time it runs.
	"""
	if not frappe.db.get_single_value("HR Settings", SETTINGS_FLAG):
		return
	as_of = getdate(as_of or today())
	settings = get_settings()

	if is_deduction_due(as_of, settings):
		try:
			deduct_closed_period(as_of, settings)
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title="Absence deduction: scheduled run failed")

	if is_preview_due(as_of, settings):
		from upande_hr.attendance.deduction_preview import create_preview

		try:
			create_preview(as_of)
			frappe.db.set_default(LAST_PREVIEW_KEY, str(get_period(as_of, settings.cutoff_day)[1]))
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title="Absence deduction: preview failed")


def get_period(date, cutoff_day: int) -> tuple:
	"""(start, end) of the deduction period `date` falls in: from a cut-off day to the day
	before the next one. Cut-off 25: 25 Dec to 24 Jan. Cut-off 1: the calendar month."""
	date = getdate(date)
	cutoff_day = cint(cutoff_day)
	start = date.replace(day=cutoff_day)
	if date.day < cutoff_day:
		start = add_months(start, -1)
	return start, add_days(add_months(start, 1), -1)


def get_closed_period(as_of, cutoff_day: int) -> tuple:
	"""The last period that has ended before `as_of`: on the cut-off day, the period ending
	yesterday; on any later day, still that one, until the next cut-off day."""
	start, _end = get_period(as_of, cutoff_day)
	return get_period(add_days(start, -1), cutoff_day)


def get_preview_date(period_start, preview_day: int):
	"""The Preview Day inside the period starting on `period_start`."""
	period_start = getdate(period_start)
	if preview_day >= period_start.day:
		return period_start.replace(day=preview_day)
	return add_months(period_start, 1).replace(day=preview_day)


def get_window_start(period_start, settings):
	"""Catch-up Days before the period start, never before Deduct From."""
	start = add_days(getdate(period_start), -cint(settings.catch_up_days))
	if settings.start_date:
		start = max(start, getdate(settings.start_date))
	return start


def get_period_end_done(key: str):
	value = frappe.db.get_default(key)
	return getdate(value) if value else None


def is_deduction_due(as_of, settings) -> bool:
	_start, end = get_closed_period(as_of, settings.cutoff_day)
	done = get_period_end_done(LAST_RUN_KEY)
	return not done or done < end


def is_preview_due(as_of, settings) -> bool:
	if not settings.preview_day:
		return False
	start, end = get_period(as_of, settings.cutoff_day)
	if getdate(as_of) < get_preview_date(start, settings.preview_day):
		return False
	done = get_period_end_done(LAST_PREVIEW_KEY)
	return not done or done < end


def deduct_closed_period(as_of=None, settings=None) -> dict | None:
	"""The scheduled run: the last closed period, from Catch-up Days before it. Records the
	period as done; returns None (and records nothing) when Deduct From is after it."""
	settings = settings or get_settings()
	period_start, period_end = get_closed_period(as_of or today(), settings.cutoff_day)
	from_date = get_window_start(period_start, settings)
	if from_date > period_end:
		return None
	result = _run(
		from_date,
		period_end,
		dry_run=False,
		skip_flagged=True,
		period_start=period_start,
		period_end=period_end,
	)
	frappe.db.set_default(LAST_RUN_KEY, str(period_end))
	return log_summary(result)


def log_summary(result: dict) -> dict:
	def pick(*actions):
		return [
			(r.employee, str(r.absence_date), r.leave_application or r.reason)
			for r in result["rows"]
			if r.action in actions and r.status != ERROR
		]

	summary = {
		"period": f"{result['period_start']} to {result['period_end']}",
		"window": f"{result['from_date']} to {result['to_date']}",
		"deducted": pick(ACTION_DEDUCT, ACTION_LWP),
		"excused": pick(ACTION_EXCUSED, ACTION_DONE),
		"flagged": pick(ACTION_FLAG),
		"failed": [(r.employee, str(r.absence_date)) for r in result["rows"] if r.status == ERROR],
		"no_attendance": [(r.employee, str(r.date), r.reason) for r in result["no_attendance"]],
		"outage_dates": result["outage_dates"],
	}
	frappe.logger("upande_hr").info({"absent_al_deduction": summary})
	return summary


@frappe.whitelist()
def run_absence_deduction(
	from_date: str | None = None,
	to_date: str | None = None,
	dry_run: int = 1,
	employee: str | None = None,
	as_of: str | None = None,
) -> dict:
	"""Run the deduction over a date range, or for the period a run on `as_of` covers.
	dry_run=1 (default) writes nothing.

	With from_date and to_date, exactly that range. Without them, the window the scheduled
	run on `as_of` (default today) covers: the last closed period, from Catch-up Days before
	it. A real run emails like the scheduled one but does not mark the period as run, so
	the scheduled run still comes (and finds the days already handled). It ignores the HR
	Settings checkbox, which gates the schedule only.

	Returns one row per Absent employee-date: the reason, the leave balance and the
	action taken (or that would be taken). Same logic as the scheduled job.
	"""
	frappe.only_for(("HR Manager", "System Manager"))
	if from_date or to_date:
		if not (from_date and to_date):
			frappe.throw(_("Give both From Date and To Date, or neither (to use As Of)."))
		return _run(getdate(from_date), getdate(to_date), dry_run=cint(dry_run), employee=employee)

	settings = get_settings()
	period_start, period_end = get_closed_period(as_of or today(), settings.cutoff_day)
	from_date = get_window_start(period_start, settings)
	if from_date > period_end:
		frappe.throw(
			_("Deduct From ({0}) is after the period {1} to {2}: nothing to deduct.").format(
				formatdate(settings.start_date), formatdate(period_start), formatdate(period_end)
			)
		)
	return _run(
		from_date,
		period_end,
		dry_run=cint(dry_run),
		employee=employee,
		period_start=period_start,
		period_end=period_end,
	)


def _run(
	from_date,
	to_date,
	dry_run: bool,
	employee: str | None = None,
	skip_flagged: bool = False,
	period_start=None,
	period_end=None,
) -> dict:
	"""The deduction over from_date..to_date. period_start/period_end are what the emails
	call the period (the scheduled run's window starts before it); default the range."""
	settings = get_settings()
	period_start = getdate(period_start or from_date)
	period_end = getdate(period_end or to_date)
	if not dry_run and not settings.start_date:
		frappe.throw(_("Set Deduct From on HR Settings > Upande before running the deduction."))
	if from_date > to_date:
		frappe.throw(_("From Date must be on or before To Date."))

	absences = get_absences(from_date, to_date, settings, employee)
	# Counted over the whole in-scope population even for a one-employee run, so that
	# re-running a single employee cannot get round the guard.
	census = get_census(from_date, to_date, settings)
	outages = get_outages(census, missing_until=add_days(to_date, -MISSING_GRACE_DAYS))
	no_attendance = get_no_attendance(census, settings, employee)
	if skip_flagged:
		# Already reported to HR by an earlier run; only an explicit run re-checks them.
		absences = [a for a in absences if not is_flagged(a)]

	# A real run books each Leave Application before planning the next day, so the ledger
	# already carries it. A dry run books nothing and keeps the tally itself.
	pending = PendingDeductions() if dry_run else None
	rows = []
	for absence in absences:
		rows.append(process_absence(absence, settings, dry_run, outages, pending))

	if not dry_run:
		log_outages(outages)
		notify_employees(rows, settings, period_start, period_end)
		send_hr_summary(
			[r for r in rows if r.status in (FLAGGED, ERROR)],
			from_date,
			to_date,
			outages,
			no_attendance=no_attendance,
			period_start=period_start,
			period_end=period_end,
		)

	counts = {}
	for row in rows:
		key = row.status if row.status == ERROR else row.action
		counts[key] = counts.get(key, 0) + 1
	if no_attendance:
		counts[NO_ATTENDANCE] = len(no_attendance)

	return {
		"from_date": str(from_date),
		"to_date": str(to_date),
		"period_start": str(period_start),
		"period_end": str(period_end),
		"dry_run": cint(dry_run),
		"settings": {
			"grades": settings.grades or _("All employees"),
			"exempt_employees": settings.exempt_employees,
			"leave_type": settings.leave_type,
			"start_date": str(settings.start_date or ""),
			"on_insufficient_balance": settings.on_insufficient_balance,
			"cutoff_day": settings.cutoff_day,
			"preview_day": settings.preview_day,
			"catch_up_days": settings.catch_up_days,
		},
		"counts": counts,
		"outage_dates": {str(date): describe_outage(outage) for date, outage in sorted(outages.items())},
		"rows": rows,
		"no_attendance": no_attendance,
	}


class PendingDeductions:
	"""Annual Leave days a dry run has planned but not booked, per employee and allocation.

	The balance plan() reads counts every leave in the allocation period, so in the real run
	the day booked for Monday already lowers the balance Tuesday is planned against. A dry
	run books nothing, so without this every day of a multi-day absence would be planned
	against the same balance: three deductions would show one final figure three times, and
	a balance of 1.5 would show three Annual Leave deductions where the real run books one
	and then two Leave Without Pay days.

	Keyed by allocation, so planned days count against the allocation they fall in and a
	window that crosses into a new leave year starts again from that year's balance.
	"""

	def __init__(self):
		self.days = {}

	def key(self, employee: str, leave_type: str, date) -> tuple:
		allocation = get_leave_allocation_records(employee, date, leave_type).get(leave_type) or {}
		return employee, leave_type, allocation.get("from_date")

	def taken(self, employee: str, leave_type: str, date) -> float:
		return self.days.get(self.key(employee, leave_type, date), 0)

	def add(self, employee: str, leave_type: str, date, days: float = 1):
		key = self.key(employee, leave_type, date)
		self.days[key] = self.days.get(key, 0) + days


def is_flagged(absence) -> bool:
	return frappe.db.get_value(LOG, make_name(absence.employee, absence.attendance_date), "status") == FLAGGED


def get_absences(from_date, to_date, settings, employee: str | None = None) -> list:
	"""Submitted Absent Attendance in range, for active employees in the configured grades,
	never before the start date or the employee's date of joining."""
	Attendance = frappe.qb.DocType("Attendance")
	Employee = frappe.qb.DocType("Employee")

	query = (
		frappe.qb.from_(Attendance)
		.join(Employee)
		.on(Employee.name == Attendance.employee)
		.select(
			Attendance.name,
			Attendance.employee,
			Attendance.employee_name,
			Attendance.attendance_date,
			Attendance.company,
			Attendance.shift,
		)
		.where(
			(Attendance.status == "Absent")
			& (Attendance.docstatus == 1)
			& (Employee.status == "Active")
			& (Attendance.attendance_date[from_date:to_date])
			& (Employee.date_of_joining.isnull() | (Attendance.attendance_date >= Employee.date_of_joining))
		)
		.orderby(Attendance.employee)
		.orderby(Attendance.attendance_date)
	)
	if settings.grades:
		query = query.where(Employee.grade.isin(settings.grades))
	if settings.exempt_employees:
		query = query.where(Attendance.employee.notin(settings.exempt_employees))
	if settings.start_date:
		query = query.where(Attendance.attendance_date >= settings.start_date)
	if employee:
		query = query.where(Attendance.employee == employee)

	return query.run(as_dict=True)


def get_in_scope_employees(settings) -> list:
	"""Active employees in a configured grade (or any, if none are set), not exempt."""
	filters = {"status": "Active"}
	if settings.grades:
		filters["grade"] = ("in", settings.grades)
	if settings.exempt_employees:
		filters["name"] = ("not in", settings.exempt_employees)
	return frappe.get_all(
		"Employee",
		filters=filters,
		fields=["name", "employee_name", "date_of_joining", "relieving_date"],
		order_by="name",
	)


def get_census(from_date, to_date, settings) -> dict:
	"""{date: _dict(working, marked, draft)} for every date from from_date to to_date.

	working: {employee: employee_name} of the in-scope employees for whom the date is a
	working day: employed on it (joined, not relieved) and not a holiday or weekly off on
	the list auto-attendance would use. marked: {employee: status} of their submitted
	Attendance. draft: employees whose only Attendance on the date is unsubmitted.
	"""
	employees = get_in_scope_employees(settings)
	census = {
		add_days(from_date, i): frappe._dict(working={}, marked={}, draft=set())
		for i in range(date_diff(to_date, from_date) + 1)
	}
	if not employees:
		return census

	attendance = frappe.get_all(
		"Attendance",
		filters={
			"employee": ("in", [e.name for e in employees]),
			"attendance_date": ("between", [from_date, to_date]),
			"docstatus": ("<", 2),
		},
		fields=["employee", "attendance_date", "status", "docstatus", "shift"],
	)
	marked, draft, shifts = {}, set(), {}
	for row in attendance:
		key = (row.employee, getdate(row.attendance_date))
		if row.docstatus == 1:
			marked[key] = row.status
			shifts[key] = row.shift
		else:
			draft.add(key)

	holidays = HolidayDates()
	for date, day in census.items():
		for employee in employees:
			if employee.date_of_joining and date < getdate(employee.date_of_joining):
				continue
			if employee.relieving_date and date > getdate(employee.relieving_date):
				continue
			key = (employee.name, date)
			if holidays.is_holiday(employee.name, date, shifts.get(key)):
				continue
			day.working[employee.name] = employee.employee_name
			if key in marked:
				day.marked[employee.name] = marked[key]
			elif key in draft:
				day.draft.add(employee.name)
	return census


def get_outages(census, missing_until=None) -> dict:
	"""{date: _dict(absent, missing, working, reasons)} for each date where more than
	OUTAGE_SHARE of the in-scope employees working that day are Absent, or have no
	submitted Attendance at all. Absent is counted before any excuse is looked at.

	The missing-Attendance leg only applies up to `missing_until` (inclusive), when given;
	_run stops it MISSING_GRACE_DAYS before the end of its window."""
	outages = {}
	for date, day in census.items():
		working = len(day.working)
		if not working:
			continue
		absent = sum(1 for e in day.working if day.marked.get(e) == "Absent")
		missing = sum(1 for e in day.working if e not in day.marked)
		check_missing = missing_until is None or date <= getdate(missing_until)
		reasons = [
			reason
			for reason, count in ((OUTAGE_ABSENT, absent), (OUTAGE_MISSING, missing))
			if count > working * OUTAGE_SHARE and (reason == OUTAGE_ABSENT or check_missing)
		]
		if reasons:
			outages[date] = frappe._dict(absent=absent, missing=missing, working=working, reasons=reasons)
	return outages


def describe_outage(outage, sentence: bool = False) -> str:
	"""Short: "4 of 6 Absent", "5 of 6 with no attendance", or both joined by "; ".
	Sentence: "4 of the 6 in-scope employees working that day are Absent"."""
	count = {OUTAGE_ABSENT: outage.absent, OUTAGE_MISSING: outage.missing}
	if not sentence:
		return "; ".join(f"{count[r]} of {outage.working} {r}" for r in outage.reasons)
	verb = {OUTAGE_ABSENT: _("are Absent"), OUTAGE_MISSING: _("have no attendance marked")}
	return _(" and ").join(
		_("{0} of the {1} in-scope employees working that day {2}").format(count[r], outage.working, verb[r])
		for r in outage.reasons
	)


def outage_title(date) -> str:
	return f"Absence deduction outage guard: {getdate(date)}"


def is_outage_logged(date) -> bool:
	return bool(frappe.db.exists("Error Log", {"method": outage_title(date)}))


def log_outages(outages: dict):
	"""One Error Log per skipped date, the first time a real run skips it (the next run's
	catch-up covers the same date again)."""
	for date, outage in sorted(outages.items()):
		if is_outage_logged(date):
			continue
		frappe.log_error(
			title=outage_title(date),
			message=_(
				"Nobody was deducted for {0}: {1}. This looks like a clock-in device, sync or "
				"attendance-marking failure. Check the attendance for this date; once it is "
				"corrected, re-run the deduction for it."
			).format(formatdate(date), describe_outage(outage, sentence=True)),
		)


def get_no_attendance(census, settings, employee: str | None = None) -> list:
	"""Working days with no submitted Attendance, for HR to follow up. Never deducted.

	Days already accounted for are left out: a pending Leave Application, a pending
	Attendance Request or an approved Gate Pass on the date.
	"""
	rows = []
	for date, day in census.items():
		if settings.start_date and date < settings.start_date:
			continue
		for name, employee_name in day.working.items():
			if name in day.marked or (employee and name != employee):
				continue
			if get_excuse(name, date, settings):
				continue
			rows.append(
				frappe._dict(
					employee=name,
					employee_name=employee_name,
					date=date,
					reason=DRAFT_ATTENDANCE if name in day.draft else NO_ATTENDANCE,
				)
			)
	return sorted(rows, key=lambda r: (r.employee, r.date))


def process_absence(
	absence, settings, dry_run: bool, outages: dict | None = None, pending: PendingDeductions | None = None
) -> frappe._dict:
	"""Decide (and unless dry_run, act on) one Absent employee-date. Never raises."""
	row = frappe._dict(
		employee=absence.employee,
		employee_name=absence.employee_name,
		absence_date=getdate(absence.attendance_date),
		attendance=absence.name,
		action=None,
		status=None,
		reason=None,
		leave_type=None,
		balance_before=None,
		balance_after=None,
		leave_application=None,
		notification=None,
	)

	try:
		plan(row, absence, settings, outages, pending)
	except Exception as e:
		row.status, row.reason = ERROR, _("Could not evaluate: {0}").format(e)
		if not dry_run:
			write_log(absence, ERROR, reason=row.reason, error=frappe.get_traceback())
		return row

	if dry_run or row.action in (ACTION_EXCUSED, ACTION_DONE):
		return row

	if row.action == ACTION_FLAG:
		row.status = FLAGGED
		write_log(
			absence,
			FLAGGED,
			reason=row.reason,
			leave_type=row.leave_type,
			balance_before=row.balance_before,
			balance_after=row.balance_before,
		)
		return row

	savepoint = "absent_al_deduction"
	frappe.db.savepoint(savepoint)
	try:
		leave = create_deduction(absence, row.leave_type)
		row.leave_application = leave.name
		row.status = DEDUCTED
		write_log(
			absence,
			DEDUCTED,
			reason=row.reason,
			leave_type=row.leave_type,
			leave_application=leave.name,
			balance_before=row.balance_before,
			balance_after=row.balance_after,
			error=None,
		)
	except Exception:
		frappe.db.rollback(save_point=savepoint)
		frappe.log_error(
			title=f"Absent AL deduction failed: {absence.employee} {absence.attendance_date}",
			reference_doctype="Attendance",
			reference_name=absence.name,
		)
		row.status = ERROR
		write_log(absence, ERROR, reason=row.reason, leave_type=row.leave_type, error=frappe.get_traceback())
		return row

	# The employee is emailed once for all their days, after the run (notify_employees).
	return row


def plan(row, absence, settings, outages: dict | None = None, pending: PendingDeductions | None = None):
	"""Fill row.action, reason, leave_type and balances. Reads only.

	`pending` is the dry run's tally of days it has planned but not booked (see
	PendingDeductions); the real run passes None because its ledger already has them.
	"""
	existing = frappe.db.get_value(LOG, make_name(absence.employee, absence.attendance_date), "status")
	if existing in (DEDUCTED, REVERSED):
		row.action, row.status = ACTION_DONE, existing
		row.reason = _("Already {0} - never deducted twice.").format(_(existing).lower())
		return

	excuse = get_excuse(absence.employee, absence.attendance_date, settings, absence.shift)
	if excuse:
		row.action, row.reason = ACTION_EXCUSED, excuse
		return

	row.reason = _("Absent, {0}.").format(_(NO_EXCUSE))

	leave_type = settings.leave_type or LEAVE_TYPE
	outage = (outages or {}).get(getdate(absence.attendance_date))
	if outage:
		row.action, row.leave_type = ACTION_FLAG, leave_type
		row.reason = f"{row.reason} " + _(
			"Outage guard: {0}, which looks like a clock-in device, sync or attendance-marking "
			"failure. Nobody is deducted for this date."
		).format(describe_outage(outage, sentence=True))
		return

	if not get_holiday_list(absence.employee, absence.attendance_date, absence.shift):
		# HRMS v16 reads holidays only from Holiday List Assignment (or the shift's own
		# list). Without one the day cannot be told apart from a weekly off.
		row.action, row.leave_type = ACTION_FLAG, leave_type
		row.reason = f"{row.reason} " + _(
			"No Holiday List Assignment for the employee or company on this date; nothing deducted."
		)
		return

	balance = flt(
		get_leave_balance_on(
			absence.employee,
			leave_type,
			absence.attendance_date,
			absence.attendance_date,
			consider_all_leaves_in_the_allocation_period=True,
			for_consumption=True,
		).get("leave_balance_for_consumption")
	)
	if pending is not None:
		balance -= pending.taken(absence.employee, leave_type, absence.attendance_date)
	row.balance_before = balance

	def deduct():
		row.action, row.leave_type, row.balance_after = ACTION_DEDUCT, leave_type, balance - 1
		if pending is not None:
			pending.add(absence.employee, leave_type, absence.attendance_date)

	if balance >= 1:
		deduct()
		return

	short = _("Insufficient {0} balance ({1}).").format(leave_type, flt(balance, 2))
	if settings.on_insufficient_balance == LEAVE_WITHOUT_PAY and settings.lwp_leave_type:
		# Checked before allow_negative: with Leave Without Pay chosen, a short balance is
		# never pushed below zero, whatever the Leave Type allows.
		row.action, row.leave_type, row.balance_after = ACTION_LWP, settings.lwp_leave_type, balance
		row.reason = f"{row.reason} {short} " + _("Booked as {0}.").format(settings.lwp_leave_type)
		return

	if cint(frappe.db.get_value("Leave Type", leave_type, "allow_negative")):
		# TSH parity (Skip and flag): the Leave Type allows it, so the balance goes negative.
		deduct()
		row.reason = f"{row.reason} " + _("{0} allows a negative balance; it goes to {1}.").format(
			leave_type, flt(balance - 1, 2)
		)
		return

	row.action, row.leave_type = ACTION_FLAG, leave_type
	row.reason = f"{row.reason} {short} " + _("Nothing deducted; flagged for HR.")


def get_excuse(employee: str, date, settings=None, shift: str | None = None) -> str | None:
	"""The first thing that excuses the absence, or None.

	A pending (not yet approved) Leave Application also excuses the day: deducting would
	collide with it on overlap validation, and it is about to be decided either way. The
	same goes for an Attendance Request still waiting for approval. A submitted Attendance
	Request does not excuse: HRMS rewrote the day's Attendance when it was submitted.
	Weekly offs are Holiday rows with weekly_off set, so the holiday check covers both.
	"""
	date = getdate(date)

	if has_gate_pass_workflow() and frappe.db.exists(
		"Gate Pass", {"employee": employee, "date": date, "docstatus": 1, "workflow_state": APPROVED}
	):
		return "Gate Pass"

	if has_pending_attendance_request(employee, date):
		return "Attendance Request"

	if frappe.db.exists(
		"Leave Application",
		{
			"employee": employee,
			"docstatus": ["<", 2],
			"status": ["not in", ["Rejected", "Cancelled"]],
			"from_date": ["<=", date],
			"to_date": [">=", date],
		},
	):
		return "Leave Application"

	if is_holiday_on(employee, date, shift):
		return "Holiday / Weekly Off"

	return None


def has_pending_attendance_request(employee: str, date) -> bool:
	"""A draft Attendance Request covering `date` that is still waiting for a decision: there
	is no active workflow, or its workflow state is empty, or the state has a way out (an
	outgoing transition). A draft in a state with no way out, such as Rejected, is decided.

	An empty state counts as pending: a request created before the workflow existed, or
	through the API, has none, and a NOT IN filter alone would silently drop it."""
	filters = {"employee": employee, "docstatus": 0, "from_date": ["<=", date], "to_date": [">=", date]}
	field, pending_states = get_attendance_request_pending_states()
	if field is None:
		return bool(frappe.db.exists("Attendance Request", filters))
	or_filters = [[field, "is", "not set"]]
	if pending_states:
		or_filters.append([field, "in", pending_states])
	return bool(
		frappe.get_all("Attendance Request", filters=filters, or_filters=or_filters, limit=1, pluck="name")
	)


def get_attendance_request_pending_states() -> tuple[str | None, list[str]]:
	"""(state field, states with an outgoing transition) of the active Attendance Request
	workflow, else (None, []) when there is none."""
	if "ald_request_pending_states" not in frappe.local.flags:
		frappe.local.flags.ald_request_pending_states = (None, [])
		workflow = frappe.db.get_value(
			"Workflow",
			{"document_type": "Attendance Request", "is_active": 1},
			["name", "workflow_state_field"],
			as_dict=True,
		)
		if workflow and frappe.get_meta("Attendance Request").has_field(workflow.workflow_state_field):
			left_from = frappe.get_all(
				"Workflow Transition", filters={"parent": workflow.name}, pluck="state", distinct=True
			)
			frappe.local.flags.ald_request_pending_states = (workflow.workflow_state_field, sorted(left_from))
	return frappe.local.flags.ald_request_pending_states


def has_gate_pass_workflow() -> bool:
	"""Gate Pass is not part of this app (on Altura it comes from upande_ta), so the check
	is skipped on a site without it instead of failing every day."""
	if "has_gate_pass" not in frappe.local.flags:
		frappe.local.flags.has_gate_pass = bool(
			frappe.db.exists("DocType", "Gate Pass")
			and frappe.get_meta("Gate Pass").has_field("workflow_state")
		)
	return frappe.local.flags.has_gate_pass


def resolve_shift(employee: str, date, shift: str | None = None) -> str | None:
	"""The Attendance's own shift, else the Shift Assignment active on the day, else the
	employee's default shift."""
	return (
		shift
		or get_assigned_shift(employee, date)
		or frappe.db.get_value("Employee", employee, "default_shift")
	)


def get_assigned_shift(employee: str, date) -> str | None:
	ShiftAssignment = frappe.qb.DocType("Shift Assignment")
	rows = (
		frappe.qb.from_(ShiftAssignment)
		.select(ShiftAssignment.shift_type)
		.where(
			(ShiftAssignment.employee == employee)
			& (ShiftAssignment.docstatus == 1)
			& (ShiftAssignment.status == "Active")
			& (ShiftAssignment.start_date <= date)
			& (ShiftAssignment.end_date.isnull() | (ShiftAssignment.end_date >= date))
		)
		.orderby(ShiftAssignment.start_date, order=frappe.qb.desc)
		.limit(1)
	).run()
	return rows[0][0] if rows else None


def get_holiday_list(employee: str, date, shift: str | None = None) -> str | None:
	"""The holiday list auto-attendance uses for this employee-date.

	Same order as HRMS's ShiftType.get_holiday_list: the shift's own Holiday List when it
	has one, else the employee's Holiday List Assignment in force on `date` (falling back
	to the company's). Kept identical so that a day auto-attendance treats as a holiday is
	never deducted, and a day it marks Absent is never wrongly excused.
	"""
	shift = resolve_shift(employee, date, shift)
	shift_list = shift and frappe.db.get_value("Shift Type", shift, "holiday_list")
	return shift_list or get_holiday_list_for_employee(employee, raise_exception=False, as_on=date)


def is_holiday_on(employee: str, date, shift: str | None = None) -> bool:
	"""Holiday or weekly off on `date`, from the list in force *then* (see get_holiday_list).

	Not erpnext's is_holiday: that resolves the employee's list as of today, which is
	wrong for a past day if their weekly-off pattern changed since.
	"""
	return HolidayDates().is_holiday(employee, date, shift)


class HolidayDates:
	"""is_holiday_on, reading each Holiday List's dates once (the census asks per
	employee per day)."""

	def __init__(self):
		self.dates = {}

	def is_holiday(self, employee: str, date, shift: str | None = None) -> bool:
		holiday_list = get_holiday_list(employee, date, shift)
		if not holiday_list:
			return False
		if holiday_list not in self.dates:
			self.dates[holiday_list] = {
				getdate(d)
				for d in frappe.get_all("Holiday", filters={"parent": holiday_list}, pluck="holiday_date")
			}
		return getdate(date) in self.dates[holiday_list]


def get_auto_deduction_class():
	base = get_controller("Leave Application")

	class AutoDeductedLeaveApplication(base):
		def validate_workflow(self):
			# Created directly at Approved; see module docstring.
			pass

		def validate_leave_approver(self):
			# Nobody approves an automatic deduction. Keep an approver when the employee
			# or department has one, but do not fail the deduction when neither does.
			if self.leave_approver:
				super().validate_leave_approver()

	return AutoDeductedLeaveApplication


def create_deduction(absence, leave_type: str = LEAVE_TYPE):
	leave_approver = get_employee_leave_approver(absence.employee)
	doc = get_auto_deduction_class()(
		{
			"doctype": "Leave Application",
			"employee": absence.employee,
			"company": absence.company,
			"leave_type": leave_type,
			"from_date": absence.attendance_date,
			"to_date": absence.attendance_date,
			"posting_date": today(),
			"status": APPROVED,
			"workflow_state": APPROVED,
			"leave_approver": leave_approver,
			"follow_via_email": 0,
			AUTO_FLAG: 1,
			"description": _("Auto-deducted: marked Absent on {0}, {1}.").format(
				formatdate(absence.attendance_date), _(NO_EXCUSE)
			),
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()
	return doc


def notify_employees(rows: list, settings, period_start, period_end):
	"""One email per employee listing every day deducted for them in this run. The
	deductions stand even if an email cannot be sent; each day's log row records what
	happened to its email."""
	by_employee = {}
	for row in rows:
		if row.status == DEDUCTED:
			by_employee.setdefault(row.employee, []).append(row)

	for employee, employee_rows in by_employee.items():
		if not settings.notify_employee:
			note = _("Not sent: employee notification is switched off.")
		else:
			try:
				note = notify_employee(employee, employee_rows, settings, period_start, period_end)
			except Exception as e:
				frappe.log_error(title=f"Absent AL deduction email failed: {employee}")
				note = _("Email failed: {0}").format(e)
		for row in employee_rows:
			row.notification = note
			frappe.db.set_value(LOG, make_name(row.employee, row.absence_date), "notification", note)


def notify_employee(employee: str, rows: list, settings, period_start, period_end) -> str:
	"""Email one employee about all their deducted days, the leave approver(s) copied."""
	from hrms.utils import get_employee_email

	leave_applications = [row.leave_application for row in rows]
	recipient = get_employee_email(employee)
	if not recipient:
		note = _("Deduction email not sent: employee has no email address.")
		comment(leave_applications, note)
		return note

	deduction_leave_type = settings.leave_type or LEAVE_TYPE
	subject, message = render(
		EMPLOYEE_TEMPLATE,
		{
			"employee": employee,
			"employee_name": rows[0].employee_name,
			"company": frappe.db.get_value("Employee", employee, "company"),
			"period_start": formatdate(period_start),
			"period_end": formatdate(period_end),
			"days": len(rows),
			"rows": [
				{
					"date": formatdate(row.absence_date),
					"weekday": _(getdate(row.absence_date).strftime("%a")),
					"leave_type": row.leave_type,
					"is_lwp": row.action == ACTION_LWP,
					"balance_after": flt(row.balance_after, 2),
				}
				for row in rows
			],
			"has_lwp": any(row.action == ACTION_LWP for row in rows),
			"deduction_leave_type": deduction_leave_type,
			"final_balance": get_current_balance(employee, deduction_leave_type),
			"leave_applications": leave_applications,
		},
	)
	# TSH parity: the leave approver is copied in when there is one.
	approvers = frappe.get_all(
		"Leave Application",
		filters={"name": ("in", leave_applications), "leave_approver": ("is", "set")},
		pluck="leave_approver",
		distinct=True,
	)
	cc = [a for a in approvers if a != recipient]
	frappe.sendmail(
		recipients=[recipient],
		cc=cc,
		subject=subject,
		message=message,
		reference_doctype="Employee",
		reference_name=employee,
	)
	note = _("Deduction email sent to {0}.").format(", ".join([recipient, *cc]))
	comment(leave_applications, note)
	return note


def get_current_balance(employee: str, leave_type: str) -> float:
	"""The employee's balance today, every booked deduction included."""
	return flt(
		get_leave_balance_on(
			employee,
			leave_type,
			today(),
			today(),
			consider_all_leaves_in_the_allocation_period=True,
			for_consumption=True,
		).get("leave_balance_for_consumption"),
		2,
	)


def comment(leave_applications: list, note: str):
	for name in leave_applications:
		frappe.get_doc("Leave Application", name).add_comment("Info", note)


def send_hr_summary(
	rows: list,
	from_date,
	to_date,
	outages: dict | None = None,
	no_attendance: list | None = None,
	period_start=None,
	period_end=None,
):
	"""One email to HR Managers per run: the Flagged and Error days, outage dates and the
	working days with no attendance marked. Nothing to report, no email."""
	no_attendance = no_attendance or []
	if not (rows or outages or no_attendance):
		return

	from frappe.utils.user import get_users_with_role

	recipients = [u for u in get_users_with_role("HR Manager") if u not in ("Administrator", "Guest")]
	if not recipients:
		frappe.log_error(
			title="Absent AL deduction: no HR Manager to send the summary to",
			message=f"{len(rows)} flagged/failed day(s), {len(no_attendance)} with no attendance, "
			f"from {from_date} to {to_date}",
		)
		return

	subject, message = render(
		HR_SUMMARY_TEMPLATE,
		{
			"from_date": formatdate(from_date),
			"to_date": formatdate(to_date),
			"period_start": formatdate(period_start or from_date),
			"period_end": formatdate(period_end or to_date),
			"outages": [
				{"date": formatdate(date), "description": describe_outage(o, sentence=True)}
				for date, o in sorted((outages or {}).items())
			],
			"rows": [
				{**r, "absence_date": formatdate(r.absence_date), "reason": r.reason or ""} for r in rows
			],
			"no_attendance": [
				{**r, "date": formatdate(r.date), "reason": _(r.reason)} for r in no_attendance
			],
		},
	)
	frappe.sendmail(recipients=recipients, subject=subject, message=message)


def write_log(absence, status: str, **values):
	"""Create or update the employee-date row. Its name is the uniqueness guarantee."""
	name = make_name(absence.employee, absence.attendance_date)
	if frappe.db.exists(LOG, name):
		doc = frappe.get_doc(LOG, name)
	else:
		doc = frappe.new_doc(LOG)
		doc.employee = absence.employee
		doc.absence_date = absence.attendance_date

	doc.update(
		{
			"employee_name": absence.employee_name,
			"company": absence.company,
			"attendance": absence.name,
			"status": status,
			**values,
		}
	)
	doc.flags.ignore_permissions = True
	doc.save()
	return doc


def on_leave_application_cancel(doc, method=None):
	"""doc_events Leave Application.on_cancel: HR reversing a deduction.

	The balance comes back through HRMS's own ledger reversal. The log row turns
	Reversed, and plan() never deducts a Reversed day again.
	"""
	if not doc.get(AUTO_FLAG):
		return

	for name in frappe.get_all(
		LOG, filters={"leave_application": doc.name, "status": DEDUCTED}, pluck="name"
	):
		log = frappe.get_doc(LOG, name)
		log.status = REVERSED
		log.reason = "\n".join(
			filter(
				None,
				[
					log.reason,
					_("Reversed: {0} cancelled by {1} on {2}.").format(
						doc.name, frappe.session.user, formatdate(today())
					),
				],
			)
		)
		log.flags.ignore_permissions = True
		log.save()
