"""Overview section data for the HR Manager dashboard: the workforce engine.

Everything is derived from one load of the in-scope employees and one `exit_info`
call, so exits and turnover agree with the Tenure section for the same scope.
"""

from collections import defaultdict
from statistics import median

import frappe
from frappe.utils import add_days, add_months, cint, getdate

from upande_hr.api.hr_dashboard import TEST_FARM, check_hr_manager
from upande_hr.api.hr_dashboard_attendance import PRESENT_STATUSES, _rate
from upande_hr.api.hr_dashboard_recruitment import _filters as _recruitment_filters
from upande_hr.api.hr_dashboard_recruitment import _openings_in_scope, _summary as _recruitment_summary
from upande_hr.api.hr_dashboard_tenure import (
	_unknown_month,
	LEAVER_STATUSES,
	NOT_SET,
	TENURE_BANDS,
	_band_points,
	_filters,
	_load,
	_month_key,
	_month_label,
	_months,
	_pct,
	_period,
	_tenure,
)
from upande_hr.api.leaver_engine import _chunks, coverage, exit_info, headcount_at, records_start, turnover
from upande_hr.api.leave_balance_engine import days_in_range

NO_FARM = "(No farm)"
TOP_DESIGNATIONS = 15
ATTENDANCE_WINDOW_DAYS = 30
ATTENDANCE_SQL = """SELECT employee, status, COUNT(*) AS days FROM `tabAttendance`
	WHERE docstatus = 1 AND attendance_date BETWEEN %(from)s AND %(to)s
	GROUP BY employee, status"""
GENDER_SEGMENTS = (("female", "Female"), ("male", "Male"), ("not_recorded", "Not recorded"))


def _is_test_employee(e):
	return e.get("custom_farm") == TEST_FARM or e.get("branch") == TEST_FARM


def _without_test_farm(rows, farm=None, branch=None):
	"""Drop Test Farm employees unless the farm or branch filter selects Test Farm."""
	if TEST_FARM in (farm, branch):
		return rows
	return [e for e in rows if not _is_test_employee(e)]


def _context(from_date, to_date, company, farm, today, state_only=False, branch=None):
	"""Everything the Overview needs, computed once. With `state_only` the period is
	not read, so a blank or reversed period is not an error and the period fields are None."""
	today = getdate(today)
	start = end = prev_from = prev_to = None
	if not state_only:
		start, end = _period(from_date, to_date)
		end = min(end, today)
		start = min(start, end)
		days = (end - start).days + 1
		prev_to = add_days(start, -1)
		prev_from = add_days(prev_to, -(days - 1))

	loaded = _load(_filters(company, farm, None, None, None, None, branch))
	everyone = _without_test_farm(loaded, farm, branch)
	active_all = [e for e in everyone if e["status"] == "Active"]
	snapshot = [e for e in active_all if getdate(e["date_of_joining"]) <= today]
	leavers = [e for e in everyone if e["status"] in LEAVER_STATUSES]
	rec_start = records_start()
	return {
		"today": today,
		"from": start,
		"to": end,
		"prev_from": prev_from,
		"prev_to": prev_to,
		"state_only": state_only,
		"everyone": everyone,
		"snapshot": snapshot,
		"active_all": active_all,
		"leavers": leavers,
		"info": exit_info(leavers),
		"start": rec_start,
		"coverage": None if state_only else coverage(start, end, rec_start),
		"test_farm_hidden": sum(
			1 for e in loaded if e["status"] == "Active" and _is_test_employee(e)
		) if len(loaded) != len(everyone) else 0,
	}


def _gender_key(e):
	return {"Female": "female", "Male": "male"}.get(e.get("gender"), "not_recorded")


def _segments(rows):
	counts = defaultdict(int)
	for e in rows:
		counts[_gender_key(e)] += 1
	return [
		{"key": key, "label": label, "value": counts[key]}
		for key, label in GENDER_SEGMENTS
		if key != "not_recorded" or counts[key]
	]


def _group(rows, key_fn):
	groups = defaultdict(list)
	for e in rows:
		groups[key_fn(e)].append(e)
	return groups


def _distribution_rows(groups):
	rows = [{"label": label, "total": len(members), "segments": _segments(members)} for label, members in groups.items()]
	return sorted(rows, key=lambda r: (-r["total"], r["label"]))


def _designation_rows(snapshot):
	rows = _distribution_rows(_group(snapshot, lambda e: e.get("designation") or NOT_SET))
	if len(rows) <= TOP_DESIGNATIONS:
		return rows
	top, rest = rows[:TOP_DESIGNATIONS], rows[TOP_DESIGNATIONS:]
	merged = defaultdict(int)
	for row in rest:
		for seg in row["segments"]:
			merged[seg["key"]] += seg["value"]
	other = {
		"label": f"Other ({len(rest)} designations)",
		"total": sum(r["total"] for r in rest),
		"segments": [
			{"key": key, "label": label, "value": merged[key]}
			for key, label in GENDER_SEGMENTS
			if key != "not_recorded" or merged[key]
		],
	}
	return top + [other]


