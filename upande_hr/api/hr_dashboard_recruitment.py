"""Recruitment section data for the HR Manager dashboard.

Scoping: recruitment records that are not tied to an employee (Job Requisition, Job
Opening, Job Applicant before hire, Interview, Interview Feedback, Job Offer, Staffing
Plan) carry no branch, so they are scoped by Company only. Everything read from Employee
or tied to one (hires, the funnel's Joined stage, the rehire pool, live headcount in the
staffing plan, Employee Onboarding) is also scoped by the user's Branch User Permissions.
A branch-restricted HR Manager therefore sees every applicant for their company, but
only the hires, leavers and onboardings of their own branches.
"""

from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate

from upande_hr.api.hr_dashboard import (
	_allowed_companies,
	_company_conditions,
	_employee_conditions,
	check_hr_manager,
)
from upande_hr.api.hr_dashboard_tenure import LEAVER_STATUSES, _period
from upande_hr.api.leaver_engine import _chunks, exit_info, tenure_years

OPENING_FIELDS = [
	"name",
	"job_title",
	"designation",
	"status",
	"posted_on",
	"closes_on",
	"closed_on",
	"company",
	"department",
	"vacancies",
	"planned_vacancies",
	"job_requisition",
	"staffing_plan",
]
# Contact details (email_id, phone_number, applicant_email) are never selected.
APPLICANT_FIELDS = ["name", "applicant_name", "status", "job_title", "source", "applicant_rating", "creation"]
REQUISITION_FIELDS = [
	"name",
	"designation",
	"department",
	"company",
	"no_of_positions",
	"posting_date",
	"expected_by",
	"completed_on",
	"status",
	"requested_by_name",
]
OPEN_REQUISITION_STATUSES = ("Pending", "Open & Approved")
PENDING_INTERVIEW_STATUSES = ("Pending", "Under Review")
INTERVIEWED_STATUSES = ("Cleared", "Rejected", "Under Review")
PENDING_ONBOARDING = ("Pending", "In Process")
STAGES = ("Applied", "Shortlisted", "Interviewed", "Offered", "Accepted", "Joined")
APPLICANT_STATUSES = ("Open", "Shortlisted", "Accepted", "Rejected")
WATCHLISTS = (
	"overdue_openings",
	"stale_interviews",
	"waiting_offers",
	"pending_onboarding",
	"overdue_requisitions",
	"rehire_pool",
)
OFFER_WAIT_DAYS = 7
NOT_RECORDED = "Not recorded"
FILTER_KEYS = ("company", "department", "designation", "opening")


# ---------------------------------------------------------------- helpers


def _filters(company=None, department=None, designation=None, opening=None):
	return {"company": company, "department": department, "designation": designation, "opening": opening}


def _page(rows, start, page_length):
	start, page_length = max(cint(start), 0), max(cint(page_length), 0) or 50
	return {"total": len(rows), "rows": rows[start : start + page_length]}


def _day(value):
	return getdate(value) if value else None


def _in_period(value, start, end):
	day = _day(value)
	return day is not None and start <= day <= end


def _mean(values, digits=1):
	return round(sum(values) / len(values), digits) if values else None


def _own_conditions(conditions, f, fields=("designation", "department")):
	"""Company permission plus the filters a doctype carries on its own fields."""
	conditions = _company_conditions(conditions, f.get("company"))
	for key in fields:
		if f.get(key):
			conditions.append([key, "=", f[key]])
	return conditions


def _openings_in_scope(f):
	"""{name: row} of openings the user may see, honouring the company filter only."""
	rows = frappe.get_list(
		"Job Opening", filters=_company_conditions([], f.get("company")), fields=OPENING_FIELDS, limit=0
	)
	return {r["name"]: r for r in rows}


def _opening_matches(opening, f):
	return (
		(not f.get("department") or opening.get("department") == f["department"])
		and (not f.get("designation") or opening.get("designation") == f["designation"])
		and (not f.get("opening") or opening["name"] == f["opening"])
	)


