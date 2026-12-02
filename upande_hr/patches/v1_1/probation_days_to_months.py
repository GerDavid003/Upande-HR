"""Move the Employee probation period from days to months, then remove the days field.

For every Employee with a period in days:
- an exact multiple of 30 (30 to 360) becomes months = days / 30, and the end date is
  recalculated with the months rule (upande_hr.employee.probation.calculate_end_date);
- anything else is not converted: months stays blank (0, the Int column's "not set") and
  the end date is left as it was. These are printed and written to one Error Log entry,
  "Probation days not converted", to hand to HR. Over 360 days (13+ months) is never
  converted, since the months field refuses more than 12.

Then the Custom Field Employee-custom_probation_period_days is deleted. Frappe never drops
a column when a field goes, so tabEmployee keeps the old values in an orphan column (a
backup until someone runs `bench trim-tables`).

Writes are raw UPDATEs: no doc saves, `modified` untouched. Re-running finds no days Custom
Field and does nothing.

Dry run from a terminal:
    bench --site <site> execute \
        upande_hr.patches.v1_1.probation_days_to_months.convert --kwargs "{'dry_run': True}"
"""

import frappe

from upande_hr.employee.probation import END_DATE, MAX_MONTHS, PERIOD_MONTHS, START_DATE, calculate_end_date

DAYS = "custom_probation_period_days"
DAYS_FIELD = f"Employee-{DAYS}"
DAYS_PER_MONTH = 30
ERROR_TITLE = "Probation days not converted"


def execute():
	convert()


def convert(dry_run=False):
	"""Returns {"converted": [(employee, name, days, months, end_date)],
	"not_converted": [(employee, name, days)]}. With dry_run nothing is written."""
	result = {"converted": [], "not_converted": []}
	field_exists = frappe.db.exists("Custom Field", DAYS_FIELD)

	# Keyed on the Custom Field, not the column: Frappe leaves the column behind when the
	# field is deleted, and those leftover values must never be converted a second time.
	if field_exists and frappe.db.has_column("Employee", DAYS):
		if not dry_run:
			ensure_months_field()
		result = plan()
		report(result, dry_run)
		if not dry_run:
			apply(result)

	if field_exists and not dry_run:
		frappe.delete_doc("Custom Field", DAYS_FIELD, ignore_permissions=True, force=True)
		frappe.clear_cache(doctype="Employee")
		print(f"deleted Custom Field {DAYS_FIELD}")

	return result


def ensure_months_field():
	"""Fixtures sync after the patches, so the months column may not exist yet."""
	if not frappe.db.has_column("Employee", PERIOD_MONTHS):
		from frappe.utils.fixtures import sync_fixtures

		sync_fixtures("upande_hr")
		frappe.clear_cache(doctype="Employee")


def plan():
	converted, not_converted = [], []
	rows = frappe.db.sql(
		f"""select name, employee_name, `{DAYS}`, `{START_DATE}`, date_of_joining
		from `tabEmployee` where coalesce(`{DAYS}`, 0) != 0 order by name""",
	)
	for name, employee_name, days, start_date, date_of_joining in rows:
		days = int(days)
		if days > 0 and days % DAYS_PER_MONTH == 0 and days // DAYS_PER_MONTH <= MAX_MONTHS:
			months = days // DAYS_PER_MONTH
			end_date = calculate_end_date(start_date or date_of_joining, months)
			converted.append((name, employee_name, days, months, end_date))
		else:
			not_converted.append((name, employee_name, days))
	return {"converted": converted, "not_converted": not_converted}


def report(result, dry_run):
	prefix = "[dry run] would convert" if dry_run else "converted"
	for name, employee_name, days, months, end_date in result["converted"]:
		print(f"{prefix} {name} ({employee_name}): {days} days -> {months} months, ends {end_date or '-'}")
	for name, employee_name, days in result["not_converted"]:
		print(f"not converted {name} ({employee_name}): {days} days")
	print(f"{len(result['converted'])} converted, {len(result['not_converted'])} not converted")


def apply(result):
	for name, _employee_name, _days, months, end_date in result["converted"]:
		frappe.db.set_value(
			"Employee", name, {PERIOD_MONTHS: months, END_DATE: end_date}, update_modified=False
		)

	if result["not_converted"]:
		lines = [f"{name}\t{employee_name}\t{days}" for name, employee_name, days in result["not_converted"]]
		frappe.log_error(
			title=ERROR_TITLE,
			message=(
				"Probation Period (in days) was replaced by Probation Period (in months). These "
				f"employees' days were not a multiple of {DAYS_PER_MONTH} (or were over "
				f"{MAX_MONTHS * DAYS_PER_MONTH}), so their months were left blank and their "
				"Probation End Date was not changed. It goes blank the next time the employee is "
				"saved unless HR enters the months.\n\n"
				"Employee\tName\tOld days\n" + "\n".join(lines)
			),
			reference_doctype="Employee",
		)
