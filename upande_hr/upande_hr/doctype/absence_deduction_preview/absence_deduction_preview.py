# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""One per Friday, created by upande_hr.attendance.deduction_preview. See that module."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate


class AbsenceDeductionPreview(Document):
	def autoname(self):
		# One document per Friday: a second insert for the same date collides on the name.
		self.name = make_name(self.preview_date)

	def validate(self):
		if not self.is_new():
			# A record of what Sunday's run was going to do as of Friday morning. Editing it
			# would make the email HR already received disagree with the document it links.
			frappe.throw(_("An Absence Deduction Preview is never edited after it is created."))

		self.total_days = flt(len(self.rows))
		self.total_employees = len({row.employee for row in self.rows})


def make_name(preview_date) -> str:
	return f"ADP-{getdate(preview_date)}"
