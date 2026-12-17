import unittest

import frappe

from upande_hr.overrides.test_staffing_plan import COMPANY, FARM_A, FARM_B, DESIGNATION
from upande_hr.staffing import budget as budget_mod

DESIGNATION_2 = "_Test Farm Picker 2"
ACCOUNTS = ["50100101 - Electricity Expense - KR", "50100102 - Water Expense - KR", "501002 - Fertilizer Expenses - KR"]


class TestBudgetGuide(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("test_budget")
		self.addCleanup(frappe.db.rollback, save_point="test_budget")
		for d in (DESIGNATION, DESIGNATION_2):
			if not frappe.db.exists("Designation", d):
				frappe.get_doc({"doctype": "Designation", "designation_name": d}).insert()
		self._accounts = iter(ACCOUNTS)
		self.budget = self.make_budget(FARM_A, "2027", 10000)

	def make_budget(self, farm, year, amount):
		doc = frappe.get_doc(
			{
				"doctype": "Budget",
				"budget_against": "Farm",
				"farm": farm,
				"company": COMPANY,
				"account": next(self._accounts),
				"from_fiscal_year": year,
				"to_fiscal_year": year,
				"budget_amount": amount,
			}
		)
		doc.insert(ignore_permissions=True)
		doc.submit()
		return doc.name

	def make_plan(self, designation=DESIGNATION, vacancies=7, budget=None, submit=False):
		plan = frappe.get_doc(
			{
				"doctype": "Staffing Plan",
				"__newname": f"_Test Budget SP {frappe.generate_hash(length=6)}",
				"company": COMPANY,
				"from_date": "2027-01-01",
				"to_date": "2027-12-31",
				"custom_is_farm_plan": 1,
				"custom_farm": FARM_A,
				"custom_budget": budget or self.budget,
				"staffing_details": [
					{"designation": designation, "vacancies": vacancies, "estimated_cost_per_position": 1000}
				],
			}
		)
		plan.insert()
		if submit:
			plan.submit()
		return plan

	def budget_messages(self):
		return [m for m in frappe.message_log if "exceeds" in str(m)]

	def test_within_budget_no_warning(self):
		frappe.clear_messages()
		plan = self.make_plan(vacancies=1)
		cost = plan.custom_total_headcount_cost
		self.assertLess(cost, 10000)
		self.assertEqual(plan.custom_budget_amount, 10000)
		self.assertEqual(plan.custom_budget_committed, 0)
		self.assertEqual(plan.custom_budget_balance, 10000 - cost)
		self.assertFalse(self.budget_messages())

	def test_over_budget_warns_but_saves(self):
		first = self.make_plan(vacancies=1, submit=True)
		frappe.clear_messages()
		second = self.make_plan(designation=DESIGNATION_2, vacancies=11)
		cost = second.custom_total_headcount_cost
		self.assertEqual(second.custom_budget_committed, first.custom_total_headcount_cost)
		self.assertEqual(second.custom_budget_balance, 10000 - first.custom_total_headcount_cost - cost)
		self.assertLess(second.custom_budget_balance, 0)
		self.assertTrue(self.budget_messages())
		self.assertTrue(frappe.db.exists("Staffing Plan", second.name))

	def test_cancelled_plans_not_committed(self):
		first = self.make_plan(vacancies=1, submit=True)
		second = self.make_plan(designation=DESIGNATION_2, vacancies=2)
		self.assertEqual(second.custom_budget_committed, first.custom_total_headcount_cost)
		first.cancel()
		second.save()
		self.assertEqual(second.custom_budget_committed, 0)

	def test_zero_budget_amount(self):
		# ERPNext refuses to submit a 0 budget, so zero it after the fact
		zero = self.make_budget(FARM_A, "2027", 1)
		frappe.db.set_value("Budget", zero, "budget_amount", 0)
		frappe.clear_messages()
		plan = self.make_plan(vacancies=2, budget=zero)
		self.assertEqual(plan.custom_budget_balance, -plan.custom_total_headcount_cost)
		self.assertTrue(self.budget_messages())

	def test_no_budget_zeroes_fields(self):
		plan = self.make_plan(vacancies=1)
		plan.custom_budget = None
		plan.save()
		self.assertEqual(
			(plan.custom_budget_amount, plan.custom_budget_committed, plan.custom_budget_balance), (0, 0, 0)
		)

	def test_budget_query_filters_farm_and_year(self):
		other_farm = self.make_budget(FARM_B, "2027", 5000)
		# huge amount: ERPNext rejects a budget below existing 2026 spend
		other_year = self.make_budget(FARM_A, "2026", 10**11)
		rows = budget_mod.budget_query(
			"Budget",
			"",
			"name",
			0,
			100,
			{"company": COMPANY, "farm": FARM_A, "from_date": "2027-01-01", "to_date": "2027-12-31"},
		)
		names = [r[0] for r in rows]
		self.assertIn(self.budget, names)
		self.assertNotIn(other_farm, names)
		self.assertNotIn(other_year, names)
		# without a farm, farm budgets of other farms are included
		rows = budget_mod.budget_query(
			"Budget", "", "name", 0, 100, {"company": COMPANY, "from_date": "2027-01-01", "to_date": "2027-12-31"}
		)
		self.assertIn(other_farm, [r[0] for r in rows])

	def test_position_excludes_own_plan(self):
		first = self.make_plan(vacancies=1, submit=True)
		pos = budget_mod.get_budget_position(self.budget, first.name)
		self.assertEqual(pos, {"amount": 10000, "committed": 0})
