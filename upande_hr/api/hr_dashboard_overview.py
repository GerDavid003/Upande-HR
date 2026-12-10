"""Overview section data for the HR Manager dashboard: the workforce engine.

Everything is derived from one load of the in-scope employees and one `exit_info`
call, so exits and turnover agree with the Tenure section for the same scope.
"""

from collections import defaultdict
from statistics import median

from frappe.utils import add_days, getdate

from upande_hr.api.hr_dashboard_tenure import (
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
from upande_hr.api.leaver_engine import exit_info, headcount_at, records_start, turnover

NO_FARM = "(No farm)"
TOP_DESIGNATIONS = 15
GENDER_SEGMENTS = (("female", "Female"), ("male", "Male"), ("not_recorded", "Not recorded"))


def _context(from_date, to_date, company, farm, today, state_only=False):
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

	everyone = _load(_filters(company, farm, None, None, None, None))
	active_all = [e for e in everyone if e["status"] == "Active"]
	snapshot = [e for e in active_all if getdate(e["date_of_joining"]) <= today]
	leavers = [e for e in everyone if e["status"] in LEAVER_STATUSES]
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
		"start": records_start(),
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


def _pct_female(rows):
	return _pct(sum(1 for e in rows if _gender_key(e) == "female"), len(rows))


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
		"pct_female": {"value": _pct_female(snapshot)},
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
		tiles["headcount"]["previous"] = opening
		tiles["joiners"] = {"value": joiners, "previous": p_joiners}
		tiles["exits"] = {
			"value": flow["exits"],
			"previous": p_flow["exits"],
			"recorded": flow["recorded"],
			"estimated": flow["estimated"],
		}
		tiles["turnover"] = {"value": flow["rate"], "previous": p_flow["rate"]}
		bridge = {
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
			{"label": _month_label(m), "month": str(m), "joiners": joiner_counts[m], "exits": exit_counts[m]}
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
