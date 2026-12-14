# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Mirror Employee Contracts onto the Employee record.

Two things are kept in step, both written straight to the database so no full Employee
save runs (and no unrelated Employee validation can block a contract action):

- the dates and type from the latest contract (sync_employee);
- the read-only Contract History table, one row per submitted contract
  (rebuild_contract_history).

set_contract_history is the Employee validate hook. It rebuilds the same table on the
document being saved, so a form left open in a browser while a contract changed cannot
write its stale rows back.
"""

import frappe

LATEST_ORDER = "end_date desc, contract_number desc, creation desc"

HISTORY_FIELD = "custom_contract_history"
HISTORY_DOCTYPE = "Employee Contract History"


def get_latest_contract(employee: str) -> dict | None:
	"""The employee's current contract: the submitted one with the latest end date.

	contract_number can repeat (amend after cancel, abandoned drafts), so it is only a
	tie-breaker after end_date.
	"""
	rows = frappe.get_all(
		"Employee Contract",
		filters={"employee": employee, "docstatus": 1},
		fields=[
			"name",
			"status",
			"start_date",
			"end_date",
			"employment_type",
			"confirmation_date",
			"confirmed_employment_type",
		],
		order_by=LATEST_ORDER,
		limit=1,
	)
	return rows[0] if rows else None


def sync_employee(employee: str, clear_confirmation: bool = False) -> None:
	"""Mirror the employee's latest live contract onto the Employee record.

	final_confirmation_date is only cleared when clear_confirmation is True (a Confirmed
	contract was just cancelled); otherwise a manually entered value is left alone.
	With no submitted contracts left, the Employee's dates are not touched.
	"""
	if clear_confirmation:
		frappe.db.set_value("Employee", employee, "final_confirmation_date", None)

	latest = get_latest_contract(employee)
	if latest:
		if latest.status == "Confirmed":
			values = {
				"custom_contract_start_date": latest.confirmation_date,
				"contract_end_date": None,
				"final_confirmation_date": latest.confirmation_date,
				"employment_type": latest.confirmed_employment_type,
			}
		else:
			values = {
				"custom_contract_start_date": latest.start_date,
				"contract_end_date": latest.end_date,
				"employment_type": latest.employment_type,
			}
		frappe.db.set_value("Employee", employee, values)

	rebuild_contract_history(employee)


def get_history_rows(employee: str) -> list[dict]:
	"""One Contract History row per submitted contract, oldest first."""
	contracts = frappe.get_all(
		"Employee Contract",
		filters={"employee": employee, "docstatus": 1},
		fields=[
			"name",
			"contract_number",
			"employment_type",
			"start_date",
			"end_date",
			"status",
			"confirmation_date",
		],
		order_by="start_date asc, contract_number asc, creation asc",
	)
	return [
		{
			"employee_contract": c.name,
			"contract_number": c.contract_number,
			"employment_type": c.employment_type,
			"from_date": c.start_date,
			"to_date": c.end_date,
			"status": c.status,
			"confirmation_date": c.confirmation_date,
		}
		for c in contracts
	]


def rebuild_contract_history(employee: str) -> None:
	"""Replace the employee's Contract History rows in the database. No Employee save."""
	frappe.db.delete(
		HISTORY_DOCTYPE,
		{"parenttype": "Employee", "parent": employee, "parentfield": HISTORY_FIELD},
	)
	for idx, row in enumerate(get_history_rows(employee), start=1):
		frappe.get_doc(
			{
				"doctype": HISTORY_DOCTYPE,
				"parenttype": "Employee",
				"parent": employee,
				"parentfield": HISTORY_FIELD,
				"idx": idx,
				**row,
			}
		).db_insert()


def set_contract_history(doc, method=None):
	"""Employee.validate - rebuild custom_contract_history from Employee Contracts.

	Rows already on the document are reused where they match a contract, so a save that
	changes nothing does not churn row names.
	"""
	if doc.is_new():
		doc.set(HISTORY_FIELD, [])
		return

	existing = {row.employee_contract: row for row in doc.get(HISTORY_FIELD) or [] if row.employee_contract}
	rows = []
	for values in get_history_rows(doc.name):
		row = existing.get(values["employee_contract"])
		if row:
			row.update(values)
		else:
			row = doc.append(HISTORY_FIELD, values)
		rows.append(row)

	for idx, row in enumerate(rows, start=1):
		row.idx = idx
	doc.set(HISTORY_FIELD, rows)
