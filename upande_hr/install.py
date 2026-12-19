import json

import frappe

from upande_hr.setup.desktop_icon import add_hr_dashboard_desktop_icon, remove_hr_dashboard_desktop_icon
from upande_hr.setup.grievance_types import seed_grievance_types
from upande_hr.setup.separation_types import seed_separation_types
from upande_hr.setup.workspace import (
	add_case_management_card,
	add_hr_dashboard_shortcut,
	remove_hr_dashboard_shortcut,
)
from upande_hr.upande_hr.employee_details import refresh_ages

DEFAULT_REMINDER_DAYS = (14, 7, 3, 0)
# The defaults until Dec 2026. update_legacy_reminder_days moves a site still on exactly
# these to DEFAULT_REMINDER_DAYS.
LEGACY_REMINDER_DAYS = (30, 14, 7, 0)
DEFAULT_REMINDER_ROLE = "HR Manager"
CONTRACT = "Employee Contract"
# The digest template (one email per recipient listing all their due contracts).
DEFAULT_EMAIL_TEMPLATE = "Contract Expiry Reminder Digest"
# The per-contract template seeded before the digest. Left on sites that have it, unused.
LEGACY_EMAIL_TEMPLATE = "Contract Expiry Reminder"
CONTRACT_DOCTYPES = (CONTRACT, "Upande HR Settings", "Contract Reminder Day", "Contract Reminder Recipient")


def after_install():
	seed_grievance_types()
	seed_separation_types()
	add_case_management_card()
	add_hr_dashboard_shortcut()
	add_hr_dashboard_desktop_icon()

	set_default_reminder_days()
	set_default_email_template()
	from upande_hr.contracts.backfill import backfill_contracts

	backfill_contracts()


def after_migrate():
	add_case_management_card()
	add_hr_dashboard_shortcut()
	add_hr_dashboard_desktop_icon()
	# Fills custom_age the first time the field lands, rather than leaving every
	# existing employee at 0 until the nightly job. One UPDATE, so cheap to repeat.
	refresh_ages()


def set_default_reminder_days():
	"""Seed the contract reminder settings. Each part only when it is still empty.

	Reminder points 14/7/3/0. If there are no recipients yet, one Role -> HR Manager row
	and reminders switched on. HR edits both tables in Upande HR Settings afterwards, and
	nothing here overwrites those edits.
	"""
	settings = frappe.get_single("Upande HR Settings")
	changed = False
	if not settings.contract_reminder_days:
		for days in DEFAULT_REMINDER_DAYS:
			settings.append("contract_reminder_days", {"days_before": days})
		changed = True
	if not settings.contract_reminder_recipients and frappe.db.exists("Role", DEFAULT_REMINDER_ROLE):
		settings.append(
			"contract_reminder_recipients", {"recipient_type": "Role", "recipient": DEFAULT_REMINDER_ROLE}
		)
		settings.enable_contract_expiry_reminders = 1
		changed = True
	if changed:
		settings.save(ignore_permissions=True)


def update_legacy_reminder_days():
	"""Move reminder days from the old default 30/14/7/0 to 14/7/3/0.

	Only when the rows are still exactly the old default (in any order); days HR has
	edited are left alone. Returns True when it changed them.
	"""
	settings = frappe.get_single("Upande HR Settings")
	days = sorted((row.days_before for row in settings.contract_reminder_days), reverse=True)
	if tuple(days) != LEGACY_REMINDER_DAYS:
		return False
	settings.set("contract_reminder_days", [])
	for days_before in DEFAULT_REMINDER_DAYS:
		settings.append("contract_reminder_days", {"days_before": days_before})
	settings.save(ignore_permissions=True)
	return True


