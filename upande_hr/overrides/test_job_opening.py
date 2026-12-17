import unittest

import frappe
from frappe.utils import add_days, nowdate

from upande_hr.staffing import counts

# Existing data on david.local; tests create only a designation, employees,
# plans and openings, all rolled back. Plans cover today so the date-based
# lookup in validate_current_vacancies is deterministic.
COMPANY = "Karen Roses"
FARM_A = "Kapkolia"
FARM_B = "Simotwo"
DESIGNATION = "_Test Farm Picker"


class TestJobOpeningFarm(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("test_job_opening")
		self.addCleanup(frappe.db.rollback, save_point="test_job_opening")
		if not frappe.db.exists("Designation", DESIGNATION):
			frappe.get_doc({"doctype": "Designation", "designation_name": DESIGNATION}).insert()
		i = 0
		for farm, n in [(FARM_A, 3), (FARM_B, 2), (None, 1)]:
			for _ in range(n):
				i += 1
				frappe.get_doc(
					{
						"doctype": "Employee",
						"first_name": f"JOTest{i}",
						"gender": "Male",
						"date_of_birth": "1990-01-01",
						"date_of_joining": "2020-01-01",
						"company": COMPANY,
						"status": "Active",
						"designation": DESIGNATION,
						"custom_farm": farm,
					}
				).insert(ignore_permissions=True, ignore_mandatory=True)

	def make_plan(self, farm=None, vacancies=2):
		plan = frappe.get_doc(
			{
				"doctype": "Staffing Plan",
				"__newname": f"_Test JO SP {frappe.generate_hash(length=6)}",
				"company": COMPANY,
				"from_date": add_days(nowdate(), -1),
				"to_date": add_days(nowdate(), 90),
				"custom_is_farm_plan": 1 if farm else 0,
				"custom_farm": farm,
				"staffing_details": [
					{"designation": DESIGNATION, "vacancies": vacancies, "estimated_cost_per_position": 1000}
				],
			}
		)
		plan.insert()
		plan.submit()
		return plan

	def make_opening(self, farm=None, **kwargs):
		doc = {
			"doctype": "Job Opening",
			"job_title": f"{DESIGNATION} {frappe.generate_hash(length=6)}",  # route must be unique
			"designation": DESIGNATION,
			"company": COMPANY,
			"status": "Open",
			"custom_farm": farm,
		}
		doc.update(kwargs)
		return frappe.get_doc(doc)

	def test_farm_opening_links_farm_plan(self):
		plan_a = self.make_plan(FARM_A)
		self.make_plan(FARM_B)
		opening = self.make_opening(FARM_A)
		opening.insert()
		self.assertEqual(opening.staffing_plan, plan_a.name)
		self.assertEqual(opening.planned_vacancies, 2)

	def test_farm_opening_counts_farm_only(self):
		self.make_plan(FARM_A)  # positions 3 + 2 = 5
		self.make_plan(FARM_B)
		self.make_opening(FARM_A).insert()
		self.make_opening(FARM_A).insert()
		self.make_opening(FARM_B).insert()  # not counted against A
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_opening(FARM_A).insert()
		self.assertIn("already open or the hiring is complete", str(ctx.exception))

	def test_no_farm_with_only_farm_plans_asks_for_farm(self):
		self.make_plan(FARM_A)
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_opening().insert()
		self.assertIn("set a Farm", str(ctx.exception))

	def test_mismatched_plan_rejected(self):
		self.make_plan(FARM_A)
		plan_b = self.make_plan(FARM_B)
		opening = self.make_opening(FARM_A, staffing_plan=plan_b.name)
		with self.assertRaises(frappe.ValidationError) as ctx:
			opening.insert()
		self.assertIn("is not for farm", str(ctx.exception))

	def test_company_plan_unchanged(self):
		plan = self.make_plan()
		opening = self.make_opening()
		opening.insert()
		self.assertEqual(opening.staffing_plan, plan.name)
		self.assertEqual(opening.planned_vacancies, 2)

	def test_farm_opening_falls_back_to_company_plan(self):
		plan = self.make_plan()  # company-wide, positions 6 + 2 = 8
		opening = self.make_opening(FARM_A)
		opening.insert()
		self.assertEqual(opening.staffing_plan, plan.name)
		self.assertEqual(opening.planned_vacancies, 2)
		# explicit link to the company plan is also accepted for a farm without a plan
		self.make_opening(FARM_B, staffing_plan=plan.name).insert()

	def test_farm_opening_blocked_when_company_count_reaches_positions(self):
		self.make_plan()  # positions 8: 6 employees + 2 openings
		self.make_opening(FARM_A).insert()
		self.make_opening(FARM_B).insert()
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_opening(FARM_A).insert()
		self.assertIn("already open or the hiring is complete", str(ctx.exception))

	def test_get_active_plans_scope(self):
		today = nowdate()
		plan_a = self.make_plan(FARM_A)
		plans = counts.get_active_plans(COMPANY, DESIGNATION, FARM_A, today, today)
		self.assertEqual([p.name for p in plans], [plan_a.name])
		self.assertEqual(counts.get_active_plans(COMPANY, DESIGNATION, FARM_B, today, today), [])
		self.assertEqual(counts.get_active_plans(COMPANY, DESIGNATION, None, today, today), [])
		self.assertTrue(counts.has_farm_plans(COMPANY, DESIGNATION, today, today))
		row = counts.get_active_plans(COMPANY, DESIGNATION, FARM_A, today, today)[0]
		self.assertEqual((row.vacancies, row.number_of_positions), (2, 5))

	def test_job_opening_count_respects_farm(self):
		self.make_opening(FARM_A, staffing_plan=None).insert()
		self.make_opening(None).insert()
		self.assertEqual(counts.get_designation_counts(DESIGNATION, COMPANY, FARM_A)["job_openings"], 1)
		self.assertEqual(counts.get_designation_counts(DESIGNATION, COMPANY, FARM_B)["job_openings"], 0)
		self.assertEqual(counts.get_designation_counts(DESIGNATION, COMPANY, None)["job_openings"], 2)

	def test_closed_opening_skips_vacancy_check(self):
		self.make_plan(FARM_A)
		opening = self.make_opening(None, status="Closed")
		opening.insert()  # no "set a Farm" error
		self.assertFalse(opening.staffing_plan)

	def test_farmless_opening_with_farm_plan_rejected(self):
		plan_a = self.make_plan(FARM_A)
		opening = self.make_opening(None, staffing_plan=plan_a.name)
		with self.assertRaises(frappe.ValidationError) as ctx:
			opening.insert()
		self.assertIn("Please set a Farm", str(ctx.exception))

	def test_company_plan_parity_with_stock(self):
		from hrms.hr.doctype.job_opening.job_opening import JobOpening

		self.make_plan()  # company-wide, positions 6 + 2 = 8
		self.make_opening(None).insert()
		custom, stock = self.make_opening(None), self.make_opening(None)
		custom.validate_current_vacancies()
		JobOpening.validate_current_vacancies(stock)
		self.assertTrue(custom.staffing_plan)
		self.assertEqual(
			(custom.staffing_plan, custom.planned_vacancies), (stock.staffing_plan, stock.planned_vacancies)
		)
		# fill up to the limit: both refuse with the same outcome
		self.make_opening(None).insert()
		outcomes = []
		for fn in (
			lambda d: d.validate_current_vacancies(),
			lambda d: JobOpening.validate_current_vacancies(d),
		):
			with self.assertRaises(frappe.ValidationError) as ctx:
				fn(self.make_opening(None))
			outcomes.append(str(ctx.exception))
		self.assertEqual(outcomes[0], outcomes[1])
