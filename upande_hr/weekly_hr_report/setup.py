# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Defaults for Weekly HR Report Settings, written once (after_install and a patch)."""

import frappe

from upande_hr.weekly_hr_report.figures import CASUAL, MANAGEMENT, SETTINGS

DEFAULT_RULES = (
	{"match_field": "Designation", "match_value": "Task Worker", "category": CASUAL},
	{"match_field": "Any", "match_value": None, "category": MANAGEMENT},
)
# The deck's four exit reasons, keyed by Reason for Leaving as typed on Employee records.
DEFAULT_EXIT_REASONS = (
	("Resigned", "Resignation (better pay/contract)"),
	("Dismissed", "Dismissal / disciplinary"),
	("End of contract", "End of contract"),
	("Deserted", "Absconded / no-show"),
	("Desserted", "Absconded / no-show"),
	("Absconded", "Absconded / no-show"),
)
# Leave Types whose approved applications are the report's sick days, when they exist.
DEFAULT_SICK_LEAVE_TYPES = ("Sick Leave",)
# Only what no other record holds: every figure is read from the system.
DEFAULTS = {
	"bed_length_m": 41.5,
}


def seed_settings():
	"""Fill unset values only: HR's own settings are never overwritten. No employees are
	excluded here; the exclude list is site data that HR maintains."""
	settings = frappe.get_single(SETTINGS)
	changed = False
	for fieldname, value in DEFAULTS.items():
		if not settings.get(fieldname):
			settings.set(fieldname, value)
			changed = True
	if not settings.category_map:
		for rule in DEFAULT_RULES:
			settings.append("category_map", rule)
		changed = True
	if seed_exit_reasons(settings):
		changed = True
	if seed_sick_leave_types(settings):
		changed = True
	if not settings.bed_making_task:
		task = frappe.db.get_value("Task", {"subject": "Bed Making"}, "name", order_by="creation")
		if task:
			settings.bed_making_task = task
			changed = True
	if changed:
		settings.flags.ignore_permissions = True
		settings.save()


def seed_exit_reasons(settings) -> bool:
	"""Fill an empty exit reason map with the deck's four reasons; HR's own map is kept."""
	if settings.get("exit_reason_map"):
		return False
	for reason, report_as in DEFAULT_EXIT_REASONS:
		settings.append("exit_reason_map", {"reason_for_leaving": reason, "report_as": report_as})
	return True


def seed_sick_leave_types(settings) -> bool:
	"""Fill an empty Sick Leave Types list with the site's sick Leave Type; HR's list is kept."""
	if settings.get("sick_leave_types"):
		return False
	found = [t for t in DEFAULT_SICK_LEAVE_TYPES if frappe.db.exists("Leave Type", t)]
	for leave_type in found:
		settings.append("sick_leave_types", {"leave_type": leave_type})
	return bool(found)
