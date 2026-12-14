"""Weekly HR Report: every figure from the system.

- Drop the Weekly HR Report Settings values that held figures (bed target, target cost per
  metre, default wage and OT rate, the three weekly budgets): their fields are gone.
- Canteen rows: the meal moves to Meal Type. On draft reports, a row with only an amount (the
  old single combined row) is deleted: HR enters canteen per meal now. Submitted reports keep
  their rows.
- H&S row "Toolbox talks" is now "Safety training / toolbox talks".
- An empty exit reason map gets the deck's four reasons.
- Show Formulas on Print starts ticked (a new Check on a Single gets no default otherwise).

Run `execute(dry_run=True)` from bench console to see what would change.
"""

import frappe

from upande_hr.weekly_hr_report.setup import seed_exit_reasons

SETTINGS = "Weekly HR Report Settings"
REMOVED_SETTINGS = (
	"daily_bed_target",
	"target_cost_per_metre",
	"default_daily_wage",
	"default_ot_rate",
	"weekly_casual_wage_budget",
	"weekly_ot_budget",
	"weekly_canteen_budget",
)
CANTEEN = "Weekly HR Report Canteen"
OLD_HS_ITEM, NEW_HS_ITEM = "Toolbox talks", "Safety training / toolbox talks"


def execute(dry_run=False):
	log = []
	singles = frappe.db.sql(
		"select field, value from `tabSingles` where doctype = %s and field in %s",
		(SETTINGS, REMOVED_SETTINGS),
	)
	log.append(f"Settings values to drop: {list(singles)}")
	if not dry_run and singles:
		frappe.db.sql(
			"delete from `tabSingles` where doctype = %s and field in %s", (SETTINGS, REMOVED_SETTINGS)
		)
		frappe.clear_document_cache(SETTINGS, SETTINGS)

	if not frappe.db.sql(
		"select 1 from `tabSingles` where doctype = %s and field = 'show_formulas_on_print'", SETTINGS
	):
		log.append("Show Formulas on Print: ticked")
		if not dry_run:
			frappe.db.set_single_value(SETTINGS, "show_formulas_on_print", 1)

	settings = frappe.get_single(SETTINGS)
	if not settings.get("exit_reason_map"):
		log.append("Exit reason map: the deck's four reasons")
		if not dry_run:
			seed_exit_reasons(settings)
			settings.flags.ignore_permissions = True
			settings.save()

	if frappe.db.has_column(CANTEEN, "meal"):
		rows = frappe.db.sql(
			f"""select c.name, c.parent, c.meal, c.pax_per_day, c.days, c.cost_per_pax, r.docstatus
			from `tab{CANTEEN}` c join `tabWeekly HR Report` r on r.name = c.parent
			where {"ifnull(c.meal_type, '') = '' and" if frappe.db.has_column(CANTEEN, "meal_type") else ""}
			ifnull(c.meal, '') != ''""",
			as_dict=True,
		)
		for r in rows:
			combined = not (r.pax_per_day and r.days and r.cost_per_pax)
			if combined and r.docstatus == 0:
				log.append(f"Delete combined canteen row {r.parent}: {r.meal}")
				if not dry_run:
					frappe.db.delete(CANTEEN, {"name": r.name})
			else:
				log.append(f"Canteen row {r.parent}: meal type {r.meal}")
				if not dry_run:
					frappe.db.set_value(
						CANTEEN, r.name, {"meal_type": r.meal, "source": "Entered"}, update_modified=False
					)

	renamed = frappe.db.count("Weekly HR Report HS Item", {"item": OLD_HS_ITEM})
	log.append(f"H&S rows renamed to {NEW_HS_ITEM}: {renamed}")
	if not dry_run and renamed:
		frappe.db.set_value(
			"Weekly HR Report HS Item", {"item": OLD_HS_ITEM}, "item", NEW_HS_ITEM, update_modified=False
		)

	for line in log:
		print(line)
	return log
