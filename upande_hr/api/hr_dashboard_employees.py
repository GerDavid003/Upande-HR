"""Employee directory data for the HR Manager dashboard."""

import re

import frappe
from dateutil.relativedelta import relativedelta
from frappe.utils import getdate

from upande_hr.api.hr_dashboard import (
	STATUS_OPTIONS,
	_company_conditions,
	check_hr_manager,
)

NOT_ASSIGNED = "__not_assigned__"


def effective_shifts(employees, on_date=None):
	"""Return {employee: (shift_type or None, is_default)} for every input row.

	An active Shift Assignment (latest creation) wins; otherwise the Employee's
	default_shift is used and flagged as default. `on_date` defaults to today.
	"""
	if not employees:
		return {}
	names = [e["name"] for e in employees]
	today = getdate(on_date) if on_date else getdate()
	rows = frappe.get_all(
		"Shift Assignment",
		filters=[
			["employee", "in", names],
			["docstatus", "=", 1],
			["status", "=", "Active"],
			["start_date", "<=", today],
		],
		or_filters=[["end_date", "is", "not set"], ["end_date", ">=", today]],
		fields=["employee", "shift_type"],
		order_by="creation desc",
	)
	assigned = {}
	for row in rows:
		assigned.setdefault(row.employee, row.shift_type)

	result = {}
	for e in employees:
		if assigned.get(e["name"]):
			result[e["name"]] = (assigned[e["name"]], False)
		elif e.get("default_shift"):
			result[e["name"]] = (e["default_shift"], True)
		else:
			result[e["name"]] = (None, False)
	return result


def effective_holiday_lists(employees):
	"""Return {employee: holiday_list name or None} for every input row.

	The latest submitted Employee-level Holiday List Assignment whose Holiday
	List covers today wins; otherwise the Employee's own holiday_list.
	holiday_list_start/end on the assignment are virtual, so the Holiday
	List's real from_date/to_date are checked in Python.
	"""
	if not employees:
		return {}
	names = [e["name"] for e in employees]
	today = getdate()
	rows = frappe.get_all(
		"Holiday List Assignment",
		filters=[
			["applicable_for", "=", "Employee"],
			["assigned_to", "in", names],
			["docstatus", "=", 1],
		],
		fields=["assigned_to", "holiday_list"],
		order_by="creation desc",
	)
	current = {}
	if rows:
		list_names = list({r.holiday_list for r in rows if r.holiday_list})
		dates = {
			h.name: h
			for h in frappe.get_all(
				"Holiday List",
				filters=[["name", "in", list_names]],
				fields=["name", "from_date", "to_date"],
			)
		}
		for row in rows:
			if row.assigned_to in current:
				continue
			hl = dates.get(row.holiday_list)
			if not hl:
				continue
			if hl.from_date and getdate(hl.from_date) > today:
				continue
			if hl.to_date and getdate(hl.to_date) < today:
				continue
			current[row.assigned_to] = row.holiday_list

	return {e["name"]: current.get(e["name"]) or e.get("holiday_list") or None for e in employees}


ROW_FIELDS = [
	"name",
	"company",
	"employee_name",
	"gender",
	"date_of_birth",
	"date_of_joining",
	"status",
	"designation",
	"department",
	"employment_type",
	"employee_category",
	"custom_farm",
	"custom_business_unit",
	"branch",
	"national_id",
	"tax_id",
	"sha_no",
	"nssf_no",
	"relieving_date",
	"reason_for_exit",
]
SEARCH_FIELDS = ["name", "employee_number", "employee_name", "national_id"]
OPTION_FIELDS = {
	"designations": "designation",
	"departments": "department",
	"employment_types": "employment_type",
	"units": "custom_farm",
	"branches": "branch",
}


def _like_term(search):
	escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
	return f"%{escaped}%"


def _scoped_employees(filters, or_filters=None):
	"""Employees visible to this user (permissions + company scoping), with the
	effective shift/holiday list resolved onto each row."""
	rows = frappe.get_list(
		"Employee",
		filters=filters,
		or_filters=or_filters,
		fields=ROW_FIELDS + ["default_shift", "holiday_list"],
		limit=0,
	)
	shifts = effective_shifts(rows)
	holiday_lists = effective_holiday_lists(rows)
	for row in rows:
		row["shift"], row["shift_is_default"] = shifts[row["name"]]
		row["holiday_list"] = holiday_lists[row["name"]]
		del row["default_shift"]
	return rows


