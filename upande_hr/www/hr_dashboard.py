import hashlib
import os

import frappe

ASSET_FILES = (
	("js", "hr-dashboard.js"),
	("js", "hr-dashboard-employees.js"),
	("js", "hr-dashboard-leave-balances.js"),
	("js", "hr-dashboard-charts.js"),
	("js", "hr-dashboard-leave.js"),
	("js", "hr-dashboard-attendance.js"),
	("js", "hr-dashboard-tenure.js"),
	("js", "hr-dashboard-recruitment.js"),
	("js", "hr-dashboard-overview.js"),
	("css", "hr-dashboard.css"),
)


def get_asset_version():
	"""Short hash of the dashboard assets' mtimes/sizes, for cache-busting."""
	h = hashlib.md5()
	for folder, name in ASSET_FILES:
		path = frappe.get_app_path("upande_hr", "public", folder, name)
		try:
			st = os.stat(path)
			h.update(f"{name}:{st.st_mtime_ns}:{st.st_size}".encode())
		except OSError:
			h.update(f"{name}:missing".encode())
	return h.hexdigest()[:10]


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/hr-dashboard"
		raise frappe.Redirect

	context.asset_version = get_asset_version()
	context.no_cache = 1
	context.show_sidebar = False
	context.full_width = True
	context.is_hr_manager = "HR Manager" in frappe.get_roles()
	context.user_email = frappe.session.user
	return context
