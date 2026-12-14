# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Monthly preview of the cut-off day's Absent deduction.

Reuses test_absent_deduction's self-contained setup (grade, holiday list, employees,
allocations), all rolled back after each test.

Run: bench --site kentrout.local run-tests --module upande_hr.attendance.test_deduction_preview
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_months, getdate

from upande_hr.attendance import absent_deduction as ad
from upande_hr.attendance import deduction_preview as dp
from upande_hr.attendance import test_absent_deduction as base
from upande_hr.attendance.absence_settings import (
	ENABLED,
	LEAVE_WITHOUT_PAY,
	ON_INSUFFICIENT,
	PREVIEW_DAY,
	START_DATE,
	get_settings,
)
from upande_hr.attendance.test_absent_deduction import (
	AL,
	CUT,
	FRIDAY,
	GRADE,
	LWP,
	MONDAY,
	SATURDAY,
	SUNDAY,
	THURSDAY,
	TUESDAY,
	WEDNESDAY,
	allocate,
	make_employee,
	mark_absent,
	raw_insert,
	unmark,
)

# The preview is made on FRIDAY (covering up to Thursday) inside the period that closes on
# CUT, the cut-off day the base tests configure.
PERIOD_START, PERIOD_END = add_months(CUT, -1), add_days(CUT, -1)


