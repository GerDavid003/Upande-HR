# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Absent -> Annual Leave deduction.

Self-contained: builds its own grade, holiday list, employees, allocations and
attendance on the site's first company, and rolls everything back after each test. It
does not use HRMSTestSuite, whose bootstrap needs a clean "_Test Company" fiscal-year
setup that sites restored from live data do not have.

Every test employee is Present on every day of PRESENT_FROM..PRESENT_TO unless a test
says otherwise (mark_absent, mark, unmark), the way auto-attendance leaves a normal week:
a day with no Attendance at all counts towards the outage guard.
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, date_diff, getdate, today

from upande_hr.attendance import absent_deduction as ad
from upande_hr.attendance.absence_email_templates import TEMPLATES
from upande_hr.attendance.absence_settings import (
	ENABLED,
	EXEMPT,
	GRADES,
	LEAVE_TYPE,
	LEAVE_WITHOUT_PAY,
	LWP_LEAVE_TYPE,
	NOTIFY,
	ON_INSUFFICIENT,
	SKIP_AND_FLAG,
	START_DATE,
	validate_hr_settings,
)

GRADE = "_Test ALD Full time staff"
OTHER_GRADE = "_Test ALD Casuals"
HOLIDAY_LIST = "_Test ALD Holidays"
MOD_LIST = "_Test ALD MOD Off Days"
AL = "_Test ALD Annual Leave"
LWP = "_Test ALD Leave Without Pay"

# A fixed, fully past Monday-Sunday week, so dates never land in the future.
MONDAY = add_days(getdate(today()), -getdate(today()).weekday() - 28)
TUESDAY, WEDNESDAY, THURSDAY, FRIDAY, SATURDAY, SUNDAY = (add_days(MONDAY, i) for i in range(1, 7))
HOLIDAY = THURSDAY
START = add_days(MONDAY, -60)
# Covers every window the tests run, the Friday preview's and the next weeks' runs included.
PRESENT_FROM, PRESENT_TO = add_days(MONDAY, -21), add_days(SUNDAY, 14)


