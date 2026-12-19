"""Contract expiry reminders: one digest per recipient per reminder run, routed by farm.

Daily job (`run_daily`): marks lapsed contracts Expired, then `send_contract_reminders`.

- A contract is due when its end date is today + a reminder day (Upande HR Settings,
  default 14/7/3/0), or when the most recent of those thresholds has passed unsent
  (catch-up: only that one, with the real days left). `due_point` decides this; the
  threshold sent is kept on the contract (`last_reminder_days`), so it is never resent.
- Recipients are worked out per contract, then grouped by user: each user gets one email
  and one bell notification listing all of their due contracts.
- Farm routing: a user gets a contract only if the employee's Branch is in their Branch
  User Permissions (those that apply to Employee or Employee Contract). A user with no
  such permission gets every farm; so does a recipient row with "All farms" ticked.
  Company User Permissions still apply on top, "All farms" included.
- Test Farm employees (Branch or Farm = Test Farm, as the HR Dashboard decides it) get
  no reminders.
- `contract_reminder_last_run` on Upande HR Settings stops a second run on the same day.
"""

import json
from urllib.parse import urlencode, urlparse

import frappe
from frappe.utils import date_diff, escape_html, formatdate, get_url_to_form, get_url_to_list, getdate, today

from upande_hr.api.hr_dashboard import is_test_employee, permitted_values
from upande_hr.contracts.sync import rebuild_contract_history

SETTINGS = "Upande HR Settings"
CONTRACT = "Employee Contract"
# Permissions on these doctypes decide what a recipient is sent (see permitted_values).
SCOPE_DOCTYPES = ("Employee", CONTRACT)
NO_FARM = "No farm"

# Built-in wording, used when no Email Template is chosen in Upande HR Settings. The app also
# seeds an editable Email Template with this same text (install.set_default_email_template).
# Values are HTML-escaped before the body is rendered (Frappe's Jinja does not autoescape),
# so templates must not apply `| e` themselves. The subject is plain text and not escaped.
DIGEST_SUBJECT = (
	"Contract expiry reminder: {{ count }} contract{{ 's' if count != 1 else '' }} ending soon ({{ farms }})"
)

DIGEST_TEMPLATE = """
<p>The following {{ count }} employee contract{{ 's are' if count != 1 else ' is' }} ending soon.</p>
{% for group in groups %}
{% if groups | length > 1 %}<h4>Ending {{ group.end_date }} ({{ group.days_text }})</h4>{% endif %}
<table border="1" cellpadding="4" cellspacing="0" style="border-collapse: collapse;">
<tr><th>Employee ID</th><th>Name</th><th>Farm (Branch)</th><th>Department</th><th>Employment Type</th><th>Contract</th><th>Start Date</th><th>End Date</th><th>Days Left</th></tr>
{% for c in group.contracts %}
<tr><td>{{ c.employee }}</td><td>{{ c.employee_name }}</td><td>{{ c.branch }}</td><td>{{ c.department }}</td><td>{{ c.employment_type }}</td><td><a href="{{ c.link }}">{{ c.contract }}</a></td><td>{{ c.start_date }}</td><td>{{ c.end_date }}</td><td>{{ c.days_left }}</td></tr>
{% endfor %}
</table>
{% endfor %}
<p><a href="{{ list_link }}">Open these contracts in the Employee Contract list</a> (Status = Active, ending on these dates).</p>
<p>Renew them together with Renew Selected.</p>
"""


# `last_reminder_days` is an Int column and cannot hold NULL (it reads 0 when never set), so
# 0 means "nothing sent yet" and a sent point of 0 is stored as -1.
def _decode_last(raw):
	if raw == -1:
		return 0
	return raw or None


def _encode_last(point):
	return -1 if point == 0 else point


def due_point(days_left, points, last_sent):
	"""The threshold to send today, or None.

	The smallest reminder day not below `days_left`: today's own threshold when there is
	one, else the most recent one that has passed (catch-up, sent once). Nothing when that
	threshold, or a later one, was already sent.
	"""
	if days_left < 0:
		return None
	candidates = [p for p in points if p >= days_left]
	if not candidates:
		return None
	p = min(candidates)
	if last_sent is not None and p >= last_sent:
		return None
	return p


