# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Attendance labels: an approved Attendance Request's reason shown as a short label in the
Custom Monthly Attendance Sheet, with Attendance.status left as HRMS set it.

Self-contained like test_absent_deduction, whose masters and helpers it reuses: everything
is rolled back after each test. The site's Attendance Request workflow is bypassed, so a
request is approved by submitting it, as the workflow's last transition does.

Run: bench --site kentrout.local run-tests --module upande_hr.attendance.test_labels
"""

from unittest.mock import patch

import frappe
from frappe.model.meta import Meta
from frappe.tests import IntegrationTestCase

from upande_hr.attendance import labels
from upande_hr.attendance.test_absent_deduction import (
	GRADE,
	MONDAY,
	TUESDAY,
	WEDNESDAY,
	make_employee,
	make_masters,
	mark,
)
from upande_hr.upande_hr.report.custom_monthly_attendance_sheet import (
	custom_monthly_attendance_sheet as sheet,
)

LABEL = labels.LABEL_FIELD
MAP = {"External Assignment": "EXT", "On Duty": "DUTY", "Mutara": "MUTAR"}
DAYS = (MONDAY, TUESDAY, WEDNESDAY)  # HOLIDAY_LIST's holiday is the Thursday


class TestAttendanceLabels(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("labels_test")
		frappe.set_user("Administrator")
		self.company = frappe.db.get_value("Company", {}, "name", order_by="creation")
		make_masters(self.company)
		set_map(MAP)

		no_workflow = patch.object(Meta, "get_workflow", return_value=None)
		no_workflow.start()
		self.addCleanup(no_workflow.stop)
		# Error Log is a MyISAM table: a real insert survives the rollback in tearDown.
		logger = patch("frappe.log_error")
		logger.start()
		self.addCleanup(logger.stop)

		# Fresh: no Attendance yet, so HRMS creates it. Present: already marked Present on
		# Monday and Tuesday, as auto-attendance leaves days the employee clocked in, and
		# Absent on Wednesday. HRMS refuses a request whose every day is already Present
		# ("Attendance status unchanged"), so an already-Present day only ever comes up
		# alongside one the request changes.
		self.fresh = make_employee(self.company, GRADE, "Labels Fresh", present=False)
		self.present = make_employee(self.company, GRADE, "Labels Present")
		mark(self.present, WEDNESDAY, "Absent")

	def tearDown(self):
		frappe.db.rollback(save_point="labels_test")

	# --- approval ------------------------------------------------------------------

	def test_mapped_reason_labels_new_attendance_and_keeps_present(self):
		request = approve(self.fresh, "External Assignment")
		rows = attendance(self.fresh)
		self.assertEqual(len(rows), 3)
		for row in rows:
			self.assertEqual(
				(row.status, row.get(LABEL), row.attendance_request), ("Present", "EXT", request)
			)

	def test_employee_already_present_also_gets_the_label(self):
		request = approve(self.present, "Working From Mutara")
		rows = attendance(self.present)
		self.assertEqual([(r.status, r.get(LABEL)) for r in rows], [("Present", "MUTAR")] * 3)
		# HRMS left Monday and Tuesday alone (no status change), so they never link back.
		self.assertEqual([r.attendance_request for r in rows], [None, None, request])

	def test_unmapped_reason_leaves_the_day_present_without_label(self):
		approve(self.fresh, "Working From KenTrout Farm")
		rows = attendance(self.fresh)
		self.assertEqual([(r.status, r.get(LABEL)) for r in rows], [("Present", None)] * 3)
		self.assertEqual(daily(self.fresh), ["P", "P", "P"])

	def test_keyword_match_is_case_insensitive_and_first_row_wins(self):
		set_map({"mutara": "MUTAR", "Working From": "WF"})
		approve(self.fresh, "Working From Mutara")
		self.assertEqual({r.get(LABEL) for r in attendance(self.fresh)}, {"MUTAR"})

	def test_days_outside_the_request_are_not_labelled(self):
		approve(self.present, "On Duty", WEDNESDAY, WEDNESDAY)
		self.assertEqual([r.get(LABEL) for r in attendance(self.present)], [None, None, "DUTY"])

	# --- cancel --------------------------------------------------------------------

	def test_cancel_clears_the_label(self):
		fresh = approve(self.fresh, "External Assignment")
		present = approve(self.present, "External Assignment")
		cancel(fresh)
		cancel(present)
		# HRMS cancels the records it created or changed; the ones it found Present stay.
		self.assertEqual(
			{(r.docstatus, r.get(LABEL)) for r in attendance(self.fresh, docstatus=None)}, {(2, None)}
		)
		self.assertEqual(
			[(r.status, r.get(LABEL)) for r in attendance(self.present)], [("Present", None)] * 2
		)

	def test_cancel_after_the_map_changed_still_clears_the_label(self):
		request = approve(self.present, "External Assignment")
		self.assertEqual({r.get(LABEL) for r in attendance(self.present)}, {"EXT"})
		set_map({"External Assignment": "XA"})
		cancel(request)
		self.assertEqual({r.get(LABEL) for r in attendance(self.present)}, {None})

		request = approve(self.present, "On Duty")
		set_map({})  # the keyword taken out altogether
		cancel(request)
		self.assertEqual({r.get(LABEL) for r in attendance(self.present)}, {None})

	def test_cancel_leaves_other_employees_and_days_alone(self):
		approve(self.fresh, "On Duty")
		request = approve(self.present, "On Duty", TUESDAY, WEDNESDAY)
		frappe.db.set_value(
			"Attendance", attendance(self.present)[0].name, LABEL, "OTHER", update_modified=False
		)
		cancel(request)
		self.assertEqual([r.get(LABEL) for r in attendance(self.present)], ["OTHER", None])
		self.assertEqual({r.get(LABEL) for r in attendance(self.fresh)}, {"DUTY"})

	# --- report --------------------------------------------------------------------

	def test_report_shows_label_daily_and_counts_present_in_summary(self):
		approve(self.fresh, "External Assignment", MONDAY, TUESDAY)
		approve(self.fresh, "Working From KenTrout Farm", WEDNESDAY, WEDNESDAY)  # unmapped
		self.assertEqual(daily(self.fresh), ["EXT", "EXT", "P"])
		self.assertEqual(daily(self.fresh, stock=True), ["P", "P", "P"])

		summary = run_sheet(self.fresh, summarized_view=1)[1][0]
		stock = run_sheet(self.fresh, summarized_view=1, stock=True)[1][0]
		self.assertEqual(summary, stock)
		self.assertEqual(summary["total_present"], 3)

	def test_report_legend_lists_the_labels_used(self):
		approve(self.fresh, "External Assignment", MONDAY, MONDAY)
		message = run_sheet(self.fresh)[2]
		self.assertIn("External Assignment - EXT", message)
		self.assertNotIn("DUTY", message)

	def test_work_from_home_day_still_shows_wfh(self):
		# Not in the map on purpose: HRMS marks the day Work From Home, the sheet shows WFH.
		approve(self.fresh, "Work From Home")
		self.assertEqual(
			[(r.status, r.get(LABEL)) for r in attendance(self.fresh)], [("Work From Home", None)] * 3
		)
		self.assertEqual(daily(self.fresh), ["WFH", "WFH", "WFH"])
		# Even a WFH day carrying a label keeps WFH: only P is replaced.
		frappe.db.set_value("Attendance", attendance(self.fresh)[0].name, LABEL, "EXT")
		self.assertEqual(daily(self.fresh), ["WFH", "WFH", "WFH"])

	# --- backfill ------------------------------------------------------------------

	def test_backfill_dry_run_then_run_then_nothing_left(self):
		set_map({})
		approve(self.fresh, "External Assignment")
		approve(self.present, "Working From Mutara", TUESDAY, WEDNESDAY)
		approve(self.present, "Work From Home", MONDAY, MONDAY)
		set_map(MAP)
		self.assertEqual(labelled(self.fresh, self.present), {})

		dry = labels.backfill_attendance_labels(MONDAY)
		self.assertTrue(dry["dry_run"])
		self.assertEqual(
			[(r["employee"], r["attendance_date"], r["reason"], r["label"]) for r in dry["rows"]],
			[
				(self.fresh, str(MONDAY), "External Assignment", "EXT"),
				(self.fresh, str(TUESDAY), "External Assignment", "EXT"),
				(self.present, str(TUESDAY), "Working From Mutara", "MUTAR"),
				(self.fresh, str(WEDNESDAY), "External Assignment", "EXT"),
				(self.present, str(WEDNESDAY), "Working From Mutara", "MUTAR"),
			],
		)
		self.assertIn("Work From Home", dry["unmatched_reasons"])
		self.assertEqual(labelled(self.fresh, self.present), {})  # a dry run writes nothing

		run = labels.backfill_attendance_labels(MONDAY, dry_run=0)
		self.assertFalse(run["dry_run"])
		self.assertEqual(run["rows"], dry["rows"])
		self.assertEqual(
			labelled(self.fresh, self.present),
			{
				(self.fresh, MONDAY): "EXT",
				(self.fresh, TUESDAY): "EXT",
				(self.fresh, WEDNESDAY): "EXT",
				(self.present, TUESDAY): "MUTAR",
				(self.present, WEDNESDAY): "MUTAR",
			},
		)
		self.assertEqual(daily(self.present), ["WFH", "MUTAR", "MUTAR"])

		again = labels.backfill_attendance_labels(MONDAY, dry_run=0)
		self.assertEqual(again["rows"], [])

	def test_backfill_skips_days_before_from_date_and_labelled_days(self):
		set_map({})
		approve(self.fresh, "External Assignment")
		set_map(MAP)
		monday = attendance(self.fresh)[0].name
		frappe.db.set_value("Attendance", attendance(self.fresh)[2].name, LABEL, "KEEP")

		result = labels.backfill_attendance_labels(TUESDAY, dry_run=0)
		self.assertEqual([r["attendance_date"] for r in result["rows"]], [str(TUESDAY)])
		self.assertIsNone(frappe.db.get_value("Attendance", monday, LABEL))
		self.assertEqual([r.get(LABEL) for r in attendance(self.fresh)], [None, "EXT", "KEEP"])

	def test_backfill_ignores_requests_ending_before_from_date_and_cancelled_ones(self):
		set_map({})
		approve(self.fresh, "External Assignment", MONDAY, MONDAY)
		cancel(approve(self.present, "On Duty", TUESDAY, WEDNESDAY))
		set_map(MAP)
		self.assertEqual(labels.backfill_attendance_labels(TUESDAY)["rows"], [])

	def test_backfill_is_for_hr_and_system_managers_only(self):
		user = "_test_labels_user@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(
				{"doctype": "User", "email": user, "first_name": "_Test Labels", "send_welcome_email": 0}
			).insert()
		frappe.set_user(user)
		with self.assertRaises(frappe.PermissionError):
			labels.backfill_attendance_labels(MONDAY)

	def test_backfill_callable_like_system_console(self):
		set_map({})
		approve(self.fresh, "On Duty", MONDAY, MONDAY)
		set_map(MAP)
		# System Console's frappe.call goes through the whitelisted-method path with string
		# args, inside the console's own POST request.
		from frappe.utils.safe_exec import call_whitelisted_function

		frappe.local.request = frappe._dict(method="POST")
		self.addCleanup(delattr, frappe.local, "request")
		result = call_whitelisted_function(
			"upande_hr.attendance.labels.backfill_attendance_labels", from_date=str(MONDAY), dry_run="0"
		)
		self.assertEqual([r["label"] for r in result["rows"]], ["DUTY"])
		self.assertEqual(labelled(self.fresh, self.present), {(self.fresh, MONDAY): "DUTY"})


# --- helpers ---------------------------------------------------------------------


def set_map(mapping: dict):
	frappe.db.delete("Attendance Label Map", {"parent": "HR Settings", "parenttype": "HR Settings"})
	for idx, (keyword, label) in enumerate(mapping.items(), 1):
		frappe.get_doc(
			{
				"doctype": "Attendance Label Map",
				"parent": "HR Settings",
				"parenttype": "HR Settings",
				"parentfield": "custom_attendance_label_map",
				"idx": idx,
				"reason_keyword": keyword,
				"attendance_label": label,
			}
		).db_insert()


def approve(employee, reason, from_date=MONDAY, to_date=WEDNESDAY):
	request = frappe.get_doc(
		{
			"doctype": "Attendance Request",
			"employee": employee,
			"company": frappe.db.get_value("Employee", employee, "company"),
			"from_date": from_date,
			"to_date": to_date,
			"reason": reason,
		}
	)
	request.insert()
	request.submit()
	return request.name


def cancel(request):
	frappe.get_doc("Attendance Request", request).cancel()


def attendance(employee, docstatus=1):
	filters = {"employee": employee, "attendance_date": ["between", [DAYS[0], DAYS[-1]]]}
	if docstatus is not None:
		filters["docstatus"] = docstatus
	return frappe.get_all(
		"Attendance",
		filters=filters,
		fields=["name", "status", "docstatus", "attendance_request", "attendance_date", LABEL],
		order_by="attendance_date, docstatus desc",
	)


def labelled(*employees):
	"""(employee, date) -> label for every labelled Attendance of the test week."""
	return {
		(r.employee, r.attendance_date): r.get(LABEL)
		for r in frappe.get_all(
			"Attendance",
			filters={
				"employee": ["in", employees],
				"attendance_date": ["between", [DAYS[0], DAYS[-1]]],
				LABEL: ["is", "set"],
			},
			fields=["employee", "attendance_date", LABEL],
		)
	}


def run_sheet(employee, stock=False, **extra):
	filters = frappe._dict(
		filter_based_on="Date Range",
		start_date=DAYS[0],
		end_date=DAYS[-1],
		company=frappe.db.get_value("Employee", employee, "company"),
		employee=employee,
		**extra,
	)
	if stock:
		return sheet.hrms_sheet.execute(filters)
	return sheet.execute(filters)


def daily(employee, stock=False):
	_columns, data, *_ = run_sheet(employee, stock=stock)
	rows = [row for row in data if row.get("employee") == employee]
	return [rows[0].get(day.strftime("%d-%m-%Y")) for day in DAYS]
