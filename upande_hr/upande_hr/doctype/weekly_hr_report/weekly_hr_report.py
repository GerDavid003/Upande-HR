# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, getdate

from upande_hr.weekly_hr_report import figures


class WeeklyHRReport(Document):
	def before_naming(self):
		# The naming expression (WHR-{week_year}-W{iso_week}) needs the week fields first.
		self.set_week()

	def before_validate(self):
		if not self.company:
			self.company = frappe.defaults.get_user_default("Company")

	def validate(self):
		self.set_week()
		self.validate_unique_week()
		figures.seed_manual_rows(self)
		figures.compute_totals(self)
		if self.docstatus == 0:
			figures.set_trend(self)

	def before_submit(self):
		if not self.figures_fetched_on:
			frappe.throw(_("Fetch Figures before submitting the report."))

	def set_week(self):
		if not self.week_start:
			return
		start = getdate(self.week_start)
		if start.weekday() != 0:
			frappe.throw(
				_("Week Starting must be a Monday; {0} is a {1}.").format(
					frappe.format(start, {"fieldtype": "Date"}), _(start.strftime("%A"))
				)
			)
		self.week_end = add_days(start, 6)
		year, week, _weekday = start.isocalendar()
		self.week_year = str(year)
		self.iso_week = f"{week:02d}"

	def validate_unique_week(self):
		filters = {"company": self.company, "week_start": self.week_start, "docstatus": ("<", 2)}
		if not self.is_new():
			# A new report already carries its name (WHR-{year}-W{week}) here, which is
			# the existing report's name too: only a saved one may exclude itself.
			filters["name"] = ("!=", self.name)
		existing = frappe.db.get_value(self.doctype, filters)
		if existing:
			frappe.throw(
				_("{0} already has a Weekly HR Report for this week: {1}.").format(
					self.company, frappe.get_desk_link(self.doctype, existing)
				)
			)