def set_default_email_template():
	"""Seed the editable reminder digest Email Template and select it, without touching client edits.

	Created by code rather than shipped as a fixture: a fixture would overwrite HR's
	edits to the wording on every migrate. Selected only when no template is chosen or the
	old per-contract default (LEGACY_EMAIL_TEMPLATE) still is, which cannot render a digest.
	Any other template HR picked stays selected. The old template itself is kept.
	"""
	from upande_hr.contracts.reminders import DIGEST_SUBJECT, DIGEST_TEMPLATE

	if not frappe.db.exists("Email Template", DEFAULT_EMAIL_TEMPLATE):
		frappe.get_doc(
			{
				"doctype": "Email Template",
				"name": DEFAULT_EMAIL_TEMPLATE,
				"subject": DIGEST_SUBJECT,
				"use_html": 1,
				"response_html": DIGEST_TEMPLATE.strip(),
			}
		).insert(ignore_permissions=True)
	current = frappe.db.get_single_value("Upande HR Settings", "contract_reminder_email_template")
	if not current or current == LEGACY_EMAIL_TEMPLATE:
		frappe.db.set_single_value("Upande HR Settings", "contract_reminder_email_template", DEFAULT_EMAIL_TEMPLATE)


def before_uninstall():
	for name in frappe.get_all("Custom Field", filters={"module": "Upande Hr"}, pluck="name"):
		frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)


def _app_installed():
	# get_global goes through the defaults cache, which remove_from_installed_apps clears
	# during a real uninstall, so this reflects the post-removal state.
	return "upande_hr" in json.loads(frappe.db.get_global("installed_apps") or "[]")


def after_uninstall():
	"""Remove what the Employee Contract feature, the HR Dashboard shortcut and its Desktop tile leave behind
	once the app is gone.

	remove_app drops the module's doctypes and their tables, Employee Contract records
	included. Records in other doctypes that point at them stay unless deleted here.
	Skipped on a dry run, where the app is still installed.
	"""
	if _app_installed():
		return

	_delete_contract_records()
	remove_hr_dashboard_shortcut()
	remove_hr_dashboard_desktop_icon()
	frappe.db.commit()  # nosemgrep
	# remove_app commits before running after_uninstall and bench ends with frappe.destroy()
	# (no commit), so without this the deletes above would be rolled back.
	frappe.clear_cache()


def _delete_contract_records():
	doctypes = list(CONTRACT_DOCTYPES)

	frappe.db.delete("Custom DocPerm", {"parent": ["in", doctypes]})
	frappe.db.delete("Property Setter", {"doc_type": ["in", doctypes]})

	_delete_contract_files()

	frappe.db.delete("Version", {"ref_doctype": CONTRACT})
	frappe.db.delete("Comment", {"reference_doctype": CONTRACT})
	frappe.db.delete("ToDo", {"reference_type": CONTRACT})
	frappe.db.delete("DocShare", {"share_doctype": CONTRACT})
	frappe.db.delete("Notification Log", {"document_type": CONTRACT})

	queue = frappe.get_all("Email Queue", {"reference_doctype": CONTRACT}, pluck="name")
	if queue:
		frappe.db.delete("Email Queue Recipient", {"parent": ["in", queue]})
		frappe.db.delete("Email Queue", {"name": ["in", queue]})

	job_types = frappe.get_all("Scheduled Job Type", {"method": ["like", "upande_hr.%"]}, pluck="name")
	if job_types:
		frappe.db.delete("Scheduled Job Log", {"scheduled_job_type": ["in", job_types]})
		frappe.db.delete("Scheduled Job Type", {"name": ["in", job_types]})

	frappe.db.delete("Series", {"name": ["like", "HR-CON-%"]})
	frappe.db.delete("Email Template", {"name": ["in", [DEFAULT_EMAIL_TEMPLATE, LEGACY_EMAIL_TEMPLATE]]})
	frappe.db.delete("Error Log", {"method": ["like", "Contract reminder failed%"]})


def _delete_contract_files():
	"""Remove contract attachments: the File records and their files on disk.

	frappe.delete_doc("File") cannot be used here: its on_trash comments on the attached
	Employee Contract, whose DocType is already gone, so it fails and the file stays on disk.
	A file on disk is kept when another File record (e.g. on an Employee) shares its content.
	"""
	for name in frappe.get_all("File", {"attached_to_doctype": CONTRACT, "is_folder": 0}, pluck="name"):
		file = frappe.get_doc("File", name)
		frappe.db.delete("File", {"name": name})
		if file.is_remote_file:
			continue
		try:
			file._delete_file_on_disk()  # only unlinks if no other File shares the content
		except Exception:
			frappe.log_error(title=f"Upande HR uninstall: could not delete file {file.file_url}")
