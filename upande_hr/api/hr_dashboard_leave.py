"""Leave section (applications list and detail) data for the HR Manager dashboard."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, date_diff, flt, getdate

from upande_hr.api.hr_dashboard import _employee_conditions, _scope_sql, check_hr_manager
from upande_hr.api.hr_dashboard_employees import _like_term
from upande_hr.api.hr_dashboard_leave_balances import _default_from_date, _resolve_dates
from upande_hr.api.leave_days import expand_leave_days
from upande_hr.api.leave_balance_engine import (
	compute_balances,
	days_in_range,
	pairs_with_ledger_entries,
)

# Marginpar's "Leave Application Workflow" states (workflow_state). If HR renames a state
# in the UI, change it here; nothing else in this module spells a state name.
#   Draft -> Pending Approval -> Approved (submitted, status Approved)
#   any open state -> Rejected; Approved -> Cancelled
STATE_DRAFT = "Draft"
STATE_PENDING_APPROVAL = "Pending Approval"
STATE_APPROVED = "Approved"
STATE_REJECTED = "Rejected"
STATE_CANCELLED = "Cancelled"

BUCKET_LABELS = {
	"approved": STATE_APPROVED,
	"pending_approval": STATE_PENDING_APPROVAL,
	"draft": STATE_DRAFT,
	"rejected": STATE_REJECTED,
	"cancelled": STATE_CANCELLED,
}
BUCKETS = tuple(BUCKET_LABELS)
# Open workflow states: shown in the ageing chart.
OPEN_BUCKETS = ("pending_approval",)


def _sql_str(value):
	return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


# First match wins. Approved is a submitted application with status Approved, whatever
# its workflow_state; an unsubmitted one with status Approved is still a draft. Anything
# not matched (Draft, or a state added later in the UI) lands in Draft.
BUCKET_SQL = f"""(CASE
	WHEN la.docstatus = 1 AND la.status = 'Approved' THEN 'approved'
	WHEN la.docstatus = 2 OR la.workflow_state = {_sql_str(STATE_CANCELLED)} THEN 'cancelled'
	WHEN la.status = 'Rejected' OR la.workflow_state = {_sql_str(STATE_REJECTED)} THEN 'rejected'
	WHEN la.workflow_state = {_sql_str(STATE_PENDING_APPROVAL)} THEN 'pending_approval'
	ELSE 'draft'
END)"""

# Leave Application has no farm or branch of its own on Marginpar: both come from the
# employee (their current farm and branch, not the ones at the time of the leave).
FROM_SQL = "`tabLeave Application` la JOIN `tabEmployee` e ON e.name = la.employee"

SORT_SQL = {
	"name": "la.name",
	"employee_name": "la.employee_name",
	"from_date": "la.from_date",
	"bucket": "FIELD({}, {})".format(BUCKET_SQL, ", ".join(f"'{b}'" for b in BUCKETS)),
}

ROW_SELECT = f"""
	la.name, la.employee, la.employee_name, la.company, e.custom_farm AS farm,
	la.department, e.designation, la.leave_type, la.from_date, la.to_date,
	la.total_leave_days, la.half_day, la.half_day_date, {BUCKET_SQL} AS bucket,
	la.workflow_state, la.modified, la.posting_date, la.leave_approver,
	la.leave_approver_name, la.description