def mark_expired_contracts(on_date=None):
	on_date = getdate(on_date or today())
	expired = frappe.get_all(
		CONTRACT,
		filters={"status": "Active", "docstatus": 1, "end_date": ["<", on_date]},
		fields=["name", "employee"],
	)
	for c in expired:
		frappe.db.set_value(CONTRACT, c.name, "status", "Expired", update_modified=False)
	# The status shows in Contract History; the Employee's dates do not change.
	for employee in {c.employee for c in expired}:
		rebuild_contract_history(employee)


# --- recipients ----------------------------------------------------------------------------


def _candidate_users(settings):
	"""{user: all_farms} from the recipient rows: enabled users with an email address.

	Role rows expand to System Users with the role, Role Profile rows to users with the
	profile, User rows to that user. A user on several rows gets "All farms" if any of
	those rows has it ticked.
	"""
	found = {}

	def add(users, all_farms):
		for user in users:
			found[user] = found.get(user, False) or bool(all_farms)

	for row in settings.contract_reminder_recipients:
		if not row.recipient:
			continue
		if row.recipient_type == "Role":
			holders = frappe.get_all(
				"Has Role", {"role": row.recipient, "parenttype": "User"}, pluck="parent", distinct=True
			)
			if holders:
				add(
					frappe.get_all(
						"User", {"name": ["in", holders], "user_type": "System User"}, pluck="name"
					),
					row.all_farms,
				)
		elif row.recipient_type == "Role Profile":
			users = set(frappe.get_all("User", {"role_profile_name": row.recipient}, pluck="name"))
			users.update(
				frappe.get_all(
					"User Role Profile", {"role_profile": row.recipient, "parenttype": "User"}, pluck="parent"
				)
			)
			add(users, row.all_farms)
		elif row.recipient_type == "User":
			add([row.recipient], row.all_farms)

	usable = _usable_users(found)
	return {user: all_farms for user, all_farms in found.items() if user in usable}


def _usable_users(users):
	if not users:
		return set()
	return set(
		frappe.get_all("User", {"name": ["in", list(users)], "enabled": 1, "email": ["is", "set"]}, pluck="name")
	) - {"Guest", "Administrator"}


class RecipientScope:
	"""What one candidate may be sent: the companies and branches from their User Permissions
	(None = unrestricted), and whether "All farms" lifts the branch limit."""

	def __init__(self, user, all_farms=False):
		self.user = user
		self.all_farms = all_farms
		self.companies = permitted_values(user, "Company", SCOPE_DOCTYPES)
		self.branches = permitted_values(user, "Branch", SCOPE_DOCTYPES)

	@property
	def every_farm(self):
		return self.all_farms or self.branches is None

	def receives(self, company, branch):
		if self.companies is not None and company not in self.companies:
			return False
		if self.every_farm:
			return True
		return bool(branch) and branch in self.branches


def _reporting_manager(employee):
	reports_to = frappe.db.get_value("Employee", employee, "reports_to")
	manager = reports_to and frappe.db.get_value("Employee", reports_to, "user_id")
	if manager and manager in _usable_users([manager]):
		return manager


def _employee_info(employee):
	fields = ["status", "branch", "company"]
	if frappe.get_meta("Employee").has_field("custom_farm"):
		fields.append("custom_farm")
	return frappe.db.get_value("Employee", employee, fields, as_dict=True) or frappe._dict()


def get_recipients(contract, settings=None, scopes=None):
	"""Users who get `contract` (needs employee and company), sorted."""
	settings = settings or frappe.get_doc(SETTINGS)
	if scopes is None:
		scopes = [RecipientScope(u, f) for u, f in _candidate_users(settings).items()]
	emp = contract.get("_employee") or _employee_info(contract.employee)
	company = emp.get("company") or contract.company
	users = {s.user for s in scopes if s.receives(company, emp.get("branch"))}
	if settings.notify_reporting_manager:
		manager = _reporting_manager(contract.employee)
		if manager:
			users.add(manager)
	return sorted(users)