class TestAbsentDeduction(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("ald_test")
		frappe.set_user("Administrator")
		frappe.local.flags.pop("has_gate_pass", None)
		frappe.local.flags.pop("ald_request_final_states", None)
		self.company = frappe.db.get_value("Company", {}, "name", order_by="creation")
		make_masters(self.company)
		configure(
			{
				ENABLED: 1,
				START_DATE: START,
				LEAVE_TYPE: AL,
				ON_INSUFFICIENT: SKIP_AND_FLAG,
				LWP_LEAVE_TYPE: LWP,
				NOTIFY: 1,
			},
			grades=[GRADE],
		)
		self.hr_manager = make_hr_manager()
		self.hr_manager_doc = frappe.get_doc("User", self.hr_manager)
		self.employee = make_employee(self.company, GRADE, "Full")
		allocate(self.employee, AL, 5)
		# Present colleagues, so the outage guard (more than half of the grade Absent, or
		# with no Attendance, on a date) stays out of the way of tests that are not about it.
		self.bystanders = [make_employee(self.company, GRADE, f"Bystander {i}", hla=False) for i in range(4)]

		# Render the shipped wording, not whatever HR has edited on this site.
		frappe.db.delete("Email Template", {"name": ("in", list(TEMPLATES))})

		self.sent = []
		mailer = patch("frappe.sendmail", side_effect=lambda **kw: self.sent.append(kw))
		mailer.start()
		self.addCleanup(mailer.stop)

		# Error Log is a MyISAM table: a real insert survives the rollback in tearDown.
		self.errors = []
		logger = patch("frappe.log_error", side_effect=lambda *a, **kw: self.errors.append(kw))
		logger.start()
		self.addCleanup(logger.stop)
		# ...and so may an outage date logged by an earlier run of these tests.
		logged = patch.object(ad, "is_outage_logged", return_value=False)
		logged.start()
		self.addCleanup(logged.stop)

	def tearDown(self):
		frappe.db.rollback(save_point="ald_test")
		frappe.local.flags.pop("has_gate_pass", None)
		frappe.local.flags.pop("ald_request_final_states", None)

	def run_week(self, dry_run=0, **kw):
		return ad._run(MONDAY, SUNDAY, dry_run=dry_run, **kw)

	def rows_for(self, result, employee, date=None):
		return [
			r
			for r in result["rows"]
			if r.employee == employee and (date is None or r.absence_date == getdate(date))
		]

	# --- gating -------------------------------------------------------------------

	def test_checkbox_off_is_a_noop(self):
		mark_absent(self.employee, TUESDAY)
		frappe.db.set_single_value("HR Settings", ENABLED, 0)
		with patch.object(ad, "deduct_recent_absences") as deduct:
			ad.run_weekly()
		deduct.assert_not_called()

		frappe.db.set_single_value("HR Settings", ENABLED, 1)
		with patch.object(ad, "deduct_recent_absences") as deduct:
			ad.run_weekly()
		deduct.assert_called_once()

	def test_enabling_requires_start_date(self):
		settings = frappe.get_doc("HR Settings")
		settings.set(ENABLED, 1)
		settings.set(START_DATE, None)
		with self.assertRaises(frappe.ValidationError):
			validate_hr_settings(settings)
		settings.set(START_DATE, START)
		validate_hr_settings(settings)

	def test_real_run_requires_start_date(self):
		frappe.db.set_single_value("HR Settings", START_DATE, None)
		with self.assertRaises(frappe.ValidationError):
			self.run_week(dry_run=0)
		self.run_week(dry_run=1)  # a dry run works without one

	# --- who and when -------------------------------------------------------------

	def test_grade_not_in_list_is_ignored(self):
		casual = make_employee(self.company, OTHER_GRADE, "Casual")
		mark_absent(casual, TUESDAY)
		self.assertEqual(self.rows_for(self.run_week(), casual), [])

	def test_empty_grade_list_means_all_employees(self):
		casual = make_employee(self.company, OTHER_GRADE, "Casual")
		allocate(casual, AL, 2)
		mark_absent(casual, TUESDAY)
		configure({}, grades=[])
		# Every employee on the site is in scope now, most with no Attendance in a test week;
		# the outage guard is not what this test is about.
		with patch.object(ad, "OUTAGE_SHARE", 1):
			[row] = self.rows_for(self.run_week(), casual)
		self.assertEqual(row.action, ad.ACTION_DEDUCT)

	def test_exempt_employee_is_never_processed(self):
		mark_absent(self.employee, TUESDAY)
		configure({}, exempt=[self.employee])
		for dry_run in (1, 0):
			result = self.run_week(dry_run=dry_run)
			self.assertEqual(self.rows_for(result, self.employee), [])
			self.assertEqual(result["settings"]["exempt_employees"], [self.employee])
		self.assertFalse(frappe.db.exists(ad.LOG, {"employee": self.employee}))
		self.assertFalse(frappe.db.exists("Leave Application", {"employee": self.employee}))
		self.assertEqual(self.sent, [])

		# Exemption also applies with an empty grade list ("all employees").
		configure({}, grades=[])
		self.assertEqual(self.rows_for(self.run_week(dry_run=1), self.employee), [])

	def test_dates_before_start_date_untouched(self):
		mark_absent(self.employee, MONDAY)
		mark_absent(self.employee, WEDNESDAY)
		frappe.db.set_single_value("HR Settings", START_DATE, TUESDAY)
		result = self.run_week()
		self.assertEqual([r.absence_date for r in self.rows_for(result, self.employee)], [WEDNESDAY])
		self.assertEqual(
			frappe.db.get_value(
				"Attendance", {"employee": self.employee, "attendance_date": MONDAY}, "status"
			),
			"Absent",
		)

	def test_dates_before_joining_untouched(self):
		mark_absent(self.employee, MONDAY)
		mark_absent(self.employee, WEDNESDAY)
		frappe.db.set_value("Employee", self.employee, "date_of_joining", TUESDAY)
		result = self.run_week()
		self.assertEqual([r.absence_date for r in self.rows_for(result, self.employee)], [WEDNESDAY])

	def test_inactive_employee_is_never_processed(self):
		mark_absent(self.employee, TUESDAY)
		for status in ("Left", "Inactive", "Suspended"):
			frappe.db.set_value("Employee", self.employee, "status", status)
			result = self.run_week(dry_run=1)
			self.assertEqual(self.rows_for(result, self.employee), [], status)

	# --- exclusions ---------------------------------------------------------------

	def assert_excused(self, date, reason):
		[row] = self.rows_for(self.run_week(), self.employee, date)
		self.assertEqual((row.action, row.reason), (ad.ACTION_EXCUSED, reason))
		self.assertFalse(frappe.db.exists(ad.LOG, {"employee": self.employee, "absence_date": date}))

	def test_holiday_excluded(self):
		mark_absent(self.employee, HOLIDAY)
		self.assert_excused(HOLIDAY, "Holiday / Weekly Off")

	def test_shift_holiday_list_wins_like_auto_attendance(self):
		"""HRMS auto-attendance uses Shift Type.holiday_list before the employee's list."""
		shift_list = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": "_Test ALD Shift Holidays",
				"from_date": add_days(START, -30),
				"to_date": add_days(today(), 30),
				"holidays": [{"holiday_date": WEDNESDAY, "description": "Shift holiday", "weekly_off": 0}],
			}
		).insert()
		shift = frappe.get_doc(
			{
				"doctype": "Shift Type",
				"__newname": "_Test ALD Shift With List",
				"start_time": "07:00:00",
				"end_time": "16:00:00",
				"holiday_list": shift_list.name,
			}
		).insert()
		assign_shift(self.employee, shift.name, START)
		mark_absent(self.employee, WEDNESDAY)
		mark_absent(self.employee, HOLIDAY)  # a holiday in the employee's list only
		result = self.run_week(dry_run=1)
		[wed] = self.rows_for(result, self.employee, WEDNESDAY)
		[thu] = self.rows_for(result, self.employee, HOLIDAY)
		self.assertEqual((wed.action, wed.reason), (ad.ACTION_EXCUSED, "Holiday / Weekly Off"))
		self.assertEqual(thu.action, ad.ACTION_DEDUCT)  # auto-attendance would mark it Absent too

		# With the shift's own list, no Holiday List Assignment is needed.
		frappe.db.delete("Holiday List Assignment", {"assigned_to": self.employee})
		mark_absent(self.employee, FRIDAY)
		[fri] = self.rows_for(self.run_week(dry_run=1), self.employee, FRIDAY)
		self.assertEqual(fri.action, ad.ACTION_DEDUCT)

	def test_gate_pass_excluded(self):
		if not frappe.db.exists("DocType", "Gate Pass"):
			self.skipTest("No Gate Pass doctype on this site")
		mark_absent(self.employee, TUESDAY)
		raw_insert("Gate Pass", employee=self.employee, date=TUESDAY, docstatus=1, workflow_state="Approved")
		self.assert_excused(TUESDAY, "Gate Pass")

	def test_unapproved_gate_pass_does_not_excuse(self):
		if not frappe.db.exists("DocType", "Gate Pass"):
			self.skipTest("No Gate Pass doctype on this site")
		mark_absent(self.employee, TUESDAY)
		raw_insert("Gate Pass", employee=self.employee, date=TUESDAY, docstatus=1, workflow_state="Rejected")
		[row] = self.rows_for(self.run_week(dry_run=1), self.employee, TUESDAY)
		self.assertEqual(row.action, ad.ACTION_DEDUCT)

	def test_missing_gate_pass_doctype_degrades(self):
		mark_absent(self.employee, TUESDAY)
		frappe.local.flags.has_gate_pass = False
		[row] = self.rows_for(self.run_week(dry_run=1), self.employee, TUESDAY)
		self.assertEqual(row.action, ad.ACTION_DEDUCT)

	def test_pending_attendance_request_excuses(self):
		mark_absent(self.employee, TUESDAY)
		request = raw_insert(
			"Attendance Request",
			employee=self.employee,
			company=self.company,
			from_date=MONDAY,
			to_date=WEDNESDAY,
			reason="On Duty",
			docstatus=0,
		)
		self.assert_excused(TUESDAY, "Attendance Request")

		# Submitted or cancelled, it no longer excuses: on submit HRMS rewrites the day's
		# Attendance, so an Absent still standing is HR's correction.
		for docstatus in (1, 2):
			frappe.db.set_value("Attendance Request", request, "docstatus", docstatus)
			[row] = self.rows_for(self.run_week(dry_run=1), self.employee, TUESDAY)
			self.assertEqual(row.action, ad.ACTION_DEDUCT, docstatus)

	def test_attendance_request_in_a_final_workflow_state_does_not_excuse(self):
		mark_absent(self.employee, TUESDAY)
		raw_insert(
			"Attendance Request",
			employee=self.employee,
			company=self.company,
			from_date=TUESDAY,
			to_date=TUESDAY,
			reason="Work From Home",
			docstatus=0,
		)
		# Stand-in for an active workflow whose final (no way out) states hold this draft.
		# A real Workflow adds a column, i.e. DDL, which would commit the test transaction.
		with patch.object(
			ad, "get_attendance_request_final_states", return_value=("reason", ["Work From Home"])
		):
			[row] = self.rows_for(self.run_week(dry_run=1), self.employee, TUESDAY)
		self.assertEqual(row.action, ad.ACTION_DEDUCT)
		with patch.object(ad, "get_attendance_request_final_states", return_value=("reason", ["On Duty"])):
			[row] = self.rows_for(self.run_week(dry_run=1), self.employee, TUESDAY)
		self.assertEqual((row.action, row.reason), (ad.ACTION_EXCUSED, "Attendance Request"))

	def test_no_workflow_means_every_draft_is_pending(self):
		if frappe.db.exists("Workflow", {"document_type": "Attendance Request", "is_active": 1}):
			self.skipTest("This site has an Attendance Request workflow")
		self.assertEqual(ad.get_attendance_request_final_states(), (None, []))

	def test_approved_leave_excluded(self):
		mark_absent(self.employee, TUESDAY)
		raw_insert(
			"Leave Application",
			employee=self.employee,
			company=self.company,
			leave_type=AL,
			from_date=TUESDAY,
			to_date=TUESDAY,
			status="Approved",
			docstatus=1,
		)
		self.assert_excused(TUESDAY, "Leave Application")

	def test_open_leave_application_excuses(self):
		"""Hellen, Altura 4-5 Dec 2026: Absent Attendance and an Open Annual Leave application."""
		mark_absent(self.employee, TUESDAY)
		application = raw_insert(
			"Leave Application",
			employee=self.employee,
			company=self.company,
			leave_type=LWP,  # any leave type
			from_date=TUESDAY,
			to_date=TUESDAY,
			status="Open",
			docstatus=0,
		)
		self.assert_excused(TUESDAY, "Leave Application")

		for status, docstatus in (("Rejected", 1), ("Cancelled", 0), ("Open", 2)):
			frappe.db.set_value("Leave Application", application, {"status": status, "docstatus": docstatus})
			[row] = self.rows_for(self.run_week(dry_run=1), self.employee, TUESDAY)
			self.assertEqual(row.action, ad.ACTION_DEDUCT, (status, docstatus))

	def test_mod_off_day_on_the_assigned_list_is_excused(self):
		"""The list in force on the date, through Holiday List Assignment, decides."""
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": MOD_LIST,
				"from_date": add_days(START, -30),
				"to_date": add_days(today(), 30),
				"holidays": [{"holiday_date": WEDNESDAY, "description": "MOD OFF", "weekly_off": 1}],
			}
		).insert()
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Employee",
				"assigned_to": self.employee,
				"holiday_list": MOD_LIST,
				"from_date": MONDAY,
			}
		).submit()
		for day in (WEDNESDAY, HOLIDAY):
			mark_absent(self.employee, day)
		result = self.run_week(dry_run=1)
		[wed] = self.rows_for(result, self.employee, WEDNESDAY)
		[thu] = self.rows_for(result, self.employee, HOLIDAY)
		self.assertEqual((wed.action, wed.reason), (ad.ACTION_EXCUSED, "Holiday / Weekly Off"))
		# Thursday is a holiday on the old list only; the MOD list is in force since Monday.
		self.assertEqual(thu.action, ad.ACTION_DEDUCT)

	# --- detection ----------------------------------------------------------------

	def test_absent_attendance_deducts(self):
		attendance = mark_absent(self.employee, TUESDAY)
		[row] = self.rows_for(self.run_week(), self.employee)

		self.assertEqual((row.action, row.status), (ad.ACTION_DEDUCT, ad.DEDUCTED))
		self.assertEqual((row.balance_before, row.balance_after), (5, 4))
		leave = frappe.get_doc("Leave Application", row.leave_application)
		self.assertEqual((leave.docstatus, leave.status, leave.leave_type), (1, "Approved", AL))
		self.assertEqual(leave.custom_auto_deducted, 1)
		self.assertEqual(leave.total_leave_days, 1)
		self.assertIn("Auto-deducted: marked Absent on", leave.description)
		self.assertIn(ad.NO_EXCUSE, leave.description)
		self.assertEqual(row.reason, f"Absent, {ad.NO_EXCUSE}.")

		log = frappe.get_doc(ad.LOG, {"employee": self.employee, "absence_date": TUESDAY})
		self.assertEqual(
			(log.status, log.leave_application, log.attendance), (ad.DEDUCTED, leave.name, attendance)
		)
		# HRMS flips the Attendance; the log keeps it identifiable as an absence.
		self.assertEqual(frappe.db.get_value("Attendance", attendance, "status"), "On Leave")

		[mail] = self.sent
		self.assertIn(f"a working day with {ad.NO_EXCUSE}.", mail["message"])
		self.assertIn("1 full day", mail["message"])
		self.assertIn("<b>4.0</b>", mail["message"])
		self.assertIn("contact HR", mail["message"])
		self.assertIn("Deduction email sent", log.notification)

	def test_only_absent_is_deducted(self):
		for day, status in (
			(MONDAY, "Present"),
			(TUESDAY, "Half Day"),
			(WEDNESDAY, "Work From Home"),
			(FRIDAY, "On Leave"),
			(SATURDAY, "Absent"),
		):
			mark(self.employee, day, status)
		result = self.run_week()
		self.assertEqual(
			[(r.absence_date, r.action) for r in self.rows_for(result, self.employee)],
			[(SATURDAY, ad.ACTION_DEDUCT)],
		)
		self.assertEqual([r for r in result["no_attendance"] if r.employee == self.employee], [])

	def test_no_attendance_is_listed_not_deducted(self):
		unmark(self.employee, TUESDAY)
		unmark(self.employee, WEDNESDAY)
		mark(self.employee, WEDNESDAY, "Absent", docstatus=0)  # saved, never submitted
		unmark(self.employee, HOLIDAY)  # a holiday: nothing to mark
		unmark(self.employee, FRIDAY)
		raw_insert(  # Friday is already in hand
			"Leave Application",
			employee=self.employee,
			company=self.company,
			leave_type=AL,
			from_date=FRIDAY,
			to_date=FRIDAY,
			status="Open",
			docstatus=0,
		)

		result = self.run_week()
		self.assertEqual(self.rows_for(result, self.employee), [])
		self.assertFalse(frappe.db.exists("Leave Application", {"employee": self.employee, "docstatus": 1}))
		self.assertEqual(
			[(r.employee, r.date, r.reason) for r in result["no_attendance"]],
			[(self.employee, TUESDAY, ad.NO_ATTENDANCE), (self.employee, WEDNESDAY, ad.DRAFT_ATTENDANCE)],
		)
		self.assertEqual(result["counts"], {ad.NO_ATTENDANCE: 2})
		self.assertEqual(
			ad.log_summary(result)["no_attendance"],
			[
				(self.employee, str(TUESDAY), ad.NO_ATTENDANCE),
				(self.employee, str(WEDNESDAY), ad.DRAFT_ATTENDANCE),
			],
		)
		# A one-employee run lists only that employee's days.
		unmark(self.bystanders[0], TUESDAY)
		self.assertEqual(
			[r.employee for r in self.run_week(dry_run=1, employee=self.employee)["no_attendance"]],
			[self.employee, self.employee],
		)

	def test_module_never_reads_employee_checkin(self):
		with patch.object(frappe, "get_all", wraps=frappe.get_all) as get_all:
			mark_absent(self.employee, TUESDAY)
			self.run_week(dry_run=1)
		self.assertNotIn("Employee Checkin", {c.args[0] for c in get_all.call_args_list if c.args})

	# --- balance ------------------------------------------------------------------

	def test_insufficient_balance_flags(self):
		# The setting applies only when the Leave Type does not allow a negative balance.
		frappe.db.set_value("Leave Type", AL, "allow_negative", 0)
		poor = make_employee(self.company, GRADE, "Poor")
		poor_attendance = mark_absent(poor, TUESDAY)
		[row] = self.rows_for(self.run_week(), poor)
		self.assertEqual((row.action, row.status), (ad.ACTION_FLAG, ad.FLAGGED))
		self.assertIsNone(row.leave_application)
		self.assertEqual(frappe.db.get_value("Attendance", poor_attendance, "status"), "Absent")
		self.assertEqual(frappe.db.get_value(ad.LOG, {"employee": poor}, "status"), ad.FLAGGED)
		# Flagged days go to HR in one summary, never to the employee.
		self.assertEqual(len(self.sent), 1)
		self.assertIn("need attention", self.sent[0]["subject"])
		self.assertIn(self.hr_manager, self.sent[0]["recipients"])

	def test_negative_balance_allowed_deducts_into_negative(self):
		"""TSH parity: with Skip and flag, allow_negative deducts into a negative balance."""
		frappe.db.set_value("Leave Type", AL, "allow_negative", 1)
		frappe.db.set_single_value("HR Settings", ON_INSUFFICIENT, SKIP_AND_FLAG)
		poor = make_employee(self.company, GRADE, "Poor")
		allocate(poor, AL, 0.5)
		mark_absent(poor, MONDAY)
		mark_absent(poor, TUESDAY)
		self.sent.clear()

		result = self.run_week()
		mon, tue = self.rows_for(result, poor)
		self.assertEqual((mon.action, mon.status, mon.leave_type), (ad.ACTION_DEDUCT, ad.DEDUCTED, AL))
		self.assertEqual((mon.balance_before, mon.balance_after), (0.5, -0.5))
		self.assertEqual((tue.balance_before, tue.balance_after), (-0.5, -1.5))
		self.assertIn("negative balance", tue.reason)
		self.assertEqual(frappe.db.get_value("Leave Application", tue.leave_application, "leave_type"), AL)
		# The balance (negative) is in the employee's email; nothing goes to HR.
		self.assertIn("<b>-1.5</b>", self.sent[-1]["message"])
		self.assertTrue(all("need attention" not in m["subject"] for m in self.sent))

	def test_lwp_setting_wins_over_negative_balance(self):
		"""Leave Without Pay books LWP below one day even when Annual Leave allows negative."""
		frappe.db.set_value("Leave Type", AL, "allow_negative", 1)
		frappe.db.set_single_value("HR Settings", ON_INSUFFICIENT, LEAVE_WITHOUT_PAY)
		poor = make_employee(self.company, GRADE, "Poor")
		allocate(poor, AL, 1.5)
		for day in (MONDAY, TUESDAY, WEDNESDAY):
			mark_absent(poor, day)

		planned = self.rows_for(self.run_week(dry_run=1), poor)
		result = self.run_week()
		booked = self.rows_for(result, poor)
		mon, tue, wed = booked
		self.assertEqual((mon.action, mon.leave_type, mon.balance_after), (ad.ACTION_DEDUCT, AL, 0.5))
		self.assertEqual((tue.action, tue.leave_type, tue.balance_before), (ad.ACTION_LWP, LWP, 0.5))
		self.assertEqual((wed.action, wed.leave_type, wed.balance_after), (ad.ACTION_LWP, LWP, 0.5))
		self.assertEqual(
			[frappe.db.get_value("Leave Application", r.leave_application, "leave_type") for r in booked],
			[AL, LWP, LWP],
		)
		# The balance never went negative.
		self.assertEqual(
			ad.get_leave_balance_on(poor, AL, WEDNESDAY, consider_all_leaves_in_the_allocation_period=True),
			0.5,
		)
		# The dry run beforehand planned exactly that.
		self.assertEqual(
			[(r.action, r.leave_type, r.balance_before, r.balance_after) for r in planned],
			[(r.action, r.leave_type, r.balance_before, r.balance_after) for r in booked],
		)

		# Manual leave applications are unaffected: Annual Leave can still go negative by hand.
		unmark(poor, FRIDAY)  # HRMS refuses leave over a Present day
		frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": poor,
				"leave_type": AL,
				"from_date": FRIDAY,
				"to_date": FRIDAY,
				"status": "Approved",
				"leave_approver": self.hr_manager,
			}
		).submit()
		self.assertEqual(
			ad.get_leave_balance_on(poor, AL, FRIDAY, consider_all_leaves_in_the_allocation_period=True),
			-0.5,
		)

	def test_dry_run_balance_is_cumulative(self):
		"""A dry run lowers the balance per planned day, as the real run's bookings do."""
		for day in (MONDAY, TUESDAY, WEDNESDAY):
			mark_absent(self.employee, day)
		planned = self.rows_for(self.run_week(dry_run=1), self.employee)
		self.assertEqual([(r.balance_before, r.balance_after) for r in planned], [(5, 4), (4, 3), (3, 2)])
		booked = self.rows_for(self.run_week(), self.employee)
		self.assertEqual(
			[(r.balance_before, r.balance_after) for r in planned],
			[(r.balance_before, r.balance_after) for r in booked],
		)

	def test_negative_balance_allowed_without_any_allocation(self):
		frappe.db.set_value("Leave Type", AL, "allow_negative", 1)
		poor = make_employee(self.company, GRADE, "Unallocated")
		mark_absent(poor, TUESDAY)
		[row] = self.rows_for(self.run_week(), poor)
		self.assertEqual((row.status, row.balance_after), (ad.DEDUCTED, -1))

	def test_insufficient_balance_books_lwp(self):
		frappe.db.set_value("Leave Type", AL, "allow_negative", 0)
		frappe.db.set_single_value("HR Settings", ON_INSUFFICIENT, LEAVE_WITHOUT_PAY)
		poor = make_employee(self.company, GRADE, "Poor")
		mark_absent(poor, TUESDAY)
		[row] = self.rows_for(self.run_week(), poor)
		self.assertEqual((row.action, row.status), (ad.ACTION_LWP, ad.DEDUCTED))
		self.assertEqual(frappe.db.get_value("Leave Application", row.leave_application, "leave_type"), LWP)
		self.assertIn("Leave Without Pay", self.sent[0]["message"])

	# --- idempotency and reversal ---------------------------------------------------

	def test_rerun_does_not_double_deduct(self):
		mark_absent(self.employee, TUESDAY)
		self.run_week()
		self.run_week()
		self.assertEqual(
			frappe.db.count(
				"Leave Application", {"employee": self.employee, "custom_auto_deducted": 1, "docstatus": 1}
			),
			1,
		)

		# Even if the day is somehow Absent again, the log stops a second deduction.
		frappe.db.set_value(
			"Attendance", {"employee": self.employee, "attendance_date": TUESDAY}, "status", "Absent"
		)
		[row] = self.rows_for(self.run_week(), self.employee)
		self.assertEqual(row.action, ad.ACTION_DONE)
		self.assertEqual(frappe.db.count("Leave Application", {"employee": self.employee, "docstatus": 1}), 1)

	def test_cancel_reverses_and_is_never_rededucted(self):
		mark_absent(self.employee, TUESDAY)
		[row] = self.rows_for(self.run_week(), self.employee)
		frappe.get_doc("Leave Application", row.leave_application).cancel()

		log = frappe.get_doc(ad.LOG, {"employee": self.employee, "absence_date": TUESDAY})
		self.assertEqual(log.status, ad.REVERSED)
		self.assertIn("Reversed", log.reason)

		# HRMS cancels the day's Attendance on leave cancel; mark it Absent again.
		mark_absent(self.employee, TUESDAY)
		[again] = self.rows_for(self.run_week(), self.employee)
		self.assertEqual((again.action, again.status), (ad.ACTION_DONE, ad.REVERSED))
		self.assertEqual(frappe.db.count("Leave Application", {"employee": self.employee, "docstatus": 1}), 0)

	# --- scheduled run window -----------------------------------------------------

	def deducted_dates(self):
		return sorted(
			getdate(d)
			for d in frappe.get_all(
				"Leave Application",
				filters={"employee": self.employee, "custom_auto_deducted": 1, "docstatus": 1},
				pluck="from_date",
			)
		)

	def test_sunday_2359_run_covers_monday_to_sunday(self):
		for day in (MONDAY, SUNDAY):
			mark_absent(self.employee, day)
		self.assertEqual(ad.get_catch_up_window(f"{SUNDAY} 23:59:00")[1], SUNDAY)
		ad.deduct_recent_absences(now=f"{SUNDAY} 23:59:00")
		self.assertEqual(self.deducted_dates(), [MONDAY, SUNDAY])

	def test_monday_midnight_run_covers_the_week_just_ended(self):
		# Altura, 23 Nov 2026: the 23:59 Sunday job started at Monday 00:00:04.
		next_monday = add_days(MONDAY, 7)
		for day in (MONDAY, TUESDAY, SUNDAY, next_monday):
			mark_absent(self.employee, day)
		self.assertEqual(ad.get_catch_up_window(f"{next_monday} 00:00:04")[1], SUNDAY)
		ad.deduct_recent_absences(now=f"{next_monday} 00:00:04")
		self.assertEqual(self.deducted_dates(), [MONDAY, TUESDAY, SUNDAY])

	def test_missed_week_is_picked_up_on_the_next_run(self):
		mark_absent(self.employee, TUESDAY)
		# No run for that week at all; the following week's run (a Monday start) finds it.
		ad.deduct_recent_absences(now=f"{add_days(MONDAY, 14)} 00:00:04")
		self.assertEqual(self.deducted_dates(), [TUESDAY])

	def test_scheduled_rerun_deducts_nothing_twice(self):
		mark_absent(self.employee, TUESDAY)
		ad.deduct_recent_absences(now=f"{SUNDAY} 23:59:00")
		# The next week's run covers the same days again.
		summary = ad.deduct_recent_absences(now=f"{add_days(SUNDAY, 7)} 23:59:00")
		self.assertEqual(summary["deducted"], [])
		self.assertEqual(self.deducted_dates(), [TUESDAY])
		self.assertEqual(frappe.db.count(ad.LOG, {"employee": self.employee}), 1)

	def test_scheduled_run_never_before_start_date(self):
		mark_absent(self.employee, MONDAY)
		mark_absent(self.employee, FRIDAY)
		frappe.db.set_single_value("HR Settings", START_DATE, WEDNESDAY)
		self.assertEqual(ad.get_catch_up_window(f"{SUNDAY} 23:59:00", WEDNESDAY)[0], WEDNESDAY)
		ad.deduct_recent_absences(now=f"{SUNDAY} 23:59:00")
		self.assertEqual(self.deducted_dates(), [FRIDAY])
		self.assertFalse(frappe.db.exists(ad.LOG, {"employee": self.employee, "absence_date": MONDAY}))

	def test_scheduled_run_with_start_date_in_the_future_does_nothing(self):
		mark_absent(self.employee, TUESDAY)
		frappe.db.set_single_value("HR Settings", START_DATE, add_days(SUNDAY, 1))
		self.assertIsNone(ad.deduct_recent_absences(now=f"{SUNDAY} 23:59:00"))
		self.assertEqual(self.deducted_dates(), [])

	def test_scheduled_run_window_is_two_weeks_back(self):
		self.assertEqual(
			ad.get_catch_up_window(f"{add_days(MONDAY, 14)} 00:00:04"),
			(MONDAY, add_days(MONDAY, 13)),
		)
		self.assertEqual(
			ad.get_catch_up_window(f"{add_days(MONDAY, 14)} 22:59:59"), (MONDAY, add_days(MONDAY, 13))
		)
		self.assertEqual(
			ad.get_catch_up_window(f"{add_days(MONDAY, 14)} 23:00:00"), (MONDAY, add_days(MONDAY, 14))
		)

	def test_scheduled_run_does_not_reflag_a_flagged_day(self):
		no_hla = make_employee(self.company, GRADE, "No HLA", hla=False)
		mark_absent(no_hla, TUESDAY)
		ad.deduct_recent_absences(now=f"{SUNDAY} 23:59:00")
		self.assertEqual(frappe.db.get_value(ad.LOG, {"employee": no_hla}, "status"), ad.FLAGGED)
		self.assertEqual(len(self.sent), 1)

		summary = ad.deduct_recent_absences(now=f"{add_days(SUNDAY, 7)} 23:59:00")
		self.assertEqual(summary["flagged"], [])
		self.assertEqual(len(self.sent), 1)
		# An explicit run by HR still re-checks it.
		[row] = self.rows_for(self.run_week(), no_hla)
		self.assertEqual(row.action, ad.ACTION_FLAG)

	# --- outage guard -------------------------------------------------------------

	def test_outage_guard_flags_a_date_with_most_employees_absent(self):
		# 6 eligible (employee + 4 bystanders + other): 4 Absent on Tuesday > half.
		other = make_employee(self.company, GRADE, "Other")
		allocate(other, AL, 5)
		for employee in (self.employee, other, *self.bystanders[:2]):
			mark_absent(employee, TUESDAY)
		mark_absent(self.employee, WEDNESDAY)  # 1 of 6: a normal day

		result = self.run_week()
		self.assertEqual(result["outage_dates"], {str(TUESDAY): "4 of 6 Absent"})
		tue = [r for r in result["rows"] if r.absence_date == TUESDAY]
		self.assertEqual(len(tue), 4)
		for row in tue:
			self.assertEqual((row.action, row.status), (ad.ACTION_FLAG, ad.FLAGGED))
			self.assertIn(
				"Outage guard: 4 of the 6 in-scope employees working that day are Absent", row.reason
			)
		self.assertFalse(
			frappe.db.exists("Leave Application", {"from_date": TUESDAY, "custom_auto_deducted": 1})
		)
		[wed] = self.rows_for(result, self.employee, WEDNESDAY)
		self.assertEqual(wed.status, ad.DEDUCTED)

		[summary] = [m for m in self.sent if "need attention" in m["subject"]]
		self.assertIn("Possible clock-in device or sync failure", summary["message"])
		self.assertIn("4 of 6 eligible employees Absent", summary["message"])
		self.assertEqual([e["title"] for e in self.outage_errors()], [ad.outage_title(TUESDAY)])

		# A one-employee re-run cannot get round the guard. A date already in the Error Log
		# is not logged again.
		self.errors.clear()
		with patch.object(ad, "is_outage_logged", return_value=True):
			[row] = self.rows_for(self.run_week(employee=other), other, TUESDAY)
		self.assertEqual(row.action, ad.ACTION_FLAG)
		self.assertEqual(self.outage_errors(), [])

	def outage_errors(self):
		return [e for e in self.errors if e.get("title", "").startswith("Absence deduction outage guard")]

	def test_outage_guard_skips_a_date_with_most_attendance_missing(self):
		# 6 in scope: the employee Absent, one Present, four with nothing marked.
		other = make_employee(self.company, GRADE, "Other")
		mark_absent(self.employee, TUESDAY)
		for employee in self.bystanders:
			unmark(employee, TUESDAY)

		dry = self.run_week(dry_run=1)
		self.assertEqual(dry["outage_dates"], {str(TUESDAY): "4 of 6 with no attendance"})
		self.assertEqual(self.outage_errors(), [])  # a dry run logs nothing

		result = self.run_week()
		[row] = self.rows_for(result, self.employee, TUESDAY)
		self.assertEqual((row.action, row.status), (ad.ACTION_FLAG, ad.FLAGGED))
		self.assertIn(
			"Outage guard: 4 of the 6 in-scope employees working that day have no attendance marked",
			row.reason,
		)
		self.assertFalse(frappe.db.exists("Leave Application", {"employee": self.employee, "docstatus": 1}))
		[log] = self.outage_errors()
		self.assertEqual(log["title"], ad.outage_title(TUESDAY))
		self.assertIn("4 of the 6 in-scope employees working that day have no attendance", log["message"])
		self.assertEqual(ad.log_summary(result)["outage_dates"], {str(TUESDAY): "4 of 6 with no attendance"})
		# The missing days are still listed for HR.
		self.assertEqual(
			{r.employee for r in result["no_attendance"] if r.date == TUESDAY}, set(self.bystanders)
		)
		self.assertTrue(other)

	def test_outage_guard_does_not_count_employees_on_a_holiday(self):
		# Six more employees with nothing marked on the test holiday, which is on their list:
		# they are not working that day, so it is not an outage (it would be 6 of 11 otherwise).
		off = [make_employee(self.company, GRADE, f"Off {i}") for i in range(6)]
		for employee in (self.employee, *off):
			unmark(employee, HOLIDAY)
		result = self.run_week(dry_run=1)
		self.assertNotIn(str(HOLIDAY), result["outage_dates"])
		self.assertEqual([r for r in result["no_attendance"] if r.date == HOLIDAY], [])

	def test_outage_guard_exactly_half_still_deducts(self):
		# 6 eligible, 3 Absent: not more than half.
		other = make_employee(self.company, GRADE, "Other")
		for employee in (self.employee, *self.bystanders[:2]):
			mark_absent(employee, TUESDAY)
		result = self.run_week(dry_run=1)
		self.assertEqual(result["outage_dates"], {})
		[row] = self.rows_for(result, self.employee, TUESDAY)
		self.assertEqual(row.action, ad.ACTION_DEDUCT)
		self.assertTrue(other)

	def test_outage_guard_ignores_exempt_and_other_grades(self):
		# Exempt employees and other grades are not eligible, so they count neither way:
		# 5 eligible, 2 Absent.
		casuals = [make_employee(self.company, OTHER_GRADE, f"Casual {i}", hla=False) for i in range(3)]
		for employee in (self.employee, self.bystanders[0], *casuals):
			mark_absent(employee, TUESDAY)
		exempt = make_employee(self.company, GRADE, "Never clocks", hla=False)
		mark_absent(exempt, TUESDAY)
		configure({}, exempt=[exempt])
		result = self.run_week(dry_run=1)
		self.assertEqual(result["outage_dates"], {})
		self.assertEqual(self.rows_for(result, self.employee)[0].action, ad.ACTION_DEDUCT)

		# Without the exemption the same day is 3 of 6, still not more than half; one more
		# Absent colleague tips it over.
		configure({}, exempt=[])
		mark_absent(self.bystanders[1], TUESDAY)
		self.assertEqual(self.run_week(dry_run=1)["outage_dates"], {str(TUESDAY): "4 of 6 Absent"})

	# --- dry run, notifications, robustness ---------------------------------------

	def test_dry_run_writes_nothing(self):
		mark_absent(self.employee, TUESDAY)
		before = {dt: frappe.db.count(dt) for dt in ("Leave Application", ad.LOG, "Email Queue")}
		result = self.run_week(dry_run=1)
		[row] = self.rows_for(result, self.employee)
		self.assertEqual((row.action, row.balance_before, row.balance_after), (ad.ACTION_DEDUCT, 5, 4))
		self.assertIsNone(row.status)
		self.assertEqual(before, {dt: frappe.db.count(dt) for dt in before})
		self.assertEqual(self.sent, [])

	def test_whitelisted_dry_run_is_restricted(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				ad.run_absence_deduction(str(MONDAY), str(SUNDAY))
		finally:
			frappe.set_user("Administrator")

	def test_dry_run_callable_from_the_browser_by_hr_manager(self):
		"""What frappe.call from the desk console does: /api/method -> execute_cmd."""
		from frappe.handler import execute_cmd

		mark_absent(self.employee, TUESDAY)
		frappe.set_user(self.hr_manager)
		frappe.local.form_dict = frappe._dict(from_date=str(MONDAY), to_date=str(SUNDAY), dry_run="1")
		frappe.local.request = frappe._dict(method="POST")  # frappe.call posts
		try:
			result = execute_cmd(ad.__name__ + ".run_absence_deduction")
		finally:
			frappe.set_user("Administrator")
			frappe.local.form_dict = frappe._dict()
			del frappe.local.request
		self.assertEqual(result["dry_run"], 1)
		[row] = self.rows_for(result, self.employee)
		self.assertEqual(row.action, ad.ACTION_DEDUCT)
		self.assertFalse(frappe.db.exists(ad.LOG, {"employee": self.employee}))
		frappe.as_json(result)  # what the response serialises

	def test_no_email_on_file(self):
		frappe.db.set_value(
			"Employee",
			self.employee,
			{"prefered_email": None, "user_id": None, "company_email": None, "personal_email": None},
		)
		mark_absent(self.employee, TUESDAY)
		[row] = self.rows_for(self.run_week(), self.employee)
		self.assertEqual(row.status, ad.DEDUCTED)
		self.assertIn(
			"no email address", frappe.db.get_value(ad.LOG, {"employee": self.employee}, "notification")
		)
		self.assertEqual(self.sent, [])

	def test_leave_approver_is_copied(self):
		self.hr_manager_doc.add_roles("Leave Approver")
		frappe.db.set_value("Employee", self.employee, "leave_approver", self.hr_manager)
		mark_absent(self.employee, TUESDAY)
		[row] = self.rows_for(self.run_week(), self.employee)
		self.assertEqual(
			frappe.db.get_value("Leave Application", row.leave_application, "leave_approver"), self.hr_manager
		)
		[mail] = self.sent
		self.assertEqual(mail["cc"], [self.hr_manager])
		self.assertIn("<b>4.0</b>", mail["message"])
		self.assertIn(
			self.hr_manager, frappe.db.get_value(ad.LOG, {"employee": self.employee}, "notification")
		)

	def test_no_leave_approver_no_cc(self):
		mark_absent(self.employee, TUESDAY)
		self.run_week()
		[mail] = self.sent
		self.assertEqual(mail["cc"], [])

	def test_no_holiday_list_assignment_flags(self):
		mark_absent(self.employee, TUESDAY)
		frappe.db.delete("Holiday List Assignment", {"assigned_to": self.employee})
		if ad.get_holiday_list_for_employee(self.employee, raise_exception=False, as_on=TUESDAY):
			self.skipTest("The company itself has a Holiday List Assignment on this site")
		[row] = self.rows_for(self.run_week(), self.employee)
		self.assertEqual((row.action, row.status), (ad.ACTION_FLAG, ad.FLAGGED))
		self.assertIn("No Holiday List Assignment", row.reason)

	def test_one_bad_record_does_not_stop_the_run(self):
		other = make_employee(self.company, GRADE, "Other")
		allocate(other, AL, 3)
		mark_absent(self.employee, TUESDAY)
		mark_absent(other, TUESDAY)

		real = ad.create_deduction

		def flaky(absence, leave_type=ad.LEAVE_TYPE):
			if absence.employee == self.employee:
				raise frappe.ValidationError("boom")
			return real(absence, leave_type)

		with patch.object(ad, "create_deduction", side_effect=flaky):
			result = self.run_week()

		[bad] = self.rows_for(result, self.employee)
		[good] = self.rows_for(result, other)
		self.assertEqual((bad.status, good.status), (ad.ERROR, ad.DEDUCTED))
		self.assertIn("boom", frappe.db.get_value(ad.LOG, {"employee": self.employee}, "error"))
		self.assertFalse(
			frappe.db.exists("Leave Application", {"employee": self.employee, "custom_auto_deducted": 1})
		)

		# An Error day is retried on the next run.
		[retry] = self.rows_for(self.run_week(), self.employee)
		self.assertEqual(retry.status, ad.DEDUCTED)


# --- helpers ---------------------------------------------------------------------


def configure(values: dict, grades: list[str] | None = None, exempt: list[str] | None = None):
	for fieldname, value in values.items():
		frappe.db.set_single_value("HR Settings", fieldname, value)
	if exempt is not None:
		frappe.db.delete(
			"Absence Deduction Exempt Employee", {"parent": "HR Settings", "parentfield": EXEMPT}
		)
		for idx, employee in enumerate(exempt, 1):
			frappe.get_doc(
				{
					"doctype": "Absence Deduction Exempt Employee",
					"parent": "HR Settings",
					"parenttype": "HR Settings",
					"parentfield": EXEMPT,
					"idx": idx,
					"employee": employee,
				}
			).db_insert()
	if grades is not None:
		frappe.db.delete("Absence Deduction Grade", {"parent": "HR Settings", "parentfield": GRADES})
		for idx, grade in enumerate(grades, 1):
			frappe.get_doc(
				{
					"doctype": "Absence Deduction Grade",
					"parent": "HR Settings",
					"parenttype": "HR Settings",
					"parentfield": GRADES,
					"idx": idx,
					"employee_grade": grade,
				}
			).db_insert()


def make_hr_manager():
	email = "_test_ald_hr@example.com"
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "_Test ALD HR", "send_welcome_email": 0}
		).insert()
	user = frappe.get_doc("User", email)
	user.add_roles("HR Manager")
	return email