def _applicants(f, openings=None):
	"""Applicants visible under the filters, each with its opening's company, department, designation.

	Applicants without a known opening are visible only to an unrestricted user with no filter set.
	"""
	openings = _openings_in_scope(f) if openings is None else openings
	unlinked_ok = _allowed_companies() is None and not any(f.get(k) for k in FILTER_KEYS)
	rows = frappe.get_list("Job Applicant", fields=APPLICANT_FIELDS, limit=0)
	result = []
	for r in rows:
		opening = openings.get(r.get("job_title"))
		if opening is None:
			if not unlinked_ok:
				continue
			r.update(opening_title=None, company=None, department=None, designation=None)
		elif _opening_matches(opening, f):
			r.update(
				opening_title=opening["job_title"],
				company=opening["company"],
				department=opening["department"],
				designation=opening["designation"],
			)
		else:
			continue
		result.append(r)
	return result


def _requisitions(f, openings=None):
	conditions = _own_conditions([], f)
	if f.get("opening"):
		openings = _openings_in_scope(f) if openings is None else openings
		opening = openings.get(f["opening"])
		linked = opening and opening.get("job_requisition")
		if not linked:
			return []
		conditions.append(["name", "=", linked])
	return frappe.get_list("Job Requisition", filters=conditions, fields=REQUISITION_FIELDS, limit=0)


def _interviews(applicant_names, extra=None):
	rows = []
	for chunk in _chunks(applicant_names):
		rows += frappe.get_list(
			"Interview",
			filters=[["job_applicant", "in", chunk], ["docstatus", "<", 2]] + (extra or []),
			fields=["name", "job_applicant", "job_opening", "status", "scheduled_on"],
			limit=0,
		)
	return rows


def _offers(f, applicants, extra=None):
	"""Offers (docstatus 0 or 1) under the filters. Offers carry company and designation themselves."""
	conditions = _own_conditions([["docstatus", "<", 2]] + (extra or []), f, fields=("designation",))
	rows = frappe.get_list(
		"Job Offer",
		filters=conditions,
		fields=["name", "job_applicant", "applicant_name", "status", "offer_date", "company", "designation"],
		limit=0,
	)
	if f.get("department") or f.get("opening"):
		allowed = {a["name"] for a in applicants}
		rows = [r for r in rows if r["job_applicant"] in allowed]
	return rows


def applicant_stages(applicants):
	"""{applicant: furthest funnel stage 1-6} (see STAGES)."""
	names = list(applicants)
	stage = dict.fromkeys(names, 1)

	def reach(applicant, level):
		if applicant in stage and level > stage[applicant]:
			stage[applicant] = level

	for chunk in _chunks(names):
		in_chunk = ["job_applicant", "in", chunk]
		for r in frappe.get_list("Job Applicant", filters=[["name", "in", chunk]], fields=["name", "status"], limit=0):
			if r["status"] in ("Shortlisted", "Accepted"):
				reach(r["name"], 2)
		for r in frappe.get_list(
			"Interview", filters=[in_chunk, ["docstatus", "<", 2]], fields=["job_applicant", "status"], limit=0
		):
			reach(r["job_applicant"], 3 if r["status"] in INTERVIEWED_STATUSES else 2)
		for r in frappe.get_list("Interview Feedback", filters=[in_chunk, ["docstatus", "=", 1]], fields=["job_applicant"], limit=0):
			reach(r["job_applicant"], 3)
		for r in frappe.get_list(
			"Job Offer", filters=[in_chunk, ["docstatus", "<", 2]], fields=["job_applicant", "status"], limit=0
		):
			if r["status"] == "Accepted":
				reach(r["job_applicant"], 5)
			elif r["status"] != "Cancelled":
				reach(r["job_applicant"], 4)
		for r in frappe.get_list(
			"Employee", filters=_employee_conditions([in_chunk], None), fields=["job_applicant"], limit=0
		):
			reach(r["job_applicant"], 6)
	return stage


