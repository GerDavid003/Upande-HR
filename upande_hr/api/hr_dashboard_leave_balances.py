"""Leave Balances data for the HR Manager dashboard."""

import frappe
from frappe import _
from frappe.utils import getdate
from frappe.utils.xlsxutils import make_xlsx

from upande_hr.api.hr_dashboard import _company_conditions, _employee_conditions, check_hr_manager
from upande_hr.api.hr_dashboard_employees import _like_term
from upande_hr.api.leave_balance_engine import (
	FIGURES,
	compute_balances,
	days_in_range,
	pairs_with_ledger_entries,
)

DEFAULT_LEAVE_TYPE = "Annual Leave"
EMPLOYEE_FIELDS = ["name", "employee_name", "company", "custom_farm", "department", "branch"]
EXPORT_HEADER = [
	"Employee ID",
	"Full Name",
	"Company",
	"Farm",
	"Department",
	"Branch",
	"Leave Type",
	"Opening Balance",
	"Allocated",
	"Taken",
	"Expired",
	"Closing Balance",
	"Negative",
]


def _scoped_employees(company=None, unit=None, department=None, search=None, branch=None):
	"""Active employees visible to this user (Company and Branch scope), narrowed by the filters."""
	filters = _employee_conditions([["status", "=", "Active"]], company, branch)
	for fieldname, value in (("custom_farm", unit), ("department", department)):
		if value:
			filters.append([fieldname, "=", value])
	or_filters = None
	if search:
		term = _like_term(search)
		or_filters = [["name", "like", term], ["employee_name", "like", term]]
	return frappe.get_list(
		"Employee", filters=filters, or_filters=or_filters, fields=EMPLOYEE_FIELDS, limit=0
	)


def _default_from_date(today):
	filters = _company_conditions(
		[
			["is_active", "=", 1],
			["from_date", "<=", today],
			["to_date", ">=", today],
		],
		None,
	)
	starts = frappe.get_all("Leave Period", filters=filters, pluck="from_date")
	return getdate(min(starts)) if starts else getdate(f"{today.year}-01-01")


def _resolve_dates(from_date, to_date):
	today = getdate()
	to_date = getdate(to_date) if to_date else today
	from_date = getdate(from_date) if from_date else _default_from_date(today)
	if from_date > to_date:
		frappe.throw(_("From Date cannot be after To Date."), frappe.ValidationError)
	return from_date, to_date


def _balance_rows(
	from_date, to_date, company, unit, department, leave_type, search, negative_only, branch=None
):
	"""All non-empty balance rows for the filters, sorted and complete (no paging)."""
	from_date, to_date = _resolve_dates(from_date, to_date)
	employees = {e["name"]: e for e in _scoped_employees(company, unit, department, search, branch)}
	pairs = pairs_with_ledger_entries(list(employees), to_date)
	if leave_type:
		pairs = {p for p in pairs if p[1] == leave_type}
	balances = compute_balances(pairs, from_date, to_date)

	rows = []
	for (employee, ltype), figures in balances.items():
		if not any(figures[f] for f in FIGURES):
			continue
		if int(negative_only or 0) and figures["closing_balance"] >= 0:
			continue
		emp = employees[employee]
		rows.append(
			{
				"employee": employee,
				"employee_name": emp["employee_name"],
				"company": emp["company"],
				"custom_farm": emp["custom_farm"],
				"department": emp["department"],
				"branch": emp["branch"],
				"leave_type": ltype,
				**figures,
				"is_negative": figures["closing_balance"] < 0,
			}
		)
	rows.sort(key=lambda r: ((r["employee_name"] or "").casefold(), r["employee"], r["leave_type"]))
	return rows