class TestDeductionPreview(IntegrationTestCase):
	# The class itself is not imported, or the runner would run its tests here too.
	setUp = base.TestAbsentDeduction.setUp
	tearDown = base.TestAbsentDeduction.tearDown

	def preview(self, as_of=FRIDAY, dry_run=False):
		return dp.create_preview(as_of, dry_run=dry_run)

	def window(self, as_of=FRIDAY):
		return dp.get_preview_window(as_of, get_settings())

	def preview_rows(self, result, employee=None):
		return [r for r in result["rows"] if employee is None or r["employee"] == employee]

	def count(self):
		return frappe.db.count(dp.PREVIEW)

	# --- window -------------------------------------------------------------------

	def test_window_is_the_runs_window_up_to_yesterday(self):
		self.assertEqual(self.window(), (PERIOD_START, PERIOD_END, add_days(PERIOD_START, -7), THURSDAY))
		# Never before Deduct From.
		frappe.db.set_single_value("HR Settings", START_DATE, TUESDAY)
		self.assertEqual(self.window(), (PERIOD_START, PERIOD_END, TUESDAY, THURSDAY))
		# Deduct From after yesterday: nothing to preview yet.
		frappe.db.set_single_value("HR Settings", START_DATE, FRIDAY)
		_start, _end, from_date, to_date = self.window()
		self.assertGreater(from_date, to_date)

	def test_today_onwards_and_days_before_the_window_not_listed(self):
		for day in (TUESDAY, FRIDAY, SATURDAY, SUNDAY):
			mark_absent(self.employee, day)
		# Before the run's window (Catch-up Days before the period): the run won't deduct it.
		mark_absent(self.employee, add_days(PERIOD_START, -8))
		result = self.preview()
		self.assertEqual([r["absence_date"] for r in result["rows"]], [str(TUESDAY)])
		self.assertEqual(
			(result["period_start"], result["period_end"], result["deduction_run_date"]),
			(str(PERIOD_START), str(PERIOD_END), str(CUT)),
		)

	# --- matches the dry run ------------------------------------------------------

	def test_rows_match_the_dry_runs_deduct_rows(self):
		other = make_employee(self.company, GRADE, "Other")
		allocate(other, AL, 2)
		for employee, day in ((self.employee, MONDAY), (self.employee, TUESDAY), (other, WEDNESDAY)):
			mark_absent(employee, day)
		mark_absent(other, TUESDAY)
		raw_insert(  # excused while it waits for approval
			"Attendance Request",
			employee=other,
			company=self.company,
			from_date=TUESDAY,
			to_date=TUESDAY,
			reason="On Duty",
			docstatus=0,  # pending
		)

		_start, _end, from_date, to_date = self.window()
		dry = ad._run(from_date, to_date, dry_run=True, skip_flagged=True)
		expected = [
			(r.employee, str(r.absence_date), r.leave_type, r.balance_after, r.reason)
			for r in dry["rows"]
			if r.action in (ad.ACTION_DEDUCT, ad.ACTION_LWP)
		]
		result = self.preview()
		self.assertEqual(
			[
				(r["employee"], r["absence_date"], r["leave_type"], r["balance_after"], r["reason"])
				for r in result["rows"]
			],
			expected,
		)
		self.assertEqual(len(expected), 3)

		doc = frappe.get_doc(dp.PREVIEW, result["name"])
		self.assertEqual((doc.preview_date, doc.deduction_run_date), (getdate(FRIDAY), CUT))
		self.assertEqual((doc.period_start, doc.period_end), (PERIOD_START, PERIOD_END))
		self.assertEqual((doc.total_employees, doc.total_days), (2, 3))
		self.assertEqual([r.weekday for r in doc.rows], ["Monday", "Tuesday", "Wednesday"])

	def test_preview_matches_what_the_cutoff_run_then_deducts(self):
		frappe.db.set_value("Leave Type", AL, "allow_negative", 1)
		frappe.db.set_single_value("HR Settings", ON_INSUFFICIENT, LEAVE_WITHOUT_PAY)
		poor = make_employee(self.company, GRADE, "Poor")
		allocate(poor, AL, 1.5)
		for day in (MONDAY, TUESDAY, WEDNESDAY):
			mark_absent(poor, day)
		for day in (MONDAY, TUESDAY):
			mark_absent(self.employee, day)

		preview = [
			(r["employee"], r["absence_date"], r["leave_type"], r["balance_after"])
			for r in self.preview()["rows"]
		]
		ad.deduct_closed_period(CUT)
		booked = [
			(r.employee, str(r.absence_date), r.leave_type, r.balance_after)
			for r in frappe.get_all(
				ad.LOG,
				filters={"status": ad.DEDUCTED, "employee": ("in", [poor, self.employee])},
				fields=["employee", "absence_date", "leave_type", "balance_after"],
				order_by="employee, absence_date",
			)
		]
		self.assertEqual(sorted(preview), sorted(booked))

	# --- exclusions ---------------------------------------------------------------

	def test_excused_deducted_flagged_and_outage_days_excluded(self):
		deducted = make_employee(self.company, GRADE, "Deducted")
		allocate(deducted, AL, 5)

		# Excused: a pending Attendance Request covers Monday.
		mark_absent(self.employee, MONDAY)
		raw_insert(
			"Attendance Request",
			employee=self.employee,
			company=self.company,
			from_date=MONDAY,
			to_date=MONDAY,
			reason="On Duty",
			docstatus=0,  # pending
		)
		# Already deducted by an earlier run, and somehow Absent again afterwards.
		mark_absent(deducted, MONDAY)
		ad._run(MONDAY, MONDAY, dry_run=False)
		self.assertEqual(frappe.db.get_value(ad.LOG, {"employee": deducted}, "status"), ad.DEDUCTED)
		frappe.db.set_value(
			"Attendance", {"employee": deducted, "attendance_date": MONDAY}, "status", "Absent"
		)
		# Flagged by an earlier run (no Holiday List Assignment).
		no_hla = make_employee(self.company, GRADE, "No HLA", hla=False)
		mark_absent(no_hla, TUESDAY)
		ad._run(TUESDAY, TUESDAY, dry_run=False)
		self.assertEqual(frappe.db.get_value(ad.LOG, {"employee": no_hla}, "status"), ad.FLAGGED)
		# Outage: 4 of 7 eligible Absent on Wednesday.
		for employee in (self.employee, *self.bystanders[:3]):
			mark_absent(employee, WEDNESDAY)
		# The one day that is due.
		mark_absent(self.employee, TUESDAY)

		result = self.preview()
		self.assertEqual(
			[(r["employee"], r["absence_date"]) for r in result["rows"]], [(self.employee, str(TUESDAY))]
		)
		# Each exclusion is the one intended, not a side effect.
		dry = ad._run(MONDAY, THURSDAY, dry_run=True)
		self.assertEqual(dry["outage_dates"], {str(WEDNESDAY): "4 of 7 Absent"})
		actions = {(r.employee, r.absence_date): r.action for r in dry["rows"]}
		self.assertEqual(actions[(self.employee, MONDAY)], ad.ACTION_EXCUSED)
		self.assertEqual(actions[(deducted, MONDAY)], ad.ACTION_DONE)
		self.assertEqual(actions[(no_hla, TUESDAY)], ad.ACTION_FLAG)

	# --- no attendance marked -----------------------------------------------------

	def test_no_attendance_days_listed_after_and_not_counted(self):
		mark_absent(self.employee, TUESDAY)
		unmark(self.employee, WEDNESDAY)
		unmark(self.bystanders[0], MONDAY)

		dry = self.preview(dry_run=True)
		self.assertEqual(
			[(r["employee"], r["absence_date"]) for r in dry["rows"]], [(self.employee, str(TUESDAY))]
		)
		self.assertEqual(
			sorted((r["employee"], r["absence_date"], r["reason"]) for r in dry["no_attendance"]),
			sorted(
				[
					(self.employee, str(WEDNESDAY), ad.NO_ATTENDANCE),
					(self.bystanders[0], str(MONDAY), ad.NO_ATTENDANCE),
				]
			),
		)
		self.assertEqual((dry["total_days"], dry["total_employees"]), (1, 1))

		doc = frappe.get_doc(dp.PREVIEW, self.preview()["name"])
		self.assertEqual((doc.total_days, doc.total_employees), (1, 1))
		self.assertEqual(len(doc.rows), 3)
		self.assertEqual([bool(r.leave_type) for r in doc.rows], [True, False, False])  # deductions first

	def test_only_no_attendance_days_still_make_a_preview(self):
		unmark(self.employee, WEDNESDAY)
		result = self.preview()
		self.assertTrue(result["created"])
		self.assertEqual((result["rows"], result["total_days"]), ([], 0))
		self.assertEqual([r["absence_date"] for r in result["no_attendance"]], [str(WEDNESDAY)])

	def test_preview_and_run_agree_on_the_same_window(self):
		other = make_employee(self.company, GRADE, "Other")
		allocate(other, AL, 2)
		for employee, day in ((self.employee, MONDAY), (other, TUESDAY), (other, WEDNESDAY)):
			mark_absent(employee, day)
		unmark(self.employee, THURSDAY)  # the test holiday: not listed
		unmark(self.bystanders[0], THURSDAY)  # no holiday list: a working day, listed
		_start, _end, from_date, to_date = self.window()

		preview = self.preview(dry_run=True)
		weekly = ad._run(from_date, to_date, dry_run=False, skip_flagged=True)
		self.assertEqual(
			[(r["employee"], r["absence_date"], r["leave_type"]) for r in preview["rows"]],
			[
				(r.employee, str(r.absence_date), r.leave_type)
				for r in weekly["rows"]
				if r.status == ad.DEDUCTED
			],
		)
		self.assertEqual(
			[(r["employee"], r["absence_date"]) for r in preview["no_attendance"]],
			[(r.employee, str(r.date)) for r in weekly["no_attendance"]],
		)
		self.assertEqual(len(preview["rows"]), 3)
		self.assertEqual(
			[(r["employee"], r["absence_date"]) for r in preview["no_attendance"]],
			[(self.bystanders[0], str(THURSDAY))],
		)

	# --- balance and leave type ---------------------------------------------------

	def test_balance_after_is_cumulative(self):
		for day in (MONDAY, TUESDAY, WEDNESDAY):
			mark_absent(self.employee, day)
		rows = self.preview_rows(self.preview(), self.employee)
		self.assertEqual([r["balance_after"] for r in rows], [4, 3, 2])

	def test_leave_type_is_what_the_run_would_book(self):
		frappe.db.set_value("Leave Type", AL, "allow_negative", 1)
		frappe.db.set_single_value("HR Settings", ON_INSUFFICIENT, LEAVE_WITHOUT_PAY)
		poor = make_employee(self.company, GRADE, "Poor")
		allocate(poor, AL, 1.5)
		for day in (MONDAY, TUESDAY, WEDNESDAY):
			mark_absent(poor, day)
		rows = self.preview_rows(self.preview(), poor)
		self.assertEqual(
			[(r["leave_type"], r["balance_after"]) for r in rows], [(AL, 0.5), (LWP, 0.5), (LWP, 0.5)]
		)

	# --- one per day ----------------------------------------------------------------

	def test_one_document_per_day_and_no_duplicate_on_rerun(self):
		mark_absent(self.employee, TUESDAY)
		before = self.count()
		first = self.preview()
		self.assertTrue(first["created"])
		self.assertEqual(self.count(), before + 1)

		mark_absent(self.employee, WEDNESDAY)  # even if more would be due by now
		second = self.preview()
		self.assertFalse(second["created"])
		self.assertEqual(second["name"], first["name"])
		self.assertEqual(self.count(), before + 1)
		self.assertEqual(len(frappe.get_doc(dp.PREVIEW, first["name"]).rows), 1)

		# Another day gets its own.
		mark_absent(self.employee, add_days(TUESDAY, 7))
		self.assertTrue(self.preview(add_days(FRIDAY, 7))["created"])
		self.assertEqual(self.count(), before + 2)

	def test_nothing_due_creates_nothing(self):
		mark_absent(self.employee, THURSDAY)  # the test holiday: excused
		before = self.count()
		result = self.preview()
		self.assertEqual((result["name"], result["created"], result["rows"]), (None, False, []))
		self.assertEqual(self.count(), before)

	def test_preview_is_never_edited(self):
		mark_absent(self.employee, TUESDAY)
		doc = frappe.get_doc(dp.PREVIEW, self.preview()["name"])
		doc.rows[0].balance_after = 99
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)

	def test_hr_manager_reads_but_cannot_create_or_write(self):
		mark_absent(self.employee, TUESDAY)
		name = self.preview()["name"]
		frappe.set_user(self.hr_manager)
		try:
			self.assertTrue(frappe.has_permission(dp.PREVIEW, "read", name))
			self.assertFalse(frappe.has_permission(dp.PREVIEW, "write", name))
			self.assertFalse(frappe.has_permission(dp.PREVIEW, "create"))
			self.assertFalse(frappe.has_permission(dp.PREVIEW, "delete", name))
		finally:
			frappe.set_user("Administrator")

	# --- gating and the whitelisted method ----------------------------------------

	def test_checkbox_off_is_a_noop(self):
		frappe.db.set_single_value("HR Settings", "custom_absence_deduction_cutoff_day", 25)
		frappe.db.set_single_value("HR Settings", PREVIEW_DAY, 20)
		frappe.db.set_default(ad.LAST_RUN_KEY, "2027-01-24")  # the run is not due
		frappe.db.set_single_value("HR Settings", ENABLED, 0)
		with patch.object(dp, "create_preview") as create:
			ad.run_daily("2027-02-20")
		create.assert_not_called()

		frappe.db.set_single_value("HR Settings", ENABLED, 1)
		with patch.object(dp, "create_preview") as create:
			ad.run_daily("2027-02-20")
		create.assert_called_once()

	def test_daily_job_creates_the_preview_document(self):
		if FRIDAY.day > 28:
			self.skipTest("FRIDAY is past the 28th, which can't be a Preview Day")
		frappe.db.set_single_value("HR Settings", PREVIEW_DAY, FRIDAY.day)
		frappe.db.set_default(ad.LAST_RUN_KEY, str(PERIOD_END))
		mark_absent(self.employee, TUESDAY)
		ad.run_daily(FRIDAY)
		doc = frappe.get_doc(dp.PREVIEW, dp.make_name(FRIDAY))
		self.assertEqual([(r.employee, r.absence_date) for r in doc.rows], [(self.employee, TUESDAY)])
		self.assertEqual(getdate(frappe.db.get_default(ad.LAST_PREVIEW_KEY)), PERIOD_END)
		# The app sends nothing itself (the site's own UI Notification on the preview may).
		self.assertFalse([m for m in self.sent if m.get("reference_doctype") == "Employee"])

	def test_whitelisted_dry_run_writes_nothing(self):
		mark_absent(self.employee, TUESDAY)
		before = {dt: frappe.db.count(dt) for dt in (dp.PREVIEW, ad.LOG, "Leave Application", "Email Queue")}
		frappe.set_user(self.hr_manager)
		try:
			result = dp.create_deduction_preview(as_of=str(FRIDAY))  # dry_run=1 by default
		finally:
			frappe.set_user("Administrator")
		self.assertEqual((result["dry_run"], result["name"], result["total_days"]), (1, None, 1))
		self.assertEqual(result["rows"][0]["absence_date"], str(TUESDAY))
		self.assertEqual(before, {dt: frappe.db.count(dt) for dt in before})
		self.assertEqual(self.sent, [])
		frappe.as_json(result)

		created = dp.create_deduction_preview(dry_run=0, as_of=str(FRIDAY))
		self.assertTrue(created["created"])
		self.assertEqual(self.count(), before[dp.PREVIEW] + 1)

	def test_whitelisted_method_is_restricted(self):
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				dp.create_deduction_preview()
		finally:
			frappe.set_user("Administrator")
