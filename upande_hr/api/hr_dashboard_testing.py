"""Test support for the HR dashboard tests. Not used by the dashboard itself.

Kaitet's tests ran as fixed users on david.local (an HR Manager, and one restricted to
"Karen Roses") against that site's data. Here the users are created inside the test's
transaction, and companies, branches and reference days are read from the site, so the
same tests run on any Marginpar copy. Everything is rolled back with the test.
"""

import frappe
from frappe.utils import add_days, getdate

HR = "hrd-test-hr@example.com"
RESTRICTED = "hrd-test-company@example.com"
BRANCH_USER = "hrd-test-branch@example.com"
HR_USER_ONLY = "hrd-test-hruser@example.com"


def _user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": email.split("@")[0],
				"send_welcome_email": 0,
				"user_type": "System User",
				"roles": [{"role": role} for role in roles],
			}
		).insert(ignore_permissions=True)
	return email


def _permission(user, allow, value):
	"""A User Permission that does not cascade onto Employee by itself (applicable_for its own
	doctype), so the test proves the dashboard enforces it, not Frappe's permission engine."""
	if not frappe.db.exists("User Permission", {"user": user, "allow": allow, "for_value": value}):
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": user,
				"allow": allow,
				"for_value": value,
				"apply_to_all_doctypes": 0,
				"applicable_for": allow,
			}
		).insert(ignore_permissions=True)
	frappe.cache.delete_value("user_permissions")


def companies_by_size():
	"""Companies with Active employees, largest first."""
	return [
		row[0]
		for row in frappe.db.sql(
			"""SELECT company FROM `tabEmployee` WHERE status = 'Active' AND IFNULL(company, '') != ''
			GROUP BY company ORDER BY COUNT(*) DESC, company"""
		)
	]


def restricted_company():
	"""The company the restricted user is limited to: the smallest one that has Active staff,
	so there is always another company to stay hidden. None when the site has only one."""
	companies = companies_by_size()
	return companies[-1] if len(companies) > 1 else None


def other_company():
	companies = companies_by_size()
	return companies[0] if len(companies) > 1 else None


def branch_with_staff(exclude=()):
	rows = frappe.db.sql(
		"""SELECT branch FROM `tabEmployee` WHERE status = 'Active' AND IFNULL(branch, '') != ''
		GROUP BY branch ORDER BY COUNT(*) DESC, branch"""
	)
	for (branch,) in rows:
		if branch not in exclude:
			return branch
	return None


def hr_manager():
	return _user(HR, ["HR Manager", "Employee"])


def restricted_user():
	"""An HR Manager limited to `restricted_company()` (None if the site has one company)."""
	company = restricted_company()
	if not company:
		return None
	_user(RESTRICTED, ["HR Manager", "Employee"])
	_permission(RESTRICTED, "Company", company)
	return RESTRICTED


def branch_user(*branches):
	"""An HR Manager limited to the given Branch values (Beth with Branch = KD Farm)."""
	_user(BRANCH_USER, ["HR Manager", "Employee"])
	for branch in branches:
		if not frappe.db.exists("Branch", branch):
			frappe.get_doc({"doctype": "Branch", "branch": branch}).insert(ignore_permissions=True)
		_permission(BRANCH_USER, "Branch", branch)
	return BRANCH_USER


def hr_user_only():
	return _user(HR_USER_ONLY, ["HR User", "Employee"])


def reference_day():
	"""The most recent working day, up to today, with a full day of marked attendance: the
	stand-in for Kaitet's fixed 14-10-2026 (a Wednesday). Sundays are skipped: they are most
	staff's week off, and the roll-call tests need people expected at work. None when the
	site has no attendance."""
	row = frappe.db.sql(
		"""SELECT attendance_date FROM `tabAttendance`
		WHERE docstatus = 1 AND attendance_date <= %(today)s AND DAYOFWEEK(attendance_date) != 1
		GROUP BY attendance_date HAVING COUNT(*) >= 20
		ORDER BY attendance_date DESC LIMIT 1""",
		{"today": getdate()},
	)
	return getdate(row[0][0]) if row else None


def leave_period_start():
	row = frappe.db.sql(
		"""SELECT MIN(from_date) FROM `tabLeave Period`
		WHERE is_active = 1 AND from_date <= %(today)s AND to_date >= %(today)s""",
		{"today": getdate()},
	)
	return getdate(row[0][0]) if row and row[0][0] else getdate(f"{getdate().year}-01-01")


def make_employee(first_name, company=None, branch=None, farm=None, **extra):
	"""A synthetic Active employee. Branch and farm are set after insert, so neither needs a
	matching Branch or Farm record."""
	company = company or (companies_by_size() or [frappe.db.get_value("Company", {}, "name")])[0]
	doc = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": first_name,
			"gender": extra.pop("gender", "Female"),
			"date_of_birth": extra.pop("date_of_birth", "1990-01-01"),
			"date_of_joining": extra.pop("date_of_joining", add_days(getdate(), -400)),
			"company": company,
			"status": "Active",
			**extra,
		}
	).insert(ignore_permissions=True)
	values = {k: v for k, v in (("branch", branch), ("custom_farm", farm)) if v}
	if values:
		frappe.db.set_value("Employee", doc.name, values, update_modified=False)
	return doc.name


def as_hr():
	frappe.set_user(hr_manager())


def as_restricted(testcase):
	user = restricted_user()
	if not user:
		testcase.skipTest("needs Active employees in two companies for a company-restricted user")
	frappe.set_user(user)


def last_month():
	"""(first, last) day of the previous calendar month as strings: the stand-in for Kaitet's
	June 2026 windows, which fall before Marginpar's HR data starts."""
	end = add_days(getdate().replace(day=1), -1)
	return str(end.replace(day=1)), str(end)
