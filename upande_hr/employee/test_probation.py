# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Probation tab on Employee: the period is in months, the end date is derived on save and
can't be set directly.

Run: bench --site kentrout.local run-tests --module upande_hr.employee.test_probation
"""

import json
import os
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from upande_hr.employee.probation import END_DATE, PERIOD_MONTHS, START_DATE, calculate_end_date
from upande_hr.patches.v1_1 import probation_days_to_months as days_patch

JOINED = "2026-02-01"


class TestProbation(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("probation_test")
		frappe.set_user("Administrator")
		self.company = frappe.db.get_value("Company", {}, "name", order_by="creation")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="probation_test")

	def make_employee(self, **values):
		doc = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": f"_Test Probation {frappe.generate_hash(length=5)}",
				"gender": frappe.db.get_value("Gender", {}, "name"),
				"date_of_birth": "1990-01-01",
				"date_of_joining": JOINED,
				"company": self.company,
				"status": "Active",
				**values,
			}
		)
		return doc.insert()

	def end_date(self, employee):
		value = frappe.db.get_value("Employee", employee, END_DATE)
		return getdate(value) if value else None

	def test_rule_is_inclusive(self):
		self.assertEqual(calculate_end_date("2026-01-01", 3), getdate("2026-03-31"))
		self.assertEqual(calculate_end_date("2026-01-01", 1), getdate("2026-01-31"))
		self.assertEqual(calculate_end_date("2026-01-15", 6), getdate("2026-07-14"))
		self.assertEqual(calculate_end_date("2026-03-01", 12), getdate("2027-02-28"))
		self.assertIsNone(calculate_end_date(None, 3))
		self.assertIsNone(calculate_end_date("2026-01-01", 0))
		self.assertIsNone(calculate_end_date("2026-01-01", None))

	def test_month_end_clamping(self):
		"""add_months clamps to the shorter month's last day, then the rule takes a day off."""
		from frappe.utils import add_months

		self.assertEqual(add_months(getdate("2026-01-31"), 1), getdate("2026-02-28"))
		self.assertEqual(calculate_end_date("2026-01-31", 1), getdate("2026-02-27"))
		# 28, 29, 30 and 31 Jan all clamp to 28 Feb, so all end 27 Feb.
		for day in (28, 29, 30):
			self.assertEqual(calculate_end_date(f"2026-01-{day}", 1), getdate("2026-02-27"))
		# Leap year: 31 Jan + 1 month = 29 Feb, ends 28 Feb.
		self.assertEqual(calculate_end_date("2028-01-31", 1), getdate("2028-02-28"))
		# Clamping only happens in the landing month: 31 Jan + 3 months = 30 Apr, ends 29 Apr.
		self.assertEqual(calculate_end_date("2026-01-31", 3), getdate("2026-04-29"))

	def test_end_date_from_explicit_start(self):
		emp = self.make_employee(**{START_DATE: "2026-01-01", PERIOD_MONTHS: 3})
		self.assertEqual(self.end_date(emp.name), getdate("2026-03-31"))

	def test_falls_back_to_date_of_joining(self):
		emp = self.make_employee(**{PERIOD_MONTHS: 3})
		# 1 Feb + 3 months = 1 May, minus a day
		self.assertEqual(self.end_date(emp.name), getdate("2026-04-30"))

	def test_blank_without_period(self):
		emp = self.make_employee(**{START_DATE: "2026-01-01"})
		self.assertIsNone(self.end_date(emp.name))

		# Clearing the period on an employee who had one blanks the end date again.
		emp.set(PERIOD_MONTHS, 1)
		emp.save()
		self.assertEqual(self.end_date(emp.name), getdate("2026-01-31"))
		emp.set(PERIOD_MONTHS, None)
		emp.save()
		self.assertIsNone(self.end_date(emp.name))

	def test_blank_without_any_start_and_no_error(self):
		# date_of_joining is mandatory on the form, so exercise the hook directly.
		from upande_hr.employee.probation import set_probation_end_date

		doc = frappe.new_doc("Employee")
		doc.set(PERIOD_MONTHS, 3)
		doc.set(END_DATE, "2026-12-31")
		set_probation_end_date(doc)
		self.assertIsNone(doc.get(END_DATE))

	def test_recalculated_when_period_changes(self):
		emp = self.make_employee(**{START_DATE: "2026-01-01", PERIOD_MONTHS: 3})
		emp.set(PERIOD_MONTHS, 6)
		emp.save()
		self.assertEqual(self.end_date(emp.name), getdate("2026-06-30"))

	def test_recalculated_when_date_of_joining_changes(self):
		emp = self.make_employee(**{PERIOD_MONTHS: 1})
		self.assertEqual(self.end_date(emp.name), getdate("2026-02-28"))
		emp.date_of_joining = "2026-03-01"
		emp.save()
		self.assertEqual(self.end_date(emp.name), getdate("2026-03-31"))

	def test_start_date_wins_over_date_of_joining(self):
		emp = self.make_employee(**{START_DATE: "2026-04-01", PERIOD_MONTHS: 1})
		emp.date_of_joining = "2026-03-01"
		emp.save()
		self.assertEqual(self.end_date(emp.name), getdate("2026-04-30"))

	def test_end_date_cannot_be_set_through_api(self):
		emp = self.make_employee(**{START_DATE: "2026-01-01", PERIOD_MONTHS: 3})

		frappe.client.set_value("Employee", emp.name, END_DATE, "2030-01-01")
		self.assertEqual(self.end_date(emp.name), getdate("2026-03-31"))

		doc = frappe.get_doc("Employee", emp.name).as_dict()
		doc[END_DATE] = "2030-01-01"
		frappe.client.save(doc)
		self.assertEqual(self.end_date(emp.name), getdate("2026-03-31"))

		# On insert too, and with no period it stays blank.
		other = self.make_employee(**{END_DATE: "2030-01-01"})
		self.assertIsNone(self.end_date(other.name))

	def test_negative_period_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self.make_employee(**{PERIOD_MONTHS: -1})

		emp = self.make_employee(**{PERIOD_MONTHS: 3})
		emp.set(PERIOD_MONTHS, -1)
		with self.assertRaises(frappe.ValidationError):
			emp.save()

	def test_zero_period_means_not_set(self):
		# Int is stored NOT NULL DEFAULT 0: every employee without a period carries 0, so it
		# can't be an error or no existing employee could be saved.
		emp = self.make_employee(**{START_DATE: "2026-01-01", PERIOD_MONTHS: 0})
		self.assertIsNone(self.end_date(emp.name))

	def test_over_six_months_warns_but_saves(self):
		with patch("frappe.msgprint") as msgprint:
			emp = self.make_employee(**{START_DATE: "2026-01-01", PERIOD_MONTHS: 6})
			msgprint.assert_not_called()

			emp.set(PERIOD_MONTHS, 9)
			emp.save()
			msgprint.assert_called_once()
			self.assertIn(
				"Kenyan law allows 6 months, extendable once to 12 by agreement", msgprint.call_args[0][0]
			)
			self.assertEqual(msgprint.call_args.kwargs["indicator"], "orange")
			self.assertEqual(self.end_date(emp.name), getdate("2026-09-30"))

			# Not repeated on every later save, only when the period changes.
			msgprint.reset_mock()
			emp.save()
			msgprint.assert_not_called()

		with patch("frappe.msgprint") as msgprint:
			emp = self.make_employee(**{PERIOD_MONTHS: 12})
			msgprint.assert_called_once()
			self.assertEqual(self.end_date(emp.name), getdate("2027-01-31"))

	def test_over_twelve_months_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self.make_employee(**{PERIOD_MONTHS: 13})

		emp = self.make_employee(**{PERIOD_MONTHS: 12})
		emp.set(PERIOD_MONTHS, 13)
		with self.assertRaises(frappe.ValidationError):
			emp.save()

	# --- days -> months -----------------------------------------------------------

	def test_days_field_is_gone_after_migrate(self):
		self.assertFalse(frappe.get_meta("Employee").has_field(days_patch.DAYS))
		self.assertFalse(frappe.db.exists("Custom Field", days_patch.DAYS_FIELD))
		self.assertTrue(frappe.get_meta("Employee").has_field(PERIOD_MONTHS))
		self.assertEqual(
			frappe.db.get_value("Custom Field", f"Employee-{END_DATE}", "insert_after"), PERIOD_MONTHS
		)
		self.assertIn(
			"upande_hr.patches.v1_1.probation_days_to_months", frappe.get_all("Patch Log", pluck="patch")
		)

		app = frappe.get_app_path("upande_hr")
		with open(os.path.join(app, "fixtures", "custom_field.json")) as f:
			fixture = {row["name"]: row for row in json.load(f)}
		self.assertNotIn(days_patch.DAYS_FIELD, fixture)
		self.assertEqual(fixture[f"Employee-{END_DATE}"]["insert_after"], PERIOD_MONTHS)
		self.assertEqual(fixture[f"Employee-{PERIOD_MONTHS}"]["label"], "Probation Period (in months)")
		self.assertNotIn(days_patch.DAYS_FIELD, json.dumps(frappe.get_hooks("fixtures")))

	def test_patch_converts_multiples_of_30_and_logs_the_rest(self):
		if not frappe.db.has_column("Employee", days_patch.DAYS):
			# Frappe keeps a removed field's column; a site that never had it can't run this.
			self.skipTest("tabEmployee has no custom_probation_period_days column")

		frappe.db.sql(f"update `tabEmployee` set `{days_patch.DAYS}` = 0")
		three = self.make_employee(**{START_DATE: "2026-01-01"})
		joined = self.make_employee()
		odd = self.make_employee(**{START_DATE: "2026-01-01"})
		too_long = self.make_employee()
		none = self.make_employee()
		for emp, days in ((three, 90), (joined, 180), (odd, 45), (too_long, 390)):
			frappe.db.sql(
				f"update `tabEmployee` set `{days_patch.DAYS}` = %s, `{END_DATE}` = %s where name = %s",
				(days, "2026-06-14" if emp is odd else None, emp.name),
			)
		# The Custom Field as live has it before the patch (no DDL: the column is already there).
		field = frappe.new_doc("Custom Field")
		field.update(
			{
				"name": days_patch.DAYS_FIELD,
				"dt": "Employee",
				"fieldname": days_patch.DAYS,
				"fieldtype": "Int",
				"label": "Probation Period (in days)",
				"insert_after": START_DATE,
			}
		)
		field.db_insert()
		logs_before = frappe.db.count("Error Log", {"method": days_patch.ERROR_TITLE})

		dry = days_patch.convert(dry_run=True)
		self.assertTrue(frappe.db.exists("Custom Field", days_patch.DAYS_FIELD))
		self.assertEqual(frappe.db.get_value("Employee", three.name, PERIOD_MONTHS), 0)

		result = days_patch.convert()
		self.assertEqual(dry, result)
		converted = {name: (days, months, end) for name, _n, days, months, end in result["converted"]}
		self.assertEqual(
			converted,
			{three.name: (90, 3, getdate("2026-03-31")), joined.name: (180, 6, getdate("2026-07-31"))},
		)
		self.assertEqual(
			{name: days for name, _n, days in result["not_converted"]}, {odd.name: 45, too_long.name: 390}
		)
		self.assertNotIn(none.name, converted)

		def stored(name):
			months, end = frappe.db.get_value("Employee", name, [PERIOD_MONTHS, END_DATE])
			return months, getdate(end) if end else None

		self.assertEqual(stored(three.name), (3, getdate("2026-03-31")))
		self.assertEqual(stored(joined.name), (6, getdate("2026-07-31")))  # from date of joining
		self.assertEqual(stored(odd.name), (0, getdate("2026-06-14")))  # left as it was
		self.assertEqual(stored(too_long.name)[0], 0)

		[log] = frappe.get_all(
			"Error Log",
			filters={"method": days_patch.ERROR_TITLE},
			fields=["error"],
			order_by="creation desc",
			limit=1,
		)
		self.assertEqual(frappe.db.count("Error Log", {"method": days_patch.ERROR_TITLE}), logs_before + 1)
		self.assertIn(f"{odd.name}\t{odd.employee_name}\t45", log.error)
		self.assertIn(f"{too_long.name}\t{too_long.employee_name}\t390", log.error)
		self.assertNotIn(three.name, log.error)

		self.assertFalse(frappe.db.exists("Custom Field", days_patch.DAYS_FIELD))
		# A second run (field gone, orphan column still there) does nothing.
		self.assertEqual(days_patch.convert(), {"converted": [], "not_converted": []})
		self.assertEqual(frappe.db.count("Error Log", {"method": days_patch.ERROR_TITLE}), logs_before + 1)
