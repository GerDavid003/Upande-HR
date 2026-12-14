"""Tenure section data for the HR Manager dashboard."""

import calendar
from collections import defaultdict
from datetime import date
from statistics import median

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, getdate

from upande_hr.api.hr_dashboard import _employee_conditions, check_hr_manager
from upande_hr.api.hr_dashboard_employees import _like_term
from upande_hr.api.leaver_engine import _chunks, coverage, exit_info, records_start, tenure_years, turnover
from upande_hr.contracts.sync import LATEST_ORDER, get_latest_contract

EMPLOYEE_FIELDS = [
	"name",
	"employee_name",
	"company",
	"custom_farm",
	"branch",
	"department",
	"designation",
	"employment_type",
	"gender",
	"status",
	"date_of_joining",
	"relieving_date",
	"date_of_birth",
	"contract_end_date",
	"date_of_retirement",
]
STATUSES = ("Active", "Left", "Inactive")
LEAVER_STATUSES = ("Left", "Inactive")
SEARCH_FIELDS = ("name", "employee_name")
MILESTONES = (5, 10, 15, 20, 25, 30, 35)
WATCHLISTS = ("anniversaries", "contracts", "retirements", "cleanup")
SORTS = ("tenure_desc", "tenure_asc", "name", "exit_desc")
CONTRACT_WINDOW_DAYS = 60
ANNIVERSARY_WINDOW_DAYS = 30
RETIREMENT_WINDOW_MONTHS = 24
STILL_WITH_US_MONTHS = 18
NOT_SET = "Not set"

# (label, upper bound exclusive), in years; the last band is open-ended.
TENURE_BANDS = (
	("< 6 months", 0.5),
	("6-12 months", 1),
	("1-2 y", 2),
	("2-5 y", 5),
	("5-10 y", 10),
	("10-20 y", 20),
	("20+ y", None),
)
STAY_BANDS = (
	("< 3 months", 0.25),
	("3-6 months", 0.5),
	("6-12 months", 1),
	("1-2 y", 2),
	("2-5 y", 5),
	("5+ y", None),
)
AGE_BANDS = (
	("< 20", 20),
	("20-29", 30),
	("30-39", 40),
	("40-49", 50),
	("50-59", 60),
	("60+", None),
)
UNKNOWN_AGE = "Unknown"


# ---------------------------------------------------------------- helpers


def _period(from_date, to_date):
	if not from_date or not to_date:
		frappe.throw(_("Please choose both a From and a To date."), frappe.ValidationError)
	try:
		start, end = getdate(from_date), getdate(to_date)
	except Exception:
		frappe.throw(_("Invalid date in the period."), frappe.ValidationError)
	if start > end:
		frappe.throw(_("From date cannot be after To date."), frappe.ValidationError)
	return start, end


def _filters(company, farm, department, designation, employment_type, search, branch=None):
	return {
		"company": company,
		"farm": farm,
		"department": department,
		"designation": designation,
		"employment_type": employment_type,
		"search": search,
		"branch": branch,
	}


def _load(filters, statuses=STATUSES):
	"""Employees visible to this user (Company and Branch scope) matching the filters."""
	conditions = _employee_conditions(
		[["status", "in", list(statuses)]], filters.get("company"), filters.get("branch")
	)
	for fieldname, key in (
		("custom_farm", "farm"),
		("department", "department"),
		("designation", "designation"),
		("employment_type", "employment_type"),
	):
		if filters.get(key):
			conditions.append([fieldname, "=", filters[key]])
	search = filters.get("search")
	or_filters = [[f, "like", _like_term(search)] for f in SEARCH_FIELDS] if search else None
	rows = frappe.get_list(
		"Employee", filters=conditions, or_filters=or_filters, fields=EMPLOYEE_FIELDS, limit=0
	)
	return [r for r in rows if r.get("date_of_joining")]


def _population(filters, today):
	"""(everyone, active snapshot, leavers). The snapshot leaves out future joiners."""
	everyone = _load(filters)
	active_all = [e for e in everyone if e["status"] == "Active"]
	snapshot = [e for e in active_all if getdate(e["date_of_joining"]) <= today]
	leavers = [e for e in everyone if e["status"] in LEAVER_STATUSES]
	return everyone, active_all, snapshot, leavers


def _tenure(e, today):
	return tenure_years(e["date_of_joining"], today)