def make_masters(company):
	for grade in (GRADE, OTHER_GRADE):
		if not frappe.db.exists("Employee Grade", grade):
			frappe.get_doc({"doctype": "Employee Grade", "__newname": grade}).insert()

	for name, extra in ((AL, {}), (LWP, {"is_lwp": 1})):
		if not frappe.db.exists("Leave Type", name):
			frappe.get_doc({"doctype": "Leave Type", "leave_type_name": name, **extra}).insert()

	if not frappe.db.exists("Holiday List", HOLIDAY_LIST):
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": HOLIDAY_LIST,
				"from_date": add_days(START, -30),
				"to_date": add_days(today(), 30),
				"holidays": [{"holiday_date": HOLIDAY, "description": "Test holiday", "weekly_off": 0}],
			}
		).insert()


def make_employee(company, grade, first_name, hla=True, present=True):
	employee = (
		frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": f"_Test ALD {first_name}",
				"gender": frappe.db.get_value("Gender", {}, "name"),
				"date_of_birth": "1990-01-01",
				"date_of_joining": add_days(START, -365),
				"company": company,
				"status": "Active",
				"grade": grade,
				"personal_email": f"ald.{frappe.generate_hash(length=6)}@example.com",
				"prefered_contact_email": "Personal Email",
			}
		)
		.insert()
		.name
	)
	if present:
		for i in range(date_diff(PRESENT_TO, PRESENT_FROM) + 1):
			mark(employee, add_days(PRESENT_FROM, i), "Present")
	if not hla:
		return employee
	frappe.get_doc(
		{
			"doctype": "Holiday List Assignment",
			"applicable_for": "Employee",
			"assigned_to": employee,
			"holiday_list": HOLIDAY_LIST,
			"from_date": add_days(START, -30),
		}
	).submit()
	return employee


