"""Farm-routed contract reminder digests, on synthetic users, employees and permissions.

Everything is created inside the test's transaction and rolled back after each test.
Contracts already on the site are marked as reminded inside that transaction, so a run
only ever sees the test's own contracts.

Built on IntegrationTestCase with the HR Dashboard's test helpers rather than
HRMSTestSuite: importing hrms/erpnext test utils runs ERPNext's test bootstrap, which
commits _Test Company, test items and test employees to the site. This module commits
nothing, so it is safe on a copy of live (no site data is named here; companies are read
from the site at run time).
"""

import email
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, today

from upande_hr.api import hr_dashboard_testing as T
from upande_hr.api.hr_dashboard import TEST_FARM
from upande_hr.contracts import reminders
from upande_hr.contracts.reminders import contract_list_link, get_recipients, send_contract_reminders

FARM_KR, FARM_KN, FARM_KD = "UHR Test Farm R", "UHR Test Farm N", "UHR Test Farm D"
ROLE = "UHR Test Reminder Role"

R_USER = "uhr-rem-r@example.com"  # Branch = FARM_KR (all doctypes)
N_USER = "uhr-rem-n@example.com"  # Branch = FARM_KN (all doctypes)
N_USER_2 = "uhr-rem-n2@example.com"  # Branch = FARM_KN, applicable_for Employee Contract only
D_USER = "uhr-rem-d@example.com"  # Branch = FARM_KD, a farm with no due contracts
OPEN_USER = "uhr-rem-open@example.com"  # the role, no Branch permission: every farm


def make_user(email, roles=(), role_profile=None, enabled=1):
	frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": email.split("@")[0],
			"enabled": enabled,
			"send_welcome_email": 0,
			"roles": [{"role": r} for r in roles],
			"role_profiles": [{"role_profile": role_profile}] if role_profile else [],
		}
	).insert(ignore_permissions=True)
	return email


def ensure_role(name):
	if not frappe.db.exists("Role", name):
		frappe.get_doc({"doctype": "Role", "role_name": name}).insert(ignore_permissions=True)


def make_contract(employee, start_date, end_date):
	doc = frappe.get_doc(
		{
			"doctype": "Employee Contract",
			"employee": employee,
			"employment_type": "Contract",
			"start_date": start_date,
			"end_date": end_date,
		}
	).insert(ignore_permissions=True)
	doc.submit()
	return doc


def perm(user, allow, value, applicable_for=None):
	frappe.get_doc(
		{
			"doctype": "User Permission",
			"user": user,
			"allow": allow,
			"for_value": value,
			"apply_to_all_doctypes": 0 if applicable_for else 1,
			"applicable_for": applicable_for,
		}
	).insert(ignore_permissions=True)


