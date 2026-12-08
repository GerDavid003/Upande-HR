# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Weekly Absent -> Annual Leave deduction.

Every Sunday night each Attendance marked Absent in the last two weeks (never before
Deduct From) is checked against the ways an absence can be excused. An unexcused day is covered by a one-day
Annual Leave Application, created and submitted directly at Approved with
custom_auto_deducted = 1, and the employee is emailed.

Opt-in per site through HR Settings.custom_enable_absent_al_deduction.

Attendance is the only source. A day is deducted only when it has a submitted Attendance
with status Absent; Present, Half Day, Work From Home, On Leave and every other status are
never deducted. Employee Checkin is not read at all: how many scans make a day Present,
Half Day or Absent is the shift's auto-attendance decision, and HR corrects the result in
Attendance (Attendance Requests, leave, manual edits), so the deduction follows Attendance.
A working day with no submitted Attendance at all is not deducted either; it is listed as
"No attendance marked" in the run's result and in the Friday preview, for HR to chase.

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
  or Cancelled, any leave type), a pending Attendance Request (draft, in a workflow state
  that is not final), an approved Gate Pass, or a holiday. A submitted Attendance Request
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
  scheduled run, the dry run and the Friday preview all go through _run().
- The scheduled run does not work out "this week" from the date it runs on: the scheduler
  starts a 23:59 Sunday job at Monday 00:00 often enough (Altura, 23 Nov 2026), and that
  skipped every week. It covers CATCH_UP_DAYS back to the day that has just ended (see
  get_catch_up_window), so a late start, a missed week or a Monday start all land on the
  right days. The log's employee + date name keeps a re-covered day from being deducted
  twice; a day already Flagged to HR is left for HR rather than re-flagged every run. The
  same look-back picks up Attendance that auto-attendance marks after the run (HRMS marks
  a day with no check-ins a day late, so Sunday's no-shows are only there next week).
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
  same week finds nothing left to deduct. The Absence Leave Deduction row keeps the link
  to that Attendance, which is how the day stays identifiable as an absence.
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.model.base_document import get_controller
from frappe.utils import (
	add_days,
	cint,
	date_diff,
	flt,
	formatdate,
	get_datetime,
	getdate,
	now_datetime,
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

# Why a deducted day was not excused. Also the employee email's {{ reason }}, which the
# shipped template reads as "a working day with {{ reason }}".
NO_EXCUSE = "no approved leave, attendance request or gate pass on record"

# Outage guard: more than this share of the in-scope employees working on a date Absent, or
# with no Attendance at all, means the attendance itself is suspect, so nobody is deducted
# for that date.
OUTAGE_SHARE = 0.5
OUTAGE_ABSENT = "Absent"
OUTAGE_MISSING = "with no attendance"

# Scheduled run: how far back each run looks, and how close to midnight a run must be for
# the day it runs on to count as finished (so the 23:59 Sunday run includes Sunday).
CATCH_UP_DAYS = 14
DAY_END_GRACE = timedelta(hours=1)


def run_weekly():
	"""Scheduler entry point - cron 59 23 * * 0."""
	if not frappe.db.get_single_value("HR Settings", SETTINGS_FLAG):
		return
	deduct_recent_absences()


def get_catch_up_window(now=None, start_date=None) -> tuple:
	"""(from_date, to_date) for a scheduled run at `now`.

	to_date is the last day that has ended: yesterday, or today when the run is within
	DAY_END_GRACE of midnight (the 23:59 Sunday run). from_date is CATCH_UP_DAYS before
	today, never before Deduct From. from_date > to_date when Deduct From is in the future.
	"""
	now = get_datetime(now or now_datetime())
	to_date = add_days(getdate(now + DAY_END_GRACE), -1)
	from_date = add_days(getdate(now), -CATCH_UP_DAYS)
	if start_date:
		from_date = max(from_date, getdate(start_date))
	return from_date, to_date


def deduct_recent_absences(now=None) -> dict | None:
	"""The scheduled run: every not-yet-handled Absent day in the catch-up window."""
	from_date, to_date = get_catch_up_window(now, get_settings().start_date)
	if from_date > to_date:
		return None
	result = _run(from_date, to_date, dry_run=False, skip_flagged=True)
	return log_summary(result)


@frappe.whitelist()
def deduct_unexcused_absences(week_of: str | None = None, employee: str | None = None) -> dict:
	"""Deduct for the Monday-Sunday week containing `week_of` (default: this week).

	Callable by HR from the console or an API call to re-run a week or smoke-test one
	employee. A manual run deliberately ignores the HR Settings toggle: the toggle gates
	the schedule, not an explicit request from HR. The start date still applies.
	"""
	frappe.only_for(("HR Manager", "System Manager"))

	week_start, week_end = get_week(week_of)
	result = _run(week_start, week_end, dry_run=False, employee=employee)
	return log_summary(result)


def log_summary(result: dict) -> dict:
	def pick(*actions):
		return [
			(r.employee, str(r.absence_date), r.leave_application or r.reason)
			for r in result["rows"]
			if r.action in actions and r.status != ERROR
		]

	summary = {
		"week": f"{result['from_date']} to {result['to_date']}",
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
	from_date: str, to_date: str, dry_run: int = 1, employee: str | None = None
) -> dict:
	"""Run the deduction over any date range. dry_run=1 (default) writes nothing.

	Returns one row per Absent employee-date: the reason, the leave balance and the
	action taken (or that would be taken). Same logic as the weekly job.
	"""
	frappe.only_for(("HR Manager", "System Manager"))
	return _run(getdate(from_date), getdate(to_date), dry_run=cint(dry_run), employee=employee)


def _run(from_date, to_date, dry_run: bool, employee: str | None = None, skip_flagged: bool = False) -> dict:
	settings = get_settings()
	if not dry_run and not settings.start_date:
		frappe.throw(_("Set Deduct From on HR Settings > Upande before running the deduction."))
	if from_date > to_date:
		frappe.throw(_("From Date must be on or before To Date."))

	absences = get_absences(from_date, to_date, settings, employee)
	# Counted over the whole in-scope population even for a one-employee run, so that
	# re-running a single employee cannot get round the guard.
	census = get_census(from_date, to_date, settings)
	outages = get_outages(census)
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
		send_hr_summary([r for r in rows if r.status in (FLAGGED, ERROR)], from_date, to_date, outages)

	counts = {}
	for row in rows:
		key = row.status if row.status == ERROR else row.action
		counts[key] = counts.get(key, 0) + 1
	if no_attendance:
		counts[NO_ATTENDANCE] = len(no_attendance)

	return {
		"from_date": str(from_date),
		"to_date": str(to_date),
		"dry_run": cint(dry_run),
		"settings": {
			"grades": settings.grades or _("All employees"),
			"exempt_employees": settings.exempt_employees,
			"leave_type": settings.leave_type,
			"start_date": str(settings.start_date or ""),
			"on_insufficient_balance": settings.on_insufficient_balance,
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


def get_week(week_of: str | None) -> tuple:
	day = getdate(week_of or today())
	monday = add_days(day, -day.weekday())
	return monday, add_days(monday, 6)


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


def get_outages(census) -> dict:
	"""{date: _dict(absent, missing, working, reasons)} for each date where more than
	OUTAGE_SHARE of the in-scope employees working that day are Absent, or have no
	submitted Attendance at all. Absent is counted before any excuse is looked at."""
	outages = {}
	for date, day in census.items():
		working = len(day.working)
		if not working:
			continue
		absent = sum(1 for e in day.working if day.marked.get(e) == "Absent")
		missing = sum(1 for e in day.working if e not in day.marked)
		reasons = [
			reason
			for reason, count in ((OUTAGE_ABSENT, absent), (OUTAGE_MISSING, missing))
			if count > working * OUTAGE_SHARE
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
	"""One Error Log per skipped date, the first time a real run skips it (the next week's
	run covers the same date again)."""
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
		log = write_log(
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

	# The deduction stands even if the email cannot be sent.
	if settings.notify_employee:
		try:
			row.notification = notify_employee(absence, leave, row, settings)
		except Exception as e:
			frappe.log_error(title=f"Absent AL deduction email failed: {absence.employee}")
			row.notification = _("Email failed: {0}").format(e)
	else:
		row.notification = _("Not sent: employee notification is switched off.")
	log.db_set("notification", row.notification)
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
	"""A draft Attendance Request covering `date`, unless a workflow has already taken it to
	a final state (one with no way out, such as Rejected)."""
	filters = {"employee": employee, "docstatus": 0, "from_date": ["<=", date], "to_date": [">=", date]}
	field, final_states = get_attendance_request_final_states()
	if final_states:
		filters[field] = ["not in", final_states]
	return bool(frappe.db.exists("Attendance Request", filters))


def get_attendance_request_final_states() -> tuple[str | None, list[str]]:
	"""(state field, final states) of the active Attendance Request workflow, else (None, [])."""
	if "ald_request_final_states" not in frappe.local.flags:
		frappe.local.flags.ald_request_final_states = (None, [])
		workflow = frappe.db.get_value(
			"Workflow",
			{"document_type": "Attendance Request", "is_active": 1},
			["name", "workflow_state_field"],
			as_dict=True,
		)
		if workflow and frappe.get_meta("Attendance Request").has_field(workflow.workflow_state_field):
			states = frappe.get_all(
				"Workflow Document State", filters={"parent": workflow.name}, pluck="state"
			)
			left_from = set(
				frappe.get_all("Workflow Transition", filters={"parent": workflow.name}, pluck="state")
			)
			frappe.local.flags.ald_request_final_states = (
				workflow.workflow_state_field,
				[state for state in states if state not in left_from],
			)
	return frappe.local.flags.ald_request_final_states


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


def notify_employee(absence, leave, row, settings) -> str:
	from hrms.utils import get_employee_email

	recipient = get_employee_email(absence.employee)
	if not recipient:
		note = _("Deduction email not sent: employee has no email address.")
		leave.add_comment("Info", note)
		return note

	subject, message = render(
		EMPLOYEE_TEMPLATE,
		{
			"employee": absence.employee,
			"employee_name": absence.employee_name,
			"absence_date": formatdate(absence.attendance_date),
			"reason": _(NO_EXCUSE),
			"leave_type": row.leave_type,
			"deduction_leave_type": settings.leave_type or LEAVE_TYPE,
			"is_lwp": row.action == ACTION_LWP,
			"balance_after": flt(row.balance_after, 2),
			"leave_application": leave.name,
		},
	)
	# TSH parity: the leave approver is copied in when there is one.
	cc = [leave.leave_approver] if leave.leave_approver and leave.leave_approver != recipient else []
	frappe.sendmail(
		recipients=[recipient],
		cc=cc,
		subject=subject,
		message=message,
		reference_doctype="Leave Application",
		reference_name=leave.name,
	)
	note = _("Deduction email sent to {0}.").format(", ".join([recipient, *cc]))
	leave.add_comment("Info", note)
	return note


def send_hr_summary(rows: list, from_date, to_date, outages: dict | None = None):
	"""One email to HR Managers listing the Flagged and Error days of a run."""
	if not rows:
		return

	from frappe.utils.user import get_users_with_role

	recipients = [u for u in get_users_with_role("HR Manager") if u not in ("Administrator", "Guest")]
	if not recipients:
		frappe.log_error(
			title="Absent AL deduction: no HR Manager to send the summary to",
			message=f"{len(rows)} flagged/failed day(s) from {from_date} to {to_date}",
		)
		return

	subject, message = render(
		HR_SUMMARY_TEMPLATE,
		{
			"from_date": formatdate(from_date),
			"to_date": formatdate(to_date),
			# The template's sentence reads "N of M eligible employees Absent", so only the
			# Absent kind goes there; a "no attendance" outage is explained in each Flagged
			# row's reason and in the Error Log.
			"outages": [
				{"date": formatdate(date), "absent": o.absent, "eligible": o.working}
				for date, o in sorted((outages or {}).items())
				if OUTAGE_ABSENT in o.reasons
			],
			"rows": [
				{**r, "absence_date": formatdate(r.absence_date), "reason": r.reason or ""} for r in rows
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