def _hires(applicant_names, extra=None):
	rows = []
	for chunk in _chunks(applicant_names):
		rows += frappe.get_list(
			"Employee",
			filters=_employee_conditions([["job_applicant", "in", chunk]] + (extra or []), None),
			fields=["name", "job_applicant", "date_of_joining"],
			limit=0,
		)
	return rows


def _applicant_row(a, stage=None):
	return {
		"name": a["name"],
		"applicant_name": a.get("applicant_name"),
		"status": a.get("status"),
		"source": a.get("source") or NOT_RECORDED,
		"applicant_rating": a.get("applicant_rating"),
		"creation": a.get("creation"),
		"opening": a.get("job_title"),
		"opening_title": a.get("opening_title"),
		"stage": stage,
	}


def _week_start(day):
	return add_days(day, -day.weekday())


def _weekly(dates, start, end):
	counts = Counter(_week_start(d) for d in dates)
	points, week, last = [], _week_start(start), _week_start(end)
	while week <= last:
		points.append({"label": week.strftime("%d-%m"), "value": counts.get(week, 0)})
		week = add_days(week, 7)
	return points


def _points(counter):
	return [{"label": k, "value": v} for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))]


# ---------------------------------------------------------------- summary


def _summary(from_date, to_date, today, f):
	start, end = _period(from_date, to_date)
	openings = _openings_in_scope(f)
	applicants = _applicants(f, openings)
	requisitions = _requisitions(f, openings)
	visible_openings = [o for o in openings.values() if _opening_matches(o, f)]

	names = [a["name"] for a in applicants]
	in_period = [a for a in applicants if _in_period(a["creation"], start, end)]
	period_names = [a["name"] for a in in_period]

	open_reqs = [r for r in requisitions if r["status"] in OPEN_REQUISITION_STATUSES]
	open_openings = [o for o in visible_openings if o["status"] == "Open"]
	interviews = _interviews(names)
	offers = _offers(f, applicants, [["status", "=", "Awaiting Response"]])

	# Funnel: cumulative counts of the furthest stage reached.
	stages = applicant_stages(period_names)
	funnel, previous = [], None
	for i, label in enumerate(STAGES, start=1):
		value = sum(1 for s in stages.values() if s >= i)
		pct = None if previous is None else (round(value / previous * 100, 1) if previous else 0.0)
		funnel.append({"label": label, "value": value, "pct": pct})
		previous = value

	# Hires and time to hire.
	by_applicant = {a["name"]: a for a in applicants}
	hires = [h for h in _hires(names) if _in_period(h["date_of_joining"], start, end)]
	hire_days = []
	for h in hires:
		days = (getdate(h["date_of_joining"]) - getdate(by_applicant[h["job_applicant"]]["creation"])).days
		if days >= 0:
			hire_days.append(days)

	# Time to fill.
	filled = [
		r
		for r in requisitions
		if r["status"] == "Filled"
		and r["completed_on"]
		and _in_period(r["posting_date"], start, end)
	]
	fill_days = [(getdate(r["completed_on"]) - getdate(r["posting_date"])).days for r in filled]

	# Interview results by opening: feedback on interviews scheduled in the period.
	period_interviews = [i for i in interviews if _in_period(i["scheduled_on"], start, end)]
	results = defaultdict(lambda: [0, 0])
	feedback = {}
	titles = Counter(o["job_title"] for o in openings.values())
	for chunk in _chunks([i["name"] for i in period_interviews]):
		for r in frappe.get_list(
			"Interview Feedback",
			filters=[["interview", "in", chunk], ["docstatus", "=", 1]],
			fields=["interview", "result"],
			limit=0,
		):
			feedback.setdefault(r["interview"], []).append(r["result"])
	for i in period_interviews:
		if i.get("job_opening") in openings:
			opening = openings[i["job_opening"]]
			title = opening["job_title"]
			key = (i["job_opening"], f"{title} ({i['job_opening']})" if titles[title] > 1 else title)
		else:
			key = ("", NOT_RECORDED)
		for result in feedback.get(i["name"], []):
			results[key][1] += 1
			results[key][0] += result == "Cleared"
	interview_results = [
		{"label": k[1], "value": round(c / t * 100, 1), "cleared": c, "total": t}
		for k, (c, t) in sorted(results.items(), key=lambda kv: (-(kv[1][0] / kv[1][1]), kv[0][1], kv[0][0]))
		if t
	]

	status_counts = Counter(a["status"] for a in in_period)
	ordered = list(APPLICANT_STATUSES) + sorted(s for s in status_counts if s and s not in APPLICANT_STATUSES)
	return {
		"cards": {
			"open_requisitions": len(open_reqs),
			"positions_requested": sum(cint(r["no_of_positions"]) for r in open_reqs),
			"open_openings": len(open_openings),
			"vacancies": sum(cint(o["vacancies"]) for o in open_openings),
			"in_pipeline": sum(1 for a in applicants if a["status"] in ("Open", "Shortlisted")),
			"interviews_awaiting": sum(1 for i in interviews if i["status"] in PENDING_INTERVIEW_STATUSES),
			"offers_awaiting": len(offers),
			"applicants": len(in_period),
			"hires": len(hires),
			"avg_time_to_fill": _mean(fill_days),
			"avg_time_to_hire": _mean(hire_days),
		},
		"charts": {
			"funnel": funnel,
			"sources": _points(Counter(a.get("source") or NOT_RECORDED for a in in_period)),
			"applicants_by_week": _weekly([getdate(a["creation"]) for a in in_period], start, end),
			"interview_results": interview_results,
			"days_to_fill": [
				{"label": f"{r['name']} · {r['designation']}", "value": d}
				for r, d in sorted(zip(filled, fill_days), key=lambda p: (-p[1], p[0]["name"]))
			],
			"applicants_by_status": [{"label": s, "value": status_counts.get(s, 0)} for s in ordered],
		},
	}


