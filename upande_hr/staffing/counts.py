import frappe
from frappe.utils.nestedset import get_descendants_of
from hrms.hr.doctype.staffing_plan.staffing_plan import get_designation_counts as hrms_get_designation_counts


@frappe.whitelist()
def get_designation_counts(
	designation: str, company: str, farm: str | None = None, job_opening: str | None = None
) -> dict | bool:
	"""Farm-aware version of HRMS get_designation_counts.

	Without a farm it delegates to HRMS (whole company + descendants).
	With a farm, Employee and Job Opening counts are also filtered on custom_farm.
	"""
	if not farm:
		return hrms_get_designation_counts(designation, company, job_opening)

	if not designation:
		return False

	company_set = get_descendants_of("Company", company)
	company_set.append(company)

	employee_count = frappe.db.count(
		"Employee",
		{
			"designation": designation,
			"status": "Active",
			"company": ("in", company_set),
			"custom_farm": farm,
		},
	)

	filters = {
		"designation": designation,
		"status": "Open",
		"company": ("in", company_set),
		"custom_farm": farm,
	}
	if job_opening:
		filters["name"] = ("!=", job_opening)

	job_openings = frappe.db.count("Job Opening", filters)

	return {"employee_count": employee_count, "job_openings": job_openings}
