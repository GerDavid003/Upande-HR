import frappe


def execute():
	"""Tick custom_is_farm_plan on plans that have a farm but predate the checkbox.

	Applies to drafts and submitted plans alike; stored counts are left untouched.
	"""
	if not frappe.db.has_column("Staffing Plan", "custom_is_farm_plan") or not frappe.db.has_column(
		"Staffing Plan", "custom_farm"
	):
		return

	frappe.db.sql(
		"""update `tabStaffing Plan` set custom_is_farm_plan = 1
		where ifnull(custom_farm, '') != '' and ifnull(custom_is_farm_plan, 0) = 0"""
	)
