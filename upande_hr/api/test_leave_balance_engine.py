import random
import time

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from hrms.hr.report.employee_leave_balance.employee_leave_balance import get_balance_details

from upande_hr.api.leave_balance_engine import (
	FIGURES,
	compute_balances,
	days_in_range,
	pairs_with_ledger_entries,
)

DEFAULT_FROM = "2026-01-01"


def _active_employees():
	return frappe.get_all("Employee", filters={"status": "Active"}, pluck="name")


def _hrms(pair, from_date, to_date):
	return get_balance_details(
		pair[0], pair[1], frappe._dict(from_date=from_date, to_date=to_date), 2
	)


class IntegrationTestLeaveBalanceEngine(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.employees = _active_employees()

	def _pairs(self, to_date, count, leave_types=None, seed=42):
		pairs = sorted(pairs_with_ledger_entries(self.employees, to_date))
		if leave_types:
			pairs = [p for p in pairs if p[1] in leave_types]
		if not pairs:
			self.skipTest("no matching leave ledger pairs in site data")
		return random.Random(seed).sample(pairs, min(count, len(pairs)))

	def _assert_matches_hrms(self, pairs, from_date, to_date):
		engine = compute_balances(set(pairs), from_date, to_date)
		self.assertEqual(set(engine), set(pairs))
		for pair in pairs:
			expected = _hrms(pair, from_date, to_date)
			self.assertEqual(set(engine[pair]), set(FIGURES))
			for key in FIGURES:
				self.assertAlmostEqual(
					engine[pair][key], expected[key], delta=0.01, msg=f"{pair} {key}"
				)

	def test_matches_hrms_default_range(self):
		to_date = str(getdate())
		self._assert_matches_hrms(self._pairs(to_date, 40), DEFAULT_FROM, to_date)

	def test_matches_hrms_mid_year_range(self):
		from_date, to_date = "2026-06-01", "2026-06-30"
		pairs = self._pairs(to_date, 25)
		straddlers = frappe.db.sql(
			"""select distinct employee, leave_type from `tabLeave Ledger Entry`
			where docstatus = 1 and transaction_type = 'Leave Application' and leaves < 0
			and ((from_date < %(f)s and to_date >= %(f)s) or (from_date <= %(t)s and to_date > %(t)s))""",
			{"f": from_date, "t": to_date},
		)
		active = set(self.employees)
		straddlers = sorted(p for p in map(tuple, straddlers) if p[0] in active)
		if straddlers:
			pairs = list(
				dict.fromkeys(
					pairs + random.Random(42).sample(straddlers, min(15, len(straddlers)))
				)
			)
		self._assert_matches_hrms(pairs, from_date, to_date)

	def test_matches_hrms_across_allocation_boundary(self):
		pairs = self._pairs("2026-01-31", 30, {"Annual Leave", "Prorata Leave"})
		self._assert_matches_hrms(pairs, "2025-12-01", "2026-01-31")

	def test_matches_hrms_single_day(self):
		self._assert_matches_hrms(self._pairs("2026-03-15", 20), "2026-03-15", "2026-03-15")

	def test_excludes_lwp_types(self):
		lwp = set(frappe.get_all("Leave Type", filters={"is_lwp": 1}, pluck="name"))
		pairs = pairs_with_ledger_entries(self.employees, str(getdate()))
		self.assertTrue(pairs)
		self.assertFalse({lt for _, lt in pairs} & lwp)

	def test_days_in_range_matches_taken(self):
		from_date, to_date = "2026-06-01", "2026-06-30"
		pairs = self._pairs(to_date, 20)
		engine = compute_balances(set(pairs), from_date, to_date)
		for employee, leave_type in pairs:
			applications = frappe.get_all(
				"Leave Application",
				filters={
					"employee": employee,
					"leave_type": leave_type,
					"docstatus": 1,
					"status": "Approved",
					"from_date": ["<=", to_date],
					"to_date": [">=", from_date],
				},
				fields=[
					"name",
					"employee",
					"leave_type",
					"from_date",
					"to_date",
					"total_leave_days",
					"half_day",
					"half_day_date",
				],
			)
			encashed = frappe.db.sql(
				"""select coalesce(sum(leaves), 0) from `tabLeave Ledger Entry`
				where docstatus = 1 and transaction_type = 'Leave Encashment'
				and employee = %s and leave_type = %s and from_date >= %s and to_date <= %s""",
				(employee, leave_type, from_date, to_date),
			)[0][0]
			total = sum(days_in_range(applications, from_date, to_date).values())
			self.assertAlmostEqual(
				total, engine[(employee, leave_type)]["leaves_taken"] - -flt_(encashed), delta=0.01,
				msg=f"{employee} {leave_type}",
			)

	def test_speed_annual_leave_all_active(self):
		to_date = getdate()
		pairs = {
			p for p in pairs_with_ledger_entries(self.employees, to_date) if p[1] == "Annual Leave"
		}
		self.assertTrue(pairs)
		start = time.perf_counter()
		compute_balances(pairs, DEFAULT_FROM, to_date)
		elapsed = time.perf_counter() - start
		print(f"\nAnnual Leave, {len(pairs)} pairs: {elapsed:.2f}s")
		self.assertLess(elapsed, 3)


def flt_(value):
	return float(value or 0)
