# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Defaults for Weekly HR Report Settings, written once (after_install and a patch)."""

import frappe

from upande_hr.weekly_hr_report.figures import CASUAL, MANAGEMENT, SETTINGS

DEFAULT_RULES = (
	{"match_field": "Designation", "match_value": "Task Worker", "category": CASUAL},
	{"match_field": "Any", "match_value": None, "category": MANAGEMENT},
)
DEFAULTS = {
	"daily_bed_target": 36,
	"bed_length_m": 41.5,
	"target_cost_per_metre": 9.64,
	"default_daily_wage": 400,
	"default_ot_rate": 75,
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
	if not settings.bed_making_task:
		task = frappe.db.get_value("Task", {"subject": "Bed Making"}, "name", order_by="creation")
		if task:
			settings.bed_making_task = task
			changed = True
	if changed:
		settings.flags.ignore_permissions = True
		settings.save()
