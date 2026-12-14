import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, today

from upande_hr.utils import holiday_compat


def _plain(ranges_map):
	return {
		key: [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(r).items()} for r in rows]
		for key, rows in ranges_map.items()
	}


class TestHolidayCompat(IntegrationTestCase):
	def test_fallback_matches_hrms(self):
		try:
			from hrms.utils import holiday_list as hrms_hl

			hrms_hl.get_holiday_list_ranges_for_employees
		except (ImportError, AttributeError):
			self.skipTest("HRMS < 16.20: no upstream implementation to compare against")

		employees = frappe.get_all(
			"Employee", filters={"status": "Active"}, fields=["name", "company"], order_by="name", limit=50
		)
		if not employees:
			self.skipTest("no active employees")
		employee_company_map = {e.name: e.company for e in employees}

		for offset in (0, 365):
			end = add_days(getdate(today()), -offset)
			start = add_days(end, -59)
			expected = hrms_hl.get_holiday_list_ranges_for_employees(employee_company_map, start, end)
			actual = holiday_compat._fallback_get_holiday_list_ranges_for_employees(
				employee_company_map, start, end
			)
			self.assertEqual(_plain(expected), _plain(actual), f"ranges differ for window ending {end}")

			expected_h = hrms_hl.get_holidays_in_ranges_map(expected)
			actual_h = holiday_compat._fallback_get_holidays_in_ranges_map(actual)
			self.assertEqual(expected_h, actual_h, f"holidays differ for window ending {end}")

			expected_h = hrms_hl.get_holidays_in_ranges_map(expected, skip_weekly_offs=True)
			actual_h = holiday_compat._fallback_get_holidays_in_ranges_map(actual, skip_weekly_offs=True)
			self.assertEqual(expected_h, actual_h)

	def test_public_names_resolve(self):
		self.assertTrue(callable(holiday_compat.get_holiday_list_ranges_for_employees))
		self.assertTrue(callable(holiday_compat.get_holidays_in_ranges_map))
