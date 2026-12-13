# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Weekly HR Report: establishment on a date, attendance rate, turnover, Fetch keeping the
manual sections, and the cross-app guards.

Self-contained: its own designation, holiday list and employees in a fixed past week, all
rolled back. The report's employee scope is patched to the employees made here, so the
site's real staff never enter the figures.

Run: bench --site kentrout.local run-tests --module upande_hr.weekly_hr_report.test_weekly_hr_report
"""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from upande_hr.weekly_hr_report import copy_open_actions, fetch_figures, figures

MONDAY = getdate("2025-03-03")  # ISO week 10 of 2025
SUNDAY = add_days(MONDAY, 6)
CASUAL_DESIGNATION = "_Test WHR Task Worker"
MGMT_DESIGNATION = "_Test WHR Manager"
HOLIDAY_LIST = "_Test WHR Sundays Off"


class TestWeeklyHRReport(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("whr_test")
		frappe.set_user("Administrator")
		self.company = frappe.db.get_value("Company", {}, "name", order_by="creation")
		self.names, self.exempt = [], set()
		for designation in (CASUAL_DESIGNATION, MGMT_DESIGNATION):
			if not frappe.db.exists("Designation", designation):
				frappe.get_doc({"doctype": "Designation", "designation_name": designation}).insert()
		if not frappe.db.exists("Holiday List", HOLIDAY_LIST):
			frappe.get_doc(
				{
					"doctype": "Holiday List",
					"holiday_list_name": HOLIDAY_LIST,
					"from_date": "2025-01-01",
					"to_date": "2025-12-31",
					"holidays": [{"holiday_date": SUNDAY, "description": "Sunday", "weekly_off": 1}],
				}
			).insert()

		settings = frappe.get_single(figures.SETTINGS)
		settings.set(
			"category_map",
			[
				{"match_field": "Designation", "match_value": CASUAL_DESIGNATION, "category": "Casual"},
				{"match_field": "Designation", "match_value": MGMT_DESIGNATION, "category": "Management"},
			],
		)
		settings.set("excluded_employees", [])
		settings.cumulative_exits_from = "2025-01-01"
		settings.bed_making_task = None
		settings.daily_bed_target = 10
		settings.bed_length_m = 40
		settings.default_daily_wage = 400
		settings.default_ot_rate = 75
		settings.flags.ignore_permissions = True
		settings.save()

		for target, replacement in (
			("employee_filters", lambda company: {"name": ("in", self.names or ["-"])}),
			("get_exempt_employees", lambda: list(self.exempt)),
		):
			patcher = patch.object(figures, target, side_effect=replacement)
			patcher.start()
			self.addCleanup(patcher.stop)

	def tearDown(self):
		frappe.db.rollback(save_point="whr_test")
		frappe.set_user("Administrator")

	# --- helpers ------------------------------------------------------------------

	def employee(self, label, designation=CASUAL_DESIGNATION, gender="Male", joined="2024-01-01", **values):
		doc = frappe.new_doc("Employee")
		doc.update(
			{
				"first_name": f"_Test WHR {label}",
				"employee_name": f"_Test WHR {label}",
				"gender": gender,
				"date_of_birth": "1990-01-01",
				"date_of_joining": joined,
				"company": self.company,
				"status": "Active",
				"designation": designation,
				**values,
			}
		)
		doc.name = f"_T-WHR-{frappe.generate_hash(length=8)}"
		doc.db_insert()
		self.names.append(doc.name)
		hla = frappe.new_doc("Holiday List Assignment")
		hla.update(
			{
				"applicable_for": "Employee",
				"assigned_to": doc.name,
				"holiday_list": HOLIDAY_LIST,
				"from_date": "2024-01-01",
				"docstatus": 1,
			}
		)
		hla.name = f"_T-WHR-HLA-{frappe.generate_hash(length=8)}"
		hla.db_insert()
		return doc.name

	def mark(self, employee, date, status):
		doc = frappe.new_doc("Attendance")
		doc.update(
			{
				"employee": employee,
				"attendance_date": date,
				"status": status,
				"docstatus": 1,
				"company": self.company,
			}
		)
		doc.name = f"_T-WHR-ATT-{frappe.generate_hash(length=10)}"
		doc.db_insert()

	def set_inactive_on(self, employee, date):
		version = frappe.new_doc("Version")
		version.update(
			{
				"ref_doctype": "Employee",
				"docname": employee,
				"data": json.dumps({"changed": [["status", "Active", "Inactive"]]}),
				"creation": f"{date} 10:00:00",
			}
		)
		version.name = f"_T-WHR-V-{frappe.generate_hash(length=8)}"
		version.db_insert()

	def report(self, **values):
		return frappe.get_doc(
			{"doctype": figures.REPORT, "company": self.company, "week_start": MONDAY, **values}
		).insert()

	def fetched(self, **values):
		doc = self.report(**values)
		fetch_figures(doc.name)
		return frappe.get_doc(figures.REPORT, doc.name)

	# --- header -------------------------------------------------------------------

	def test_week_fields_naming_and_monday_rule(self):
		doc = self.report()
		self.assertEqual((doc.iso_week, doc.week_year, getdate(doc.week_end)), ("10", "2025", SUNDAY))
		self.assertEqual(doc.name, "WHR-2025-W10")
		self.assertEqual([r.item for r in doc.hs_items], list(figures.HS_ITEMS))
		self.assertEqual([r.area for r in doc.rag], list(figures.RAG_AREAS))
		with self.assertRaises(frappe.ValidationError):
			self.report()  # one per company and week
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(
				{"doctype": figures.REPORT, "company": self.company, "week_start": add_days(MONDAY, 1)}
			).insert()

	# --- establishment on a date ----------------------------------------------------

	def test_establishment_counts_staff_in_post_on_week_end(self):
		self.employee("Casual M")
		self.employee("Casual F", gender="Female")
		self.employee("Manager F", MGMT_DESIGNATION, "Female")
		self.employee("Joins after week end", joined=add_days(SUNDAY, 1))
		self.employee("Left before week end", status="Left", relieving_date=add_days(SUNDAY, -10))
		self.employee("Leaves after week end", status="Left", relieving_date=add_days(SUNDAY, 3))
		deserter = self.employee("Inactive, no relieving date", status="Inactive")
		self.set_inactive_on(deserter, add_days(MONDAY, -20))
		self.employee("No rule matches", designation=None)
		excluded = self.employee("Excluded", MGMT_DESIGNATION)
		settings = frappe.get_single(figures.SETTINGS)
		settings.append("excluded_employees", {"employee": excluded})
		settings.save()

		doc = self.fetched()
		# Joiner after week end, leaver before it, the Inactive deserter and the excluded
		# employee are out; the leaver after week end is still in post.
		self.assertEqual((doc.casual_male, doc.casual_female, doc.casual_total), (2, 1, 3))
		self.assertEqual((doc.mgmt_male, doc.mgmt_female, doc.mgmt_total), (0, 1, 1))
		self.assertEqual(doc.other_total, 1)
		self.assertEqual([r.employee_name for r in doc.uncategorised], ["_Test WHR No rule matches"])
		self.assertEqual(doc.own_total, 5)
		self.assertEqual([r.employee for r in doc.exit_date_issues], [deserter])
		self.assertEqual(getdate(doc.exit_date_issues[0].date), add_days(MONDAY, -20))

	def test_version_log_dates_exit_and_reactivation_cancels_it(self):
		back = self.employee("Back again", status="Inactive")
		self.set_inactive_on(back, "2025-02-01")
		version = frappe.new_doc("Version")
		version.update(
			{
				"ref_doctype": "Employee",
				"docname": back,
				"data": json.dumps({"changed": [["status", "Inactive", "Active"]]}),
				"creation": "2025-02-10 10:00:00",
			}
		)
		version.name = f"_T-WHR-V-{frappe.generate_hash(length=8)}"
		version.db_insert()
		self.set_inactive_on(back, add_days(MONDAY, 2))  # Wednesday of the report week
		never = self.employee("Created inactive", status="Inactive")

		employees = figures.get_employees(self.company)
		exits = figures.get_exit_dates(employees)
		self.assertEqual(exits[back].date, add_days(MONDAY, 2))
		self.assertEqual(exits[back].source, figures.VERSION_LOG)
		self.assertEqual(exits[never].source, figures.NEVER_ACTIVE)
		by_name = {e.name: e for e in employees}
		self.assertTrue(figures.in_post(by_name[back], add_days(MONDAY, 1), exits))
		self.assertFalse(figures.in_post(by_name[back], add_days(MONDAY, 2), exits))
		self.assertFalse(figures.in_post(by_name[never], MONDAY, exits))

	# --- attendance -----------------------------------------------------------------

	def test_attendance_rate_formula(self):
		days = [("A", d) for d in range(6)] + [("B", 0)]
		attendance = {
			("A", 0): "Present",
			("A", 1): "Work From Home",
			("A", 2): "Half Day",
			("A", 3): "Absent",
			("A", 4): "On Leave",
			("B", 0): "Absent",
		}  # ("A", 5) has no record
		c = figures.attendance_counts(days, attendance, suspect_keys={("B", 0)})
		self.assertEqual(c["present"], 2.5)  # Present + WFH + 0.5 Half Day
		self.assertEqual((c["working"], c["expected"]), (7, 6))  # the suspect absence is left out
		self.assertEqual(
			(c["absent"], c["on_leave"], c["no_record"], c["half_day"], c["wfh"]), (1, 1, 1, 1, 1)
		)
		self.assertAlmostEqual(c["rate"], 2.5 * 100 / 6)

	def test_attendance_uses_holiday_list_and_flags_suspect_absences(self):
		worker = self.employee("Worker")
		exempt = self.employee("Exempt")
		gone = self.employee("Gone", status="Left", relieving_date=add_days(MONDAY, 2))
		self.exempt = {exempt}
		statuses = ["Present", "Present", "Half Day", "Work From Home", "Absent", "Present"]
		for i, status in enumerate(statuses):
			self.mark(worker, add_days(MONDAY, i), status)
		self.mark(worker, SUNDAY, "Absent")  # week-off on the holiday list: suspect
		for i in range(5):
			self.mark(exempt, add_days(MONDAY, i), "Absent" if i == 0 else "Present")  # Sat: no record
		self.mark(gone, add_days(MONDAY, 1), "Present")
		self.mark(gone, add_days(MONDAY, 3), "Absent")  # after relieving date: suspect

		doc = self.fetched()
		# Working days: worker 6 + exempt 6 (Sundays off) + gone Mon-Tue 2 = 14.
		self.assertEqual(doc.att_working_days, 14)
		self.assertEqual(doc.att_suspect, 3)
		self.assertEqual(doc.att_expected, 13)  # less the exempt employee's Monday Absent
		self.assertEqual(doc.att_present, 3.5 + 1 + 4 + 1)  # worker 4.5, exempt 4, gone 1
		self.assertEqual(doc.att_absent, 1)
		self.assertEqual(doc.att_no_record, 2)  # exempt's Saturday, gone's Monday
		self.assertAlmostEqual(doc.att_rate, doc.att_present * 100 / 13)
		reasons = {(r.employee, getdate(r.date)): r.detail for r in doc.suspect_absences}
		self.assertIn("Holiday", reasons[(worker, SUNDAY)])
		self.assertIn("exempt", reasons[(exempt, MONDAY)])
		self.assertIn("Not in post", reasons[(gone, add_days(MONDAY, 3))])

	# --- turnover ---------------------------------------------------------------------

	def test_weekly_and_cumulative_turnover(self):
		for i in range(6):
			self.employee(f"Stays {i}")
		self.employee(
			"Exit in week", status="Left", relieving_date=add_days(MONDAY, 3), reason_for_leaving="Resigned"
		)
		self.employee("Exit in Feb", status="Left", relieving_date="2025-02-10")
		self.employee("Exit in Jan", status="Left", relieving_date="2025-01-20")
		self.employee("Exit before ops", status="Left", relieving_date="2024-12-20")
		self.employee("Joiner", joined=add_days(MONDAY, 1))

		doc = self.fetched(outsourced=[{"party": "Contractors", "male": 2, "female": 1}])
		self.assertEqual(doc.own_total, 7)  # six stayers and the joiner
		self.assertEqual(doc.workforce_total, 10)
		self.assertEqual((doc.exits_total, doc.exits_casual, doc.joiners), (1, 1, 1))
		self.assertEqual(doc.cumulative_exits, 3)  # since 1 Jan 2025, not the December exit
		self.assertAlmostEqual(doc.weekly_turnover, 10.0)
		self.assertAlmostEqual(doc.cumulative_turnover, 30.0)
		exit_row = next(r for r in doc.movements if r.movement == "Exit")
		self.assertEqual((exit_row.reason, exit_row.category), ("Resigned", "Casual"))

	# --- fetch keeps manual sections ------------------------------------------------------

	def test_fetch_keeps_manual_sections_and_bed_columns(self):
		self.employee("Worker")
		doc = self.report(
			outsourced=[{"party": "Mutara operators", "male": 3, "female": 1}],
			week_in_one_line="A steady week",
			show_cause_letters=2,
			override_warnings=1,
			warnings_manual=5,
			ot_mutara_hours=4,
			ot_mutara_cost=300,
			canteen=[{"meal": "Lunch", "pax_per_day": 47, "days": 6, "cost_per_pax": 50}],
			actions=[{"area": "Workforce", "highlight": "Fill vacancy", "status": "Amber"}],
		)
		doc.hs_items[0].count = 3
		doc.rag[0].status = "Green"
		doc.save()
		fetch_figures(doc.name)
		doc = frappe.get_doc(figures.REPORT, doc.name)
		monday = doc.bed_days[0]
		monday.expected_override = 7
		monday.reason = "Rain"
		doc.bed_days[1].non_working = 1
		doc.save()

		fetch_figures(doc.name)
		doc = frappe.get_doc(figures.REPORT, doc.name)
		self.assertEqual(doc.week_in_one_line, "A steady week")
		self.assertEqual((doc.show_cause_letters, doc.warnings_issued), (2, 5))
		self.assertEqual((doc.outsourced_total, doc.workforce_total), (4, 5))
		self.assertEqual((doc.hs_items[0].count, doc.rag[0].status), (3, "Green"))
		self.assertEqual([a.highlight for a in doc.actions], ["Fill vacancy"])
		self.assertEqual(doc.canteen_total, 47 * 6 * 50)
		self.assertEqual(doc.ot_total_cost, 300)
		self.assertEqual((doc.bed_days[0].expected_override, doc.bed_days[0].reason), (7, "Rain"))
		self.assertEqual([r.expected_beds for r in doc.bed_days], [7, 0, 10, 10, 10, 10])
		self.assertEqual(doc.beds_expected, 47)
		self.assertEqual(doc.total_labour_cost, doc.total_casual_wages + 300 + 47 * 6 * 50)

	def test_submitted_report_is_frozen_and_actions_copy_forward(self):
		self.employee("Worker")
		previous = self.report(
			week_start=add_days(MONDAY, -7),
			actions=[
				{"area": "Workforce", "highlight": "Open item", "status": "Red"},
				{"area": "Workforce", "highlight": "Closed item", "status": "Green", "done": 1},
			],
		)
		fetch_figures(previous.name)
		previous = frappe.get_doc(figures.REPORT, previous.name)
		previous.submit()
		with self.assertRaises(frappe.ValidationError):
			fetch_figures(previous.name)

		doc = self.report()
		self.assertEqual(copy_open_actions(doc.name)["copied"], 1)
		self.assertEqual(copy_open_actions(doc.name)["copied"], 0)  # never duplicated
		doc = frappe.get_doc(figures.REPORT, doc.name)
		self.assertEqual([a.highlight for a in doc.actions], ["Open item"])
		fetch_figures(doc.name)
		doc = frappe.get_doc(figures.REPORT, doc.name)
		self.assertEqual(doc.trend_label_2, "Wk 9")
		self.assertNotEqual(doc.trend[0].week_2, "—")  # read from last week's saved report
		self.assertEqual(doc.trend[0].week_4, "—")  # no report for next week

	# --- cross-app guards -----------------------------------------------------------------

	def test_other_apps_absent(self):
		self.employee("Worker")
		real = figures.has_doctype
		absent = {
			"Work Management Actuals",
			"Work Actuals Employee",
			"Bulk Overtime",
			"Bulk Overtime Entry",
			"Daily Meal Cost",
			"Daily Meal Cost Item",
			"Meal Checkin",
			"Disciplinary Case",
			"Disciplinary Warning",
		}
		with patch.object(figures, "has_doctype", side_effect=lambda dt: dt not in absent and real(dt)):
			self.assertEqual(figures.get_work_actuals(MONDAY, SUNDAY), [])
			doc = self.fetched()
		self.assertEqual((doc.beds_actual, doc.casual_wages, doc.rest_day_casuals), (0, 0, 0))
		self.assertEqual((doc.ot_altura_hours, doc.ot_altura_cost), (0, 0))
		self.assertEqual((doc.disc_outstanding, doc.warnings_auto), (0, 0))
		self.assertEqual(doc.canteen_source, "Manual")
		self.assertEqual(doc.own_total, 1)

	def test_work_actuals_wages_rest_day_and_cost_per_metre(self):
		if not (
			figures.has_doctype("Work Management Actuals") and figures.has_doctype("Work Actuals Employee")
		):
			self.skipTest("work_management is not installed")
		casual = (
			self.employee("Bed maker", custom_daily_wage=450)
			if frappe.db.has_column("Employee", "custom_daily_wage")
			else self.employee("Bed maker")
		)
		manager = self.employee("Supervisor", MGMT_DESIGNATION)
		frappe.db.set_single_value(figures.SETTINGS, "default_daily_wage", 400)
		task = frappe.get_doc({"doctype": "Task", "subject": "_Test WHR Bed Making"}).insert().name
		frappe.db.set_single_value(figures.SETTINGS, "bed_making_task", task)
		actuals = frappe.new_doc("Work Management Actuals")
		actuals.update({"task": task, "from_date": MONDAY, "to_date": add_days(MONDAY, 1), "docstatus": 1})
		actuals.name = f"_T-WHR-WMA-{frappe.generate_hash(length=8)}"
		actuals.db_insert()
		rows = [
			(casual, MONDAY, 1, 450, 1),
			(casual, add_days(MONDAY, 1), 1, 450, 1),
			(manager, MONDAY, 1, 0, 0),  # salaried: beds count, no pay
		]
		for i, (employee, date, qty, amount, in_payroll) in enumerate(rows, start=1):
			row = frappe.new_doc("Work Actuals Employee")
			row.update(
				{
					"parent": actuals.name,
					"parenttype": "Work Management Actuals",
					"parentfield": "employees",
					"idx": i,
					"employee": employee,
					"work_date": date,
					"actual_quantity": qty,
					"amount": amount,
					"count_in_payroll": in_payroll,
				}
			)
			row.name = f"_T-WHR-WAE-{frappe.generate_hash(length=8)}"
			row.db_insert()

		doc = self.fetched()
		self.assertEqual((doc.casual_wages, doc.casual_wage_days, doc.bed_maker_wages), (900, 2, 900))
		self.assertEqual(doc.rest_day_casuals, 1)
		# Worked days pay the casual's own 450; the rest day is the flat 400 default.
		self.assertEqual(doc.rest_day_amount, 400)
		self.assertEqual(doc.total_casual_wages, 900 + 400)
		self.assertEqual(doc.beds_actual, 3)
		self.assertEqual(doc.metres_actual, 120)
		self.assertAlmostEqual(doc.cost_per_metre, 900 / 120)
