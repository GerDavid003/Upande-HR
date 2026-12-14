"""Per-day expansion of Leave Applications, for day-level dashboard charts."""

from collections import defaultdict

import frappe
from frappe.utils import add_days, date_diff, flt, getdate
from upande_hr.utils.holiday_compat import get_holiday_list_ranges_for_employees, get_holidays_in_ranges_map

from upande_hr.api.leave_balance_engine import days_in_range

RECONCILE_TOLERANCE = 0.01


def expand_leave_days(rows, from_date, to_date, targets=None):
	"""Spread each Leave Application over its calendar days inside [from_date, to_date].

	Returns {application name: {date: days}}; only dates with a value > 0 appear.
	Holidays (incl. weekly offs) are skipped unless the leave type includes holidays, and
	the half-day date counts 0.5.
	`targets` may carry a precomputed `days_in_range(rows, from_date, to_date)`. The per-application total is then reconciled with
	`days_in_range` so the day-level figures always add up to the balance figures.
	"""
	from_date, to_date = getdate(from_date), getdate(to_date)
	rows = list(rows)
	if not rows:
		return {}

	include_holiday = dict(frappe.get_all("Leave Type", fields=["name", "include_holiday"], as_list=True))

	employee_company = {row["employee"]: row.get("company") for row in rows}
	holiday_ranges = get_holiday_list_ranges_for_employees(employee_company, from_date, to_date)
	holidays = defaultdict(set)
	for employee, entries in get_holidays_in_ranges_map(holiday_ranges).items():
		holidays[employee] = {getdate(entry.holiday_date) for entry in entries}

	if targets is None:
		targets = days_in_range(rows, from_date, to_date)

	result = {}
	for row in rows:
		name = row["name"]
		start = max(getdate(row["from_date"]), from_date)
		end = min(getdate(row["to_date"]), to_date)
		if start > end:
			result[name] = {}
			continue

		span = [add_days(start, i) for i in range(date_diff(end, start) + 1)]
		skip_holidays = not include_holiday.get(row["leave_type"])
		employee_holidays = holidays[row["employee"]]
		is_half_day = bool(flt(row["total_leave_days"]) % 1)
		half_day_date = getdate(row["half_day_date"]) if row.get("half_day_date") else None
		single_day = getdate(row["from_date"]) == getdate(row["to_date"])

		days = {}
		for day in span:
			if skip_holidays and day in employee_holidays:
				continue
			if is_half_day and (single_day or day == half_day_date):
				days[day] = 0.5
			else:
				days[day] = 1.0

		result[name] = _reconcile(days, flt(targets.get(name)), span)
	return result


def _reconcile(days, target, span):
	total = sum(days.values())
	if abs(total - target) <= RECONCILE_TOLERANCE:
		return days
	if total > 0:
		factor = target / total
		return {day: value * factor for day, value in days.items() if value * factor > 0}
	if target > 0:
		return {day: target / len(span) for day in span}
	return days
