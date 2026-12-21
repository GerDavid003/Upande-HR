app_name = "upande_hr"
app_title = "Upande Hr"
app_publisher = "Upande"
app_description = "HR customisations for Upande"
app_email = "otieno@upande.com"
app_license = "mit"

# Apps
# ------------------

# Bulk Overtime Entry (upande_ta) is read when checking for an overtime overlap on
# the same employee/date. Every read of it is still guarded with frappe.db.exists so
# the check degrades quietly rather than hard-failing.
required_apps = ["upande_ta"]

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "upande_hr",
# 		"logo": "/assets/upande_hr/logo.png",
# 		"title": "Upande Hr",
# 		"route": "/upande_hr",
# 		"has_permission": "upande_hr.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/upande_hr/css/upande_hr.css"
# app_include_js = "/assets/upande_hr/js/upande_hr.js"

# include js, css files in header of web template
# web_include_css = "/assets/upande_hr/css/upande_hr.css"
# web_include_js = "/assets/upande_hr/js/upande_hr.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "upande_hr/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
doctype_js = {
	"Employee": "public/js/employee.js",
	"Disciplinary Case": "public/js/disciplinary_case.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "upande_hr/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "upande_hr.utils.jinja_methods",
# 	"filters": "upande_hr.utils.jinja_filters"
# }
jinja = {
	"methods": [
		"upande_hr.weekly_hr_report.print_assets.weekly_hr_report_assets",
		"upande_hr.weekly_hr_report.print_assets.weekly_hr_report_formulas",
	]
}

# Fixtures
# ------------

# Filtered by name rather than by module: a module filter sweeps in every Custom Field
# anyone later tags to "Upande Hr", including ones this app never created.
#
# The Employee statutory fields (national_id, tax_id, nssf_no, sha_no and their column
# break) are deliberately NOT here. TSH already carries an equivalent, correctly
# prefixed set — custom_national_id_no, custom_kra_pin, custom_nssf_no, custom_sha_no —
# inside its own custom_statutory_details section, so shipping the unprefixed ones would
# put a second, duplicate block of statutory fields on the Employee form. They need the
# custom_ prefix before they ship anywhere; that is a separate PR against main.
fixtures = [
	{
		"doctype": "Custom Field",
		"filters": [
			[
				"name",
				"in",
				[
					"Attendance-custom_comp_off_override",
					"Attendance-custom_comp_off_request",
					# Absent -> Annual Leave deduction, on an Upande tab at the end of
					# HR Settings.
					"HR Settings-custom_upande_tab",
					"HR Settings-custom_absent_deduction_section",
					"HR Settings-custom_enable_absent_al_deduction",
					"Leave Application-custom_auto_deducted",
					# Altura additions to the Absent Deduction section, one linear anchor
					# chain off custom_enable_absent_al_deduction.
					"HR Settings-custom_absence_deduction_grades",
					"HR Settings-custom_absence_deduction_exempt_employees",
					"HR Settings-custom_absence_deduction_leave_type",
					"HR Settings-custom_single_scan_counts_as_absent",
					"HR Settings-custom_absence_deduction_start_date",
					"HR Settings-custom_absence_deduction_cutoff_day",
					"HR Settings-custom_absence_deduction_preview_day",
					"HR Settings-custom_absence_deduction_catch_up_days",
					"HR Settings-custom_absence_on_insufficient_balance",
					"HR Settings-custom_absence_lwp_leave_type",
					"HR Settings-custom_notify_employee_on_absence_deduction",
					# MOD Roster section, after the last Absent Deduction field.
					"HR Settings-custom_mod_roster_section",
					"HR Settings-custom_enable_mod_roster",
					"HR Settings-custom_mod_duty_weekday",
					"HR Settings-custom_mod_generate_weeks_ahead",
					"HR Settings-custom_mod_min_on_duty",
					"Holiday List Assignment-custom_mod_roster",
					# Attendance Labels section, after the last MOD Roster field, and the
					# label an approved Attendance Request leaves on its Attendance days.
					"HR Settings-custom_attendance_labels_section",
					"HR Settings-custom_attendance_label_map",
					"Attendance-custom_attendance_label",
					# Probation tab on Employee, directly after the Overview tab (anchored on
					# its last field, HRMS's grade).
					"Employee-custom_probation_tab",
					"Employee-custom_probation_start_date",
					"Employee-custom_probation_period_months",
					"Employee-custom_probation_end_date",
				],
			]
		],
	},
	{
		"doctype": "Workflow",
		"filters": [["name", "in", ["Extra Shift Compensation Approval"]]],
	},
]

# Doctype Class Overrides
# ------------------------

override_doctype_class = {
	"Compensatory Leave Request": "upande_hr.overrides.compensatory_leave_request.CustomCompensatoryLeaveRequest"
}

# Installation
# ------------

# before_install = "upande_hr.install.before_install"
after_install = "upande_hr.install.after_install"

# Absence deduction Email Templates are created when missing, never overwritten, so HR
# can edit the wording. A fixture would be re-imported with force=True on every migrate.
after_migrate = ["upande_hr.attendance.absence_email_templates.ensure_email_templates"]

# Uninstallation
# ------------

before_uninstall = "upande_hr.install.before_uninstall"
# after_uninstall = "upande_hr.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "upande_hr.utils.before_app_install"
# after_app_install = "upande_hr.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "upande_hr.utils.before_app_uninstall"
# after_app_uninstall = "upande_hr.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "upande_hr.build.after_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "upande_hr.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	"HR Settings": {
		"validate": [
			"upande_hr.attendance.absence_settings.validate_hr_settings",
			"upande_hr.attendance.mod_roster.validate_hr_settings",
		],
	},
	# MOD Roster: the roster owns an active MOD's employee-level assignments, and keeps
	# their lists in step with the base list (Employee.holiday_list or an assignment).
	"Holiday List Assignment": {
		"validate": "upande_hr.attendance.mod_roster.validate_holiday_list_assignment",
	},
	"Holiday List": {
		"on_update": "upande_hr.attendance.mod_roster.on_holiday_list_update",
	},
	"Employee": {
		# Probation tab: recalculates custom_probation_end_date on every save.
		"validate": "upande_hr.employee.probation.set_probation_end_date",
		"on_update": "upande_hr.attendance.mod_roster.on_employee_update",
	},
	"Leave Application": {
		# Cancelling an auto-deducted Leave Application marks its Absence Leave
		# Deduction row Reversed, so the day is never deducted again.
		"on_cancel": "upande_hr.attendance.absent_deduction.on_leave_application_cancel",
	},
	"Attendance": {
		# Runs after Attendance.validate(), so it gets the last word over
		# check_leave_record() reassigning status back to "On Leave".
		"validate": "upande_hr.overrides.attendance.reassert_comp_off_override"
	},
	# Attendance Labels: an approved request's reason is mapped to a short label
	# (HR Settings > Attendance Labels) shown in the Custom Monthly Attendance Sheet.
	"Attendance Request": {
		"on_submit": "upande_hr.attendance.labels.apply_attendance_label",
		"on_cancel": "upande_hr.attendance.labels.clear_attendance_label",
	},
}

