"""Leave section (applications list and detail) data for the HR Manager dashboard."""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, flt, getdate

from upande_hr.api.hr_dashboard import _company_conditions, check_hr_manager
from upande_hr.api.hr_dashboard_employees import _like_term
from upande_hr.api.hr_dashboard_leave_balances import _default_from_date, _resolve_dates
from upande_hr.api.leave_balance_engine import (
	compute_balances,
	days_in_range,
	pairs_with_ledger_entries,
)

BUCKET_LABELS = {
	"approved": "Approved",
	"pending_verification": "Pending Verification",
	"verified": "Verified",
	"pending_approval": "Pending Approval",
	"draft": "Draft",
	"rejected": "Rejected",
	"cancelled": "Cancelled",
}
BUCKETS = tuple(BUCKET_LABELS)

# First match wins. A submitted application with status Approved is approved (this
# includes the legacy "Approved by HR" state); an unsubmitted one with status Approved
# is still a draft.
BUCKET_SQL = """(CASE
	WHEN la.docstatus = 1 AND la.status = 'Approved' THEN 'approved'
	WHEN la.docstatus = 2 OR la.workflow_state = 'Cancelled' THEN 'cancelled'
	WHEN la.status = 'Rejected' OR la.workflow_state = 'Rejected' THEN 'rejected'
	WHEN la.workflow_state = 'Pending Verification' THEN 'pending_verification'
	WHEN la.workflow_state = 'Verified' THEN 'verified'
	WHEN la.workflow_state = 'Pending Approval' THEN 'pending_approval'
	ELSE 'draft'
END)"""

FROM_SQL = "`tabLeave Application` la JOIN `tabEmployee` e ON e.name = la.employee"
LEGACY_STATE = "Approved by HR"

SORT_SQL = {
	"name": "la.name",
	"employee_name": "la.employee_name",
	"from_date": "la.from_date",
	"bucket": "FIELD({}, {})".format(BUCKET_SQL, ", ".join(f"'{b}'" for b in BUCKETS)),
}

ROW_SELECT = f"""
	la.name, la.employee, la.employee_name, la.company, la.custom_farm AS farm,
	la.department, e.designation, la.leave_type, la.from_date, la.to_date,
	la.total_leave_days, la.half_day, la.half_day_date, {BUCKET_SQL} AS bucket,
	la.workflow_state, la.modified, la.posting_date, la.leave_approver,
	la.leave_approver_name, la.description
"""


def _where(
	from_date,
	to_date,
	company,
	farm,
	department,
	designation,
	leave_type,
	status,
	search,
	include_dates=True,
	include_status=True,
):
	"""WHERE clause (with leading WHERE) and named params for the scoped applications."""
	clauses, params = [], {}

	for index, (_field, operator, value) in enumerate(_company_conditions([], company)):
		if operator == "=":
			clauses.append(f"la.company = %(company_{index})s")
			params[f"company_{index}"] = value
		elif value:
			clauses.append(f"la.company IN %(company_{index})s")
			params[f"company_{index}"] = tuple(value)
		else:
			clauses.append("1 = 0")

	# Same permission-aware employee visibility as the sibling dashboard sections.
	visible = frappe.get_list(
		"Employee", filters=_company_conditions([], company), pluck="name", limit=0
	)
	if visible:
		clauses.append("la.employee IN %(visible)s")
		params["visible"] = tuple(visible)
	else:
		clauses.append("1 = 0")

	if include_dates:
		clauses.append("la.from_date <= %(to_date)s AND la.to_date >= %(from_date)s")
		params.update(from_date=from_date, to_date=to_date)
	for column, key, value in (
		("la.custom_farm", "farm", farm),
		("la.department", "department", department),
		("e.designation", "designation", designation),
		("la.leave_type", "leave_type", leave_type),
	):
		if value:
			clauses.append(f"{column} = %({key})s")
			params[key] = value
	if include_status and status and status in BUCKETS:
		clauses.append(f"{BUCKET_SQL} = %(status)s")
		params["status"] = status
	if search:
		clauses.append(
			"(la.employee LIKE %(search)s OR la.employee_name LIKE %(search)s OR la.name LIKE %(search)s)"
		)
		params["search"] = _like_term(search)

	return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def _date_range(from_date, to_date):
	"""The Leave section defaults to today -> today, not the leave period start."""
	today = getdate()
	return _resolve_dates(from_date or today, to_date or today)


