"""Weekly HR Report: sick days from Leave, Show Cause Letter, exempt staff out of attendance.

- Sick Leave Types starts with the site's "Sick Leave" (an empty list only).
- Draft reports lose the entered "Sick days" H&S row (sick days come from Leave Applications)
  and their entered show-cause count (counted from Show Cause Letter now). Submitted reports
  keep what they printed.
- Print Format "Show Cause Letter" is created once, non-standard, so HR can edit it in the
  UI; an existing one is never touched.

Run `execute(dry_run=True)` from bench console to see what would change.
"""

import frappe

from upande_hr.weekly_hr_report.setup import seed_sick_leave_types

SETTINGS = "Weekly HR Report Settings"
PRINT_FORMAT = "Show Cause Letter"


def execute(dry_run=False):
	log = []
	settings = frappe.get_single(SETTINGS)
	if not settings.get("sick_leave_types") and seed_sick_leave_types(settings):
		log.append(f"Sick Leave Types: {[r.leave_type for r in settings.sick_leave_types]}")
		if not dry_run:
			settings.flags.ignore_permissions = True
			settings.save()

	drafts = frappe.get_all("Weekly HR Report", filters={"docstatus": 0}, pluck="name")
	if drafts:
		rows = frappe.get_all(
			"Weekly HR Report HS Item",
			filters={"parent": ("in", drafts), "parenttype": "Weekly HR Report", "item": "Sick days"},
			fields=["name", "parent", "count"],
		)
		log.append(f"Draft 'Sick days' H&S rows to delete: {[(r.parent, r.count) for r in rows]}")
		entered = frappe.get_all(
			"Weekly HR Report",
			filters={"name": ("in", drafts), "show_cause_letters": (">", 0)},
			fields=["name", "show_cause_letters"],
		)
		log.append(
			f"Draft entered show-cause counts to clear: {[(r.name, r.show_cause_letters) for r in entered]}"
		)
		if not dry_run:
			for r in rows:
				frappe.db.delete("Weekly HR Report HS Item", {"name": r.name})
			for r in entered:
				frappe.db.set_value(
					"Weekly HR Report", r.name, "show_cause_letters", 0, update_modified=False
				)

	if frappe.db.exists("Print Format", PRINT_FORMAT):
		log.append(f"Print Format {PRINT_FORMAT}: exists, left as it is")
	else:
		log.append(f"Print Format {PRINT_FORMAT}: created")
		if not dry_run:
			create_print_format()

	for line in log:
		print(line)
	return log


def create_print_format():
	doc = frappe.new_doc("Print Format")
	doc.update(
		{
			"name": PRINT_FORMAT,
			"doc_type": "Show Cause Letter",
			"module": "Upande Hr",
			"standard": "No",
			"custom_format": 1,
			"print_format_type": "Jinja",
			"html": HTML,
			"css": CSS,
			"disabled": 0,
		}
	)
	doc.insert(ignore_permissions=True)


# Plain strings, not f-strings: the template is full of Jinja {{ }} and {% %}.
HTML = """{%- set issuer = frappe.db.get_value("User", doc.issued_by, "full_name") if doc.issued_by else "" -%}
{%- set fmt = "%d %B %Y" -%}
{% if letter_head and not no_letterhead %}<div class="letter-head">{{ letter_head }}</div>{% endif %}
<div class="scl">
	<table class="scl-meta">
		<tr><td>Ref:</td><td><b>{{ doc.name }}</b>{% if doc.disciplinary_case %} &nbsp;(Case {{ doc.disciplinary_case }}){% endif %}</td></tr>
		<tr><td>Date:</td><td>{{ frappe.utils.getdate(doc.issue_date).strftime(fmt) }}</td></tr>
	</table>

	<p class="scl-to">
		<b>{{ doc.employee_name }}</b><br>
		{% if doc.designation %}{{ doc.designation }}<br>{% endif %}
		{% if doc.department %}{{ doc.department }}<br>{% endif %}
		Employee No. {{ doc.employee }}
	</p>

	<p>Dear {{ doc.employee_name }},</p>

	<p class="scl-re">RE: NOTICE TO SHOW CAUSE</p>

	<p>It has been brought to the attention of management that:</p>
	<div class="scl-allegation">{{ doc.subject }}</div>
	{% if doc.details %}<div class="scl-details">{{ doc.details }}</div>{% endif %}

	<p>If proven, this conduct would be a breach of the Company's rules and of your terms of employment.</p>

	<p>You are therefore required to <b>show cause, in writing, why disciplinary action should not be taken against you</b>.
	Your written response must reach the Human Resources office no later than
	<b>{{ frappe.utils.getdate(doc.response_due_date).strftime(fmt) if doc.response_due_date else "the date given by HR" }}</b>.</p>

	<p>Please set out your account of the events and any facts or circumstances you would like management to consider.
	If no response is received by that date, the matter will be decided on the information available.</p>

	<p>This letter is not a finding against you. It gives you the opportunity to be heard before any decision is made.</p>

	<p>Yours faithfully,</p>

	<table class="scl-sign">
		<tr>
			<td>
				<div class="scl-line"></div>
				<b>{{ issuer or "____________________" }}</b><br>
				For: Human Resources, {{ frappe.db.get_value("Employee", doc.employee, "company") or "" }}
			</td>
			<td>
				<div class="scl-ack">ACKNOWLEDGEMENT OF RECEIPT</div>
				I acknowledge receipt of this letter.<br><br>
				Name: {{ doc.employee_name }}<br><br>
				Signature: ________________________<br><br>
				Date: ________________________
			</td>
		</tr>
	</table>
</div>
"""

CSS = """.scl { font-size: 11pt; line-height: 1.5; color: #222; }
.scl p { margin: 0 0 3mm; }
.scl table.scl-meta { margin-bottom: 6mm; }
.scl table.scl-meta td { padding: 0 4mm 1mm 0; vertical-align: top; }
.scl .scl-to { margin-bottom: 6mm; }
.scl .scl-re { font-weight: 700; text-decoration: underline; letter-spacing: 0.02em; margin: 4mm 0; }
.scl .scl-allegation { border-left: 3px solid #16494A; padding: 2mm 4mm; margin: 0 0 3mm; background: #F1F4F4; white-space: pre-line; }
.scl .scl-details { margin: 0 0 3mm; }
.scl table.scl-sign { width: 100%; margin-top: 14mm; border-collapse: collapse; }
.scl table.scl-sign td { width: 50%; vertical-align: top; padding-right: 8mm; }
.scl .scl-line { border-top: 1px solid #222; width: 60mm; margin-bottom: 1.5mm; }
.scl .scl-ack { font-weight: 700; font-size: 9.5pt; letter-spacing: 0.06em; margin-bottom: 2mm; }
"""