def _exit_tenure(e, entry):
	"""Tenure at exit for a dated exit, else None."""
	if entry["exit_date"] is None:
		return None
	return tenure_years(e["date_of_joining"], entry["exit_date"])


def _band_points(values, bands):
	counts = [0] * len(bands)
	for v in values:
		for i, (_label, upper) in enumerate(bands):
			if upper is None or v < upper:
				counts[i] += 1
				break
	return [{"label": label, "value": count} for (label, _upper), count in zip(bands, counts)]


def _pct(part, whole):
	return round(100 * part / whole, 1) if whole else None


def _median_by(rows, key, today):
	groups = defaultdict(list)
	for e in rows:
		groups[e.get(key) or NOT_SET].append(_tenure(e, today))
	points = [
		{"label": label, "value": round(median(values), 1), "count": len(values)}
		for label, values in groups.items()
	]
	return sorted(points, key=lambda p: (-p["value"], p["label"]))


def _months(start, end):
	"""First-of-month dates covering start..end, chronologically."""
	month = date(start.year, start.month, 1)
	last = date(end.year, end.month, 1)
	while month <= last:
		yield month
		month = add_months(month, 1)


def _month_label(month):
	return f"{calendar.month_abbr[month.month]} {month.year}"


def _month_key(day):
	day = getdate(day)
	return date(day.year, day.month, 1)


def _anniversary(joined, year):
	"""The joining anniversary in `year`; 29 February falls on 28 February in non-leap years."""
	try:
		return date(year, joined.month, joined.day)
	except ValueError:
		return date(year, 2, 28)


def _age(dob, today):
	return int((today - getdate(dob)).days / 365.25)


def _page(rows, start, page_length):
	start = max(cint(start), 0)
	page_length = min(max(cint(page_length) or 50, 1), 500)
	return {"total": len(rows), "rows": rows[start : start + page_length]}


def _base_row(e):
	return {
		"employee": e["name"],
		"employee_name": e["employee_name"],
		"company": e["company"],
		"farm": e["custom_farm"],
		"branch": e["branch"],
		"department": e["department"],
		"designation": e["designation"],
		"employment_type": e["employment_type"],
		"date_of_joining": str(getdate(e["date_of_joining"])),
	}


def _usable_leavers(leavers, info):
	"""Leavers whose exit does not precede their joining date. Only the "how long
	leavers stayed" chart needs these; the rest are counted in `negative_stay_excluded`
	but still count as exits and in turnover, by their exit date."""
	good, negative = [], 0
	for e in leavers:
		entry = info[e["name"]]
		if entry["exit_date"] is not None and entry["exit_date"] < getdate(e["date_of_joining"]):
			negative += 1
		else:
			good.append(e)
	return good, negative


# ---------------------------------------------------------------- summary


