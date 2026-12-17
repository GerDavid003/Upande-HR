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

	conditions = [
		"b.docstatus = 1",
		"b.company = %(company)s",
		"fy_from.year_start_date <= %(to_date)s",
		"fy_to.year_end_date >= %(from_date)s",
		"(b.name like %(txt)s or ifnull(b.farm, '') like %(txt)s or b.account like %(txt)s)",
	]
	if filters.get("farm"):
		conditions.append("b.budget_against = 'Farm' and b.farm = %(farm)s")

	return frappe.db.sql(
		f"""select b.name, b.account, b.farm, b.budget_amount
		from `tabBudget` b
		join `tabFiscal Year` fy_from on fy_from.name = b.from_fiscal_year
		join `tabFiscal Year` fy_to on fy_to.name = b.to_fiscal_year
		where {" and ".join(conditions)}
		order by b.name
		limit %(start)s, %(page_len)s""",
		{
			"company": filters.get("company"),
			"farm": filters.get("farm"),
			"from_date": filters.get("from_date"),
			"to_date": filters.get("to_date"),
			"txt": f"%{txt or ''}%",
			"start": frappe.utils.cint(start),
			"page_len": min(frappe.utils.cint(page_len) or 20, 100),
		},
	)
