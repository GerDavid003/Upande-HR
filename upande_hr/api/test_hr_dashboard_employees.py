import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from upande_hr.api.hr_dashboard_employees import effective_holiday_lists, effective_shifts


def _active_shift_assignments():
	today = getdate()
	return frappe.get_all(
		"Shift Assignment",
		filters=[
			["docstatus", "=", 1],
			["status", "=", "Active"],
			["start_date", "<=", today],
		],
		or_filters=[["end_date", "is", "not set"], ["end_date", ">=", today]],
		fields=["employee", "shift_type"],
		order_by="creation desc",
		limit=500,
	)


def _employee_row(name):
	return frappe.db.get_value(
		"Employee", name, ["name", "default_shift", "holiday_list"], as_dict=True
	)


class IntegrationTestEffectiveResolvers(IntegrationTestCase):
	def test_empty_input_returns_empty_dict(self):
		self.assertEqual(effective_shifts([]), {})
		self.assertEqual(effective_holiday_lists([]), {})

	def test_active_assignment_wins_over_default_shift(self):
		rows = _active_shift_assignments()
		if not rows:
			self.skipTest("no active shift assignment in site data")
		# first row per employee is the latest by creation
		latest = {}
		for r in rows:
			latest.setdefault(r.employee, r.shift_type)
		employee, shift_type = next(iter(latest.items()))
		self.assertEqual(
			effective_shifts([_employee_row(employee)])[employee], (shift_type, False)
		)

	def test_no_active_assignment_falls_back_to_default_shift(self):
		active = {r.employee for r in _active_shift_assignments()}
		candidates = frappe.get_all(
			"Employee",
			filters=[["default_shift", "is", "set"]],
			fields=["name", "default_shift", "holiday_list"],
			limit=200,
		)
		row = next((c for c in candidates if c.name not in active), None)
		if not row:
			self.skipTest("no employee with default shift and no active assignment")
		self.assertEqual(effective_shifts([row])[row.name], (row.default_shift, True))

	def test_no_assignment_and_no_default_is_none(self):
		active = {r.employee for r in _active_shift_assignments()}
		candidates = frappe.get_all(
			"Employee",
			filters=[["default_shift", "is", "not set"]],
			fields=["name", "default_shift", "holiday_list"],
			limit=200,
		)
		row = next((c for c in candidates if c.name not in active), None)
		if not row:
			self.skipTest("no employee without default shift or active assignment")
		self.assertEqual(effective_shifts([row])[row.name], (None, False))

	def test_cancelled_holiday_assignment_is_ignored(self):
		row, holiday_list = self._employee_without_assignments_and_a_list()
		self._insert_assignment(row.name, holiday_list, docstatus=2)
		self.assertEqual(effective_holiday_lists([row])[row.name], row.holiday_list)

	def test_current_holiday_assignment_returns_list_name(self):
		today = getdate()
		current_lists = {
			h.name
			for h in frappe.get_all(
				"Holiday List",
				filters=[["from_date", "<=", today]],
				or_filters=[["to_date", "is", "not set"], ["to_date", ">=", today]],
				fields=["name"],
			)
		}
		rows = frappe.get_all(
			"Holiday List Assignment",
			filters=[["applicable_for", "=", "Employee"], ["docstatus", "=", 1]],
			fields=["assigned_to", "holiday_list"],
			order_by="creation desc",
		)
		latest_current = {}
		for r in rows:
			if r.holiday_list in current_lists:
				latest_current.setdefault(r.assigned_to, r.holiday_list)
		for employee, holiday_list in latest_current.items():
			row = _employee_row(employee)
			if row:
				self.assertEqual(
					effective_holiday_lists([row])[employee], holiday_list
				)
				return
		self.skipTest("no employee with a current submitted holiday assignment")

	def test_expired_holiday_list_falls_back(self):
		row, _ = self._employee_without_assignments_and_a_list()
		expired = frappe.get_all(
			"Holiday List",
			filters=[["to_date", "<", getdate()], ["name", "!=", row.holiday_list or ""]],
			pluck="name",
			limit=1,
		)
		if not expired:
			self.skipTest("no expired Holiday List in site data")
		self._insert_assignment(row.name, expired[0], docstatus=1)
		self.assertEqual(effective_holiday_lists([row])[row.name], row.holiday_list)

	def _employee_without_assignments_and_a_list(self):
		"""Employee with no Holiday List Assignment at all, plus a Holiday List covering today."""
		assigned = set(
			frappe.get_all("Holiday List Assignment", pluck="assigned_to")
		)
		candidates = frappe.get_all(
			"Employee", fields=["name", "default_shift", "holiday_list"], limit=500
		)
		row = next((c for c in candidates if c.name not in assigned), None)
		# Must cover today, so only the docstatus filter can exclude it.
		covering = frappe.get_all(
			"Holiday List",
			filters=[
				["from_date", "<=", getdate()],
				["name", "!=", (row.holiday_list if row else None) or ""],
			],
			or_filters=[["to_date", "is", "not set"], ["to_date", ">=", getdate()]],
			pluck="name",
			limit=1,
		)
		holiday_list = covering[0] if covering else None
		if not row or not holiday_list:
			self.skipTest("no suitable Employee/Holiday List in site data")
		return row, holiday_list

	def _insert_assignment(self, employee, holiday_list, docstatus):
		# Raw insert bypasses submit/overlap validation; rolled back in tearDown.
		frappe.db.savepoint("hda_fixture")
		self.addCleanup(frappe.db.rollback, save_point="hda_fixture")
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Employee",
				"assigned_to": employee,
				"holiday_list": holiday_list,
				"docstatus": docstatus,
			}
		).db_insert()