def _summary(from_date, to_date, today, filters):
	start, end = _period(from_date, to_date)
	everyone, active_all, snapshot, leavers = _population(filters, today)
	info = exit_info(leavers)
	rec_start = records_start()
	usable, negative = _usable_leavers(leavers, info)

	tenures = [_tenure(e, today) for e in snapshot]
	under_1y = sum(1 for t in tenures if t < 1)
	over_10y = sum(1 for t in tenures if t >= 10)
	flow = turnover(start, end, active_all, leavers, info, rec_start)
	joiners = [e for e in everyone if start <= getdate(e["date_of_joining"]) <= end]
	undated = [e for e in leavers if info[e["name"]]["basis"] != "recorded"]
	before_records = sum(1 for e in leavers if info[e["name"]]["basis"] == "before_records")

	cover = coverage(start, end, rec_start)
	unknown = cover == "none"

	cards = {
		"active": len(snapshot),
		"median_tenure": round(median(tenures), 1) if tenures else None,
		"avg_tenure": round(sum(tenures) / len(tenures), 1) if tenures else None,
		"under_1y": under_1y,
		"under_1y_pct": _pct(under_1y, len(snapshot)),
		"over_10y": over_10y,
		"over_10y_pct": _pct(over_10y, len(snapshot)),
		"exits": None if unknown else flow["exits"],
		"exits_recorded": None if unknown else flow["recorded"],
		"exits_estimated": None if unknown else flow["estimated"],
		"turnover_rate": None if unknown else flow["rate"],
		"joiners": len(joiners),
		"undated_exits": len(undated),
		"contracts_due": len(_contracts(snapshot, today)),
	}

	joiner_counts = defaultdict(int)
	for e in joiners:
		joiner_counts[_month_key(e["date_of_joining"])] += 1
	leaver_counts = defaultdict(lambda: {"recorded": 0, "estimated": 0})
	for e in leavers:
		entry = info[e["name"]]
		if entry["exit_date"] is not None and start <= entry["exit_date"] <= end:
			leaver_counts[_month_key(entry["exit_date"])][entry["basis"]] += 1

	stays = []
	for e in usable:
		years = _exit_tenure(e, info[e["name"]])
		if years is not None:
			stays.append(years)

	age_values = [_age(e["date_of_birth"], today) for e in snapshot if e.get("date_of_birth")]
	age_points = _band_points(age_values, AGE_BANDS)
	unknown_age = len(snapshot) - len(age_values)
	if unknown_age:
		age_points.append({"label": UNKNOWN_AGE, "value": unknown_age})

	charts = {
		"tenure_bands": _band_points(tenures, TENURE_BANDS),
		"joiners_by_month": [
			{"label": _month_label(m), "month": str(m), "value": joiner_counts.get(m, 0)}
			for m in _months(start, end)
		],
		"leavers_by_month": [
			{
				"label": _month_label(m),
				"month": str(m),
				"value": None if _unknown_month(m, rec_start, end) else leaver_counts[m]["recorded"] + leaver_counts[m]["estimated"],
				"recorded": None if _unknown_month(m, rec_start, end) else leaver_counts[m]["recorded"],
				"estimated": None if _unknown_month(m, rec_start, end) else leaver_counts[m]["estimated"],
			}
			for m in _months(start, end)
		],
		"tenure_by_department": _median_by(snapshot, "department", today),
		"tenure_by_employment_type": _median_by(snapshot, "employment_type", today),
		"age_bands": age_points,
		"stay_before_leaving": _band_points(stays, STAY_BANDS),
		"still_with_us": _still_with_us(everyone, today),
	}
	return {
		"today": str(today),
		"period": {"from": str(start), "to": str(end), "coverage": cover},
		"records_start": str(rec_start) if rec_start else None,
		"cards": cards,
		"charts": charts,
		"notes": {"before_records_hidden": before_records, "negative_stay_excluded": negative},
	}


def _unknown_month(month, rec_start, period_end=None):
	"""A month whose shown part lies wholly before records start has unknown exits, not none.

	The shown part ends at the period end when that falls inside the month: with records
	starting 21 Jul and a period ending 20 Jul, July is unknown, though July as a whole is not.
	"""
	if rec_start is None:
		return True
	shown_end = add_days(add_months(month, 1), -1)
	if period_end is not None:
		shown_end = min(shown_end, getdate(period_end))
	return shown_end < rec_start


def _still_with_us(everyone, today):
	first = _month_key(add_months(today, -(STILL_WITH_US_MONTHS - 1)))
	joined, active = defaultdict(int), defaultdict(int)
	for e in everyone:
		doj = getdate(e["date_of_joining"])
		if doj > today or _month_key(doj) < first:
			continue
		joined[_month_key(doj)] += 1
		active[_month_key(doj)] += e["status"] == "Active"
	return [
		{
			"label": _month_label(m),
			"month": str(m),
			"value": _pct(active[m], joined[m]),
			"joined": joined[m],
			"active": active[m],
		}
		for m in _months(first, today)
		if joined[m]
	]


# ---------------------------------------------------------------- watch lists


def _latest_contracts(employees):
	"""{employee: latest submitted Employee Contract name}, in contracts/sync.py's order."""
	latest = {}
	for chunk in _chunks(list(employees)):
		for row in frappe.get_all(
			"Employee Contract",
			filters={"employee": ["in", chunk], "docstatus": 1},
			fields=["name", "employee"],
			order_by=LATEST_ORDER,
			limit=0,
		):
			latest.setdefault(row["employee"], row["name"])
	return latest


def _contracts(snapshot, today):
	limit = add_days(today, CONTRACT_WINDOW_DAYS)
	rows = [
		e for e in snapshot if e.get("contract_end_date") and getdate(e["contract_end_date"]) <= limit
	]
	return sorted(rows, key=lambda e: (getdate(e["contract_end_date"]), e["name"]))


