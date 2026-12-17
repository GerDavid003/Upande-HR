import frappe
from frappe.utils import flt


def get_budget_position(budget: str, exclude_plan: str | None = None) -> dict:
	"""Budget amount and what submitted Staffing Plans have already committed to it."""
	amount = flt(frappe.db.get_value("Budget", budget, "budget_amount"))
	committed = frappe.db.sql(
		"""select ifnull(sum(custom_total_headcount_cost), 0) from `tabStaffing Plan`
		where docstatus = 1 and custom_budget = %s and name != %s""",
		(budget, exclude_plan or ""),
	)[0][0]
	return {"amount": amount, "committed": flt(committed)}


@frappe.whitelist()
def budget_query(doctype, txt, searchfield, start, page_len, filters):
	if isinstance(filters, str):
		filters = frappe.parse_json(filters)
	filters = frappe._dict(filters or {})

	frappe.has_permission("Budget", "read", throw=True)
	if filters.get("company"):
		frappe.has_permission("Company", "read", filters.company, throw=True)

	# fiscal range overlaps plan dates: from-year starts before plan end, to-year ends after plan start
	from_fys = frappe.get_all(
		"Fiscal Year", filters={"year_start_date": ["<=", filters.get("to_date")]}, pluck="name"
	)
	to_fys = frappe.get_all(
		"Fiscal Year", filters={"year_end_date": [">=", filters.get("from_date")]}, pluck="name"
	)
	if not from_fys or not to_fys:
		return []

	query_filters = {
		"docstatus": 1,
		"company": filters.get("company"),
		"from_fiscal_year": ["in", from_fys],
		"to_fiscal_year": ["in", to_fys],
	}
	if filters.get("farm"):
		query_filters["budget_against"] = "Farm"
		query_filters["farm"] = filters.farm

	like = f"%{txt or ''}%"
	# get_list applies role, user-permission and permission-query rules
	return frappe.get_list(
		"Budget",
		filters=query_filters,
		or_filters=[["name", "like", like], ["farm", "like", like], ["account", "like", like]],
		fields=["name", "account", "farm", "budget_amount"],
		order_by="name",
		limit_start=frappe.utils.cint(start),
		limit_page_length=min(frappe.utils.cint(page_len) or 20, 100),
		as_list=True,
	)
