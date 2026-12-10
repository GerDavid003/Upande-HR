"""Leaver engine for the HR dashboard Tenure and Recruitment sections.

Dates every employee exit: a recorded relieving date wins; otherwise the latest
sign of activity (checkin, attendance, salary slip) is an estimate; leavers with
none of these left before the records began.
"""

from collections import defaultdict
from datetime import timedelta

import frappe
from frappe.utils import getdate

BASES = ("recorded", "estimated", "before_records")
PRESENT_STATUSES = ("Present", "Half Day", "Work From Home")


def _chunks(items, size=1000):
	items = list(items)
	for i in range(0, len(items), size):
		yield items[i : i + size]


def _min_date(sql):
	rows = frappe.db.sql(sql)
	return getdate(rows[0][0]) if rows and rows[0][0] else None


def records_start():
	"""Earliest date across submitted Attendance, Employee Checkin and submitted Salary Slip."""
	found = [
		_min_date("select attendance_date from `tabAttendance` where docstatus = 1 order by attendance_date limit 1"),
		_min_date("select min(time) from `tabEmployee Checkin`"),
		_min_date("select start_date from `tabSalary Slip` where docstatus = 1 order by start_date limit 1"),
	]
	found = [d for d in found if d]
	return min(found) if found else None


def coverage(start, end, rec_start):
	"""How much of the period the records cover: exits are dated only from records start.
	"none" = wholly before it (exits unknown, not zero), "partial" = it starts inside, else "full"."""
	if rec_start is None or end < rec_start:
		return "none"
	return "partial" if start < rec_start else "full"


def _latest_by_employee(names, sql):
	"""{employee: latest date} from a grouped query taking an `names` tuple."""
	result = {}
	for chunk in _chunks(names):
		for employee, day in frappe.db.sql(sql, {"names": tuple(chunk)}):
			if day:
				result[employee] = getdate(day)
	return result


def exit_info(leavers):
	"""{employee: {exit_date, basis, source, last_checkin, last_attendance, last_salary_slip}}."""
	names = [row["name"] for row in leavers if not row.get("relieving_date")]
	checkin = _latest_by_employee(
		names,
		"select employee, max(date(time)) from `tabEmployee Checkin` where employee in %(names)s group by employee",
	)
	attendance = _latest_by_employee(
		names,
		"""select employee, max(attendance_date) from `tabAttendance`
		where employee in %(names)s and docstatus = 1
			and status in ('Present', 'Half Day', 'Work From Home')
		group by employee""",
	)
	salary = _latest_by_employee(
		names,
		"""select employee, max(end_date) from `tabSalary Slip`
		where employee in %(names)s and docstatus = 1 group by employee""",
	)

	info = {}
	for row in leavers:
		name = row["name"]
		last = {
			"checkin": checkin.get(name),
			"attendance": attendance.get(name),
			"salary_slip": salary.get(name),
		}
		entry = {
			"exit_date": None,
			"basis": "before_records",
			"source": None,
			"last_checkin": last["checkin"],
			"last_attendance": last["attendance"],
			"last_salary_slip": last["salary_slip"],
		}
		if row.get("relieving_date"):
			entry.update(exit_date=getdate(row["relieving_date"]), basis="recorded", source="relieving_date")
		else:
			dated = [(day, source) for source, day in last.items() if day]
			if dated:
				day, source = max(dated, key=lambda pair: pair[0])
				entry.update(exit_date=day, basis="estimated", source=source)
		info[name] = entry
	return info


def tenure_years(joined, on):
	return (getdate(on) - getdate(joined)).days / 365.25


def headcount_at(x, active, leavers, info, start):
	"""Employees on the books on date x. Before-records leavers count only before records start."""
	x = getdate(x)
	count = sum(1 for e in active if getdate(e["date_of_joining"]) <= x)
	for e in leavers:
		if not e.get("date_of_joining") or getdate(e["date_of_joining"]) > x:
			continue
		entry = info[e["name"]]
		if entry["exit_date"] is not None:
			count += entry["exit_date"] > x
		elif start is not None:
			count += x < start
	return count


def turnover(from_date, to_date, active, leavers, info, start):
	from_date, to_date = getdate(from_date), getdate(to_date)
	counts = defaultdict(int)
	for e in leavers:
		entry = info[e["name"]]
		if entry["exit_date"] is not None and from_date <= entry["exit_date"] <= to_date:
			counts[entry["basis"]] += 1
	exits = counts["recorded"] + counts["estimated"]
	avg = (
		headcount_at(from_date, active, leavers, info, start)
		+ headcount_at(to_date, active, leavers, info, start)
	) / 2
	return {
		"exits": exits,
		"recorded": counts["recorded"],
		"estimated": counts["estimated"],
		"avg_headcount": avg,
		"rate": round(exits / avg * 100, 1) if avg else None,
	}