# --- digest --------------------------------------------------------------------------------


def _days_text(days_left):
	if days_left == 0:
		return "ends today"
	return f"ending in {days_left} day{'s' if days_left != 1 else ''}"


def _get_email_template():
	"""(subject, body) Jinja sources: the chosen Email Template, else the built-in wording."""
	name = frappe.db.get_single_value(SETTINGS, "contract_reminder_email_template")
	if name and frappe.db.exists("Email Template", name):
		tpl = frappe.get_cached_doc("Email Template", name)
		body = tpl.response_html if tpl.use_html else tpl.response
		return tpl.subject or DIGEST_SUBJECT, body or DIGEST_TEMPLATE
	return DIGEST_SUBJECT, DIGEST_TEMPLATE


def contract_list_link(end_dates, absolute=True):
	"""The Employee Contract list filtered to Status = Active and these end dates."""
	dates = sorted({str(getdate(d)) for d in end_dates})
	end_date = dates[0] if len(dates) == 1 else json.dumps(["in", dates])
	query = urlencode({"status": "Active", "end_date": end_date})
	url = get_url_to_list(CONTRACT)  # Frappe's own desk route (/desk/employee-contract on v16)
	if not absolute:
		url = urlparse(url).path
	return f"{url}?{query}"


def _row(c, days_left):
	emp = c._employee
	return {
		"employee": c.employee,
		"employee_name": c.employee_name or "",
		"branch": emp.get("branch") or "",
		"company": emp.get("company") or c.company or "",
		"department": c.department or "",
		"employment_type": c.employment_type or "",
		"contract": c.name,
		"contract_number": c.contract_number,
		"start_date": formatdate(c.start_date),
		"end_date": formatdate(c.end_date),
		"end_date_raw": str(getdate(c.end_date)),
		"days_left": days_left,
		"link": get_url_to_form(CONTRACT, c.name),
	}


def _escape(value):
	if isinstance(value, str):
		return escape_html(value)
	if isinstance(value, dict):
		return {k: _escape(v) for k, v in value.items()}
	if isinstance(value, list):
		return [_escape(v) for v in value]
	return value


def digest_context(user, rows):
	rows = sorted(rows, key=lambda r: (r["end_date_raw"], r["employee_name"].lower(), r["contract"]))
	groups = []
	for r in rows:
		if not groups or groups[-1]["end_date_raw"] != r["end_date_raw"]:
			groups.append(
				{
					"end_date": r["end_date"],
					"end_date_raw": r["end_date_raw"],
					"days_left": r["days_left"],
					"days_text": _days_text(r["days_left"]),
					"contracts": [],
				}
			)
		groups[-1]["contracts"].append(r)
	farms = sorted({r["branch"] for r in rows if r["branch"]})
	if any(not r["branch"] for r in rows):
		farms.append(NO_FARM)
	end_dates = [r["end_date_raw"] for r in rows]
	return {
		"recipient": user,
		"recipient_name": frappe.utils.get_fullname(user),
		"contracts": rows,
		"groups": groups,
		"count": len(rows),
		"farms": ", ".join(farms),
		"list_link": contract_list_link(end_dates),
		"list_path": contract_list_link(end_dates, absolute=False),
	}


def render_digest(user, rows):
	context = digest_context(user, rows)
	subject_src, body_src = _get_email_template()
	subject = frappe.render_template(subject_src, context).strip()
	return subject, frappe.render_template(body_src, _escape(context)), context


def _send_digest(user, rows):
	subject, message, context = render_digest(user, rows)
	first = context["contracts"][0]["contract"]
	frappe.get_doc(
		{
			"doctype": "Notification Log",
			"type": "Alert",
			"for_user": user,
			"subject": subject,
			"document_type": CONTRACT,
			"document_name": first,
			"link": context["list_path"],
		}
	).insert(ignore_permissions=True)
	frappe.sendmail(
		recipients=[frappe.db.get_value("User", user, "email")],
		subject=subject,
		message=message,
		# The first contract, so the queued email is tied to the feature (and removed on uninstall).
		reference_doctype=CONTRACT,
		reference_name=first,
	)


