# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Friday preview of Sunday's Absent deduction, for HR only.

Every Friday at 08:00 (site time) this creates one Absence Deduction Preview listing the
absences Sunday night's run will deduct, so HR can chase missing Attendance Requests
first. The app only creates the document. The emails are UI Notifications HR builds on it
(Event: New); nothing here sends mail, and employees are never told about the preview.

The plan comes from the deduction's own dry run (absent_deduction._run with dry_run=1 and
skip_flagged, the same call the scheduled run makes for real), so the two can't disagree on
logic: who is eligible, what excuses a day, the outage guard, the balance and whether the
day goes to Annual Leave or Leave Without Pay. The days it would deduct are listed;
excused days, days already deducted, reversed or flagged by an earlier run, and outage
dates (Flagged) are left out. The dry run lowers the balance per planned day, so an
employee's balance_after is cumulative across their rows.

The working days with no submitted Attendance at all ("No attendance marked", never
deducted) are listed after them, with no Leave Type, so HR can get the attendance marked
before Sunday. They are not counted in total_days or total_employees, which stay the
deduction's own figures.

Window: the days Sunday's run will cover that have already ended. It starts where Sunday's
catch-up window starts (CATCH_UP_DAYS before Sunday, never before Deduct From) and ends
with the last finished day (Thursday, for the 08:00 Friday run). Absences from Friday to
Sunday are not in the preview: Sunday's run deducts them without a preview, or the next
week's does.

No rows of either kind, no document (so no empty email). Idempotent per day: a second run on a day that
already has a preview changes nothing.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, now_datetime

from upande_hr.attendance import absent_deduction as ad
from upande_hr.attendance.absence_settings import get_settings
from upande_hr.upande_hr.doctype.absence_deduction_preview.absence_deduction_preview import (
	is_deduction_row,
	make_name,
)

PREVIEW = "Absence Deduction Preview"
DEDUCTING_ACTIONS = (ad.ACTION_DEDUCT, ad.ACTION_LWP)
SUNDAY = 6
# The weekly run's cron time (hooks.py, "59 23 * * 0"), used to work out its window.
RUN_TIME = "23:59:00"


def run_friday():
	"""Scheduler entry point - cron 0 8 * * 5. Gated on the deduction checkbox."""
	if not frappe.db.get_single_value("HR Settings", ad.SETTINGS_FLAG):
		return
	create_preview()


@frappe.whitelist()
def create_deduction_preview(dry_run: int = 1) -> dict:
	"""Build today's preview. dry_run=1 (default) returns it without writing anything.

	For HR or a System Manager to try the UI Notifications from the desk console:
	    frappe.call("upande_hr.attendance.deduction_preview.create_deduction_preview",
	        {dry_run: 0})
	Like the other manual runs it ignores the HR Settings checkbox, which gates the
	schedule only. On a day that already has a preview, dry_run=0 returns it unchanged;
	delete it first (System Manager) to see the New notification fire again.
	"""
	frappe.only_for(("HR Manager", "System Manager"))
	return create_preview(dry_run=cint(dry_run))


def create_preview(now=None, dry_run: bool = False) -> dict:
	"""Create (unless dry_run) the preview for the day `now` falls on.

	Returns {"name", "created", "dry_run", "preview_date", "deduction_run_date",
	"from_date", "to_date", "total_employees", "total_days", "rows"}. "name" is the
	existing or new document, None when nothing was written.
	"""
	now = get_datetime(now or now_datetime())
	preview_date = getdate(now)
	name = make_name(preview_date)
	existing = frappe.db.exists(PREVIEW, name)

	if existing and not dry_run:
		doc = frappe.get_doc(PREVIEW, existing)
		return summary(doc, created=False, dry_run=False)

	doc = build_preview(now)
	if doc.rows and not dry_run:
		doc.flags.ignore_permissions = True
		doc.insert()
		return summary(doc, created=True, dry_run=False)

	doc.run_method("validate")  # totals, as insert would set them
	result = summary(doc, created=False, dry_run=dry_run)
	result["name"] = existing or None
	return result


def build_preview(now) -> "frappe.model.document.Document":
	"""An unsaved Absence Deduction Preview holding what Sunday's run would deduct."""
	settings = get_settings()
	preview_date = getdate(now)
	run_date, from_date, to_date = get_preview_window(now, settings.start_date)

	doc = frappe.new_doc(PREVIEW)
	doc.update(
		{
			"preview_date": preview_date,
			"deduction_run_date": run_date,
			"from_date": from_date,
			"to_date": to_date,
		}
	)
	# The real run refuses to start without Deduct From, so it would deduct nothing.
	if not settings.start_date or from_date > to_date:
		return doc

	result = ad._run(from_date, to_date, dry_run=True, skip_flagged=True)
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


def get_preview_window(now=None, start_date=None) -> tuple:
	"""(deduction_run_date, from_date, to_date) for a preview made at `now`.

	The run date is the coming Sunday (today, on a Sunday). from_date is where that run's
	catch-up window starts; to_date is the last day that has ended by `now`. from_date >
	to_date means there is nothing to preview yet (Deduct From after the last finished day).
	"""
	now = get_datetime(now or now_datetime())
	today = getdate(now)
	run_date = add_days(today, (SUNDAY - today.weekday()) % 7)
	from_date, _run_to = ad.get_catch_up_window(f"{run_date} {RUN_TIME}", start_date)
	_from, to_date = ad.get_catch_up_window(now)
	return run_date, from_date, to_date


def summary(doc, created: bool, dry_run: bool) -> dict:
	"""The document as a dict: rows holds the days Sunday's run would deduct, no_attendance
	the working days with no submitted Attendance."""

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
