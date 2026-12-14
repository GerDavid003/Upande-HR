# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Monthly preview of the coming absence deduction, for HR only.

On the Preview Day (HR Settings, default the 20th; 0 switches it off) absent_deduction's
daily job creates one Absence Deduction Preview listing the absences the cut-off day's run
will deduct, so HR can get Attendance Requests filed and approved first. If the job does
not run that day it is made the next day it does, until the cut-off day. The app only
creates the document. The emails are UI Notifications HR builds on it (Event: New);
nothing here sends mail, and employees are never told about the preview.

The plan comes from the deduction's own dry run (absent_deduction._run with dry_run=1 and
skip_flagged, the same call the scheduled run makes for real), so the two can't disagree on
logic: who is eligible, what excuses a day, the outage guard, the balance and whether the
day goes to Annual Leave or Leave Without Pay. The days it would deduct are listed;
excused days, days already deducted, reversed or flagged by an earlier run, and outage
dates (Flagged) are left out. The dry run lowers the balance per planned day, so an
employee's balance_after is cumulative across their rows.

The working days with no submitted Attendance at all ("No attendance marked", never
deducted) are listed after them, with no Leave Type, so HR can get the attendance marked
before the run. They are not counted in total_days or total_employees, which stay the
deduction's own figures.

Window: the period yesterday falls in (period_start, period_end), checked from where the
run's window starts (Catch-up Days before the period, never before Deduct From) to
yesterday. Absences from today to the period end are not in the preview; the run deducts
them without one.

No rows of either kind, no document (so no empty email). Idempotent per day: a second run on a day that
already has a preview changes nothing.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, today

from upande_hr.attendance import absent_deduction as ad
from upande_hr.attendance.absence_settings import get_settings
from upande_hr.upande_hr.doctype.absence_deduction_preview.absence_deduction_preview import (
	is_deduction_row,
	make_name,
)

PREVIEW = "Absence Deduction Preview"
DEDUCTING_ACTIONS = (ad.ACTION_DEDUCT, ad.ACTION_LWP)


@frappe.whitelist()
def create_deduction_preview(dry_run: int = 1, as_of: str | None = None) -> dict:
	"""Build the preview as it would be made on `as_of` (default today). dry_run=1 (default)
	returns it without writing anything.

	For HR or a System Manager to try the UI Notifications from the desk console:
	    frappe.call("upande_hr.attendance.deduction_preview.create_deduction_preview",
	        {dry_run: 0})
	Like the other manual runs it ignores the HR Settings checkbox, which gates the
	schedule only. On a day that already has a preview, dry_run=0 returns it unchanged;
	delete it first (System Manager) to see the New notification fire again.
	"""
	frappe.only_for(("HR Manager", "System Manager"))
	return create_preview(as_of, dry_run=cint(dry_run))


def create_preview(as_of=None, dry_run: bool = False) -> dict:
	"""Create (unless dry_run) the preview for the day `as_of`.

	Returns {"name", "created", "dry_run", "preview_date", "deduction_run_date",
	"period_start", "period_end", "from_date", "to_date", "total_employees", "total_days",
	"rows", "no_attendance"}. "name" is the existing or new document, None when nothing was
	written.
	"""
	preview_date = getdate(as_of or today())
	name = make_name(preview_date)
	existing = frappe.db.exists(PREVIEW, name)

	if existing and not dry_run:
		doc = frappe.get_doc(PREVIEW, existing)
		return summary(doc, created=False, dry_run=False)

	doc = build_preview(preview_date)
	if doc.rows and not dry_run:
		doc.flags.ignore_permissions = True
		doc.insert()
		return summary(doc, created=True, dry_run=False)

	doc.run_method("validate")  # totals, as insert would set them
	result = summary(doc, created=False, dry_run=dry_run)
	result["name"] = existing or None
	return result


def get_preview_window(preview_date, settings) -> tuple:
	"""(period_start, period_end, from_date, to_date) for a preview made on `preview_date`:
	the period yesterday falls in, from the run's window start to yesterday. from_date >
	to_date means there is nothing to preview yet (Deduct From after yesterday)."""
	yesterday = add_days(getdate(preview_date), -1)
	period_start, period_end = ad.get_period(yesterday, settings.cutoff_day)
	return period_start, period_end, ad.get_window_start(period_start, settings), yesterday


def build_preview(preview_date) -> "frappe.model.document.Document":
	"""An unsaved Absence Deduction Preview holding what the cut-off day's run would deduct."""
	settings = get_settings()
	preview_date = getdate(preview_date)
	period_start, period_end, from_date, to_date = get_preview_window(preview_date, settings)

	doc = frappe.new_doc(PREVIEW)
	doc.update(
		{
			"preview_date": preview_date,
			"deduction_run_date": add_days(period_end, 1),
			"period_start": period_start,
			"period_end": period_end,
			"from_date": from_date,
			"to_date": to_date,
		}
	)
	# The real run refuses to start without Deduct From, so it would deduct nothing.
	if not settings.start_date or from_date > to_date:
		return doc

	result = ad._run(
		from_date, to_date, dry_run=True, skip_flagged=True, period_start=period_start, period_end=period_end
	)
	for row in result["rows"]:
		if row.action not in DEDUCTING_ACTIONS or row.status == ad.ERROR:
			continue
		doc.append(
			"rows",
			{
				"employee": row.employee,
				"employee_name": row.employee_name,
				"absence_date": row.absence_date,
				"weekday": _(getdate(row.absence_date).strftime("%A")),
				"reason": row.reason,
				"leave_type": row.leave_type,
				"balance_after": flt(row.balance_after, 2),
			},
		)
	for row in result["no_attendance"]:
		# No Leave Type: nothing will be booked (see is_deduction_row).
		doc.append(
			"rows",
			{
				"employee": row.employee,
				"employee_name": row.employee_name,
				"absence_date": row.date,
				"weekday": _(getdate(row.date).strftime("%A")),
				"reason": _(row.reason),
			},
		)
	return doc


def summary(doc, created: bool, dry_run: bool) -> dict:
	"""The document as a dict: rows holds the days the cut-off day's run would deduct,
	no_attendance the working days with no submitted Attendance."""

	def as_dict(r):
		return {
			"employee": r.employee,
			"employee_name": r.employee_name,
			"absence_date": str(r.absence_date),
			"weekday": r.weekday,
			"reason": r.reason,
			"leave_type": r.leave_type,
			"balance_after": r.balance_after,
		}

	return {
		"name": doc.name if not doc.is_new() else None,
		"created": created,
		"dry_run": cint(dry_run),
		"preview_date": str(doc.preview_date),
		"deduction_run_date": str(doc.deduction_run_date),
		"period_start": str(doc.period_start or ""),
		"period_end": str(doc.period_end or ""),
		"from_date": str(doc.from_date or ""),
		"to_date": str(doc.to_date or ""),
		"total_employees": doc.total_employees,
		"total_days": doc.total_days,
		"rows": [as_dict(r) for r in doc.rows if is_deduction_row(r)],
		"no_attendance": [
			{k: v for k, v in as_dict(r).items() if k not in ("leave_type", "balance_after")}
			for r in doc.rows
			if not is_deduction_row(r)
		],
	}
