import unittest

import frappe
from frappe.utils import add_days, nowdate

# Existing data on david.local: tests create only a designation and employees,
# all rolled back in tearDown.
COMPANY = "Karen Roses"
FARM_A = "Kapkolia"
FARM_B = "Simotwo"
DESIGNATION = "_Test Farm Picker"


class TestStaffingPlanFarm(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("test_staffing_plan")
		self.addCleanup(frappe.db.rollback, save_point="test_staffing_plan")
		if not frappe.db.exists("Designation", DESIGNATION):
			frappe.get_doc({"doctype": "Designation", "designation_name": DESIGNATION}).insert()
		self.farm_a, self.farm_b = FARM_A, FARM_B
		i = 0
		for farm, n in [(FARM_A, 3), (FARM_B, 2), (None, 1)]:
			for _ in range(n):
				i += 1
				frappe.get_doc(
					{
						"doctype": "Employee",
						"first_name": f"SPTest{i}",
						"gender": "Male",
						"date_of_birth": "1990-01-01",
						"date_of_joining": "2020-01-01",
						"company": COMPANY,
						"status": "Active",
						"designation": DESIGNATION,
						"custom_farm": farm,
					}
				).insert(ignore_permissions=True, ignore_mandatory=True)

	def make_plan(self, **kwargs):
		doc = {
			"doctype": "Staffing Plan",
			"__newname": f"_Test Farm SP {frappe.generate_hash(length=6)}",
			"company": COMPANY,
			"from_date": add_days(nowdate(), 1),
			"to_date": add_days(nowdate(), 90),
			"staffing_details": [
				{
					"designation": DESIGNATION,
					"vacancies": 4,
					"estimated_cost_per_position": 1000,
				}
			],
		}
		doc.update(kwargs)
		return frappe.get_doc(doc)

	def test_farm_plan_counts_only_farm_employees(self):
		plan = self.make_plan(custom_is_farm_plan=1, custom_farm=self.farm_a)
		plan.insert()
		row = plan.staffing_details[0]
		self.assertEqual(row.current_count, 3)
		self.assertEqual(row.number_of_positions, 7)
		self.assertEqual(row.custom_headcount_cost, 7000)
		self.assertEqual(plan.custom_total_headcount_cost, 7000)
		self.assertEqual(plan.total_estimated_budget, 4000)

	def test_company_plan_counts_whole_company(self):
		plan = self.make_plan()
		plan.insert()
		self.assertEqual(plan.staffing_details[0].current_count, 6)

	def test_unticking_clears_farm(self):
		plan = self.make_plan(custom_is_farm_plan=1, custom_farm=self.farm_a)
		plan.insert()
		plan.custom_is_farm_plan = 0
		plan.save()
		self.assertIsNone(plan.custom_farm)
		self.assertEqual(plan.staffing_details[0].current_count, 6)

	def test_farm_required_when_ticked(self):
		plan = self.make_plan(custom_is_farm_plan=1)
		self.assertRaises(frappe.MandatoryError, plan.insert)

	def make_year_plan(self, submit=False, **kwargs):
		plan = self.make_plan(from_date="2027-01-01", to_date="2027-12-31", **kwargs)
		plan.insert()
		if submit:
			plan.submit()
		return plan

	def test_two_farms_do_not_clash(self):
		self.make_year_plan(submit=True, custom_is_farm_plan=1, custom_farm=self.farm_a)
		plan_b = self.make_year_plan(custom_is_farm_plan=1, custom_farm=self.farm_b)
		self.assertTrue(frappe.db.exists("Staffing Plan", plan_b.name))

	def test_same_farm_clashes(self):
		first = self.make_year_plan(submit=True, custom_is_farm_plan=1, custom_farm=self.farm_a)
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.make_year_plan(custom_is_farm_plan=1, custom_farm=self.farm_a)
		self.assertIn(first.name, str(ctx.exception))

	def test_company_plan_blocks_farm_plan(self):
		self.make_year_plan(submit=True)
		with self.assertRaises(frappe.ValidationError):
			self.make_year_plan(custom_is_farm_plan=1, custom_farm=self.farm_a)

	def test_farm_plan_blocks_company_plan(self):
		self.make_year_plan(submit=True, custom_is_farm_plan=1, custom_farm=self.farm_a)
		with self.assertRaises(frappe.ValidationError):
			self.make_year_plan()

	def test_cancelled_plan_does_not_block(self):
		first = self.make_year_plan(submit=True, custom_is_farm_plan=1, custom_farm=self.farm_a)
		first.cancel()
		plan = self.make_year_plan(custom_is_farm_plan=1, custom_farm=self.farm_a)
		self.assertTrue(frappe.db.exists("Staffing Plan", plan.name))


class TestMarkLegacyFarmPlans(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("test_legacy_plan")
		self.addCleanup(frappe.db.rollback, save_point="test_legacy_plan")
		if not frappe.db.exists("Designation", DESIGNATION):
			frappe.get_doc({"doctype": "Designation", "designation_name": DESIGNATION}).insert()

	def test_patch_ticks_plans_with_farm(self):
		from upande_hr.patches.mark_legacy_farm_staffing_plans import execute

		def make(**kw):
			return frappe.get_doc(
				{
					"doctype": "Staffing Plan",
					"__newname": f"_Test Legacy SP {frappe.generate_hash(length=6)}",
					"company": COMPANY,
					"from_date": add_days(nowdate(), 1),
					"to_date": add_days(nowdate(), 90),
					"staffing_details": [{"designation": DESIGNATION, "vacancies": 1}],
					**kw,
				}
			).insert()

		legacy = make()
		legacy.db_set({"custom_farm": FARM_A, "custom_is_farm_plan": 0})
		company_wide = make()
		execute()
		execute()  # idempotent
		self.assertEqual(frappe.db.get_value("Staffing Plan", legacy.name, "custom_is_farm_plan"), 1)
		self.assertEqual(frappe.db.get_value("Staffing Plan", legacy.name, "custom_farm"), FARM_A)
		self.assertEqual(frappe.db.get_value("Staffing Plan", company_wide.name, "custom_is_farm_plan"), 0)
