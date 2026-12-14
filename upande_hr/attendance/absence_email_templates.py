# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Email Templates for the Absent -> Annual Leave deduction.

Shipped as create-if-missing records, not as a fixture: sync_fixtures imports with
force=True on every migrate, which would overwrite whatever wording HR has edited.
ensure_email_templates() runs after every migrate and only inserts a template that does
not exist, so HR owns the wording from then on. Deleting a template restores the
default on the next migrate.

The weekly run's templates ("Absence Leave Deduction" and "Absence Leave Deduction HR
Summary") are no longer used or shipped. Sites that have them keep them until HR deletes
them, and they are not re-created.
"""

import frappe

EMPLOYEE_TEMPLATE = "Absence Deduction Summary"
HR_SUMMARY_TEMPLATE = "Absence Deduction Run Summary - HR"

# Shared pieces of the card layout the site's Notifications use.
_LABEL = "padding:10px 0;border-bottom:1px solid #f4eae8;color:#8b7975;font-size:12px;letter-spacing:0.04em;text-transform:uppercase;"
_VALUE = "padding:10px 0;border-bottom:1px solid #f4eae8;font-weight:600;"
_TH = "padding:8px 8px 8px 0;border-bottom:1px solid #ece0de;color:#8b7975;font-size:11px;letter-spacing:0.04em;text-transform:uppercase;"
_TD = "padding:8px 8px 8px 0;border-bottom:1px solid #f4eae8;"

TEMPLATES = {
	EMPLOYEE_TEMPLATE: {
		"subject": "Leave deducted for {{ days }} absent day(s), {{ period_start }} to {{ period_end }}",
		"response_html": f"""<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color:#f5f3f2;padding:20px 0;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
<tr><td align="center">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="600" style="width:100%;max-width:600px;background-color:#ffffff;border:1px solid #ece0de;border-radius:10px;">

<tr><td style="background-color:#9F2D20;padding:26px 30px;border-radius:10px 10px 0 0;">
<div style="color:#ffffff;font-size:20px;font-weight:600;line-height:26px;">Leave Deducted</div>
<div style="color:#f3c9c3;font-size:13px;line-height:19px;">{{{{ period_start }}}} &rarr; {{{{ period_end }}}}</div>
</td></tr>

<tr><td style="padding:26px 30px 0 30px;color:#3a2c2a;font-size:15px;line-height:23px;">
<p style="margin:0 0 10px 0;">Dear {{{{ employee_name }}}},</p>
<p style="margin:0;">You were marked <b>Absent</b> on the working day(s) below, with no approved leave, attendance request or gate pass on record. One full day has been booked for each.</p>
</td></tr>

<tr><td style="padding:20px 30px 0 30px;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color:#fdefed;border-radius:8px;">
<tr>
<td align="center" width="50%" style="padding:18px 14px;">
<div style="font-size:32px;font-weight:700;color:#8a281c;line-height:34px;">{{{{ days }}}}</div>
<div style="font-size:11px;color:#8b736f;letter-spacing:0.08em;text-transform:uppercase;padding-top:4px;">Day(s) deducted</div>
</td>
<td align="center" width="50%" style="padding:18px 14px;border-left:1px solid #f3d6d1;">
<div style="font-size:32px;font-weight:700;color:#8a281c;line-height:34px;">{{{{ final_balance }}}}</div>
<div style="font-size:11px;color:#8b736f;letter-spacing:0.08em;text-transform:uppercase;padding-top:4px;">{{{{ deduction_leave_type }}}} balance now</div>
</td>
</tr></table>
</td></tr>

<tr><td style="padding:22px 30px 0 30px;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size:14px;color:#3a2c2a;">
<tr>
<td style="{_TH}">Date</td>
<td style="{_TH}">Booked as</td>
<td align="right" style="{_TH}padding-right:0;">{{{{ deduction_leave_type }}}} balance after</td>
</tr>
{{% for row in rows %}}<tr>
<td style="{_TD}">{{{{ row.weekday }}}} {{{{ row.date }}}}</td>
<td style="{_TD}">{{{{ row.leave_type }}}}{{% if row.is_lwp %}} <span style="color:#8b7975;">(unpaid)</span>{{% endif %}}</td>
<td align="right" style="{_TD}padding-right:0;font-weight:600;">{{{{ row.balance_after }}}}</td>
</tr>{{% endfor %}}
</table>
</td></tr>

