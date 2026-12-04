"""Employee directory data for the HR Manager dashboard."""

import frappe
from frappe.utils import getdate

NOT_ASSIGNED = "__not_assigned__"


def effective_shifts(employees):
	"""Return {employee: (shift_type or None, is_default)} for every input row.

	An active Shift Assignment (latest creation) wins; otherwise the Employee's
	default_shift is used and flagged as default.
	"""
	if not employees:
		return {}
	names = [e["name"] for e in employees]
	today = getdate()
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