class ReminderDigestBase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.addCleanup(frappe.db.rollback)
		companies = T.companies_by_size()
		if not companies:
			self.skipTest("needs a company with Active employees")
		self.company = companies[0]
		self.other_company = companies[1] if len(companies) > 1 else None
		self.today = getdate(today())
		if not frappe.db.exists("Employment Type", "Contract"):
			frappe.get_doc({"doctype": "Employment Type", "employee_type_name": "Contract"}).insert()
		for farm in (FARM_KR, FARM_KN, FARM_KD):
			if not frappe.db.exists("Branch", farm):
				frappe.get_doc({"doctype": "Branch", "branch": farm}).insert(ignore_permissions=True)
		ensure_role(ROLE)
		# Real contracts on the site stay out of these runs (rolled back with the test).
		frappe.db.sql("update `tabEmployee Contract` set last_reminder_days = -1 where status = 'Active'")

		make_user(R_USER, [ROLE])
		make_user(N_USER, [ROLE])
		make_user(N_USER_2, [ROLE])
		make_user(D_USER, [ROLE])
		make_user(OPEN_USER, [ROLE])
		perm(R_USER, "Branch", FARM_KR)
		perm(N_USER, "Branch", FARM_KN)
		perm(N_USER_2, "Branch", FARM_KN, applicable_for="Employee Contract")
		perm(D_USER, "Branch", FARM_KD)

	def employee(self, first_name, branch, company=None, **extra):
		return T.make_employee(first_name, company=company or self.company, branch=branch, **extra)

	def contract(self, first_name, branch, days_left, last_sent=None):
		c = make_contract(self.employee(first_name, branch), add_days(self.today, -20), add_days(self.today, days_left))
		if last_sent is not None:
			frappe.db.set_value("Employee Contract", c.name, "last_reminder_days", reminders._encode_last(last_sent))
		return c

	def settings(self, rows=((("Role", ROLE, 0)),), points=(14, 7, 3, 0), enabled=1, template=None):
		frappe.clear_document_cache("Upande HR Settings")
		s = frappe.get_doc("Upande HR Settings")
		s.enable_contract_expiry_reminders = enabled
		s.notify_reporting_manager = 0
		s.contract_reminder_email_template = template
		s.contract_reminder_last_run = None
		s.set("contract_reminder_days", [{"days_before": p} for p in points])
		s.set(
			"contract_reminder_recipients",
			[{"recipient_type": t, "recipient": r, "all_farms": f} for t, r, f in rows],
		)
		s.save()

	def run_job(self, on_date=None):
		frappe.db.set_single_value("Upande HR Settings", "contract_reminder_last_run", None)
		return send_contract_reminders(on_date)

	# what each user received

	def emails(self, user):
		return frappe.db.sql(
			"""select q.name, q.message from `tabEmail Queue` q
			join `tabEmail Queue Recipient` r on r.parent = q.name where r.recipient = %s""",
			user,
			as_dict=True,
		)

	def clear_emails(self, user):
		for mail in self.emails(user):
			frappe.db.delete("Email Queue Recipient", {"parent": mail.name})
			frappe.db.delete("Email Queue", {"name": mail.name})

	def bells(self, user):
		return frappe.get_all(
			"Notification Log",
			{"for_user": user, "type": "Alert", "document_type": "Employee Contract"},
			["subject", "link", "document_name"],
		)

	def text(self, raw):
		"""The email's decoded HTML part (the stored message is quoted-printable). The plain
		text alternative is generated from it and un-escapes entities, so it is left out."""
		parts = [
			part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8")
			for part in email.message_from_string(raw).walk()
			if part.get_content_type() == "text/html"
		]
		return "\n".join(parts)

	def received(self, user):
		"""Contract names in the user's one digest; fails if they got more than one."""
		mails = self.emails(user)
		self.assertLessEqual(len(mails), 1, f"{user} got {len(mails)} emails")
		if not mails:
			return set()
		body = self.text(mails[0].message)
		return {c for c in self.all_contracts if c in body}

	def track(self, *contracts):
		self.all_contracts = getattr(self, "all_contracts", set()) | {c.name for c in contracts}
		return contracts


