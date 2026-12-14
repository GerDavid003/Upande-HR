import os

import frappe
from frappe.tests import IntegrationTestCase

from upande_hr.www import hr_dashboard
from upande_hr.api import hr_dashboard_testing as T


class IntegrationTestHRDashboardContext(IntegrationTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")

	def test_guest_is_redirected_to_login(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.Redirect):
			hr_dashboard.get_context({})
		self.assertEqual(
			frappe.local.flags.redirect_location, "/login?redirect-to=/hr-dashboard"
		)

	def test_hr_manager_context_flags_allowed(self):
		T.as_hr()
		context = frappe._dict()
		hr_dashboard.get_context(context)
		self.assertTrue(context.is_hr_manager)
		self.assertEqual(context.user_email, T.HR)
		self.assertEqual(context.no_cache, 1)
		self.assertFalse(context.show_sidebar)
		self.assertTrue(context.asset_version)

	def test_non_hr_manager_context_flags_denied(self):
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": "no-hr-role-2@example.com",
				"first_name": "No HR Role 2",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
		frappe.set_user(user.name)
		context = frappe._dict()
		hr_dashboard.get_context(context)
		self.assertFalse(context.is_hr_manager)

	def test_leave_assets_affect_version_and_are_loaded(self):
		self.assertIn(("js", "hr-dashboard-charts.js"), hr_dashboard.ASSET_FILES)
		self.assertIn(("js", "hr-dashboard-leave.js"), hr_dashboard.ASSET_FILES)
		before = hr_dashboard.get_asset_version()
		path = frappe.get_app_path("upande_hr", "public", "js", "hr-dashboard-leave.js")
		st = os.stat(path)
		os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
		try:
			self.assertNotEqual(before, hr_dashboard.get_asset_version())
		finally:
			os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))

		with open(os.path.join(os.path.dirname(hr_dashboard.__file__), "hr-dashboard.html")) as f:
			html = f.read()
		charts = html.index("hr-dashboard-charts.js?v={{ asset_version }}")
		leave = html.index("hr-dashboard-leave.js?v={{ asset_version }}")
		self.assertLess(charts, leave)

	def test_attendance_asset_is_registered_and_loaded_after_leave(self):
		self.assertIn(("js", "hr-dashboard-attendance.js"), hr_dashboard.ASSET_FILES)
		with open(os.path.join(os.path.dirname(hr_dashboard.__file__), "hr-dashboard.html")) as f:
			html = f.read()
		leave = html.index("hr-dashboard-leave.js?v={{ asset_version }}")
		attendance = html.index("hr-dashboard-attendance.js?v={{ asset_version }}")
		self.assertLess(leave, attendance)

	def test_tenure_asset_is_registered_and_loaded_after_attendance(self):
		self.assertIn(("js", "hr-dashboard-tenure.js"), hr_dashboard.ASSET_FILES)
		with open(os.path.join(os.path.dirname(hr_dashboard.__file__), "hr-dashboard.html")) as f:
			html = f.read()
		attendance = html.index("hr-dashboard-attendance.js?v={{ asset_version }}")
		tenure = html.index("hr-dashboard-tenure.js?v={{ asset_version }}")
		self.assertLess(attendance, tenure)

	def test_recruitment_asset_is_registered_and_loaded_after_tenure(self):
		self.assertIn(("js", "hr-dashboard-recruitment.js"), hr_dashboard.ASSET_FILES)
		with open(os.path.join(os.path.dirname(hr_dashboard.__file__), "hr-dashboard.html")) as f:
			html = f.read()
		tenure = html.index("hr-dashboard-tenure.js?v={{ asset_version }}")
		recruitment = html.index("hr-dashboard-recruitment.js?v={{ asset_version }}")
		self.assertLess(tenure, recruitment)

	def test_overview_asset_is_registered_and_loaded_after_recruitment(self):
		self.assertIn(("js", "hr-dashboard-overview.js"), hr_dashboard.ASSET_FILES)
		with open(os.path.join(os.path.dirname(hr_dashboard.__file__), "hr-dashboard.html")) as f:
			html = f.read()
		recruitment = html.index("hr-dashboard-recruitment.js?v={{ asset_version }}")
		overview = html.index("hr-dashboard-overview.js?v={{ asset_version }}")
		self.assertLess(recruitment, overview)
