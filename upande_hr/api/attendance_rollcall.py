"""Roll-call engine for the HR dashboard Shift & Attendance section.

For a day D every employee lands in exactly one bucket (on leave, week off,
public holiday, expected) and carries the effective shift, punches and marked
attendance for that day.
"""

from collections import defaultdict
from datetime import timedelta

import frappe
from frappe.utils import date_diff, getdate
from upande_hr.utils.holiday_compat import get_holiday_list_ranges_for_employees, get_holidays_in_ranges_map

from upande_hr.api.hr_dashboard_employees import effective_shifts

BUCKETS = ("on_leave", "week_off", "holiday", "expected")


def punch_date_sql(alias="c"):
	"""SQL expression for a punch's shift date: date(shift_start), else date(time)."""
	return f"COALESCE(DATE({alias}.shift_start), DATE({alias}.time))"


def _chunks(items, size=1000):
	items = list(items)
	for i in range(0, len(items), size):
		yield items[i : i + size]


def _days(from_date, to_date):
	return [from_date + timedelta(days=i) for i in range(date_diff(to_date, from_date) + 1)]


def _holiday_map(employees, from_date, to_date):
	"""{employee: {date: 'week_off' | 'holiday'}} for the window."""
	company = {e["name"]: e.get("company") for e in employees}
	ranges = get_holiday_list_ranges_for_employees(company, from_date, to_date)
	result = defaultdict(dict)
	for employee, entries in get_holidays_in_ranges_map(ranges).items():
		for entry in entries:
			day = getdate(entry.holiday_date)
			if from_date <= day <= to_date:
				kind = "week_off" if entry.get("weekly_off") else "holiday"
				# a weekly off wins over a public holiday on the same date
				if result[employee].get(day) != "week_off":
					result[employee][day] = kind
	return result


def _leave_map(names, from_date, to_date):
	"""Return (on_leave, half_day):
	on_leave {employee: {date: leave_type or None}} from approved applications
	(minus the half-day date) and On Leave attendance; half_day {(employee, date): leave_type}.
	"""
	on_leave = defaultdict(dict)
	half_day = {}
	wanted = set(names)
	# one query over the window each, filtered in Python: a chunked `employee IN`
	# re-scans the whole window per chunk and is several times slower
	apps = frappe.db.sql(
		"""SELECT employee, leave_type, from_date, to_date, half_day_date
		FROM `tabLeave Application`
		WHERE docstatus = 1 AND status = 'Approved'
			AND from_date <= %(to)s AND to_date >= %(from)s""",
		{"from": from_date, "to": to_date},
		as_dict=True,
	)
	for app in apps:
		if app.employee not in wanted:
			continue
		half = getdate(app.half_day_date) if app.half_day_date else None
		start, end = max(getdate(app.from_date), from_date), min(getdate(app.to_date), to_date)
		for day in _days(start, end):
			if day == half:
				half_day[(app.employee, day)] = app.leave_type
			else:
				on_leave[app.employee][day] = app.leave_type
	att = frappe.db.sql(
		"""SELECT employee, attendance_date FROM `tabAttendance`
		WHERE docstatus = 1 AND status = 'On Leave'
			AND attendance_date BETWEEN %(from)s AND %(to)s""",
		{"from": from_date, "to": to_date},
		as_dict=True,
	)
	for row in att:
		if row.employee not in wanted:
			continue
		day = getdate(row.attendance_date)
		# the leave's own On Leave attendance must not cancel its half-day exception
		if (row.employee, day) not in half_day:
			on_leave[row.employee].setdefault(day, None)
	return on_leave, half_day


def _bucket(on_leave, holidays, employee, day):
	if day in on_leave.get(employee, ()):
		return "on_leave"
	kind = holidays.get(employee, {}).get(day)
	return kind or "expected"


def bucket_series(employees, from_date, to_date, holidays=None):
	"""{date: {employee: bucket}} for every day in the window, with one holiday
	resolution and one leave query for the whole window. `holidays` is an optional
	precomputed `_holiday_map` covering the window."""
	from_date, to_date = getdate(from_date), getdate(to_date)
	if not employees:
		return {day: {} for day in _days(from_date, to_date)}
	names = [e["name"] for e in employees]
	if holidays is None:
		holidays = _holiday_map(employees, from_date, to_date)
	on_leave, _half = _leave_map(names, from_date, to_date)
	return {
		day: {n: _bucket(on_leave, holidays, n, day) for n in names}
		for day in _days(from_date, to_date)
	}


def _punches(names, day):
	"""{employee: {first_in, last_out, punches}} over punches whose shift date is `day`."""
	result = {}
	# shift_start is at most a day away from the punch time
	lo, hi = day - timedelta(days=1), day + timedelta(days=2)
	for chunk in _chunks(names):
		rows = frappe.db.sql(
			f"""SELECT c.employee,
				MIN(CASE WHEN c.log_type = 'IN' THEN c.time END) AS first_in,
				MAX(CASE WHEN c.log_type = 'OUT' THEN c.time END) AS last_out,
				COUNT(*) AS punches
			FROM `tabEmployee Checkin` c
			WHERE c.employee IN %(emps)s AND c.time >= %(lo)s AND c.time < %(hi)s
				AND {punch_date_sql("c")} = %(day)s
			GROUP BY c.employee""",
			{"emps": chunk, "lo": lo, "hi": hi, "day": day},
			as_dict=True,
		)
		for r in rows:
			result[r.employee] = r
	return result


def _attendance(names, day):
	result = {}
	for chunk in _chunks(names):
		rows = frappe.db.sql(
			"""SELECT name, employee, status, late_entry, early_exit, working_hours,
				custom_marking_reason
			FROM `tabAttendance`
			WHERE docstatus = 1 AND attendance_date = %(day)s AND employee IN %(emps)s
			ORDER BY creation""",
			{"day": day, "emps": chunk},
			as_dict=True,
		)
		for r in rows:
			result[r.employee] = {
				"name": r.name,
				"status": r.status,
				"late_entry": r.late_entry,
				"early_exit": r.early_exit,
				"working_hours": r.working_hours,
				"custom_marking_reason": r.custom_marking_reason,
			}
	return result


def roll_call(employees, day, holidays=None):
	"""{employee: roll-call record} for day `day`; see module docstring.
	`holidays` is an optional precomputed `_holiday_map` covering `day`."""
	day = getdate(day)
	if not employees:
		return {}
	names = [e["name"] for e in employees]
	if holidays is None:
		holidays = _holiday_map(employees, day, day)
	on_leave, half_day = _leave_map(names, day, day)
	shifts = effective_shifts(employees, on_date=day)
	punches = _punches(names, day)
	attendance = _attendance(names, day)

	result = {}
	for n in names:
		p = punches.get(n)
		shift, is_default = shifts.get(n, (None, False))
		result[n] = {
			"bucket": _bucket(on_leave, holidays, n, day),
			"half_day_leave": (n, day) in half_day,
			"leave_type": on_leave.get(n, {}).get(day) or half_day.get((n, day)),
			"shift": shift,
			"shift_is_default": is_default,
			"first_in": p.first_in if p else None,
			"last_out": p.last_out if p else None,
			"clocked_in": bool(p and p.first_in),
			"clocked_out": bool(p and p.last_out),
			"punches": int(p.punches) if p else 0,
			"attendance": attendance.get(n),
		}
	return result
