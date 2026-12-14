# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate


class ShowCauseLetter(Document):
	def validate(self):
		if (
			self.response_due_date
			and self.issue_date
			and getdate(self.response_due_date) < getdate(self.issue_date)
		):
			frappe.throw(_("Response Due Date cannot be before the Issue Date."))
		if self.response_received and not self.response_date:
			frappe.throw(_("Enter the Response Date."))

	def on_update_after_submit(self):
		self.validate()