def _farm(e):
	return e.get("custom_farm") or NO_FARM


def _median_tenure(rows, today):
	values = [_tenure(e, today) for e in rows]
	return round(median(values), 1) if values else None


def _gender_count(rows, key):
	return sum(1 for e in rows if _gender_key(e) == key)


def _pct_female(rows):
	return _pct(_gender_count(rows, "female"), len(rows))


def _pct_male(rows):
	return _pct(_gender_count(rows, "male"), len(rows))


def _flow(ctx, active, leavers, joiners_pool, start, end):
	"""(joiners, turnover dict) for one period over the given employees."""
	joiners = sum(1 for e in joiners_pool if start <= getdate(e["date_of_joining"]) <= end)
	return joiners, turnover(start, end, active, leavers, ctx["info"], ctx["start"])


def _workforce(ctx):
	today, snapshot, info = ctx["today"], ctx["snapshot"], ctx["info"]
	active_all, leavers, everyone, rec_start = ctx["active_all"], ctx["leavers"], ctx["everyone"], ctx["start"]
	state_only = ctx["state_only"]
	start, end = ctx["from"], ctx["to"]

	tiles = {
		"headcount": {"value": len(snapshot), "previous": None},
		"pct_female": {"value": _pct_female(snapshot), "count": _gender_count(snapshot, "female")},
		"pct_male": {"value": _pct_male(snapshot), "count": _gender_count(snapshot, "male")},
		"joiners": None,
		"exits": None,
		"turnover": None,
		"median_tenure": {"value": _median_tenure(snapshot, today)},
	}
	bridge = None
	flow_by_month = None
	if not state_only:
		joiners, flow = _flow(ctx, active_all, leavers, everyone, start, end)
		p_joiners, p_flow = _flow(ctx, active_all, leavers, everyone, ctx["prev_from"], ctx["prev_to"])
		opening = headcount_at(add_days(start, -1), active_all, leavers, info, rec_start)
		closing = headcount_at(end, active_all, leavers, info, rec_start)
		# the day before From precedes records start: undated leavers are counted as still
		# employed there, so the comparison would be an artefact
		tiles["headcount"]["previous"] = None if rec_start is None or add_days(start, -1) < rec_start else opening
		unknown = ctx["coverage"] == "none"
		# exits are not recorded before records start: a previous period reaching back
		# there would read as 0 exits, so it has no comparable figure
		before_records = rec_start is not None and ctx["prev_from"] < rec_start
		tiles["joiners"] = {"value": joiners, "previous": p_joiners}
		tiles["exits"] = {
			"value": None if unknown else flow["exits"],
			"previous": None if before_records else p_flow["exits"],
			"recorded": None if unknown else flow["recorded"],
			"estimated": None if unknown else flow["estimated"],
		}
		tiles["turnover"] = {
			"value": None if unknown else flow["rate"],
			"previous": None if before_records else p_flow["rate"],
		}
		bridge = None if unknown else {
			"start": opening,
			"joiners": joiners,
			"exits": flow["exits"],
			"adjustment": closing - (opening + joiners - flow["exits"]),
			"end": closing,
		}
		joiner_counts, exit_counts = defaultdict(int), defaultdict(int)
		for e in everyone:
			if start <= getdate(e["date_of_joining"]) <= end:
				joiner_counts[_month_key(e["date_of_joining"])] += 1
		for e in leavers:
			day = info[e["name"]]["exit_date"]
			if day is not None and start <= day <= end:
				exit_counts[_month_key(day)] += 1
		flow_by_month = [
			{
				"label": _month_label(m), "month": str(m), "joiners": joiner_counts[m],
				# a month whose shown part is wholly before records start: exits unknown, not none
				"exits": None if _unknown_month(m, rec_start, end) else exit_counts[m],
			}
			for m in _months(start, end)
		]

	farms = sorted({_farm(e) for e in everyone})
	by_farm = {
		"snapshot": _group(snapshot, _farm),
		"active": _group(active_all, _farm),
		"leavers": _group(leavers, _farm),
		"everyone": _group(everyone, _farm),
	}
	scorecard_rows = {}
	for farm in farms:
		snap = by_farm["snapshot"].get(farm, [])
		row = {
			"farm": farm,
			"headcount": len(snap),
			"pct_female": _pct_female(snap),
			"pct_male": _pct_male(snap),
			"joiners": None,
			"exits": None,
			"turnover": None,
			"median_tenure": _median_tenure(snap, today),
		}
		if not state_only:
			row["joiners"], farm_flow = _flow(
				ctx, by_farm["active"].get(farm, []), by_farm["leavers"].get(farm, []),
				by_farm["everyone"].get(farm, []), start, end,
			)
			if ctx["coverage"] != "none":
				row["exits"], row["turnover"] = farm_flow["exits"], farm_flow["rate"]
		scorecard_rows[farm] = row

	return {
		"tiles": tiles,
		"scorecard_rows": scorecard_rows,
		"distribution": {
			"farm": _distribution_rows(by_farm["snapshot"]),
			"department": _distribution_rows(_group(snapshot, lambda e: e.get("department") or NOT_SET)),
			"designation": _designation_rows(snapshot),
		},
		"bridge": bridge,
		"flow_by_month": flow_by_month,
		"tenure_bands": _band_points([_tenure(e, today) for e in snapshot], TENURE_BANDS),
	}


