import frappe
from frappe.utils import add_days, today
from hrms.hr.doctype.attendance_request.test_attendance_request import get_employee
from hrms.hr.doctype.leave_period.test_leave_period import create_leave_period
from hrms.hr.doctype.leave_policy.test_leave_policy import create_leave_policy
from hrms.hr.doctype.leave_type.test_leave_type import create_leave_type
from hrms.tests.utils import HRMSTestSuite

from upande_hr.contracts.leave_setup import get_setup_context, setup_contract_and_leave
from upande_hr.upande_hr.doctype.employee_contract.employee_contract import confirm_as_permanent
from upande_hr.upande_hr.doctype.employee_contract.test_employee_contract import make_contract

LEAVE_TYPE = "UHR Setup Leave"


class TestLeaveSetup(HRMSTestSuite):
	def setUp(self):
		super().setUp()
		for name in ("Contract", "Permanent"):
			if not frappe.db.exists("Employment Type", name):
				frappe.get_doc({"doctype": "Employment Type", "employee_type_name": name}).insert()
		self.employee = get_employee()
		self.emp = self.employee.name
		self.company = self.employee.company
		frappe.db.set_value(
			"Employee",
			self.emp,
			{"date_of_joining": "2026-01-01", "status": "Active", "final_confirmation_date": None},
		)
		frappe.db.delete("Employee Contract", {"employee": self.emp})
		frappe.db.delete("Leave Policy Assignment", {"employee": self.emp})
		frappe.db.delete("Leave Allocation", {"employee": self.emp})
		create_leave_type(leave_type_name=LEAVE_TYPE, is_carry_forward=0)
		policy = create_leave_policy(leave_type=LEAVE_TYPE, annual_allocation=12)
		policy.insert()
		policy.submit()
		self.policy = policy.name
		frappe.db.delete("Leave Period", {"company": self.company})
		self.period = create_leave_period("2026-01-01", "2026-12-31", self.company).name

	def make_lpa(self, from_date, to_date):
		doc = frappe.get_doc(
			{
				"doctype": "Leave Policy Assignment",
				"employee": self.emp,
				"leave_policy": self.policy,
				"assignment_based_on": "",
				"effective_from": from_date,
				"effective_to": to_date,
			}
		)
		doc.insert()
		doc.submit()
		return doc

	def ctx(self, **kw):
		return get_setup_context(self.emp, **kw)

	def test_context_new_employee_needs_both(self):
		c = self.ctx()
		self.assertTrue(c["needs_contract"])
		self.assertTrue(c["needs_leave"])
		self.assertEqual(c["default_basis"], "Contract Dates")
		self.assertEqual(c["basis_options"], ["Contract Dates", "Leave Period"])

	def test_context_confirmation_date_without_contract_does_not_need_contract(self):
		frappe.db.set_value("Employee", self.emp, "final_confirmation_date", "2026-02-01")
		self.assertFalse(self.ctx()["needs_contract"])

	def test_context_expired_lpa_needs_leave(self):
		frappe.db.set_value("Employee", self.emp, "date_of_joining", add_days(today(), -400))
		lpa = self.make_lpa(add_days(today(), -300), add_days(today(), -1))
		self.assertTrue(self.ctx()["needs_leave"])
		frappe.db.delete("Leave Policy Assignment", {"name": lpa.name})
		frappe.db.delete("Leave Allocation", {"employee": self.emp})
		self.make_lpa(add_days(today(), -300), today())
		self.assertFalse(self.ctx()["needs_leave"])

	def test_context_future_joiner_with_lpa_does_not_need_leave(self):
		doj = add_days(today(), 30)
		frappe.db.set_value("Employee", self.emp, "date_of_joining", doj)
		self.make_lpa(doj, add_days(doj, 364))
		self.assertFalse(self.ctx()["needs_leave"])

	def _renewal(self):
		make_contract(self.emp, "2026-01-01", "2026-03-31")
		return make_contract(self.emp, "2026-04-01", "2026-06-30")

	def test_context_renewal_gap_after_current_lpa(self):
		renewal = self._renewal()
		self.make_lpa("2026-01-01", "2026-04-30")
		c = self.ctx(event="renewal", contract=renewal.name)
		self.assertEqual(str(c["proposed_from"]), "2026-05-01")
		self.assertEqual(str(c["proposed_to"]), "2026-06-30")
		self.assertTrue(c["needs_leave"])
		self.assertEqual(c["default_basis"], "Contract Dates")
		self.assertFalse(c["needs_contract"])

	def test_context_renewal_fully_covered(self):
		renewal = self._renewal()
		self.make_lpa("2026-01-01", "2026-12-31")
		self.assertFalse(self.ctx(event="renewal", contract=renewal.name)["needs_leave"])

	def _confirmed(self):
		c = make_contract(self.emp, "2026-01-01", "2026-06-30")
		confirm_as_permanent(c.name, "2026-04-01", "Permanent")
		return c

	def test_context_confirmation_to_end_of_leave_period(self):
		c = self._confirmed()
		ctx = self.ctx(event="confirmation", contract=c.name)
		self.assertEqual(str(ctx["proposed_from"]), "2026-04-01")
		self.assertEqual(str(ctx["proposed_to"]), "2026-12-31")
		self.assertEqual(ctx["basis_options"][0], "Confirmation Date")
		self.assertEqual(ctx["default_basis"], "Leave Period")
		self.assertEqual(ctx["default_leave_period"], self.period)

	def test_context_confirmation_without_leave_period(self):
		c = self._confirmed()
		frappe.db.delete("Leave Period", {"company": self.company})
		ctx = self.ctx(event="confirmation", contract=c.name)
		self.assertEqual(str(ctx["proposed_to"]), "2027-03-31")
		self.assertIsNone(ctx["default_leave_period"])

	def test_setup_creates_and_submits_both(self):
		res = setup_contract_and_leave(
			self.emp,
			{"employment_type": "Contract", "start_date": "2026-01-01", "duration_months": 3},
			{
				"leave_policy": self.policy,
				"basis": "Contract Dates",
				"effective_from": "2026-01-01",
				"effective_to": "2026-03-31",
			},
		)
		c = frappe.get_doc("Employee Contract", res["contract"])
		self.assertEqual((c.docstatus, c.status, str(c.end_date)), (1, "Active", "2026-03-31"))
		lpa = frappe.get_doc("Leave Policy Assignment", res["leave_policy_assignment"])
		self.assertEqual(lpa.docstatus, 1)
		self.assertFalse(lpa.assignment_based_on)
		self.assertEqual((str(lpa.effective_from), str(lpa.effective_to)), ("2026-01-01", "2026-03-31"))
		self.assertEqual(str(frappe.db.get_value("Employee", self.emp, "contract_end_date")), "2026-03-31")

	def test_setup_leave_period_basis(self):
		res = setup_contract_and_leave(
			self.emp,
			None,
			{"leave_policy": self.policy, "basis": "Leave Period", "leave_period": self.period},
		)
		self.assertIsNone(res["contract"])
		lpa = frappe.get_doc("Leave Policy Assignment", res["leave_policy_assignment"])
		self.assertEqual(lpa.assignment_based_on, "Leave Period")
		self.assertEqual((str(lpa.effective_from), str(lpa.effective_to)), ("2026-01-01", "2026-12-31"))

	def test_joining_date_basis_not_offered(self):
		self.assertNotIn("Joining Date", self.ctx()["basis_options"])
		c = make_contract(self.emp, "2026-01-01", "2026-03-31", employment_type="Contract")
		d = frappe.get_doc(
			{"doctype": "Employee Contract", "employee": self.emp, "employment_type": "Contract",
			 "previous_contract": c.name, "start_date": "2026-04-01", "end_date": "2026-06-30"}
		).insert()
		d.submit()
		self.assertNotIn("Joining Date", self.ctx(event="renewal", contract=d.name)["basis_options"])
		confirm_as_permanent(d.name, "2026-07-01", "Permanent")
		self.assertEqual(
			self.ctx(event="confirmation", contract=d.name)["basis_options"], ["Confirmation Date", "Leave Period"]
		)

	def test_setup_joining_date_basis_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			setup_contract_and_leave(self.emp, None, {"leave_policy": self.policy, "basis": "Joining Date"})
		self.assertFalse(frappe.db.exists("Leave Policy Assignment", {"employee": self.emp}))

	def test_setup_is_atomic_on_lpa_failure(self):
		self.make_lpa("2026-01-01", "2026-12-31")
		with self.assertRaises(frappe.ValidationError):
			setup_contract_and_leave(
				self.emp,
				{"employment_type": "Contract", "start_date": "2026-01-01", "duration_months": 3},
				{
					"leave_policy": self.policy,
					"basis": "Contract Dates",
					"effective_from": "2026-01-01",
					"effective_to": "2026-03-31",
				},
			)
		self.assertFalse(frappe.db.exists("Employee Contract", {"employee": self.emp}))

	def test_setup_requires_contract_or_leave(self):
		with self.assertRaises(frappe.ValidationError):
			setup_contract_and_leave(self.emp, None, None)

	def test_reassign_after_expiry(self):
		self.make_lpa("2026-01-01", "2026-03-31")
		res = setup_contract_and_leave(
			self.emp,
			None,
			{
				"leave_policy": self.policy,
				"basis": "Contract Dates",
				"effective_from": "2026-04-01",
				"effective_to": "2026-06-30",
			},
		)
		self.assertTrue(res["leave_policy_assignment"])

	def test_context_contract_of_other_employee_rejected(self):
		renewal = self._renewal()
		other = frappe.db.get_value("Employee", {"name": ("!=", self.emp)}, "name")
		if not other:
			other = frappe.get_doc(
				{**self.employee.as_dict(), "name": None, "first_name": "UHR Other", "employee_name": None}
			).insert().name
		with self.assertRaises(frappe.ValidationError):
			get_setup_context(other, event="renewal", contract=renewal.name)

	def test_context_unknown_event_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self.ctx(event="bogus")

	def test_setup_unknown_basis_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			setup_contract_and_leave(self.emp, None, {"leave_policy": self.policy, "basis": "Bogus"})

	def test_context_confirmation_outside_periods_defaults_to_confirmation_date(self):
		c = make_contract(self.emp, "2026-01-01", "2027-12-31")
		confirm_as_permanent(c.name, "2027-06-01", "Permanent")
		ctx = self.ctx(event="confirmation", contract=c.name)
		self.assertIsNone(ctx["default_leave_period"])
		self.assertEqual(ctx["default_basis"], "Confirmation Date")

	def test_context_renewal_outside_periods_has_no_default_period(self):
		make_contract(self.emp, "2026-07-01", "2026-12-31")
		renewal = make_contract(self.emp, "2027-01-01", "2027-06-30")
		ctx = self.ctx(event="renewal", contract=renewal.name)
		self.assertIsNone(ctx["default_leave_period"])

	def test_context_confirmation_overlapping_lpa_defaults_to_confirmation_date(self):
		c = self._confirmed()
		lpa = self.make_lpa("2026-01-01", "2026-05-31")
		ctx = self.ctx(event="confirmation", contract=c.name)
		self.assertEqual(str(ctx["proposed_from"]), "2026-06-01")
		self.assertEqual(ctx["default_basis"], "Confirmation Date")
		self.assertEqual(ctx["lpas"][0]["name"], lpa.name)

	def test_context_setup_confirmed_expired_lpa_does_not_default_to_contract_dates(self):
		self._confirmed()
		self.make_lpa("2025-01-01", "2025-12-31")
		ctx = self.ctx()
		self.assertEqual(ctx["default_basis"], "Leave Period")
		self.assertEqual(ctx["default_leave_period"], self.period)

	def test_context_setup_confirmed_no_usable_period_has_empty_dates(self):
		self._confirmed()
		self.make_lpa("2026-01-01", "2026-03-31")
		ctx = self.ctx()
		self.assertEqual(ctx["default_basis"], "Contract Dates")
		self.assertIsNone(ctx["proposed_from"])
		self.assertIsNone(ctx["proposed_to"])

	def test_setup_from_after_to_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			setup_contract_and_leave(
				self.emp,
				None,
				{
					"leave_policy": self.policy,
					"basis": "Contract Dates",
					"effective_from": "2026-07-01",
					"effective_to": "2026-06-30",
				},
			)

	def test_error_messages_escape_client_values(self):
		with self.assertRaises(frappe.ValidationError):
			self.ctx(event="<img src=x>")
		self.assertNotIn("<img", frappe.local.message_log[-1]["message"])