# ---------------------------------------------------------------- openings


def _openings_table(from_date, to_date, today, start_row, page_length, f):
	start, end = _period(from_date, to_date)
	openings = _openings_in_scope(f)
	rows = [
		o
		for o in openings.values()
		if _opening_matches(o, f) and (o["status"] == "Open" or _in_period(o["posted_on"], start, end))
	]
	rows.sort(key=lambda o: (str(o["posted_on"] or ""), o["name"]), reverse=True)
	page = _page(rows, start_row, page_length)

	wanted = {o["name"] for o in page["rows"]}
	applicants = [a for a in _applicants(f, openings) if a.get("job_title") in wanted]
	stages = applicant_stages([a["name"] for a in applicants])
	per_opening = defaultdict(list)
	for a in applicants:
		per_opening[a["job_title"]].append(stages[a["name"]])

	out = []
	for o in page["rows"]:
		levels = per_opening.get(o["name"], [])
		posted = _day(o["posted_on"])
		closed = _day(o["closed_on"]) if o["status"] != "Open" else None
		out.append(
			{
				"name": o["name"],
				"job_title": o["job_title"],
				"company": o["company"],
				"department": o["department"],
				"designation": o["designation"],
				"status": o["status"],
				"posted_on": o["posted_on"],
				"closes_on": o["closes_on"],
				"days_open": max(((closed or today) - posted).days, 0) if posted else None,
				"vacancies": cint(o["vacancies"]),
				"applicants": len(levels),
				"shortlisted": sum(1 for s in levels if s >= 2),
				"interviewed": sum(1 for s in levels if s >= 3),
				"offered": sum(1 for s in levels if s >= 4),
				"joined": sum(1 for s in levels if s >= 6),
				"overdue": _is_overdue_opening(o, today),
			}
		)
	return {"total": page["total"], "rows": out}