def allocate(employee, leave_type, days):
	frappe.get_doc(
		{
			"doctype": "Leave Allocation",
			"employee": employee,
			"leave_type": leave_type,
			"from_date": START,
			"to_date": add_days(today(), 30),
			"new_leaves_allocated": days,
		}
	).submit()


def mark_absent(employee, date, shift=None):
	unmark(employee, date)
	attendance = frappe.get_doc(
		{
			"doctype": "Attendance",
			"employee": employee,
			"attendance_date": date,
			"status": "Absent",
			"shift": shift,
		}
	)
	attendance.submit()
	return attendance.name


def assign_shift(employee, shift, start):
	raw_insert(
		"Shift Assignment",
		employee=employee,
		shift_type=shift,
		start_date=start,
		status="Active",
		docstatus=1,
		company=frappe.db.get_value("Employee", employee, "company"),
	)


def mark(employee, date, status, docstatus=1):
	"""Attendance as auto-attendance or HR leaves it, without the controller."""
	unmark(employee, date)
	return raw_insert(
		"Attendance", employee=employee, attendance_date=date, status=status, docstatus=docstatus
	)


def unmark(employee, date):
	"""No Attendance at all on the date (a cancelled one stays: it never counts)."""
	frappe.db.delete("Attendance", {"employee": employee, "attendance_date": date, "docstatus": ("<", 2)})


def raw_insert(doctype, **values):
	"""Insert without controllers, to set up a state (e.g. an approved Gate Pass)
	without walking its whole workflow."""
	doc = frappe.new_doc(doctype)
	doc.update(values)
	doc.name = f"_Test ALD {frappe.generate_hash(length=10)}"
	doc.db_insert()
	return doc.name
