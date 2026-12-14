def execute():
	"""Store the monthly deduction's cut-off, preview and catch-up defaults (25, 20, 7).
	Values HR has already set are left alone."""
	import frappe

	from upande_hr.attendance.absence_settings import CUTOFF_DAY, seed_schedule_defaults

	if not frappe.get_meta("HR Settings").has_field(CUTOFF_DAY):
		from frappe.utils.fixtures import sync_fixtures

		sync_fixtures("upande_hr")
		frappe.clear_cache(doctype="HR Settings")

	seed_schedule_defaults()
