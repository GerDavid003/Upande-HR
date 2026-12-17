app_name = "upande_hr"
app_title = "Upande Hr"
app_publisher = "Upande"
app_description = "HR customisations for Upande"
app_email = "otieno@upande.com"
app_license = "mit"

# Apps
# ------------------

required_apps = ["upande_stores", "upande_core"]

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
	"Leave Application": "public/js/leave_application.js",
	"Employee": ["public/js/contract_leave_setup.js", "public/js/employee.js"],
	"Employee Contract": "public/js/contract_leave_setup.js",
	"Staffing Plan": "public/js/staffing_plan.js",
	"Job Opening": "public/js/job_opening.js",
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

# Fixtures
# ------------

fixtures = [
    {
        "doctype": "Custom Field",
        "filters": [["module", "=", "Upande Hr"]],
    }
]

# Doctype Class Overrides
# ------------------------

override_doctype_dashboards = {"Employee": "upande_hr.overrides.employee_dashboard.get_dashboard_data"}

override_doctype_class = {
	"Compensatory Leave Request": "upande_hr.overrides.compensatory_leave_request.CustomCompensatoryLeaveRequest",
	"Leave Application": "upande_hr.overrides.leave_application.CustomLeaveApplication",
	"Staffing Plan": "upande_hr.overrides.staffing_plan.CustomStaffingPlan",
	"Job Opening": "upande_hr.overrides.job_opening.CustomJobOpening",
	"Job Offer": "upande_hr.overrides.job_offer.CustomJobOffer",
}

# Installation
# ------------

# before_install = "upande_hr.install.before_install"
after_install = "upande_hr.install.after_install"

# Uninstallation
# ------------

before_uninstall = "upande_hr.install.before_uninstall"

after_uninstall = "upande_hr.install.after_uninstall"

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
	"Employee": {
		"validate": "upande_hr.overrides.employee.validate_reason_for_exit_when_left",
	},
}

# Scheduled Tasks
# ---------------

scheduler_events = {
	"daily": ["upande_hr.contracts.reminders.run_daily"],
}

# scheduler_events_template = {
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