def _is_overdue_opening(o, today):
	return o["status"] == "Open" and bool(o["closes_on"]) and getdate(o["closes_on"]) < today


# ---------------------------------------------------------------- rehire pool


def _leavers(designations):
	if not designations:
		return []
	return frappe.get_list(
		"Employee",
		filters=_employee_conditions(
			[["status", "in", list(LEAVER_STATUSES)], ["designation", "in", list(designations)]], None
		),
		fields=[
			"name",
			"employee_name",
			"company",
			"department",
			"designation",
			"status",
			"date_of_joining",
			"relieving_date",
		],
		limit=0,
	)


def _rehire_rows(designations, openings_by_designation=None):
	leavers = _leavers(designations)
	info = exit_info(leavers)
	rows = []
	for e in leavers:
		entry = info[e["name"]]
		exit_date = entry["exit_date"]
		tenure = None
		if exit_date and e.get("date_of_joining") and exit_date >= getdate(e["date_of_joining"]):
			tenure = round(tenure_years(e["date_of_joining"], exit_date), 1)
		rows.append(
			{
				"employee": e["name"],
				"employee_name": e["employee_name"],
				"company": e["company"],
				"department": e["department"],
				"designation": e["designation"],
				"status": e["status"],
				"date_of_joining": e["date_of_joining"],
				"exit_date": exit_date,
				"exit_basis": entry["basis"],
				"tenure_at_exit": tenure,
				"openings": (openings_by_designation or {}).get(e["designation"], []),
			}
		)
	rows.sort(key=lambda r: (r["exit_date"] is None, -(r["exit_date"].toordinal() if r["exit_date"] else 0)))
	return rows


# ---------------------------------------------------------------- drawer


def _opening_detail(name):
	openings = _openings_in_scope(_filters())
	opening = openings.get(name)
	if not opening:
		frappe.throw(_("You are not permitted to view this Job Opening."), frappe.PermissionError)

	requisition = None
	if opening.get("job_requisition"):
		found = frappe.get_list(
			"Job Requisition",
			filters=_company_conditions([["name", "=", opening["job_requisition"]]], None),
			fields=REQUISITION_FIELDS,
			limit=1,
		)
		requisition = found[0] if found else None

	applicants = _applicants(_filters(opening=name), openings)
	levels = applicant_stages([a["name"] for a in applicants])
	stages = [
		{
			"stage": i,
			"label": label,
			"applicants": [_applicant_row(a, i) for a in applicants if levels[a["name"]] == i],
		}
		for i, label in enumerate(STAGES, start=1)
	]
	pool = _rehire_rows({opening["designation"]}) if opening.get("designation") else []
	return {
		"opening": opening,
		"requisition": requisition,
		"stages": stages,
		"rehire_pool": pool[:50],
		"rehire_total": len(pool),
	}


# ---------------------------------------------------------------- staffing