# ---------------------------------------------------------------- activity readers


def _attendance_window(to_date, farm_of):
	"""({farm: [present, marked]}, [present, marked]) for the 30 days ending `to_date`,
	counting only employees in `farm_of`. One grouped query on the attendance_date index."""
	rows = frappe.db.sql(
		ATTENDANCE_SQL, {"from": add_days(to_date, 1 - ATTENDANCE_WINDOW_DAYS), "to": to_date}, as_dict=True
	)
	by_farm, total = defaultdict(lambda: [0, 0]), [0, 0]
	for r in rows:
		farm = farm_of.get(r["employee"])
		if farm is None or r["status"] not in PRESENT_STATUSES + ("Absent",):
			continue
		present = r["status"] in PRESENT_STATUSES
		for cell in (by_farm[farm], total):
			cell[0] += r["days"] if present else 0
			cell[1] += r["days"]
	return by_farm, total


def _approved_leave(employees, start, today):
	"""Approved applications of `employees` that overlap [start, today]."""
	rows = []
	for chunk in _chunks(employees):
		rows += frappe.db.sql(
			"""SELECT name, employee, leave_type, from_date, to_date, total_leave_days, half_day, half_day_date
			FROM `tabLeave Application`
			WHERE employee IN %(employees)s AND docstatus = 1 AND status = 'Approved'
			AND from_date <= %(to)s AND to_date >= %(from)s""",
			{"employees": chunk, "from": start, "to": today},
			as_dict=True,
		)
	return rows


def _vacancies(ctx, company, farm, branch=None):
	"""(total open vacancies, {farm: vacancies credited}). A farm is credited with an opening
	only when every Active employee of the opening's department is on that one farm."""
	openings = [o for o in _openings_in_scope(_recruitment_filters(company)).values() if o["status"] == "Open"]
	if farm:
		active = [
			e
			for e in _without_test_farm(_load(_filters(company, None, None, None, None, None, branch)), branch=branch)
			if e["status"] == "Active"
		]
	else:
		active = ctx["active_all"]
	farms_of = defaultdict(set)
	for e in active:
		farms_of[e.get("department")].add(_farm(e))
	total, credits = 0, defaultdict(int)
	for o in openings:
		count = cint(o["vacancies"])
		total += count
		owners = farms_of.get(o.get("department")) if o.get("department") else None
		if owners and len(owners) == 1:
			credits[next(iter(owners))] += count
	return total, credits


def _rate_of(cell):
	return _rate(cell[0], cell[1], cell[1])


# ---------------------------------------------------------------- assembly


