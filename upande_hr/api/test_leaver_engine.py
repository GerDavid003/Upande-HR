import time
from datetime import date

import frappe
from frappe.tests import IntegrationTestCase

from upande_hr.api.leaver_engine import BASES, exit_info, records_start, tenure_years, turnover


def _scalar(sql, **params):
	return frappe.db.sql(sql, params)[0][0]


def _day(value):
	return frappe.utils.getdate(value) if value else None


class IntegrationTestLeaverEngine(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.leavers = frappe.get_all(
			"Employee",
			filters={"status": ["in", ["Left", "Inactive"]]},
			fields=["name", "relieving_date", "date_of_joining"],
			limit=0,
		)
		cls.info = exit_info(cls.leavers)

	def _by_basis(self, basis):
		return [n for n, v in self.info.items() if v["basis"] == basis]

	def test_every_leaver_one_basis(self):
		self.assertEqual(set(self.info), {e["name"] for e in self.leavers})
		for v in self.info.values():
			self.assertIn(v["basis"], BASES)

	def test_recorded_count(self):
		expected = _scalar(
			"select count(*) from `tabEmployee` where status in ('Left','Inactive') and relieving_date is not null"
		)
		self.assertEqual(len(self._by_basis("recorded")), expected)

	def test_estimated_uses_latest_source(self):
		names = self._by_basis("estimated")[:20]
		if not names:
			self.skipTest("no estimated leavers")
		for n in names:
			sources = {
				"checkin": _scalar("select max(date(time)) from `tabEmployee Checkin` where employee=%(n)s", n=n),
				"attendance": _scalar(
					"""select max(attendance_date) from `tabAttendance` where employee=%(n)s and docstatus=1
					and status in ('Present','Half Day','Work From Home')""",
					n=n,
				),
				"salary_slip": _scalar(
					"select max(end_date) from `tabSalary Slip` where employee=%(n)s and docstatus=1", n=n
				),
			}
			sources = {k: _day(v) for k, v in sources.items() if v}
			latest = max(sources.values())
			self.assertEqual(self.info[n]["exit_date"], latest)
			self.assertEqual(sources[self.info[n]["source"]], latest)

	def test_before_records_have_no_activity(self):
		names = self._by_basis("before_records")[:50]
		if not names:
			self.skipTest("no before-records leavers")
		for n in names:
			self.assertIsNone(self.info[n]["exit_date"])
			self.assertEqual(_scalar("select count(*) from `tabEmployee Checkin` where employee=%(n)s", n=n), 0)
			self.assertEqual(
				_scalar(
					"""select count(*) from `tabAttendance` where employee=%(n)s and docstatus=1
					and status in ('Present','Half Day','Work From Home')""",
					n=n,
				),
				0,
			)
			self.assertEqual(
				_scalar("select count(*) from `tabSalary Slip` where employee=%(n)s and docstatus=1", n=n), 0
			)

	def test_setting_relieving_date_makes_recorded(self):
		names = self._by_basis("estimated")
		if not names:
			self.skipTest("no estimated leavers")
		frappe.db.savepoint("leaver_engine")
		try:
			frappe.db.set_value("Employee", names[0], "relieving_date", "2026-03-15", update_modified=False)
			rows = frappe.get_all(
				"Employee", filters={"name": names[0]}, fields=["name", "relieving_date"], limit=0
			)
			result = exit_info(rows)[names[0]]
			self.assertEqual(result["basis"], "recorded")
			self.assertEqual(result["exit_date"], date(2026, 3, 15))
			self.assertEqual(result["source"], "relieving_date")
		finally:
			frappe.db.rollback(save_point="leaver_engine")

	def test_records_start(self):
		mins = [
			_scalar("select min(attendance_date) from `tabAttendance` where docstatus=1"),
			_scalar("select min(date(time)) from `tabEmployee Checkin`"),
			_scalar("select min(start_date) from `tabSalary Slip` where docstatus=1"),
		]
		self.assertEqual(records_start(), min(_day(m) for m in mins if m))

	def test_tenure_years(self):
		self.assertEqual(round(tenure_years(date(2020, 1, 1), date(2026, 1, 1)), 1), 6.0)

	def test_turnover_identity(self):
		active = frappe.get_all(
			"Employee",
			filters={"status": "Active", "date_of_joining": ["<=", "2026-12-10"]},
			fields=["name", "date_of_joining"],
			limit=0,
		)
		t = turnover("2026-01-01", "2026-12-10", active, self.leavers, self.info, records_start())
		self.assertEqual(t["exits"], t["recorded"] + t["estimated"])
		self.assertGreater(t["avg_headcount"], 0)
		self.assertEqual(t["rate"], round(t["exits"] / t["avg_headcount"] * 100, 1))

	def test_turnover_zero_headcount(self):
		t = turnover("2026-01-01", "2026-02-01", [], [], {}, None)
		self.assertEqual(t["exits"], 0)
		self.assertIsNone(t["rate"])

	def test_speed(self):
		start = time.perf_counter()
		exit_info(self.leavers)
		self.assertLess(time.perf_counter() - start, 0.8)