def _staffing(from_date, to_date, today, company, designation):
	start, end = _period(from_date, to_date)
	plans = frappe.get_list(
		"Staffing Plan",
		filters=_company_conditions([["docstatus", "<", 2]], company),
		fields=["name", "company", "from_date", "to_date"],
		limit=0,
	)
	plans = [
		p
		for p in plans
		if (getdate(p["from_date"]) <= end and getdate(p["to_date"]) >= start)
		or getdate(p["from_date"]) <= today <= getdate(p["to_date"])
		or getdate(p["from_date"]) > today
	]
	if not plans:
		return {"rows": []}
	details = frappe.get_all(
		"Staffing Plan Detail",
		filters={"parent": ["in", [p["name"] for p in plans]], "parenttype": "Staffing Plan"},
		fields=[
			"parent",
			"designation",
			"number_of_positions",
			"estimated_cost_per_position",
			"total_estimated_cost",
		],
		order_by="parent, idx",
	)
	if designation:
		details = [d for d in details if d["designation"] == designation]

	headcount = {}
	if details:
		for r in frappe.get_list(
			"Employee",
			filters=_employee_conditions(
				[["status", "=", "Active"], ["designation", "in", list({d["designation"] for d in details})]],
				company,
			),
			fields=["company", "designation"],
			limit=0,
		):
			headcount[(r["company"], r["designation"])] = headcount.get((r["company"], r["designation"]), 0) + 1
	vacancies = defaultdict(int)
	for o in frappe.get_list(
		"Job Opening",
		filters=[["status", "=", "Open"], ["staffing_plan", "in", [p["name"] for p in plans]]],
		fields=["staffing_plan", "designation", "vacancies"],
		limit=0,
	):
		vacancies[(o["staffing_plan"], o["designation"])] += cint(o["vacancies"])

	by_plan = {p["name"]: p for p in plans}
	rows = []
	for d in details:
		plan = by_plan[d["parent"]]
		planned = cint(d["number_of_positions"])
		live = headcount.get((plan["company"], d["designation"]), 0)
		cost = flt(d["total_estimated_cost"]) or planned * flt(d["estimated_cost_per_position"])
		rows.append(
			{
				"plan": plan["name"],
				"company": plan["company"],
				"from_date": plan["from_date"],
				"to_date": plan["to_date"],
				"designation": d["designation"],
				"planned": planned,
				"live_headcount": live,
				"gap": planned - live,
				"open_vacancies": vacancies.get((plan["name"], d["designation"]), 0),
				"estimated_cost": cost,
			}
		)
	return {"rows": rows}


# ---------------------------------------------------------------- watch lists


def _watchlist(list_name, today, start_row, page_length, f):
	if list_name not in WATCHLISTS:
		frappe.throw(_("Unknown watch list {0}.").format(list_name), frappe.ValidationError)
	openings = _openings_in_scope(f)

	if list_name == "overdue_openings":
		rows = [
			{
				"name": o["name"],
				"job_title": o["job_title"],
				"company": o["company"],
				"department": o["department"],
				"designation": o["designation"],
				"vacancies": cint(o["vacancies"]),
				"closes_on": o["closes_on"],
				"days_overdue": (today - getdate(o["closes_on"])).days,
			}
			for o in openings.values()
			if _opening_matches(o, f) and _is_overdue_opening(o, today)
		]
		rows.sort(key=lambda r: (-r["days_overdue"], r["name"]))

	elif list_name == "overdue_requisitions":
		rows = [
			{
				**{k: r[k] for k in REQUISITION_FIELDS if k not in ("completed_on",)},
				"days_overdue": (today - getdate(r["expected_by"])).days,
			}
			for r in _requisitions(f, openings)
			if r["status"] in OPEN_REQUISITION_STATUSES and r["expected_by"] and getdate(r["expected_by"]) < today
		]
		rows.sort(key=lambda r: (-r["days_overdue"], r["name"]))

	elif list_name == "stale_interviews":
		applicants = {a["name"]: a for a in _applicants(f, openings)}
		rows = [
			{
				"name": i["name"],
				"job_applicant": i["job_applicant"],
				"applicant_name": applicants[i["job_applicant"]]["applicant_name"],
				"job_opening": i["job_opening"],
				"opening_title": openings[i["job_opening"]]["job_title"] if i.get("job_opening") in openings else None,
				"status": i["status"],
				"scheduled_on": i["scheduled_on"],
				"days_late": (today - getdate(i["scheduled_on"])).days,
			}
			for i in _interviews(
				list(applicants), [["status", "=", "Pending"], ["scheduled_on", "<", today]]
			)
		]
		rows.sort(key=lambda r: (-r["days_late"], r["name"]))

	elif list_name == "waiting_offers":
		cutoff = add_days(today, -OFFER_WAIT_DAYS)
		rows = [
			{**o, "days_waiting": (today - getdate(o["offer_date"])).days}
			for o in _offers(
				f, _applicants(f, openings), [["status", "=", "Awaiting Response"], ["offer_date", "<", cutoff]]
			)
		]
		rows.sort(key=lambda r: (-r["days_waiting"], r["name"]))

	elif list_name == "pending_onboarding":
		conditions = _own_conditions(
			[["docstatus", "=", 1], ["boarding_status", "in", list(PENDING_ONBOARDING)]], f
		)
		rows = frappe.get_list(
			"Employee Onboarding",
			filters=conditions,
			fields=[
				"name",
				"employee",
				"employee_name",
				"job_applicant",
				"company",
				"department",
				"designation",
				"date_of_joining",
				"boarding_status",
			],
			limit=0,
		)
		if f.get("opening"):
			allowed = {a["name"] for a in _applicants(f, openings)}
			rows = [r for r in rows if r["job_applicant"] in allowed]
		# Onboarding is tied to an employee, so it follows the Branch scope too.
		visible = set()
		for chunk in _chunks({r["employee"] for r in rows if r.get("employee")}):
			visible.update(
				frappe.get_list(
					"Employee", filters=_employee_conditions([["name", "in", chunk]], None), pluck="name", limit=0
				)
			)
		rows = [r for r in rows if r.get("employee") in visible]
		for r in rows:
			r["days_waiting"] = max((today - getdate(r["date_of_joining"])).days, 0) if r["date_of_joining"] else None
		rows.sort(key=lambda r: (-(r["days_waiting"] or 0), r["name"]))

	else:  # rehire_pool
		by_designation = defaultdict(list)
		for o in openings.values():
			if o["status"] == "Open" and o.get("designation") and _opening_matches(o, f):
				by_designation[o["designation"]].append(o["name"])
		rows = _rehire_rows(set(by_designation), by_designation)

	return _page(rows, start_row, page_length)


