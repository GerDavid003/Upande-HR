import time

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, getdate, nowdate

from upande_hr.api.leave_balance_engine import days_in_range
from upande_hr.api.leave_days import expand_leave_days
from upande_hr.api import hr_dashboard_testing as T

HR = T.HR
FIELDS = ["name", "employee", "company", "leave_type", "from_date", "to_date", "total_leave_days", "half_day_date"]
PERIOD_START = str(T.leave_period_start())


def _approved(from_date, to_date):
	return frappe.get_all(
		"Leave Application",
		filters={
			"docstatus": 1,
			"status": "Approved",
			"from_date": ["<=", to_date],
			"to_date": [">=", from_date],
		},
		fields=FIELDS,
		limit_page_length=0,
	)


class IntegrationTestLeaveDays(IntegrationTestCase):
	def setUp(self):
		T.as_hr()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _assert_sums_match(self, rows, from_date, to_date):
		expanded = expand_leave_days(rows, from_date, to_date)
		expected = days_in_range(rows, from_date, to_date)
		for row in rows:
			name = row["name"]
			self.assertLessEqual(
				abs(sum(expanded[name].values()) - expected[name]), 0.01, f"{name}: day sum != days_in_range"
			)

	def test_sums_equal_days_in_range_leave_period(self):
		rows = _approved(PERIOD_START, nowdate())
		self.assertTrue(rows, "no approved applications to test against")
		self._assert_sums_match(rows, PERIOD_START, nowdate())

	def test_sums_equal_days_in_range_straddlers(self):
		start, end = (getdate(d) for d in T.last_month())
		rows = _approved(start, end)
		straddlers = [r for r in rows if getdate(r["from_date"]) < start or getdate(r["to_date"]) > end]
		self.assertTrue(straddlers, "no application straddles the range")
		self._assert_sums_match(rows, start, end)

	def test_dates_inside_range_only(self):
		start, end = (getdate(d) for d in T.last_month())
		expanded = expand_leave_days(_approved(start, end), start, end)
		for name, days in expanded.items():
			for day, value in days.items():
				self.assertTrue(start <= day <= end, f"{name}: {day} outside range")
				self.assertGreater(value, 0)

	def test_skips_holidays_when_not_included(self):
		from upande_hr.utils.holiday_compat import get_holiday_list_ranges_for_employees, get_holidays_in_ranges_map

		no_holiday_types = {
			t.name for t in frappe.get_all("Leave Type", filters={"include_holiday": 0}, fields=["name"])
		}
		rows = [r for r in _approved(PERIOD_START, nowdate()) if r["leave_type"] in no_holiday_types]
		ranges = get_holiday_list_ranges_for_employees(
			{r["employee"]: r["company"] for r in rows}, PERIOD_START, nowdate()
		)
		holidays = get_holidays_in_ranges_map(ranges)
		expanded = expand_leave_days(rows, PERIOD_START, nowdate())

		checked = 0
		for row in rows:
			start, end = max(getdate(row["from_date"]), getdate(PERIOD_START)), min(
				getdate(row["to_date"]), getdate(nowdate())
			)
			if start == end:
				continue
			for entry in holidays.get(row["employee"], []):
				if start < getdate(entry.holiday_date) < end:
					self.assertNotIn(getdate(entry.holiday_date), expanded[row["name"]])
					checked += 1
		if not checked:
			self.skipTest("no holiday falls inside an include_holiday=0 application")

	def test_half_day_counts_half(self):
		start, end = getdate(PERIOD_START), getdate(nowdate())
		rows = [
			r
			for r in _approved(start, end)
			if flt(r["total_leave_days"]) % 1 == 0.5
			and r["half_day_date"]
			and start <= getdate(r["half_day_date"]) <= end
		]
		if not rows:
			self.skipTest("no half-day application with half_day_date inside the range")
		expanded = expand_leave_days(rows, start, end)
		for row in rows:
			self.assertAlmostEqual(expanded[row["name"]].get(getdate(row["half_day_date"])), 0.5, places=2)

	def test_speed_leave_period(self):
		rows = _approved(PERIOD_START, nowdate())
		self.assertTrue(rows)
		# warm the shared caches, then time only the expansion beyond days_in_range
		expand_leave_days(rows, PERIOD_START, nowdate())
		t0 = time.perf_counter()
		expand_leave_days(rows, PERIOD_START, nowdate())
		total = time.perf_counter() - t0
		t0 = time.perf_counter()
		days_in_range(rows, PERIOD_START, nowdate())
		elapsed = total - (time.perf_counter() - t0)
		self.assertLess(elapsed, 1.5, f"expansion took {elapsed:.2f}s")
