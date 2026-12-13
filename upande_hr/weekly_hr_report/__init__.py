# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Weekly HR Report: whitelisted actions behind the form's buttons."""

import frappe
from frappe import _

from upande_hr.weekly_hr_report import figures


def _get_draft(name: str):
	doc = frappe.get_doc(figures.REPORT, name)
	doc.check_permission("write")
	if doc.docstatus != 0:
		frappe.throw(_("{0} is submitted: its figures are frozen.").format(name))
	return doc


@frappe.whitelist()
def fetch_figures(name: str) -> dict:
	"""Recompute the system figures of a draft report and save it. Manual sections are kept."""
	doc = _get_draft(name)
	figures.fetch(doc)
	doc.save()
	return {"name": doc.name, "fetched_on": doc.figures_fetched_on}


@frappe.whitelist()
def copy_open_actions(name: str) -> dict:
	"""Copy the previous week's open (not done) actions into this draft report."""
	doc = _get_draft(name)
	copied = figures.copy_open_actions(doc)
	if copied:
		doc.save()
	return {"copied": copied}