# ---------------------------------------------------------------- endpoints


@frappe.whitelist()
def get_recruitment_filter_options(company=None):
	check_hr_manager()
	everyone = _openings_in_scope(_filters())
	rows = _openings_in_scope(_filters(company=company)) if company else everyone

	def distinct(fieldname, source):
		return sorted({r[fieldname] for r in source.values() if r.get(fieldname)})

	return {
		"companies": distinct("company", everyone),
		"departments": distinct("department", rows),
		"designations": distinct("designation", rows),
		"openings": [
			{"name": o["name"], "job_title": o["job_title"], "status": o["status"]}
			for o in sorted(rows.values(), key=lambda o: o["job_title"] or "")
		],
	}


@frappe.whitelist()
def get_recruitment_summary(from_date=None, to_date=None, company=None, department=None, designation=None, opening=None):
	check_hr_manager()
	return _summary(from_date, to_date, getdate(), _filters(company, department, designation, opening))


@frappe.whitelist()
def get_recruitment_openings(
	from_date=None,
	to_date=None,
	start=0,
	page_length=50,
	company=None,
	department=None,
	designation=None,
	opening=None,
):
	check_hr_manager()
	return _openings_table(
		from_date, to_date, getdate(), start, page_length, _filters(company, department, designation, opening)
	)


@frappe.whitelist()
def get_opening_detail(name):
	check_hr_manager()
	return _opening_detail(name)


@frappe.whitelist()
def get_staffing_plan(from_date=None, to_date=None, company=None, designation=None):
	check_hr_manager()
	return _staffing(from_date, to_date, getdate(), company, designation)


@frappe.whitelist()
def get_recruitment_watchlist(
	list_name, start=0, page_length=50, company=None, department=None, designation=None, opening=None
):
	check_hr_manager()
	return _watchlist(
		list_name, getdate(), start, page_length, _filters(company, department, designation, opening)
	)
