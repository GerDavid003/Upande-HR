from unittest.mock import patch

import frappe
from frappe.utils import getdate
from hrms.hr.doctype.attendance_request.test_attendance_request import get_employee
from hrms.tests.utils import HRMSTestSuite

from upande_hr.contracts import bulk
from upande_hr.upande_hr.doctype.employee_contract.employee_contract import (
	confirm_as_permanent,
	make_renewal,
)
from upande_hr.upande_hr.doctype.employee_contract.test_employee_contract import make_contract


def make_employee(first_name):
	"""A fresh Active employee, copied from the HRMS test employee for its company."""
	base = get_employee()
	doc = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": first_name,
			"gender": base.gender,
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2020-01-01",
			"company": base.company,
			"status": "Active",
		}
	).insert()
	return doc.name


class TestBulkRenewal(HRMSTestSuite):
	def setUp(self):
		super().setUp()
		for name in ("Seasonal", "Full-time"):
			if not frappe.db.exists("Employment Type", name):
				frappe.get_doc({"doctype": "Employment Type", "employee_type_name": name}).insert()

		self.valid = [make_employee(f"Bulk Valid {i}") for i in range(3)]
		self.left = make_employee("Bulk Left")
		self.confirmed = make_employee("Bulk Confirmed")
		self.renewed = make_employee("Bulk Renewed")

	def seasonal(self, employee, start="2026-01-01", end="2026-01-31"):
		return make_contract(employee, start, end, employment_type="Seasonal")

	def _status(self, name):
		return frappe.db.get_value("Employee Contract", name, "status")

	def mixed_selection(self):
		"""Three valid, one not-latest, one Confirmed, one Left."""
		valid = [self.seasonal(e) for e in self.valid]

		old = self.seasonal(self.renewed)
		d = make_renewal(old.name)
		frappe.get_doc(d).insert().submit()

		confirmed = self.seasonal(self.confirmed)
		confirm_as_permanent(confirmed.name, "2026-02-01", "Full-time")

		left = self.seasonal(self.left)
		frappe.db.set_value("Employee", self.left, "status", "Left")

		return valid, [old, confirmed, left]

	def test_mixed_selection(self):
		valid, invalid = self.mixed_selection()
		result = bulk.renew_contracts([c.name for c in valid + invalid], 1, 1)

		self.assertFalse(result["queued"])
		self.assertEqual(sorted(c["contract"] for c in result["created"]), sorted(c.name for c in valid))
		skipped = {s["contract"]: s["reason"] for s in result["skipped"]}
		self.assertEqual(set(skipped), {c.name for c in invalid})
		old, confirmed, left = invalid
		self.assertIn("latest", skipped[old.name])
		self.assertIn("Confirmed", skipped[confirmed.name])
		self.assertIn("left", skipped[left.name])

		# Nothing was created for the skipped ones; `old` keeps only its earlier renewal.
		def renewals(c):
			return frappe.db.count("Employee Contract", {"previous_contract": c.name, "docstatus": ["<", 2]})

		self.assertEqual(renewals(old), 1)
		self.assertEqual(renewals(confirmed), 0)
		self.assertEqual(renewals(left), 0)

	def test_previous_marked_renewed(self):
		valid, _ = self.mixed_selection()
		result = bulk.renew_contracts([c.name for c in valid], 1, 1)
		for c in valid:
			self.assertEqual(self._status(c.name), "Renewed")
		for row in result["created"]:
			new = frappe.get_doc("Employee Contract", row["renewal"])
			self.assertEqual(new.docstatus, 1)
			self.assertEqual(new.status, "Active")
			self.assertEqual(new.employment_type, "Seasonal")
			self.assertEqual(new.previous_contract, row["contract"])

	def test_employee_dates_move_forward(self):
		c = self.seasonal(self.valid[0])
		bulk.renew_contracts([c.name], 2, 1)
		emp = frappe.db.get_value(
			"Employee", self.valid[0], ["custom_contract_start_date", "contract_end_date"], as_dict=True
		)
		self.assertEqual(getdate(emp.custom_contract_start_date), getdate("2026-02-01"))
		self.assertEqual(getdate(emp.contract_end_date), getdate("2026-03-31"))
		history = frappe.get_all(
			"Employee Contract History", {"parent": self.valid[0], "parenttype": "Employee"}, pluck="status"
		)
		self.assertEqual(sorted(history), ["Active", "Renewed"])

	def test_draft_only(self):
		c = self.seasonal(self.valid[0])
		result = bulk.renew_contracts([c.name], 1, 0)
		new = frappe.get_doc("Employee Contract", result["created"][0]["renewal"])
		self.assertEqual(new.docstatus, 0)
		self.assertEqual(self._status(c.name), "Active")
		# A second run does not create a second draft.
		again = bulk.renew_contracts([c.name], 1, 0)
		self.assertEqual(again["created"], [])
		self.assertIn("draft", again["skipped"][0]["reason"])

	def test_large_selection_runs_in_background(self):
		valid = [self.seasonal(e) for e in self.valid]
		names = [c.name for c in valid]
		with patch.object(bulk, "INLINE_LIMIT", 2), patch("frappe.enqueue") as enqueue:
			result = bulk.renew_contracts(names, 1, 1)
		self.assertEqual(result, {"queued": True, "count": 3})
		kwargs = enqueue.call_args.kwargs
		self.assertEqual(enqueue.call_args.args[0], "upande_hr.contracts.bulk.run_in_background")
		self.assertEqual(kwargs["contracts"], names)

		# What the worker then runs, minus the commit.
		with patch.object(frappe.db, "commit"), patch("frappe.publish_realtime") as publish:
			done = bulk.run_in_background(names, 1, 1, frappe.session.user)
		self.assertEqual(len(done["created"]), 3)
		events = [c for c in publish.call_args_list if c.args and c.args[0] == bulk.REALTIME_EVENT]
		self.assertEqual(len(events), 1)
		self.assertEqual(events[0].kwargs["user"], frappe.session.user)
		self.assertTrue(
			frappe.db.exists(
				"Notification Log",
				{"for_user": frappe.session.user, "subject": ["like", "Bulk contract renewal finished: 3 renewed%"]},
			)
		)

	def test_rejects_bad_input(self):
		with self.assertRaises(frappe.ValidationError):
			bulk.renew_contracts([], 1, 1)
		c = self.seasonal(self.valid[0])
		with self.assertRaises(frappe.ValidationError):
			bulk.renew_contracts([c.name], 0, 1)