class TestFarmRouting(ReminderDigestBase):
	def setUp(self):
		super().setUp()
		self.kr, self.kn = self.track(
			self.contract("Rem R One", FARM_KR, 7),
			self.contract("Rem N One", FARM_KN, 7),
		)

	def test_each_farm_goes_to_its_own_users(self):
		self.settings()
		self.run_job()
		self.assertEqual(self.received(R_USER), {self.kr.name})
		self.assertEqual(self.received(N_USER), {self.kn.name})
		# Employee Contract-scoped Branch permission counts for reminders too.
		self.assertEqual(self.received(N_USER_2), {self.kn.name})

	def test_farm_with_nothing_due_gets_nothing(self):
		self.settings()
		self.run_job()
		self.assertEqual(self.emails(D_USER), [])
		self.assertEqual(self.bells(D_USER), [])

	def test_no_branch_permission_gets_every_farm(self):
		self.settings()
		self.run_job()
		self.assertEqual(self.received(OPEN_USER), {self.kr.name, self.kn.name})

	def test_hr_manager_without_branch_gets_every_farm(self):
		hr = make_user("uhr-rem-hrm@example.com", ["HR Manager"])
		self.settings(rows=[("Role", "HR Manager", 0)])
		self.run_job()
		self.assertEqual(self.received(hr), {self.kr.name, self.kn.name})
		self.assertEqual(self.emails(R_USER), [])

	def test_branch_permission_for_other_doctype_is_ignored(self):
		u = make_user("uhr-rem-leave@example.com", [ROLE])
		perm(u, "Branch", FARM_KR, applicable_for="Leave Application")
		self.settings()
		self.run_job()
		self.assertEqual(self.received(u), {self.kr.name, self.kn.name})

	def test_all_farms_row_overrides_branch(self):
		self.settings(rows=[("Role", ROLE, 0), ("User", R_USER, 1)])
		self.run_job()
		self.assertEqual(self.received(R_USER), {self.kr.name, self.kn.name})
		self.assertEqual(self.received(N_USER), {self.kn.name})

	def test_company_filter_applies_to_all_farms_rows(self):
		if not self.other_company:
			self.skipTest("needs a second company")
		perm(R_USER, "Company", self.other_company, applicable_for="Employee")
		elsewhere = make_user("uhr-rem-elsewhere@example.com", [ROLE])
		perm(elsewhere, "Company", self.other_company)
		self.settings(rows=[("Role", ROLE, 0), ("User", R_USER, 1)])
		self.run_job()
		self.assertEqual(self.emails(R_USER), [])
		self.assertEqual(self.emails(elsewhere), [])
		self.assertEqual(self.received(OPEN_USER), {self.kr.name, self.kn.name})

	def test_blank_branch_only_to_every_farm_users(self):
		(blank,) = self.track(self.contract("Rem No Farm", None, 7))
		self.settings(rows=[("Role", ROLE, 0), ("User", N_USER, 1)])
		summary = self.run_job()
		self.assertIn(blank.name, self.received(OPEN_USER))
		self.assertIn(blank.name, self.received(N_USER))
		self.assertNotIn(blank.name, self.received(R_USER))
		self.assertNotIn(blank.name, self.received(N_USER_2))
		self.assertEqual(summary["blank_branch"], [blank.employee])
		self.assertIn("No farm", self.bells(OPEN_USER)[0].subject)

	def test_test_farm_contracts_excluded(self):
		if not frappe.db.exists("Branch", TEST_FARM):
			frappe.get_doc({"doctype": "Branch", "branch": TEST_FARM}).insert(ignore_permissions=True)
		by_branch, by_farm = self.track(
			self.contract("Rem Test Branch", TEST_FARM, 7),
			self.contract("Rem Test Farm Field", FARM_KN, 7),
		)
		frappe.db.set_value("Employee", by_farm.employee, "custom_farm", TEST_FARM, update_modified=False)
		test_farm_user = make_user("uhr-rem-testfarm@example.com", [ROLE])
		perm(test_farm_user, "Branch", TEST_FARM)
		self.settings(rows=[("Role", ROLE, 0), ("User", R_USER, 1)])
		summary = self.run_job()

		# every-farm users still get the real farms, never Test Farm
		self.assertEqual(self.received(OPEN_USER), {self.kr.name, self.kn.name})
		self.assertEqual(self.received(R_USER), {self.kr.name, self.kn.name})
		self.assertEqual(self.received(N_USER), {self.kn.name})
		self.assertEqual(self.emails(test_farm_user), [])
		self.assertEqual(
			self.bells(OPEN_USER)[0].subject,
			f"Contract expiry reminder: 2 contracts ending soon ({FARM_KN}, {FARM_KR})",
		)
		self.assertEqual(summary["due"], 2)
		for c in (by_branch, by_farm):
			self.assertFalse(frappe.db.get_value("Employee Contract", c.name, "last_reminder_days"))

	def test_disabled_users_skipped(self):
		off = make_user("uhr-rem-off@example.com", [ROLE], enabled=0)
		off_row = make_user("uhr-rem-offrow@example.com", enabled=0)
		self.settings(rows=[("Role", ROLE, 0), ("User", off_row, 1)])
		self.run_job()
		self.assertEqual(self.emails(off), [])
		self.assertEqual(self.emails(off_row), [])
		self.assertEqual(self.bells(off), [])


	def test_company_permission_for_other_doctype_ignored(self):
		if not self.other_company:
			self.skipTest("needs a second company")
		u = make_user("uhr-rem-leavecompany@example.com", [ROLE])
		perm(u, "Company", self.other_company, applicable_for="Leave Application")
		self.settings()
		self.run_job()
		self.assertEqual(self.received(u), {self.kr.name, self.kn.name})

	def test_role_profile_rows(self):
		ensure_role("UHR Test Profile Role")
		frappe.get_doc(
			{"doctype": "Role Profile", "role_profile": "UHR Test Profile", "roles": [{"role": "UHR Test Profile Role"}]}
		).insert(ignore_permissions=True)
		by_child = make_user("uhr-rem-profile@example.com", role_profile="UHR Test Profile")
		legacy = make_user("uhr-rem-legacy@example.com")
		frappe.db.set_value("User", legacy, "role_profile_name", "UHR Test Profile")
		perm(by_child, "Branch", FARM_KN)
		self.settings(rows=[("Role Profile", "UHR Test Profile", 0)])
		self.assertEqual(get_recipients(self.kn), [legacy, by_child])
		self.assertEqual(get_recipients(self.kr), [legacy])

	def test_user_on_two_rows_once(self):
		self.settings(rows=[("Role", ROLE, 0), ("User", OPEN_USER, 0)])
		self.run_job()
		self.assertEqual(len(self.emails(OPEN_USER)), 1)
		self.assertEqual(len(self.bells(OPEN_USER)), 1)

	def test_reporting_manager_added_whatever_their_farm(self):
		mgr_user = make_user("uhr-rem-mgr@example.com")
		mgr = self.employee("Rem Manager", FARM_KD, user_id=mgr_user)
		emp = frappe.db.get_value("Employee Contract", self.kn.name, "employee")
		frappe.db.set_value("Employee", emp, "reports_to", mgr)
		self.settings()
		s = frappe.get_doc("Upande HR Settings")
		s.notify_reporting_manager = 1
		s.save()
		self.run_job()
		self.assertEqual(self.received(mgr_user), {self.kn.name})