# --- job -----------------------------------------------------------------------------------


def _due_contracts(points, on_date):
	contracts = frappe.get_all(
		CONTRACT,
		filters={"status": "Active", "docstatus": 1, "end_date": [">=", on_date]},
		fields=[
			"name", "employee", "employee_name", "company", "department", "contract_number",
			"employment_type", "start_date", "end_date", "last_reminder_days",
		],
	)
	due = []
	for c in contracts:
		days_left = date_diff(c.end_date, on_date)
		point = due_point(days_left, points, _decode_last(c.last_reminder_days))
		if point is None:
			continue
		c._employee = _employee_info(c.employee)
		# Test Farm contracts are skipped and never marked, so they stay out on every run.
		if c._employee.get("status") != "Active" or is_test_employee(c._employee):
			continue
		due.append((c, point, days_left))
	return due


def send_contract_reminders(on_date=None):
	"""Send today's digests. Returns a summary (also written to the contract_reminders log)."""
	settings = frappe.get_doc(SETTINGS)
	summary = {"due": 0, "sent_to": [], "failed": [], "blank_branch": [], "skipped": None}
	if not settings.enable_contract_expiry_reminders:
		summary["skipped"] = "disabled"
		return summary
	on_date = getdate(on_date or today())
	last_run = settings.get("contract_reminder_last_run")
	if last_run and getdate(last_run) >= on_date:
		summary["skipped"] = f"already ran for {last_run}"
		return summary

	points = [d.days_before for d in settings.contract_reminder_days]
	scopes = [RecipientScope(u, f) for u, f in _candidate_users(settings).items()]

	by_user = {}
	recipients_of = {}
	due = _due_contracts(points, on_date)
	for c, _point, days_left in due:
		try:
			users = get_recipients(c, settings, scopes)
		except Exception:
			frappe.log_error(title=f"Contract reminder failed: {c.name}")
			continue
		recipients_of[c.name] = users
		if not c._employee.get("branch"):
			summary["blank_branch"].append(c.employee)
		row = _row(c, days_left)
		for user in users:
			by_user.setdefault(user, []).append(row)

	sent = set()
	for user in sorted(by_user):
		frappe.db.savepoint("contract_reminder")
		try:
			_send_digest(user, by_user[user])
			sent.add(user)
		except Exception:
			frappe.db.rollback(save_point="contract_reminder")
			frappe.log_error(title=f"Contract reminder failed: {user}")
			summary["failed"].append(user)

	# A contract counts as sent once any of its recipients got it (or it had none), so it is
	# never sent twice. One whose every recipient failed is tried again on the next run.
	for c, point, _days_left in due:
		users = recipients_of.get(c.name)
		if users is None or (users and not sent.intersection(users)):
			continue
		frappe.db.set_value(CONTRACT, c.name, "last_reminder_days", _encode_last(point), update_modified=False)
		summary["due"] += 1

	frappe.db.set_single_value(SETTINGS, "contract_reminder_last_run", on_date)
	summary["sent_to"] = sorted(sent)
	summary["blank_branch"] = sorted(set(summary["blank_branch"]))
	_log_summary(on_date, summary)
	return summary


def _log_summary(on_date, summary):
	logger = frappe.logger("contract_reminders", allow_site=True)
	logger.info(
		f"{on_date}: {summary['due']} contract(s) reminded, digests to {len(summary['sent_to'])} user(s)"
		+ (f", failed for {summary['failed']}" if summary["failed"] else "")
	)
	if summary["blank_branch"]:
		logger.warning(
			f"{on_date}: employees with no Branch, sent only to all-farms recipients: "
			+ ", ".join(summary["blank_branch"])
		)


def run_daily():
	mark_expired_contracts()
	return send_contract_reminders()