@frappe.whitelist()
def get_leave_filter_options(company=None):
	check_hr_manager()
	all_where, all_params = _where(
		None, None, None, None, None, None, None, None, None, include_dates=False, include_status=False
	)

	def distinct(column, scope_where, scope_params):
		extra = f"{column} IS NOT NULL AND {column} != ''"
		scoped = f"{scope_where} AND {extra}" if scope_where else f"WHERE {extra}"
		return frappe.db.sql(
			f"SELECT DISTINCT {column} FROM {FROM_SQL} {scoped} ORDER BY {column}",
			scope_params,
			pluck=True,
		)

	company_where, company_params = _where(
		None, None, company, None, None, None, None, None, None, include_dates=False, include_status=False
	)
	return {
		"companies": distinct("la.company", all_where, all_params),
		"farms": distinct("la.custom_farm", company_where, company_params),
		"departments": distinct("la.department", company_where, company_params),
		"designations": distinct("e.designation", company_where, company_params),
		"leave_types": distinct("la.leave_type", company_where, company_params),
		"statuses": [{"value": key, "label": BUCKET_LABELS[key]} for key in BUCKETS],
	}


def _shape(row, in_range=None):
	today = getdate()
	row = dict(row)
	row["legacy"] = row["workflow_state"] == LEGACY_STATE
	row["days_in_state"] = date_diff(today, getdate(row["modified"]))
	row["days_in_range"] = (
		in_range.get(row["name"]) if row["bucket"] == "approved" and in_range else None
	)
	return row


@frappe.whitelist()
def get_leave_applications(
	from_date=None,
	to_date=None,
	company=None,
	farm=None,
	department=None,
	designation=None,
	leave_type=None,
	status=None,
	search=None,
	start=0,
	page_length=50,
	sort_by="from_date",
	sort_order="desc",
):
	check_hr_manager()
	from_date, to_date = _date_range(from_date, to_date)
	where, params = _where(
		from_date, to_date, company, farm, department, designation, leave_type, status, search
	)

	start = max(cint(start), 0)
	page_length = min(max(cint(page_length), 0), 500)
	order_column = SORT_SQL.get(sort_by, SORT_SQL["from_date"])
	direction = "ASC" if str(sort_order).lower() == "asc" else "DESC"

	total = frappe.db.sql(f"SELECT COUNT(*) FROM {FROM_SQL} {where}", params)[0][0]
	rows = frappe.db.sql(
		f"""SELECT {ROW_SELECT} FROM {FROM_SQL} {where}
		ORDER BY {order_column} {direction}, la.name ASC
		LIMIT %(start)s, %(page_length)s""",
		{**params, "start": start, "page_length": page_length},
		as_dict=True,
	)
	approved = [r for r in rows if r["bucket"] == "approved"]
	in_range = days_in_range(approved, from_date, to_date) if approved else {}
	return {"rows": [_shape(r, in_range) for r in rows], "total": total}


@frappe.whitelist()
def get_leave_application_detail(name):
	check_hr_manager()
	where, params = _where(None, None, None, None, None, None, None, None, None, include_dates=False)
	where = (where + " AND " if where else "WHERE ") + "la.name = %(name)s"
	rows = frappe.db.sql(
		f"SELECT {ROW_SELECT} FROM {FROM_SQL} {where}", {**params, "name": name}, as_dict=True
	)
	if not rows:
		if frappe.db.exists("Leave Application", name):
			frappe.throw(_("You are not permitted to view this application."), frappe.PermissionError)
		frappe.throw(_("Leave Application {0} not found.").format(name), frappe.DoesNotExistError)

	today = getdate()
	row = rows[0]
	detail = _shape(row)
	detail["employee_block"] = {
		"name": row["employee"],
		"employee_name": row["employee_name"],
		"company": row["company"],
		"farm": row["farm"],
		"department": row["department"],
		"designation": row["designation"],
	}

	balance = None
	pair = (row["employee"], row["leave_type"])
	# pairs_with_ledger_entries drops LWP types and pairs with no ledger entry.
	if pair in pairs_with_ledger_entries([row["employee"]], today):
		figures = compute_balances({pair}, _default_from_date(today), today).get(pair)
		if figures:
			balance = flt(figures["closing_balance"])
	detail["balance"] = balance
	return detail
