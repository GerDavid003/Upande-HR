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
SICK_LEAVE = "_Test WHR Sick"
OTHER_LEAVE = "_Test WHR Annual"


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
		for leave_type in (SICK_LEAVE, OTHER_LEAVE):
			if not frappe.db.exists("Leave Type", leave_type):
				frappe.get_doc({"doctype": "Leave Type", "leave_type_name": leave_type}).insert()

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
		settings.bed_length_m = 40
		settings.show_formulas_on_print = 1
		settings.set("exit_reason_map", [{"reason_for_leaving": "resigned", "report_as": "Resignation"}])
		settings.set("sick_leave_types", [{"leave_type": SICK_LEAVE}])
		settings.flags.ignore_permissions = True
		settings.save()

		# Work Management Settings as the site has them would leak in: pin them.
		self.wm = frappe._dict(
			current_daily_wage=0, pay_weekly_off_on_full_attendance=1, weekly_off_bonus_amount=400
		)
		for target, replacement in (
			("employee_filters", lambda company: {"name": ("in", self.names or ["-"])}),
			("get_exempt_employees", lambda: list(self.exempt)),
			("get_wm_settings", lambda: frappe._dict(self.wm)),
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

	def leave(self, employee, leave_type, from_date, to_date, status="Approved", half_day_date=None):
		doc = frappe.new_doc("Leave Application")
		doc.update(
			{
				"employee": employee,
				"leave_type": leave_type,
				"from_date": from_date,
				"to_date": to_date,
				"half_day": 1 if half_day_date else 0,
				"half_day_date": half_day_date,
				"status": status,
				"docstatus": 1,
				"company": self.company,
			}
		)
		doc.name = f"_T-WHR-LA-{frappe.generate_hash(length=8)}"
		doc.db_insert()

	def show_cause(self, employee, issue_date, docstatus=1):
		doc = frappe.new_doc("Show Cause Letter")
		doc.update(
			{
				"employee": employee,
				"issue_date": issue_date,
				"response_due_date": add_days(issue_date, 3),
				"subject": "Left the greenhouse without permission",
				"docstatus": docstatus,
			}
		)
		doc.name = f"_T-WHR-SCL-{frappe.generate_hash(length=8)}"
		doc.db_insert()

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
		self.assertEqual(
			[(r.meal_type, r.source) for r in doc.canteen], [("Lunch", "Entered"), ("Uji", "Entered")]
		)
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
		exempt = self.employee("Exempt", designation=MGMT_DESIGNATION)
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
		# Working days: worker 6 (Sundays off) + gone Mon-Tue 2 = 8. The exempt employee
		# (the absence deduction's list) is out of every attendance figure.
		self.assertEqual(doc.att_working_days, 8)
		self.assertEqual(doc.att_suspect, 2)
		self.assertEqual(doc.att_expected, 8)
		self.assertEqual(doc.att_present, 3.5 + 1 + 1)  # worker 4.5 (half day, WFH), gone 1
		self.assertEqual(doc.att_absent, 1)
		self.assertEqual(doc.att_no_record, 1)  # gone's Monday
		self.assertAlmostEqual(doc.att_rate, doc.att_present * 100 / 8)
		reasons = {(r.employee, getdate(r.date)): r.detail for r in doc.suspect_absences}
		self.assertIn("Holiday", reasons[(worker, SUNDAY)])
		self.assertIn("Not in post", reasons[(gone, add_days(MONDAY, 3))])
		self.assertNotIn(exempt, {r.employee for r in doc.suspect_absences})

		# ... but still in headcount, gender and category, and listed for HR to see.
		self.assertEqual((doc.workforce_total, doc.mgmt_total), (2, 1))
		self.assertEqual(doc.att_exempt, 1)
		self.assertEqual(
			[(r.employee, r.detail) for r in doc.exempt_from_attendance], [(exempt, MGMT_DESIGNATION)]
		)
		self.assertEqual(
			json.loads(doc.formulas)["att_rate"],
			"5.5 present \u00f7 8 expected working days \u00b7 1 exempt staff excluded",
		)

	def test_sick_days_from_approved_sick_leave_on_working_days(self):
		worker = self.employee("Worker")
		other = self.employee("Other")
		# Thu to next Mon: Thu, Fri, Sat count; Sunday is off; Monday is next week.
		self.leave(worker, SICK_LEAVE, add_days(MONDAY, 3), add_days(MONDAY, 7))
		self.leave(
			other, SICK_LEAVE, add_days(MONDAY, 1), add_days(MONDAY, 1), half_day_date=add_days(MONDAY, 1)
		)
		self.leave(other, SICK_LEAVE, add_days(MONDAY, 2), add_days(MONDAY, 2), status="Rejected")
		self.leave(other, OTHER_LEAVE, add_days(MONDAY, 4), add_days(MONDAY, 4))
		self.leave(other, SICK_LEAVE, add_days(MONDAY, -3), add_days(MONDAY, -1))  # the week before

		doc = self.fetched()
		self.assertEqual(doc.sick_days, 3 + 0.5)
		self.assertTrue(
			json.loads(doc.formulas)["sick_days"].startswith(f"Approved {SICK_LEAVE} applications, ")
		)
		self.assertNotIn("Sick days", [r.item for r in doc.hs_items])

	def test_show_cause_letters_counted_by_issue_date(self):
		worker = self.employee("Worker")
		self.show_cause(worker, MONDAY)
		self.show_cause(worker, SUNDAY)
		self.show_cause(worker, add_days(SUNDAY, 1))  # next week
		self.show_cause(worker, add_days(MONDAY, 2), docstatus=0)  # draft
		self.show_cause(worker, add_days(MONDAY, 2), docstatus=2)  # cancelled

		doc = self.fetched()
		self.assertEqual(doc.show_cause_letters, 2)
		self.assertTrue(
			json.loads(doc.formulas)["show_cause_letters"].startswith("Show Cause Letter, issue date ")
		)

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
		self.assertEqual(exit_row.reason_group, "Resignation")  # mapped case-insensitively
		self.assertEqual(doc.exit_reason_labels, "Resignation")
		self.assertEqual(figures.reason_group("Deserted", {"resigned": "Resignation"}), "Other")
		self.assertEqual(figures.reason_group("  ", {}), "Not recorded")
		self.assertEqual(json.loads(doc.formulas)["weekly_turnover"], "1 exits \u00f7 10 headcount")

	# --- fetch keeps manual sections ------------------------------------------------------

	def test_fetch_keeps_entered_sections(self):
		self.employee("Worker")
		doc = self.report(
			outsourced=[{"party": "Mutara operators", "male": 3, "female": 1}],
			week_in_one_line="A steady week",
			ot_mutara_hours=4,
			ot_mutara_cost=300,
			canteen=[
				{"meal_type": "Lunch", "pax_per_day": 47, "days": 6, "total_cost": 31041.22},
				{"meal_type": "Uji", "pax_per_day": 80, "days": 6, "total_cost": 4234.50},
			],
			actions=[{"area": "Workforce", "highlight": "Fill vacancy", "status": "Amber"}],
		)
		doc.hs_items[0].count = 3
		doc.rag[0].status = "Green"
		doc.save()
		fetch_figures(doc.name)
		doc = frappe.get_doc(figures.REPORT, doc.name)
		doc.bed_days[0].reason = "Rain"
		doc.save()

		fetch_figures(doc.name)
		doc = frappe.get_doc(figures.REPORT, doc.name)
		self.assertEqual(doc.week_in_one_line, "A steady week")
		self.assertEqual((doc.show_cause_letters, doc.warnings_issued), (0, 0))  # both from the system
		self.assertEqual((doc.outsourced_total, doc.workforce_total), (4, 5))
		self.assertEqual((doc.hs_items[0].count, doc.rag[0].status), (3, "Green"))
		self.assertEqual([a.highlight for a in doc.actions], ["Fill vacancy"])
		lunch = doc.canteen[0]
		# HR enters the total; cost per pax is derived from it.
		self.assertEqual((lunch.total_pax, lunch.cost_per_pax, lunch.source), (282, 110.08, "Entered"))
		self.assertEqual(doc.canteen_total, 35275.72)
		self.assertAlmostEqual(doc.canteen_daily_cost, 110.08 + 8.82)  # one of each meal per person
		self.assertEqual(doc.ot_total_cost, 300)
		# OT and canteen have no budget in the system: their budget = actual.
		self.assertAlmostEqual(doc.labour_budget, doc.week_estimate + 300 + 35275.72)
		self.assertAlmostEqual(doc.budget_variance, doc.casual_wage_variance)
		self.assertEqual(doc.bed_days[0].reason, "Rain")
		self.assertEqual([r.expected_beds for r in doc.bed_days], [0] * 6)  # no Planner, no target
		self.assertEqual(doc.total_labour_cost, doc.total_casual_wages + 300 + doc.canteen_total)
		formulas = json.loads(doc.formulas)
		self.assertEqual(
			formulas["canteen:Lunch"], "KSh 31,041.22 \u00f7 282 pax (47 \u00d7 6 days) (entered by HR)"
		)
		self.assertEqual(formulas["canteen_daily_cost"], "1 Lunch (KSh 110.08) + 1 Uji (KSh 8.82)")
		self.assertEqual(formulas["workforce_total"], "0 mgmt + 1 casuals + 4 outsourced")
		self.assertIn("No bed-making Task", [r.issue for r in doc.data_quality])

		# An entered value changed on the form updates its caption on save, without a Fetch.
		doc.canteen[0].pax_per_day = 40
		doc.save()
		self.assertEqual(doc.canteen[0].cost_per_pax, round(31041.22 / 240, 2))
		self.assertIn("240 pax", json.loads(doc.formulas)["canteen:Lunch"])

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
			"Work Management Planner",
			"Staffing Plan",
		}
		with patch.object(figures, "has_doctype", side_effect=lambda dt: dt not in absent and real(dt)):
			self.assertEqual(figures.get_work_actuals(MONDAY, SUNDAY), [])
			doc = self.fetched()
		self.assertEqual((doc.beds_actual, doc.casual_wages, doc.rest_day_casuals), (0, 0, 0))
		self.assertEqual((doc.ot_altura_hours, doc.ot_altura_cost), (0, 0))
		self.assertEqual((doc.disc_outstanding, doc.warnings_issued), (0, 0))
		self.assertEqual({r.source for r in doc.canteen}, {"Entered"})
		self.assertEqual(doc.own_total, 1)

	def insert(self, doctype, **values):
		"""db_insert a row without its controller (other apps' validations are not under test)."""
		doc = frappe.new_doc(doctype)
		doc.update(values)
		doc.name = f"_T-WHR-{frappe.generate_hash(length=10)}"
		doc.db_insert()
		return doc

	def test_work_actuals_wages_baseline_and_cost_per_metre(self):
		if not all(
			figures.has_doctype(dt)
			for dt in ("Work Management Actuals", "Work Actuals Employee", figures.WM_PLANNER)
		):
			self.skipTest("work_management is not installed")
		if not frappe.db.has_column("Employee", "custom_daily_wage"):
			self.skipTest("Employee has no Daily Wage")
		casual = self.employee("Bed maker", custom_daily_wage=400)
		self.employee("Electrician", custom_daily_wage=2300)
		self.employee("Idle casual", custom_daily_wage=400)
		manager = self.employee("Supervisor", MGMT_DESIGNATION)
		task = frappe.get_doc({"doctype": "Task", "subject": "_Test WHR Bed Making"}).insert().name
		frappe.db.set_single_value(figures.SETTINGS, "bed_making_task", task)
		for day, qty in ((0, 2), (1, 1)):
			date = add_days(MONDAY, day)
			self.insert(
				figures.WM_PLANNER,
				company=self.company,
				task=task,
				from_date=date,
				to_date=date,
				working_days=1,
				daily_target=1,
				people_per_day=qty,
				person_days=qty,
				quantity=qty,
				docstatus=1,
			)
		actuals = self.insert(
			"Work Management Actuals", task=task, from_date=MONDAY, to_date=add_days(MONDAY, 1), docstatus=1
		)
		rows = [
			(casual, MONDAY, 1, 400, 1),
			(casual, add_days(MONDAY, 1), 1, 400, 1),
			(manager, MONDAY, 1, 0, 0),  # salaried: beds count, no pay
		]
		for i, (employee, date, qty, amount, in_payroll) in enumerate(rows, start=1):
			self.insert(
				"Work Actuals Employee",
				parent=actuals.name,
				parenttype="Work Management Actuals",
				parentfield="employees",
				idx=i,
				employee=employee,
				work_date=date,
				actual_quantity=qty,
				amount=amount,
				count_in_payroll=in_payroll,
			)

		doc = self.fetched()
		# Baseline: every casual in post at their own Daily Wage.
		self.assertEqual(doc.casual_daily_baseline, 400 + 2300 + 400)
		self.assertEqual((doc.week_estimate, doc.month_estimate), (3100 * 7, 3100 * 30))
		formulas = json.loads(doc.formulas)
		self.assertEqual(formulas["casual_daily_baseline"], "(2 \u00d7 400) + (1 \u00d7 2,300)")
		self.assertEqual((doc.casual_wages, doc.casual_wage_days, doc.bed_maker_wages), (800, 2, 800))
		# Rest day: one per casual who worked, at the WM weekly off-day amount.
		self.assertEqual((doc.rest_day_casuals, doc.rest_day_rate, doc.rest_day_amount), (1, 400, 400))
		self.assertEqual(doc.total_casual_wages, 1200)
		self.assertEqual((doc.casual_wage_budget, doc.casual_wage_variance), (21700, 21700 - 1200))
		# Planned beds from the Planner; plan = actual every day is flagged.
		self.assertEqual([r.expected_beds for r in doc.bed_days[:2]], [2, 1])
		self.assertEqual((doc.beds_expected, doc.beds_actual, doc.beds_achievement), (3, 3, 100))
		self.assertIn("Plan equals actual every day", [r.issue for r in doc.data_quality])
		self.assertEqual(doc.metres_actual, 120)
		self.assertAlmostEqual(doc.cost_per_metre, 800 / 120)
		# Target: daily wage / (planned beds per person per day x bed length). WM's wage is 0
		# here, so the most common casual Daily Wage is used, and that is reported.
		self.assertEqual((doc.daily_wage, doc.bed_daily_target), (400, 1))
		self.assertAlmostEqual(doc.target_cost_per_metre, 400 / 40)
		self.assertIn("WM daily wage not set", [r.issue for r in doc.data_quality])

		self.wm.current_daily_wage = 500
		self.wm.pay_weekly_off_on_full_attendance = 0
		doc = self.refetch(doc)
		self.assertEqual(doc.daily_wage, 500)
		self.assertAlmostEqual(doc.target_cost_per_metre, 500 / 40)
		self.assertEqual((doc.rest_day_casuals, doc.rest_day_amount), (0, 0))

	def refetch(self, doc):
		fetch_figures(doc.name)
		return frappe.get_doc(figures.REPORT, doc.name)

	def test_overtime_priced_from_overtime_type_never_a_default(self):
		if not (figures.has_doctype("Bulk Overtime") and figures.has_doctype("Overtime Type")):
			self.skipTest("HRMS overtime is not installed")
		worker = self.employee("Worker")
		for name, rate in (("_Test WHR OT Set", 50), ("_Test WHR OT Unset", 0)):
			if not frappe.db.exists("Overtime Type", name):
				ot = frappe.new_doc("Overtime Type")
				ot.update({"standard_multiplier": 1.5, "hourly_rate": rate})
				ot.name = name
				ot.db_insert()
		bulk = self.insert(
			"Bulk Overtime", company=self.company, from_date=MONDAY, to_date=SUNDAY, docstatus=1
		)
		for i, (hours, ot_type) in enumerate(((4, "_Test WHR OT Set"), (2, "_Test WHR OT Unset")), start=1):
			self.insert(
				"Bulk Overtime Entry",
				parent=bulk.name,
				parenttype="Bulk Overtime",
				parentfield="bulk_overtime_entries",
				idx=i,
				employee=worker,
				overtime_date=add_days(MONDAY, i),
				approved_hours=hours,
				overtime_type=ot_type,
			)
		doc = self.fetched()
		self.assertEqual(doc.ot_altura_hours, 6)
		self.assertEqual(doc.ot_altura_cost, 4 * 50 * 1.5)  # the unset type's 2 h are priced at 0
		self.assertEqual((doc.ot_altura_rate, doc.ot_rate_label), (75, "1.5\u00d7 @ KSh 75.00/hr"))
		notes = [r.detail for r in doc.data_quality if r.issue == "OT rate not set"]
		self.assertEqual(len(notes), 1)
		self.assertIn("_Test WHR OT Unset", notes[0])
		trend = {r.indicator: r for r in doc.trend}
		self.assertIn("Overtime hours & cost \u2013 Altura (1.5\u00d7 @ KSh 75.00/hr)", trend)

	def test_establishment_from_staffing_plan(self):
		if not figures.has_doctype("Staffing Plan"):
			self.skipTest("Staffing Plan is not installed")
		for i in range(3):
			self.employee(f"Staff {i}")
		# The site's own plans may cover the test week too: count on top of them.
		before, plans = figures.get_establishment(self.company, SUNDAY)
		plan = self.insert(
			"Staffing Plan", company=self.company, from_date="2025-01-01", to_date="2025-12-31", docstatus=1
		)
		for i, n in enumerate((2, 3), start=1):
			self.insert(
				"Staffing Plan Detail",
				parent=plan.name,
				parenttype="Staffing Plan",
				parentfield="staffing_details",
				idx=i,
				designation=CASUAL_DESIGNATION,
				number_of_positions=n,
			)
		doc = self.fetched()
		self.assertEqual(doc.establishment, before + 5)
		formula = json.loads(doc.formulas)["establishment"]
		parts = set(formula.removesuffix(" positions").split(" + "))
		self.assertEqual(parts, {f"{name}: {n}" for name, n in [*plans, (plan.name, 5)]})
		self.assertNotIn("Establishment below headcount", [r.issue for r in doc.data_quality])
		row = next(r for r in doc.trend if r.indicator == "Establishment (expected workforce)")
		self.assertEqual((row.week_3, row.formula), (str(before + 5), formula))
		self.assertFalse(doc.establishment_short)

		# A plan below the headcount in post is no establishment: "—", exits % of headcount.
		doc.append("outsourced", {"party": "Contractors", "male": before + 5, "female": 0})
		doc.save()
		self.assertTrue(doc.establishment_short)
		self.assertEqual(
			json.loads(doc.formulas)["establishment"],
			f"Staffing Plan covers only {before + 5} positions; % of headcount",
		)
		rows = {r.indicator: r for r in doc.trend}
		self.assertEqual(rows["Establishment (expected workforce)"].week_3, "\u2014")
		self.assertIn("Employee exits (% of headcount)", rows)

	def test_canteen_from_daily_meal_cost_and_meal_checkin(self):
		if not (figures.has_doctype("Daily Meal Cost") and figures.has_doctype("Meal Checkin")):
			self.skipTest("upande_ta is not installed")
		worker = self.employee("Eater")
		for day, cost in ((0, 100), (1, 120)):
			date = add_days(MONDAY, day)
			meal_cost = self.insert("Daily Meal Cost", date=date, company=self.company)
			self.insert(
				"Daily Meal Cost Item",
				parent=meal_cost.name,
				parenttype="Daily Meal Cost",
				parentfield="meals",
				idx=1,
				meal_type="Lunch",
				cost_per_meal=cost,
			)
			for _n in range(day + 1):  # 1 lunch on Monday, 2 on Tuesday
				self.insert("Meal Checkin", employee=worker, log_type="Lunch", time=f"{date} 13:00:00")
		doc = self.fetched(canteen=[{"meal_type": "Uji", "pax_per_day": 10, "days": 5, "total_cost": 450}])
		rows = {r.meal_type: r for r in doc.canteen}
		lunch = rows["Lunch"]
		self.assertEqual((lunch.days, lunch.pax_per_day), (2, 1.5))
		self.assertEqual(lunch.total_cost, 100 * 1 + 120 * 2)  # each day's checkins at that day's cost
		self.assertEqual(lunch.cost_per_pax, round(340 / 3, 2))
		self.assertEqual(lunch.source, "Meal Checkin / Daily Meal Cost")
		self.assertEqual((rows["Uji"].total_cost, rows["Uji"].source), (450, "Entered"))

	def test_formulas_follow_the_print_setting(self):
		from upande_hr.weekly_hr_report.print_assets import weekly_hr_report_formulas

		self.employee("Worker")
		doc = self.fetched()
		self.assertIn("att_rate", weekly_hr_report_formulas(doc.formulas))
		frappe.db.set_single_value(figures.SETTINGS, "show_formulas_on_print", 0)
		self.assertEqual(weekly_hr_report_formulas(doc.formulas), {})
		self.assertIn("att_rate", weekly_hr_report_formulas(doc.formulas, 1))  # basis columns
