import frappe
from frappe import _
from frappe.utils import cint, getdate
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


def _plan_scope_sql(farm: str | None) -> tuple[str, dict]:
	if farm:
		return "and sp.custom_is_farm_plan = 1 and sp.custom_farm = %(farm)s", {"farm": farm}
	return "and ifnull(sp.custom_is_farm_plan, 0) = 0", {}


@frappe.whitelist()
def get_active_plans(
	company: str,
	designation: str,
	farm: str | None,
	from_date,
	to_date,
	company_wide_fallback: bool | int = False,
) -> list[dict]:
	"""Submitted staffing plans overlapping the dates for a designation.

	With a farm only that farm's plans; without, only company-wide plans, falling
	back to the parent company like stock HRMS does. With company_wide_fallback, a
	farm with no plan of its own falls back to the company-wide plan (recruitment).
	"""
	frappe.has_permission("Staffing Plan", "read", throw=True)
	return _get_active_plans(
		company,
		designation,
		farm,
		from_date,
		to_date,
		company_wide_fallback=bool(cint(company_wide_fallback)),
	)


def _get_active_plans(
	company,
	designation,
	farm,
	from_date,
	to_date,
	parent_fallback=True,
	strict=True,
	company_wide_fallback=False,
) -> list[dict]:
	"""Permission-free core of get_active_plans, for use inside document validation.

	strict=False returns [] instead of throwing when company/designation is missing.
	Rows carry custom_is_farm_plan so callers know which scope governs.
	"""
	if not company or not designation:
		if not strict:
			return []
		frappe.throw(_("Please select Company and Designation"))

	scope, values = _plan_scope_sql(farm)
	values.update(
		{
			"company": company,
			"designation": designation,
			"from_date": getdate(from_date),
			"to_date": getdate(to_date),
		}
	)
	plans = frappe.db.sql(
		f"""select sp.name, spd.vacancies, spd.number_of_positions, sp.from_date, sp.to_date,
		ifnull(sp.custom_is_farm_plan, 0) as custom_is_farm_plan
		from `tabStaffing Plan Detail` spd join `tabStaffing Plan` sp on spd.parent = sp.name
		where sp.company = %(company)s and spd.designation = %(designation)s and sp.docstatus = 1
		and sp.to_date >= %(from_date)s and sp.from_date <= %(to_date)s
		{scope}""",
		values,
		as_dict=True,
	)

	if not plans and farm and company_wide_fallback:
		# no plan for this farm: the company-wide plan governs it (no mixing)
		return _get_active_plans(
			company, designation, None, from_date, to_date, parent_fallback, strict
		)
	if not plans and not farm and parent_fallback:
		parent_company = frappe.get_cached_value("Company", company, "parent_company")
		if parent_company:
			return _get_active_plans(parent_company, designation, None, from_date, to_date)
	return plans


@frappe.whitelist()
def has_farm_plans(company: str, designation: str, from_date, to_date) -> bool:
	"""True when any submitted farm plan covers the designation in the period."""
	frappe.has_permission("Staffing Plan", "read", throw=True)
	return _has_farm_plans(company, designation, from_date, to_date)


def _has_farm_plans(company, designation, from_date, to_date) -> bool:
	"""Permission-free core of has_farm_plans."""
	return bool(
		frappe.db.sql(
			"""select 1 from `tabStaffing Plan Detail` spd join `tabStaffing Plan` sp on spd.parent = sp.name
			where sp.company = %s and spd.designation = %s and sp.docstatus = 1
			and sp.to_date >= %s and sp.from_date <= %s and sp.custom_is_farm_plan = 1 limit 1""",
			(company, designation, getdate(from_date), getdate(to_date)),
		)
	)