class TestDigest(ReminderDigestBase):
	def test_one_email_and_one_bell_per_user(self):
		contracts = self.track(
			self.contract("Rem N Zeta", FARM_KN, 7),
			self.contract("Rem N Alpha", FARM_KN, 7),
			self.contract("Rem N Late", FARM_KN, 14),
			self.contract("Rem R Only", FARM_KR, 7),
		)
		self.settings()
		self.run_job()
		kn = {c.name for c in contracts[:3]}
		self.assertEqual(self.received(N_USER), kn)
		bells = self.bells(N_USER)
		self.assertEqual(len(bells), 1)
		self.assertEqual(bells[0].subject, f"Contract expiry reminder: 3 contracts ending soon ({FARM_KN})")
		self.assertEqual(
			bells[0].link,
			contract_list_link([add_days(self.today, 7), add_days(self.today, 14)], absolute=False),
		)

		# sorted by end date, then name, with a heading per end date
		body = self.text(self.emails(N_USER)[0].message)
		alpha, zeta, late = (body.index(c.name) for c in (contracts[1], contracts[0], contracts[2]))
		self.assertLess(alpha, zeta)
		self.assertLess(zeta, late)
		self.assertEqual(body.count("<h4>Ending"), 2)
		self.assertIn("Renew Selected", body)
		self.assertIn("/desk/employee-contract?status=Active", body)

		# a user on both farms: both listed in the subject
		self.assertEqual(
			self.bells(OPEN_USER)[0].subject,
			f"Contract expiry reminder: 4 contracts ending soon ({FARM_KN}, {FARM_KR})",
		)

	def test_single_end_date_has_no_heading_and_singular_subject(self):
		self.track(self.contract("Rem N Single", FARM_KN, 3))
		self.settings()
		self.run_job()
		self.assertEqual(self.bells(N_USER)[0].subject, f"Contract expiry reminder: 1 contract ending soon ({FARM_KN})")
		body = self.text(self.emails(N_USER)[0].message)
		self.assertNotIn("<h4>", body)
		self.assertIn(f"end_date={add_days(self.today, 3)}", body)

	def test_only_reminder_days_send(self):
		ten, seven, three, zero = self.track(
			self.contract("Rem Ten", FARM_KN, 10, last_sent=14),
			self.contract("Rem Seven", FARM_KN, 7, last_sent=14),
			self.contract("Rem Three", FARM_KN, 3, last_sent=7),
			self.contract("Rem Zero", FARM_KN, 0, last_sent=3),
		)
		self.settings()
		self.run_job()
		self.assertEqual(self.received(N_USER), {seven.name, three.name, zero.name})
		self.assertEqual(frappe.db.get_value("Employee Contract", zero.name, "last_reminder_days"), -1)

	def test_nothing_due_sends_nothing(self):
		self.track(self.contract("Rem Ten", FARM_KN, 10, last_sent=14), self.contract("Rem Far", FARM_KN, 40))
		self.settings()
		summary = self.run_job()
		self.assertEqual(summary["due"], 0)
		self.assertEqual(self.emails(OPEN_USER), [])
		self.assertEqual(self.bells(OPEN_USER), [])

	def test_catch_up_sends_most_recent_missed_threshold_once(self):
		# created after its 7-day date: 5 days left, nothing sent yet
		late, last_minute, on_time = self.track(
			self.contract("Rem Late", FARM_KN, 5),
			self.contract("Rem Last Minute", FARM_KN, 1),
			self.contract("Rem On Time", FARM_KN, 7, last_sent=14),
		)
		self.settings()
		self.run_job()
		self.assertEqual(self.received(N_USER), {late.name, last_minute.name, on_time.name})
		self.assertEqual(len(self.bells(N_USER)), 1)
		body = self.text(self.emails(N_USER)[0].message)
		# the real days left (Frappe inlines styles onto each cell)
		self.assertRegex(body, r"Rem Late</td>(?:.|\n)*?>5</td>")
		self.assertEqual(frappe.db.get_value("Employee Contract", late.name, "last_reminder_days"), 7)
		# only the most recent missed threshold (3), never 14 or 7 as well
		self.assertEqual(frappe.db.get_value("Employee Contract", last_minute.name, "last_reminder_days"), 3)

		# next day: nothing new for "late" (4 days left, 7 already sent)
		self.clear_emails(N_USER)
		self.run_job(add_days(self.today, 1))
		self.assertNotIn(late.name, self.received(N_USER))
		# two days on, late hits its 3-day threshold
		self.clear_emails(N_USER)
		self.run_job(add_days(self.today, 2))
		self.assertIn(late.name, self.received(N_USER))

	def test_second_run_same_day_sends_nothing(self):
		(c,) = self.track(self.contract("Rem Twice", FARM_KN, 7))
		self.settings()
		self.run_job()
		self.assertEqual(len(self.emails(N_USER)), 1)
		summary = send_contract_reminders()  # last-run date not cleared
		self.assertEqual(summary["skipped"], f"already ran for {self.today}")
		self.assertEqual(len(self.emails(N_USER)), 1)
		self.assertEqual(len(self.bells(N_USER)), 1)

	def test_sent_threshold_never_resent(self):
		(c,) = self.track(self.contract("Rem Once", FARM_KN, 7))
		self.settings()
		self.run_job()
		summary = self.run_job()  # last-run cleared: the contract's own record stops it
		self.assertEqual(summary["due"], 0)
		self.assertEqual(len(self.emails(N_USER)), 1)

	def test_disabled_reminders_send_nothing(self):
		(c,) = self.track(self.contract("Rem Off", FARM_KN, 7))
		self.settings(enabled=0)
		self.run_job()
		self.assertEqual(self.emails(OPEN_USER), [])
		self.assertFalse(frappe.db.get_value("Employee Contract", c.name, "last_reminder_days"))

	def test_failed_user_does_not_block_others(self):
		shared, kn_only = self.track(
			self.contract("Rem Shared", FARM_KR, 7),
			self.contract("Rem KN Only", FARM_KN, 7),
		)
		self.settings(rows=[("User", R_USER, 0), ("User", N_USER, 0)])
		real = reminders._send_digest

		def flaky(user, rows):
			if user == N_USER:
				raise Exception("boom")
			return real(user, rows)

		with patch.object(reminders, "_send_digest", side_effect=flaky):
			summary = self.run_job()
		self.assertEqual(summary["failed"], [N_USER])
		self.assertEqual(self.received(R_USER), {shared.name})
		self.assertEqual(self.bells(N_USER), [])
		# nobody got the KN contract, so it is tried again next run; the KR one is done
		self.assertFalse(frappe.db.get_value("Employee Contract", kn_only.name, "last_reminder_days"))
		self.assertEqual(frappe.db.get_value("Employee Contract", shared.name, "last_reminder_days"), 7)

	def test_body_escaped(self):
		(c,) = self.track(self.contract("Rem Esc", FARM_KN, 7))
		frappe.db.set_value("Employee Contract", c.name, "employee_name", "<b>x</b>")
		self.settings()
		self.run_job()
		body = self.text(self.emails(N_USER)[0].message)
		self.assertIn("&lt;b&gt;x&lt;/b&gt;", body)
		self.assertNotIn("<b>x</b>", body)

	def test_custom_template_gets_contracts_and_recipient(self):
		name = "UHR Digest Test Template"
		frappe.get_doc(
			{
				"doctype": "Email Template",
				"name": name,
				"subject": "{{ count }} for {{ recipient }}",
				"use_html": 1,
				"response_html": "{% for c in contracts %}[{{ c.contract }}|{{ c.days_left }}]{% endfor %}",
			}
		).insert(ignore_permissions=True)
		(c,) = self.track(self.contract("Rem Tpl", FARM_KN, 7))
		self.settings(template=name)
		self.run_job()
		self.assertEqual(self.bells(N_USER)[0].subject, f"1 for {N_USER}")
		self.assertIn(f"[{c.name}|7]", self.text(self.emails(N_USER)[0].message))