<tr><td style="padding:22px 30px 0 30px;">
<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="font-size:14px;color:#3a2c2a;">
<tr><td style="{_LABEL}">Period</td><td align="right" style="{_VALUE}">{{{{ period_start }}}} &rarr; {{{{ period_end }}}}</td></tr>
<tr><td style="padding:10px 0;color:#8b7975;font-size:12px;letter-spacing:0.04em;text-transform:uppercase;">{{{{ deduction_leave_type }}}} balance now</td><td align="right" style="padding:10px 0;font-weight:600;">{{{{ final_balance }}}} day(s)</td></tr>
</table>
</td></tr>

{{% if has_lwp %}}<tr><td style="padding:18px 30px 0 30px;color:#3a2c2a;font-size:14px;line-height:22px;">
<p style="margin:0;">Days booked as unpaid leave were not covered by your {{{{ deduction_leave_type }}}} balance and will reduce your pay.</p>
</td></tr>{{% endif %}}

<tr><td style="padding:18px 30px 0 30px;color:#3a2c2a;font-size:14px;line-height:22px;">
<p style="margin:0;">If you believe a day is wrong, for example because you were at work, on an approved gate pass or on approved leave, please contact HR. HR can reverse any of these deductions (Leave Application {{{{ leave_applications|join(", ") }}}}).</p>
</td></tr>

<tr><td style="padding:20px 30px 28px 30px;">
<p style="margin:0;color:#8b7975;font-size:13px;line-height:20px;">Human Resources &middot; {{{{ company }}}}</p>
</td></tr>

</table>
</td></tr>
</table>
""",
	},
	HR_SUMMARY_TEMPLATE: {
		"subject": "Absence deduction up to {{ period_end }}: {{ rows|length }} day(s) need attention, {{ no_attendance|length }} with no attendance",
		"response_html": """<p>The absence leave deduction for the period {{ period_start }} to {{ period_end }} (absences checked from {{ from_date }} to {{ to_date }}) has run. The days below need HR.</p>

{% if outages %}
<p><b>Possible clock-in device, sync or attendance-marking failure.</b> Nobody was deducted on {% for o in outages %}{{ o.date }} ({{ o.description }}){% if not loop.last %}, {% endif %}{% endfor %}. Check the attendance for these dates; once it is corrected, re-run the deduction for them.</p>
{% endif %}

{% if rows %}
<p><b>Not deducted ({{ rows|length }})</b></p>
<table border="1" cellpadding="4" cellspacing="0" style="border-collapse: collapse;">
<tr><th>Employee</th><th>Name</th><th>Date</th><th>Status</th><th>Reason</th></tr>
{% for row in rows %}
<tr><td>{{ row.employee }}</td><td>{{ row.employee_name }}</td><td>{{ row.absence_date }}</td><td>{{ row.status }}</td><td>{{ row.reason }}</td></tr>
{% endfor %}
</table>
<p><b>Flagged</b>: nothing was deducted; the Reason column says why (not enough leave balance, no Holiday List Assignment, or the outage guard). <b>Error</b>: the deduction failed; see the Error field on the row. Both are listed in the Absence Leave Deductions report.</p>
{% endif %}

{% if no_attendance %}
<p><b>No attendance marked ({{ no_attendance|length }})</b>: working days with no submitted Attendance. Nothing is deducted for them; please get the attendance marked.</p>
<table border="1" cellpadding="4" cellspacing="0" style="border-collapse: collapse;">
<tr><th>Employee</th><th>Name</th><th>Date</th><th>Note</th></tr>
{% for row in no_attendance %}
<tr><td>{{ row.employee }}</td><td>{{ row.employee_name }}</td><td>{{ row.date }}</td><td>{{ row.reason }}</td></tr>
{% endfor %}
</table>
{% endif %}
""",
	},
}


def ensure_email_templates():
	"""after_migrate: insert any missing template, never touch an existing one."""
	for name, values in TEMPLATES.items():
		if frappe.db.exists("Email Template", name):
			continue
		frappe.get_doc({"doctype": "Email Template", "name": name, "use_html": 1, **values}).insert(
			ignore_permissions=True
		)


def render(name: str, context: dict) -> tuple[str, str]:
	"""(subject, message) from the site's template, or the shipped default if HR deleted it."""
	if frappe.db.exists("Email Template", name):
		template = frappe.get_doc("Email Template", name)
		body = template.response_html if template.use_html else template.response
		subject = template.subject
	else:
		subject, body = TEMPLATES[name]["subject"], TEMPLATES[name]["response_html"]

	return frappe.render_template(subject, context), frappe.render_template(body, context)