"""


def _visible_employees(company, branch=None):
	return frappe.get_list(
		"Employee", filters=_employee_conditions([], company, branch), pluck="name", limit=0
	)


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
	visible=None,
	branch=None,
):
	"""WHERE clause (with leading WHERE) and named params for the scoped applications.

	`visible` is a precomputed `_visible_employees(company, branch)` to skip the permission query."""
	# Company from the application, branch from the employee (the application has none).
	clauses, params = _scope_sql("e", company, branch, company_column="la.company")

	# Same permission-aware employee visibility as the sibling dashboard sections.
	if visible is None:
		visible = _visible_employees(company, branch)
	if visible:
		clauses.append("la.employee IN %(visible)s")
		params["visible"] = tuple(visible)
	else:
		clauses.append("1 = 0")

	if include_dates:
		clauses.append("la.from_date <= %(to_date)s AND la.to_date >= %(from_date)s")
		params.update(from_date=from_date, to_date=to_date)
	for column, key, value in (
		("e.custom_farm", "farm", farm),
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
	# Farm, branch and designation lists come from employees in scope, not only from
	# those with applications, so the filters match the other tabs.
	employees = frappe.get_list(
		"Employee",
		filters=_employee_conditions([], company),
		fields=["custom_farm", "branch"],
		limit=0,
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
		"farms": sorted({e["custom_farm"] for e in employees if e.get("custom_farm")}),
		"branches": sorted({e["branch"] for e in employees if e.get("branch")}),
		"departments": distinct("la.department", company_where, company_params),
		"designations": distinct("e.designation", company_where, company_params),
		"leave_types": distinct("la.leave_type", company_where, company_params),
		"statuses": [{"value": key, "label": BUCKET_LABELS[key]} for key in BUCKETS],
	}


def _shape(row, in_range=None):
	today = getdate()
	row = dict(row)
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
	branch=None,
):
	check_hr_manager()
	from_date, to_date = _date_range(from_date, to_date)
	where, params = _where(
		from_date, to_date, company, farm, department, designation, leave_type, status, search,
		branch=branch,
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


TREND_DAILY_MAX_DAYS = 62
TOP_N = 15
AGEING_LABELS = ("0\u20133 days", "4\u20137 days", "8+ days")
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

APPROVED_SELECT = """la.name, la.employee, la.company, e.custom_farm AS farm, la.department,
	e.designation, la.leave_type, la.from_date, la.to_date, la.total_leave_days, la.half_day_date"""


def _group_chart(pairs, top=None):
	"""[(label, days)] -> [{label, value}] summed per label, descending, empty -> "(None)".

	With `top`, the smallest bars beyond the first `top` fold into one "Other" bar."""
	totals = defaultdict(float)
	for label, value in pairs:
		totals[label or "(None)"] += flt(value)
	ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
	if top and len(ordered) > top:
		rest = sum(value for _label, value in ordered[top:])
		ordered = ordered[:top] + [("Other", rest)]
	return [{"label": label, "value": round(value, 2)} for label, value in ordered]


def _month_starts(from_date, to_date):
	month = from_date.replace(day=1)
	while month <= to_date:
		yield month
		month = add_months(month, 1)


@frappe.whitelist()
def get_leave_summary(
	from_date=None,
	to_date=None,
	company=None,
	farm=None,
	department=None,
	designation=None,
	leave_type=None,
	status=None,
	search=None,
	branch=None,
):
	check_hr_manager()
	from_date, to_date = _date_range(from_date, to_date)
	today = getdate()
	visible = _visible_employees(company, branch)
	filters = (company, farm, department, designation, leave_type)

	def where(start, end, *, dates=True, with_status=False, extra=None):
		sql, params = _where(
			start, end, *filters, status, search,
			include_dates=dates, include_status=with_status, visible=visible, branch=branch,
		)
		if extra:
			sql = (sql + " AND " if sql else "WHERE ") + extra
		return sql, params

	def bucket_counts(sql, params):
		counts = dict.fromkeys(BUCKETS, 0)
		for bucket, count in frappe.db.sql(
			f"SELECT {BUCKET_SQL}, COUNT(*) FROM {FROM_SQL} {sql} GROUP BY 1", params
		):
			counts[bucket] = count
		return counts

	def approved_rows(start, end):
		sql, params = where(start, end, extra=f"{BUCKET_SQL} = 'approved'")
		return frappe.db.sql(
			f"SELECT {APPROVED_SELECT} FROM {FROM_SQL} {sql}", params, as_dict=True
		)

	# Cards honour every filter incl. Status; the funnel honours all but Status.
	no_status = bucket_counts(*where(from_date, to_date))
	counts = bucket_counts(*where(from_date, to_date, with_status=True)) if status in BUCKETS else no_status

	approved = approved_rows(from_date, to_date)
	in_range = days_in_range(approved, from_date, to_date) if approved else {}

	cards = {
		"on_leave": len({row["employee"] for row in approved}),
		"total": sum(counts.values()),
		**counts,
	}

	def by(key, top=None):
		return _group_chart(((row[key], in_range.get(row["name"])) for row in approved), top)

	# Draft -> Pending Approval -> Approved: an application that left Draft was submitted
	# for approval, whatever happened next.
	submitted = sum(no_status.values()) - no_status["draft"]

	def step(label, value):
		return {"label": label, "value": value, "pct": round(value * 100 / submitted, 1) if submitted else 0}

	funnel = {
		"steps": [
			step("Submitted for approval", submitted),
			step(STATE_APPROVED, no_status["approved"]),
		],
		"rejected": no_status["rejected"],
		"cancelled": no_status["cancelled"],
	}

	# Trend: a 1-day range is too thin to chart, so look back 30 days.
	one_day = from_date == to_date
	trend_from, trend_note = (add_days(to_date, -29), "Last 30 days") if one_day else (from_date, None)
	if one_day:
		trend_rows, trend_targets = approved_rows(trend_from, to_date), None
	else:
		trend_rows, trend_targets = approved, in_range
	expanded = expand_leave_days(trend_rows, trend_from, to_date, targets=trend_targets)
	per_day = defaultdict(float)
	for days in expanded.values():
		for day, value in days.items():
			per_day[day] += value
	if date_diff(to_date, trend_from) + 1 <= TREND_DAILY_MAX_DAYS:
		granularity = "day"
		points = [
			{"label": day.strftime("%d %b"), "value": round(per_day.get(day, 0), 2)}
			for day in (add_days(trend_from, i) for i in range(date_diff(to_date, trend_from) + 1))
		]
	else:
		granularity = "month"
		monthly = defaultdict(float)
		for day, value in per_day.items():
			monthly[day.replace(day=1)] += value
		points = [
			{"label": month.strftime("%b %Y"), "value": round(monthly.get(month, 0), 2)}
			for month in _month_starts(trend_from, to_date)
		]
	trend = {
		"granularity": granularity,
		"from": str(trend_from),
		"to": str(to_date),
		"note": trend_note,
		"points": points,
	}

	# Ageing: open workflow states, ignoring dates and Status.
	ageing_sql, ageing_params = where(None, None, dates=False, extra=f"{BUCKET_SQL} IN %(open)s")
	ages = frappe.db.sql(
		f"""SELECT CASE WHEN DATEDIFF(%(today)s, DATE(la.modified)) <= 3 THEN 0
			WHEN DATEDIFF(%(today)s, DATE(la.modified)) <= 7 THEN 1 ELSE 2 END, COUNT(*)
		FROM {FROM_SQL} {ageing_sql} GROUP BY 1""",
		{**ageing_params, "today": today, "open": OPEN_BUCKETS},
	)
	age_counts = dict(ages)
	ageing = [{"label": label, "value": age_counts.get(i, 0)} for i, label in enumerate(AGEING_LABELS)]

	# Next 7 days: approved leave from today, ignoring the dates and Status filters.
	week_end = add_days(today, 6)
	week_rows = approved_rows(today, week_end)
	on_day = defaultdict(dict)
	for row in week_rows:
		# On leave = date overlap, same definition as the On Leave card (holidays count).
		for i in range(7):
			day = add_days(today, i)
			if getdate(row["from_date"]) <= day <= getdate(row["to_date"]):
				on_day[day].setdefault(row["employee"], row)
	names = dict(
		frappe.db.get_all(
			"Employee",
			filters={"name": ("in", list({r["employee"] for r in week_rows}) or [""])},
			fields=["name", "employee_name"],
			as_list=True,
		)
	)
	next_days, people = [], []
	for i in range(7):
		day = add_days(today, i)
		next_days.append({"label": day.strftime("%a %d-%m"), "date": str(day), "value": len(on_day[day])})
		people.extend(
			{
				"date": str(day),
				"employee": employee,
				"employee_name": names.get(employee),
				"leave_type": row["leave_type"],
			}
			for employee, row in on_day[day].items()
		)

	# Sick leave by weekday, over the range (or the leave period for a 1-day range).
	if one_day:
		sick_from, sick_note = _default_from_date(to_date), "Leave period"
		sick_rows = approved_rows(sick_from, to_date)
		sick_targets = None
	else:
		sick_from, sick_note = from_date, None
		sick_rows, sick_targets = approved, in_range
	sick_rows = [r for r in sick_rows if "sick" in (r["leave_type"] or "").lower()]
	weekday = [0.0] * 7
	for days in expand_leave_days(sick_rows, sick_from, to_date, targets=sick_targets).values():
		for day, value in days.items():
			weekday[day.weekday()] += value

	return {
		"range": {"from": str(from_date), "to": str(to_date)},
		"cards": cards,
		"charts": {
			"by_farm": by("farm"),
			"by_department": by("department", TOP_N),
			"by_designation": by("designation", TOP_N),
			"by_leave_type": by("leave_type"),
			"trend": trend,
			"funnel": funnel,
			"ageing": ageing,
			"next_7_days": {"days": next_days, "people": people},
			"sick_by_weekday": {
				"from": str(sick_from),
				"to": str(to_date),
				"note": sick_note,
				"points": [{"label": label, "value": round(v, 2)} for label, v in zip(WEEKDAYS, weekday)],
			},
		},
	}