SORT_FIELDS = {
	"employee_id": "name",
	"full_name": "employee_name",
	"department": "department",
	"employment_type": "employment_type",
	"unit": "custom_farm",
}
DEFAULT_SORT = "full_name"


def _natural_key(value):
	"""Case-insensitive key where digit runs compare numerically."""
	parts = re.split(r"(\d+)", str(value).casefold())
	return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p != ""]


def _sort_rows(rows, sort_by, sort_order):
	"""Sort in place semantics (returns a new list): natural order on the chosen field,
	ties broken by Full Name then Employee ID ascending, empty values always last."""
	fieldname = SORT_FIELDS.get(sort_by, SORT_FIELDS[DEFAULT_SORT])
	rows = sorted(rows, key=lambda r: (_natural_key(r["employee_name"] or ""), _natural_key(r["name"])))
	filled = [r for r in rows if r.get(fieldname)]
	empty = [r for r in rows if not r.get(fieldname)]
	# sorted() is stable (also with reverse=True), so the tie-break order survives.
	filled.sort(key=lambda r: _natural_key(r[fieldname]), reverse=(sort_order == "desc"))
	return filled + empty


def _add_age_and_service(rows):
	today = getdate()
	for row in rows:
		dob = row.get("date_of_birth")
		row["age"] = relativedelta(today, getdate(dob)).years if dob and getdate(dob) <= today else None
		joined = row.get("date_of_joining")
		service = None
		if joined:
			joined = getdate(joined)
			end = today
			if row.get("relieving_date") and getdate(row["relieving_date"]) < today:
				end = getdate(row["relieving_date"])
			if end >= joined:
				delta = relativedelta(end, joined)
				service = {"years": delta.years, "months": delta.months}
		row["years_of_service"] = service


def _matches(value, wanted):
	if wanted == NOT_ASSIGNED:
		return value is None
	return value == wanted


@frappe.whitelist()
def get_employees(
	company=None,
	status=None,
	designation=None,
	department=None,
	employment_type=None,
	unit=None,
	branch=None,
	shift=None,
	holiday_list=None,
	search=None,
	sort_by=None,
	sort_order=None,
	start=0,
	page_length=50,
):
	check_hr_manager()
	start = max(int(start), 0)
	page_length = min(max(int(page_length), 0), 500)

	filters = _company_conditions([], company)
	for fieldname, value in (
		("status", status),
		("designation", designation),
		("department", department),
		("employment_type", employment_type),
		("custom_farm", unit),
		("branch", branch),
	):
		if value:
			filters.append([fieldname, "=", value])

	or_filters = None
	if search:
		term = _like_term(search)
		or_filters = [[f, "like", term] for f in SEARCH_FIELDS]

	rows = _scoped_employees(filters, or_filters)
	if shift:
		rows = [r for r in rows if _matches(r["shift"], shift)]
	if holiday_list:
		rows = [r for r in rows if _matches(r["holiday_list"], holiday_list)]

	rows = _sort_rows(rows, sort_by, sort_order)
	cards = {
		"total": len(rows),
		"male": sum(1 for r in rows if r["gender"] == "Male"),
		"female": sum(1 for r in rows if r["gender"] == "Female"),
	}
	page = rows[start : start + page_length]
	_add_age_and_service(page)
	return {
		"employees": page,
		"total": len(rows),
		"cards": cards,
	}


COMPANY_INDEPENDENT_OPTIONS = ("employment_types",)


@frappe.whitelist()
def get_employee_filter_options(company=None):
	check_hr_manager()
	rows = _scoped_employees(_company_conditions([], None))
	# Every list except companies/statuses/employment types follows the selected company.
	company_rows = _scoped_employees(_company_conditions([], company)) if company else rows

	def distinct(fieldname, source=None):
		return sorted({r[fieldname] for r in (rows if source is None else source) if r.get(fieldname)})

	options = {"companies": distinct("company"), "statuses": STATUS_OPTIONS}
	for key, fieldname in OPTION_FIELDS.items():
		options[key] = distinct(fieldname, None if key in COMPANY_INDEPENDENT_OPTIONS else company_rows)
	options["shifts"] = distinct("shift", company_rows)
	options["holiday_lists"] = distinct("holiday_list", company_rows)
	options["not_assigned"] = NOT_ASSIGNED
	return options
