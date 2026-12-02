# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Probation tab on Employee.

The period is in months. The end date is always derived, never entered: Employee.validate
recalculates it on every save (form, import or API), so a value sent for it is overwritten.
public/js/employee.js mirrors calculate_end_date() for the live preview on the form; keep
the two in step.
"""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, getdate

START_DATE = "custom_probation_start_date"
PERIOD_MONTHS = "custom_probation_period_months"
END_DATE = "custom_probation_end_date"

# Kenyan Employment Act s.42: probation up to 6 months, extendable once by agreement to a
# total of 12. Over 6 warns, over 12 is refused.
STATUTORY_MONTHS = 6
MAX_MONTHS = 12


def calculate_end_date(start_date, period_months):
	"""Last day of probation: start plus the months, minus one day (inclusive).

	3 months from 1 Jan ends 31 Mar. add_months clamps to the end of a shorter month, so
	1 month from 31 Jan is 28 Feb before the minus one day, and the probation ends 27 Feb
	(28 Feb in a leap year: 29 Feb - 1). This is the single place the counting rule lives.
	"""
	period_months = cint(period_months)
	if not start_date or period_months <= 0:
		return None
	return add_days(add_months(getdate(start_date), period_months), -1)


def set_probation_end_date(doc, method=None):
	"""Employee.validate: check the period, then recalculate the end date.

	Int fields are stored NOT NULL DEFAULT 0, so 0 is what every employee without a period
	carries; it means "not set" and leaves the end date blank rather than raising.
	"""
	months = cint(doc.get(PERIOD_MONTHS))
	label = _(doc.meta.get_label(PERIOD_MONTHS))
	if months < 0:
		frappe.throw(
			_("{0} must be greater than 0.").format(label),
			title=_("Invalid Probation Period"),
		)
	if months > MAX_MONTHS:
		frappe.throw(
			_("{0} can't be more than {1} months.").format(label, MAX_MONTHS),
			title=_("Invalid Probation Period"),
		)
	if months > STATUTORY_MONTHS and (doc.is_new() or doc.has_value_changed(PERIOD_MONTHS)):
		frappe.msgprint(
			_("{0} is {1} months. Kenyan law allows 6 months, extendable once to 12 by agreement.").format(
				label, months
			),
			title=_("Long Probation"),
			indicator="orange",
		)

	start_date = doc.get(START_DATE) or doc.get("date_of_joining")
	doc.set(END_DATE, calculate_end_date(start_date, months))