def _overview(ctx, company, farm, branch=None):
	wf = _workforce(ctx)
	tiles, rows = wf["tiles"], wf["scorecard_rows"]
	today, snapshot, state_only = ctx["today"], ctx["snapshot"], ctx["state_only"]
	farm_of = {e["name"]: _farm(e) for e in snapshot}
	headcount = defaultdict(int)
	for f in farm_of.values():
		headcount[f] += 1

	leave_rows = _approved_leave(list(farm_of), today if state_only else ctx["from"], today) if farm_of else []
	on_leave = defaultdict(set)
	for r in leave_rows:
		if getdate(r["from_date"]) <= today <= getdate(r["to_date"]):
			on_leave[farm_of[r["employee"]]].add(r["employee"])
	tiles["on_leave_today"] = {"value": sum(len(v) for v in on_leave.values())}

	att_by_farm, att_total = None, None
	leave_by_farm = None
	period = None
	tiles["attendance_rate"] = None
	if not state_only:
		att_to = ctx["to"]
		att_by_farm, att_total = _attendance_window(att_to, farm_of)
		_, prev_total = _attendance_window(add_days(att_to, -ATTENDANCE_WINDOW_DAYS), farm_of)
		tiles["attendance_rate"] = {"value": _rate_of(att_total), "previous": _rate_of(prev_total)}
		days = defaultdict(float)
		per_app = days_in_range(leave_rows, ctx["from"], ctx["to"])
		for r in leave_rows:
			days[farm_of[r["employee"]]] += per_app[r["name"]]
		leave_by_farm = [
			{"label": f, "value": round(days[f] / n, 1), "days": round(days[f], 1), "headcount": n}
			for f, n in sorted(headcount.items())
		]
		period = {
			"from": str(ctx["from"]), "to": str(ctx["to"]),
			"prev_from": str(ctx["prev_from"]), "prev_to": str(ctx["prev_to"]),
			"att_from": str(add_days(att_to, 1 - ATTENDANCE_WINDOW_DAYS)), "att_to": str(att_to),
			"att_prev_from": str(add_days(att_to, 1 - 2 * ATTENDANCE_WINDOW_DAYS)),
			"att_prev_to": str(add_days(att_to, -ATTENDANCE_WINDOW_DAYS)),
			"today": str(today),
			"records_start": str(ctx["start"]) if ctx["start"] else None,
			"coverage": ctx["coverage"],
		}

	total_vac, credits = _vacancies(ctx, company, farm, branch)
	attributable = sum(credits.values())
	tiles["open_vacancies"] = {
		"value": (credits.get(farm) or None) if farm else total_vac,
		"attributable": (credits.get(farm) or 0) if farm else attributable,
	}

	for name, row in rows.items():
		row["attendance_rate"] = _rate_of(att_by_farm[name]) if att_by_farm is not None and name in att_by_farm else None
		row["on_leave_today"] = len(on_leave.get(name, ()))
		row["open_vacancies"] = credits.get(name) or None
	ordered = sorted(rows.values(), key=lambda r: (-r["headcount"], r["farm"]))
	total = {
		"farm": "Total",
		"headcount": tiles["headcount"]["value"],
		"pct_female": tiles["pct_female"]["value"],
		"pct_male": tiles["pct_male"]["value"],
		"attendance_rate": tiles["attendance_rate"] and tiles["attendance_rate"]["value"],
		"on_leave_today": tiles["on_leave_today"]["value"],
		"joiners": tiles["joiners"] and tiles["joiners"]["value"],
		"exits": tiles["exits"] and tiles["exits"]["value"],
		"turnover": tiles["turnover"] and tiles["turnover"]["value"],
		"median_tenure": tiles["median_tenure"]["value"],
		"open_vacancies": tiles["open_vacancies"]["value"],
	}

	attendance_chart = None
	if att_by_farm is not None:
		attendance_chart = sorted(
			(
				{"label": f, "value": _rate_of(att_by_farm[f]) if f in att_by_farm else None,
				 "present": att_by_farm[f][0] if f in att_by_farm else 0,
				 "marked": att_by_farm[f][1] if f in att_by_farm else 0}
				for f in headcount
			),
			key=lambda c: (c["value"] is None, c["value"] or 0, c["label"]),
		)
	funnel = None
	if not state_only:
		funnel = _recruitment_summary(
			str(ctx["from"]), str(ctx["to"]), today, _recruitment_filters(company)
		)["charts"]["funnel"]

	empty = not ctx["everyone"]
	return {
		"notes": {"test_farm": TEST_FARM, "test_farm_hidden": ctx["test_farm_hidden"]},
		"period": period,
		"tiles": tiles,
		"scorecard": {"rows": ordered, "total": total},
		"distribution": wf["distribution"],
		"charts": {
			"bridge": wf["bridge"],
			"flow_by_month": None if state_only else ([] if empty else wf["flow_by_month"]),
			"attendance_by_farm": attendance_chart,
			"leave_by_farm": leave_by_farm,
			"funnel": funnel,
			"tenure_bands": [] if empty else wf["tenure_bands"],
		},
	}


# ---------------------------------------------------------------- endpoints


@frappe.whitelist()
def get_overview_filter_options(company=None):
	check_hr_manager()
	everyone = _load(_filters(None, None, None, None, None, None))
	rows = _load(_filters(company, None, None, None, None, None)) if company else everyone
	# Test Farm stays in the lists so it can be picked explicitly.
	return {
		"companies": sorted({r["company"] for r in everyone if r.get("company")}),
		"farms": sorted({r["custom_farm"] for r in rows if r.get("custom_farm")}),
		"branches": sorted({r["branch"] for r in rows if r.get("branch")}),
		"test_farm": TEST_FARM,
	}


@frappe.whitelist()
def get_overview(from_date=None, to_date=None, company=None, farm=None, state_only=0, branch=None):
	check_hr_manager()
	ctx = _context(from_date, to_date, company, farm, getdate(), state_only=bool(cint(state_only)), branch=branch)
	return _overview(ctx, company, farm, branch)
