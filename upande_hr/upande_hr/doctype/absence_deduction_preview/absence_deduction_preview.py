# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""One per Preview Day, created by upande_hr.attendance.deduction_preview. See that module."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate


class AbsenceDeductionPreview(Document):
	def autoname(self):
		# One document per day: a second insert for the same date collides on the name.
		self.name = make_name(self.preview_date)

	def validate(self):
		if not self.is_new():
			# A record of what the cut-off day's run was going to do as of the preview day. Editing it
			# would make the email HR already received disagree with the document it links.
			frappe.throw(_("An Absence Deduction Preview is never edited after it is created."))

		# Deduction days only: "No attendance marked" rows are there for HR to follow up and
		# are never deducted.
		deductions = [row for row in self.rows if is_deduction_row(row)]
		self.total_days = flt(len(deductions))
		self.total_employees = len({row.employee for row in deductions})


def is_deduction_row(row) -> bool:
	"""A day the cut-off day's run would book. A "No attendance marked" row has no Leave Type."""
	return bool(row.leave_type)


def make_name(preview_date) -> str:
	return f"ADP-{getdate(preview_date)}"