def _watchlist(list_name, today, start, page_length, filters):
	if list_name not in WATCHLISTS:
		frappe.throw(_("Unknown watch list: {0}").format(list_name), frappe.ValidationError)
	if list_name == "cleanup":
		_everyone, _active_all, _snapshot, leavers = _population(filters, today)
		info = exit_info(leavers)
		pending = [e for e in leavers if info[e["name"]]["basis"] != "recorded"]
		pending.sort(
			key=lambda e: (
				info[e["name"]]["exit_date"] is None,
				-(info[e["name"]]["exit_date"] or date.min).toordinal(),
				e["name"],
			)
		)
		rows = []
		for e in pending:
			entry = info[e["name"]]
			rows.append(
				{
					**_base_row(e),
					"status": e["status"],
					"exit_date": str(entry["exit_date"]) if entry["exit_date"] else None,
					"basis": entry["basis"],
					"source": entry["source"],
				}
			)
		return _page(rows, start, page_length)

	_everyone, _active_all, snapshot, _leavers = _population(filters, today)
	if list_name == "contracts":
		due = _contracts(snapshot, today)
		contracts = _latest_contracts(e["name"] for e in due)
		rows = []
		for e in due:
			end = getdate(e["contract_end_date"])
			rows.append(
				{
					**_base_row(e),
					"contract_end_date": str(end),
					"days_left": (end - today).days,
					"overdue": end < today,
					# Employee.contract_end_date is kept in step with this contract by
					# contracts/sync.py; None for an end date entered by hand.
					"employee_contract": contracts.get(e["name"]),
				}
			)
		return _page(rows, start, page_length)

	if list_name == "retirements":
		limit = add_months(today, RETIREMENT_WINDOW_MONTHS)
		dated = [e for e in snapshot if e.get("date_of_retirement")]
		due = sorted(
			(e for e in dated if today <= getdate(e["date_of_retirement"]) <= limit),
			key=lambda e: (getdate(e["date_of_retirement"]), e["name"]),
		)
		rows = [{**_base_row(e), "date_of_retirement": str(getdate(e["date_of_retirement"]))} for e in due]
		result = _page(rows, start, page_length)
		result["no_retirement_date"] = len(snapshot) - len(dated)
		return result

	end = add_days(today, ANNIVERSARY_WINDOW_DAYS)
	found = []
	for e in snapshot:
		joined = getdate(e["date_of_joining"])
		for year in (today.year, today.year + 1):
			day = _anniversary(joined, year)
			years = year - joined.year
			if today <= day <= end and years in MILESTONES:
				found.append((day, e["name"], {**_base_row(e), "date": str(day), "years": years}))
	found.sort(key=lambda t: (t[0], t[1]))
	return _page([row for _d, _n, row in found], start, page_length)


# ---------------------------------------------------------------- employees


def _employees(kind, today, start, page_length, sort, filters):
	if kind not in ("active", "leavers"):
		frappe.throw(_("Unknown list: {0}").format(kind), frappe.ValidationError)
	_everyone, _active_all, snapshot, leavers = _population(filters, today)
	if kind == "active":
		rows = [{**_base_row(e), "tenure_years": round(_tenure(e, today), 1)} for e in snapshot]
	else:
		info = exit_info(leavers)
		rows = []
		for e in leavers:
			entry = info[e["name"]]
			years = _exit_tenure(e, entry)
			rows.append(
				{
					**_base_row(e),
					"status": e["status"],
					"tenure_years": round(years, 1) if years is not None and years >= 0 else None,
					"exit_date": str(entry["exit_date"]) if entry["exit_date"] else None,
					"basis": entry["basis"],
					"source": entry["source"],
				}
			)
	rows.sort(key=lambda r: r["employee"])
	if sort not in SORTS:
		sort = "tenure_desc"
	if sort in ("tenure_desc", "tenure_asc"):
		known = [r for r in rows if r["tenure_years"] is not None]
		unknown = [r for r in rows if r["tenure_years"] is None]
		known.sort(key=lambda r: r["tenure_years"], reverse=sort == "tenure_desc")
		rows = known + unknown
	elif sort == "name":
		rows.sort(key=lambda r: (r["employee_name"] or "").lower())
	elif kind == "leavers":
		dated = sorted((r for r in rows if r["exit_date"]), key=lambda r: r["exit_date"], reverse=True)
		rows = dated + [r for r in rows if not r["exit_date"]]
	return _page(rows, start, page_length)


