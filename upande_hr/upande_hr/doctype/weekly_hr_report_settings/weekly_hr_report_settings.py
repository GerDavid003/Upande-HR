# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class WeeklyHRReportSettings(Document):
	def validate(self):
		seen = set()
		for row in self.excluded_employees or []:
			if row.employee in seen:
				frappe.throw(_("Row {0}: {1} is excluded twice.").format(row.idx, row.employee))
			seen.add(row.employee)
		for row in self.category_map or []:
			if row.match_field != "Any" and not (row.match_value or "").strip():
				frappe.throw(_("Category rule {0}: enter the value to match.").format(row.idx))
		mapped = set()
		for row in self.exit_reason_map or []:
			reason = (row.reason_for_leaving or "").strip().lower()
			if reason in mapped:
				frappe.throw(
					_("Exit reason {0}: {1} is mapped twice.").format(row.idx, row.reason_for_leaving)
				)
			mapped.add(reason)