class TestReminderSetup(ReminderDigestBase):
	def days(self):
		frappe.clear_document_cache("Upande HR Settings")
		return [r.days_before for r in frappe.get_doc("Upande HR Settings").contract_reminder_days]

	def test_patch_moves_old_default_only(self):
		from upande_hr.install import update_legacy_reminder_days

		self.settings(points=(30, 14, 7, 0), enabled=0)
		self.assertTrue(update_legacy_reminder_days())
		self.assertEqual(self.days(), [14, 7, 3, 0])

		self.settings(points=(0, 7, 14, 30), enabled=0)  # same days, other order
		self.assertTrue(update_legacy_reminder_days())
		self.assertEqual(self.days(), [14, 7, 3, 0])

		for custom in ((30, 14, 7), (21, 7, 0), (30, 14, 7, 1), (14, 7, 3, 0)):
			self.settings(points=custom, enabled=0)
			self.assertFalse(update_legacy_reminder_days())
			self.assertEqual(self.days(), list(custom))

	def test_digest_template_seeded_and_selected_only_over_old_default(self):
		from upande_hr.install import DEFAULT_EMAIL_TEMPLATE, LEGACY_EMAIL_TEMPLATE, set_default_email_template

		def selected():
			return frappe.db.get_single_value("Upande HR Settings", "contract_reminder_email_template")

		if not frappe.db.exists("Email Template", LEGACY_EMAIL_TEMPLATE):
			frappe.get_doc(
				{"doctype": "Email Template", "name": LEGACY_EMAIL_TEMPLATE, "subject": "S", "response": "B"}
			).insert(ignore_permissions=True)
		frappe.delete_doc_if_exists("Email Template", DEFAULT_EMAIL_TEMPLATE, force=True)
		frappe.db.set_single_value("Upande HR Settings", "contract_reminder_email_template", LEGACY_EMAIL_TEMPLATE)
		set_default_email_template()
		self.assertTrue(frappe.db.exists("Email Template", DEFAULT_EMAIL_TEMPLATE))
		self.assertTrue(frappe.db.exists("Email Template", LEGACY_EMAIL_TEMPLATE))  # kept, unused
		self.assertEqual(selected(), DEFAULT_EMAIL_TEMPLATE)

		# HR's own choice and edits survive a re-run
		frappe.db.set_value("Email Template", DEFAULT_EMAIL_TEMPLATE, "subject", "Edited")
		frappe.get_doc({"doctype": "Email Template", "name": "UHR Own Choice", "subject": "S", "response": "B"}).insert(
			ignore_permissions=True
		)
		frappe.db.set_single_value("Upande HR Settings", "contract_reminder_email_template", "UHR Own Choice")
		set_default_email_template()
		self.assertEqual(selected(), "UHR Own Choice")
		self.assertEqual(frappe.db.get_value("Email Template", DEFAULT_EMAIL_TEMPLATE, "subject"), "Edited")

	def test_seeded_template_renders_like_builtin(self):
		from upande_hr.install import DEFAULT_EMAIL_TEMPLATE, set_default_email_template

		frappe.delete_doc_if_exists("Email Template", DEFAULT_EMAIL_TEMPLATE, force=True)
		set_default_email_template()
		(c,) = self.track(self.contract("Rem Seeded", FARM_KN, 7))
		self.settings(template=DEFAULT_EMAIL_TEMPLATE)
		self.run_job()
		self.assertEqual(self.bells(N_USER)[0].subject, f"Contract expiry reminder: 1 contract ending soon ({FARM_KN})")
		self.assertIn("Renew Selected", self.text(self.emails(N_USER)[0].message))