def _last_activity(employee):
	"""Each activity source's latest date for one employee (indexed by employee)."""

	def one(sql):
		rows = frappe.db.sql(sql, {"employee": employee})
		return getdate(rows[0][0]) if rows and rows[0][0] else None

	return {
		"last_checkin": one("select max(date(time)) from `tabEmployee Checkin` where employee = %(employee)s"),
		"last_attendance": one(
			"""select max(attendance_date) from `tabAttendance` where employee = %(employee)s
			and docstatus = 1 and status in ('Present', 'Half Day', 'Work From Home')"""
		),
		"last_salary_slip": one(
			"select max(end_date) from `tabSalary Slip` where employee = %(employee)s and docstatus = 1"
		),
	}


def _drawer(employee, today):
	rows = frappe.get_list(
		"Employee",
		filters=_employee_conditions([["name", "=", employee]], None),
		fields=EMPLOYEE_FIELDS,
		limit=1,
	)
	if not rows:
		frappe.throw(_("You are not permitted to view this employee."), frappe.PermissionError)
	e = rows[0]
	result = {
		"employee": {
			**_base_row(e),
			"status": e["status"],
			"date_of_birth": str(e["date_of_birth"]) if e["date_of_birth"] else None,
		},
		"employment_type": e["employment_type"],
		"contract_end_date": str(e["contract_end_date"]) if e["contract_end_date"] else None,
		"employee_contract": (get_latest_contract(e["name"]) or {}).get("name"),
		"date_of_retirement": str(e["date_of_retirement"]) if e["date_of_retirement"] else None,
		"work_history": frappe.get_all(
			"Employee Internal Work History",
			filters={"parent": employee, "parenttype": "Employee"},
			fields=["branch", "department", "designation", "from_date", "to_date"],
			order_by="idx",
			limit=0,
		),
	}
	if e["status"] in LEAVER_STATUSES:
		entry = exit_info([e])[e["name"]]
		entry.update(_last_activity(employee))
		years = _exit_tenure(e, entry)
		result["tenure_years"] = round(years, 1) if years is not None and years >= 0 else None
		result["exit_info"] = {k: (str(v) if isinstance(v, date) else v) for k, v in entry.items()}
	else:
		result["tenure_years"] = round(_tenure(e, today), 1) if getdate(e["date_of_joining"]) <= today else None
	return result


# ---------------------------------------------------------------- endpoints


@frappe.whitelist()
def get_tenure_filter_options(company=None):
	check_hr_manager()
	everyone = _load(_filters(None, None, None, None, None, None))
	rows = _load(_filters(company, None, None, None, None, None)) if company else everyone

	def distinct(fieldname, source):
		return sorted({r[fieldname] for r in source if r.get(fieldname)})

	return {
		"companies": distinct("company", everyone),
		"farms": distinct("custom_farm", rows),
		"branches": distinct("branch", rows),
		"departments": distinct("department", rows),
		"designations": distinct("designation", rows),
		"employment_types": distinct("employment_type", rows),
	}


@frappe.whitelist()
def get_tenure_summary(
	from_date=None,
	to_date=None,
	company=None,
	farm=None,
	department=None,
	designation=None,
	employment_type=None,
	search=None,
	branch=None,
):
	check_hr_manager()
	return _summary(
		from_date,
		to_date,
		getdate(),
		_filters(company, farm, department, designation, employment_type, search, branch),
	)


@frappe.whitelist()
def get_tenure_employees(
	kind,
	start=0,
	page_length=50,
	sort="tenure_desc",
	company=None,
	farm=None,
	department=None,
	designation=None,
	employment_type=None,
	search=None,
	branch=None,
):
	check_hr_manager()
	return _employees(
		kind,
		getdate(),
		start,
		page_length,
		sort,
		_filters(company, farm, department, designation, employment_type, search, branch),
	)


@frappe.whitelist()
def get_tenure_employee(employee):
	check_hr_manager()
	return _drawer(employee, getdate())


@frappe.whitelist()
def get_tenure_watchlist(
	list_name,
	start=0,
	page_length=50,
	company=None,
	farm=None,
	department=None,
	designation=None,
	employment_type=None,
	search=None,
	branch=None,
):
	check_hr_manager()
	return _watchlist(
		list_name,
		getdate(),
		start,
		page_length,
		_filters(company, farm, department, designation, employment_type, search, branch),
	)
