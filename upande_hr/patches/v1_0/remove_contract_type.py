# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Retire Contract Type now that Employee Contract carries the contract.

Runs after backfill_employee_contracts, so contract #1 already exists for everyone who
qualified before the old Contract History rows are replaced.

1. Delete the Contract Type field on Employee and the lead-days field on HR Settings,
   and their stored values.
2. Delete the Contract Type records and DocType.
3. Remove the permlevel-2 DocPerm rows on Employee that only guarded the old editable
   Contract History, if nothing else on Employee still uses permlevel 2.
4. Drop the Contract Type and Remarks columns the history child table no longer has.
5. Rebuild Contract History for every employee from their Employee Contracts.
"""

import frappe

from upande_hr.contracts.sync import rebuild_contract_history

CUSTOM_FIELDS = (
	("Employee", "custom_contract_type"),
	("HR Settings", "custom_contract_expiry_lead_days"),
)
HISTORY_DOCTYPE = "Employee Contract History"
RETIRED_HISTORY_COLUMNS = ("contract_type", "remarks")
PERMLEVEL = 2


def execute():
	for dt, fieldname in CUSTOM_FIELDS:
		remove_custom_field(dt, fieldname)

	if frappe.db.table_exists("Contract Type"):
		frappe.db.delete("Contract Type")
	frappe.delete_doc("DocType", "Contract Type", force=1, ignore_missing=True, ignore_permissions=True)
	# delete_doc removes the DocType record but leaves its (now empty) table behind.
	frappe.db.sql_ddl("DROP TABLE IF EXISTS `tabContract Type`")

	remove_history_permlevel()

	for column in RETIRED_HISTORY_COLUMNS:
		if frappe.db.has_column(HISTORY_DOCTYPE, column) and not frappe.get_meta(HISTORY_DOCTYPE).has_field(column):
			frappe.db.sql_ddl(f"ALTER TABLE `tab{HISTORY_DOCTYPE}` DROP COLUMN `{column}`")

	for employee in frappe.get_all("Employee", pluck="name"):
		rebuild_contract_history(employee)

	frappe.clear_cache(doctype="Employee")


def remove_custom_field(dt, fieldname):
	name = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": fieldname}, "name")
	if name:
		frappe.delete_doc("Custom Field", name, force=1, ignore_permissions=True)

	if frappe.get_meta(dt).issingle:
		frappe.db.delete("Singles", {"doctype": dt, "field": fieldname})
	elif frappe.db.has_column(dt, fieldname):
		frappe.db.sql_ddl(f"ALTER TABLE `tab{dt}` DROP COLUMN `{fieldname}`")
	frappe.clear_cache(doctype=dt)


def remove_history_permlevel():
	"""Drop the level-2 rows add_contract_history_permlevel created, if level 2 is free."""
	in_use = (
		frappe.get_all("DocField", {"parent": "Employee", "permlevel": PERMLEVEL}, pluck="fieldname")
		+ frappe.get_all("Custom Field", {"dt": "Employee", "permlevel": PERMLEVEL}, pluck="fieldname")
		+ frappe.get_all(
			"Property Setter",
			{"doc_type": "Employee", "property": "permlevel", "value": str(PERMLEVEL)},
			pluck="field_name",
		)
	)
	# custom_contract_history itself moves back to permlevel 0 when fixtures sync, which
	# happens after patches, so it does not count as a user of level 2.
	in_use = [f for f in in_use if f != "custom_contract_history"]
	if in_use:
		print(f"Kept permlevel-{PERMLEVEL} DocPerm rows on Employee, still used by: {', '.join(in_use)}")
		return

	frappe.db.delete("Custom DocPerm", {"parent": "Employee", "permlevel": PERMLEVEL})
	# Fixture sync runs later; until then the field must not sit at a level nobody can read.
	frappe.db.set_value(
		"Custom Field",
		{"dt": "Employee", "fieldname": "custom_contract_history"},
		"permlevel",
		0,
		update_modified=False,
	)
	frappe.clear_cache(doctype="Employee")