# Scheduled Tasks
# ---------------

scheduler_events = {
	"cron": {
		# Daily 01:00 - monthly absence deduction on the HR Settings cut-off day, and the
		# Absence Deduction Preview on the preview day (HR's UI Notifications email it).
		# Both are made up on a later day if missed. Gated on
		# HR Settings.custom_enable_absent_al_deduction inside the job.
		"0 1 * * *": ["upande_hr.attendance.absent_deduction.run_daily"],
	},
	# MOD Roster: extend the lists, cover warning and next-year check. Gated on
	# HR Settings.custom_enable_mod_roster inside the job.
	"daily": ["upande_hr.attendance.mod_roster.run_daily"],
}

# scheduler_events = {
# 	"all": [
# 		"upande_hr.tasks.all"
# 	],
# 	"daily": [
# 		"upande_hr.tasks.daily"
# 	],
# 	"hourly": [
# 		"upande_hr.tasks.hourly"
# 	],
# 	"weekly": [
# 		"upande_hr.tasks.weekly"
# 	],
# 	"monthly": [
# 		"upande_hr.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "upande_hr.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "upande_hr.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "upande_hr.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "upande_hr.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["upande_hr.utils.before_request"]
# after_request = ["upande_hr.utils.after_request"]

# Job Events
# ----------
# before_job = ["upande_hr.utils.before_job"]
# after_job = ["upande_hr.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"upande_hr.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []
