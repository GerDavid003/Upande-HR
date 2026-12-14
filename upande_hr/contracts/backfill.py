# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Contract #1 for Active employees who already have a Contract End Date.

Start date: custom_contract_start_date when it is set and on or after date_of_joining,
otherwise date_of_joining. Employment type: the Employee's own. There is no fallback
type: Marginpar has no "Contract" Employment Type, so an employee without one is
skipped and listed rather than guessed. Idempotent: anyone who already has an Employee
Contract is left alone.
"""

import frappe
from frappe.utils import getdate, today

from upande_hr.contracts.sync import rebuild_contract_history

REMARKS = "Auto-created from Employee Contract End Date"


def backfill_contracts():
	"""Create contract #1 for Active employees that have a contract end date but no contracts."""
	created, skipped = [], []
	employees = frappe.get_all(
		"Employee",
		filters={"status": "Active", "contract_end_date": ["is", "set"]},
		fields=[
			"name",
			"employment_type",
			"date_of_joining",
			"custom_contract_start_date",
			"contract_end_date",
		],
		order_by="name",
	)
	for emp in employees:
		if frappe.db.exists("Employee Contract", {"employee": emp.name}):
			continue
		savepoint = "backfill_contract"
		frappe.db.savepoint(savepoint)
		try:
			if not emp.employment_type:
				raise ValueError("Employee has no Employment Type")
			if not emp.date_of_joining:
				raise ValueError("Employee has no date of joining")

			start_date = getdate(emp.date_of_joining)
			if emp.custom_contract_start_date and getdate(emp.custom_contract_start_date) >= start_date:
				start_date = getdate(emp.custom_contract_start_date)
			if getdate(emp.contract_end_date) < start_date:
				raise ValueError(f"Contract end date {emp.contract_end_date} is before the start date {start_date}")

			doc = frappe.get_doc(
				{
					"doctype": "Employee Contract",
					"employee": emp.name,
					"employment_type": emp.employment_type,
					"start_date": start_date,
					"end_date": emp.contract_end_date,
					"remarks": REMARKS,
				}
			)
			doc.insert(ignore_permissions=True)
			doc.submit()
			if getdate(emp.contract_end_date) < getdate(today()):
				doc.db_set("status", "Expired")
				rebuild_contract_history(emp.name)
			created.append(doc.name)
		except Exception as e:
			frappe.db.rollback(save_point=savepoint)
			frappe.clear_messages()
			skipped.append((emp.name, str(e)))

	print(f"Employee contract backfill: {len(created)} created, {len(skipped)} skipped")
	for name in created:
		print(f"  created {name}")
	for name, reason in skipped:
		print(f"  skipped {name}: {reason}")
	return {"created": created, "skipped": skipped}