@frappe.whitelist()
def get_leave_balance_options(company=None):
	check_hr_manager()
	rows = _scoped_employees()
	company_rows = _scoped_employees(company) if company else rows

	def distinct(fieldname, source):
		return sorted({r[fieldname] for r in source if r.get(fieldname)})

	leave_types = []
	if rows:
		allocated = frappe.get_all(
			"Leave Allocation",
			filters=[["docstatus", "=", 1], ["employee", "in", [r["name"] for r in rows]]],
			pluck="leave_type",
			distinct=True,
		)
		if allocated:
			leave_types = sorted(
				frappe.get_all(
					"Leave Type",
					filters=[["name", "in", allocated], ["is_lwp", "=", 0]],
					pluck="name",
				)
			)

	today = getdate()
	return {
		"companies": distinct("company", rows),
		"units": distinct("custom_farm", company_rows),
		"departments": distinct("department", company_rows),
		"branches": distinct("branch", company_rows),
		"leave_types": leave_types,
		"default_from_date": str(_default_from_date(today)),
		"default_to_date": str(today),
	}


@frappe.whitelist()
def get_leave_balances(
	from_date=None,
	to_date=None,
	company=None,
	unit=None,
	department=None,
	leave_type=DEFAULT_LEAVE_TYPE,
	search=None,
	negative_only=0,
	branch=None,
	start=0,
	page_length=50,
):
	check_hr_manager()
	start = max(int(start), 0)
	page_length = min(max(int(page_length), 0), 500)
	rows = _balance_rows(
		from_date, to_date, company, unit, department, leave_type, search, negative_only, branch
	)
	return {"rows": rows[start : start + page_length], "total": len(rows)}


@frappe.whitelist()
def get_leave_applications(employee, from_date, to_date):
	check_hr_manager()
	from_date, to_date = _resolve_dates(from_date, to_date)
	visible = frappe.get_list(
		"Employee",
		filters=_employee_conditions([["name", "=", employee]], None),
		fields=["name", "employee_name"],
		limit=1,
	)
	if not visible:
		frappe.throw(_("You are not permitted to view this employee."), frappe.PermissionError)

	rows = frappe.get_all(
		"Leave Application",
		filters=[
			["employee", "=", employee],
			["docstatus", "=", 1],
			["status", "=", "Approved"],
			["from_date", "<=", to_date],
			["to_date", ">=", from_date],
			["leave_type", "in", _non_lwp_leave_types()],
		],
		fields=[
			"name",
			"employee",
			"leave_type",
			"from_date",
			"to_date",
			"total_leave_days",
			"half_day_date",
		],
		order_by="from_date asc, name asc",
	)
	in_range = days_in_range(rows, from_date, to_date)
	return {
		"employee": employee,
		"employee_name": visible[0]["employee_name"],
		"applications": [
			{
				"name": r["name"],
				"leave_type": r["leave_type"],
				"from_date": r["from_date"],
				"to_date": r["to_date"],
				"total_leave_days": r["total_leave_days"],
				"days_in_range": in_range[r["name"]],
			}
			for r in rows
		],
	}


def _non_lwp_leave_types():
	return frappe.get_all("Leave Type", filters={"is_lwp": 0}, pluck="name")


@frappe.whitelist()
def export_leave_balances(
	from_date=None,
	to_date=None,
	company=None,
	unit=None,
	department=None,
	leave_type=DEFAULT_LEAVE_TYPE,
	search=None,
	negative_only=0,
	branch=None,
):
	check_hr_manager()
	from_date, to_date = _resolve_dates(from_date, to_date)
	rows = _balance_rows(
		from_date, to_date, company, unit, department, leave_type, search, negative_only, branch
	)
	data = [EXPORT_HEADER] + [
		[
			r["employee"],
			r["employee_name"],
			r["company"],
			r["custom_farm"],
			r["department"],
			r["branch"],
			r["leave_type"],
			r["opening_balance"],
			r["leaves_allocated"],
			r["leaves_taken"],
			r["leaves_expired"],
			r["closing_balance"],
			"Yes" if r["is_negative"] else "No",
		]
		for r in rows
	]
	filename = f"leave-balances-{from_date}-to-{to_date}.xlsx"
	frappe.response["filename"] = filename
	frappe.response["filecontent"] = make_xlsx(data, "Leave Balances").getvalue()
	frappe.response["type"] = "binary"
