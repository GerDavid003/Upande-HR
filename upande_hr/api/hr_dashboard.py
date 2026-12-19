"""Shared access rules for the HR Manager dashboard (/hr-dashboard).

Access: HR Manager only (`check_hr_manager`), then scoped by the user's Company and
Branch User Permissions.

- Company scoping (`_company_conditions`) applies to every doctype that carries a
  `company` column, Employee included.
- Branch scoping applies to everything tied to an employee. Employee is filtered on its
  own `branch`; doctypes without a branch column (Attendance, Employee Checkin, Leave
  Application, Leave Allocation, Salary Slip, ...) are reached through the scoped
  employee set or a join on `e.branch`.
- Recruitment records not tied to an employee (Job Requisition, Job Opening, Job
  Applicant before hire, Interview, Job Offer, Staffing Plan) have no branch and stay
  scoped by Company only.

Use `_employee_conditions` for every Employee read; `_company_conditions` alone is for
doctypes that have no employee behind them.
"""

import frappe
from frappe import _
from frappe.permissions import get_allowed_docs_for_doctype, get_user_permissions

STATUS_OPTIONS = ["Active", "Inactive", "Suspended", "Left"]

# Marginpar keeps test employees under Branch "Test Farm" and Farm "Test Farm" on live.
# The Overview leaves them out of its headcount and comparisons unless the farm (or
# branch) filter picks this value explicitly. The other tabs list them like anyone else.
TEST_FARM = "Test Farm"


def is_test_employee(employee):
	"""A Test Farm employee: Branch or Farm (custom_farm) is TEST_FARM. `employee` is a dict
	with those keys. Shared by the Overview and the contract expiry reminders."""
	return employee.get("custom_farm") == TEST_FARM or employee.get("branch") == TEST_FARM


def check_hr_manager():
	if "HR Manager" not in frappe.get_roles():
		frappe.throw(_("You are not permitted to access the HR Dashboard."), frappe.PermissionError)


def permitted_values(user, allow, applicable_for=None):
	"""None means unrestricted. Otherwise the `allow` values (e.g. Branch) `user` is limited to.

	Read through Frappe's `get_user_permissions`, so descendants of tree doctypes and
	`hide_descendants` come out as they do in desk. With `applicable_for` (a list of
	doctypes) only permissions that apply to one of them count, the way desk decides it:
	blank applicable_for (apply to all doctypes) or equal to that doctype. A user whose
	permissions on `allow` all apply elsewhere is unrestricted.

	Shared by the HR Dashboard and the contract expiry reminders.
	"""
	if not user or user in ("Administrator", "Guest"):
		return None
	permissions = get_user_permissions(user).get(allow)
	if not permissions:
		return None
	if applicable_for is None:
		values = [permission.doc for permission in permissions]
	else:
		values = []
		for doctype in applicable_for:
			values.extend(get_allowed_docs_for_doctype(permissions, doctype))
	return list(dict.fromkeys(values)) or None


def _allowed_values(doctype):
	"""None means unrestricted. Otherwise the values this session's user is limited to,
	from their User Permission records on `doctype`.

	These permissions may be scoped with applicable_for, so Frappe's own permission
	engine does not always cascade them onto Employee; the dashboard enforces them itself
	and counts every permission on `doctype`, whatever it applies to.
	"""
	return permitted_values(frappe.session.user, doctype)


def _allowed_companies():
	return _allowed_values("Company")


def _allowed_branches():
	return _allowed_values("Branch")


def _effective(allowed, requested):
	"""The values a query may match: None = no restriction, [] = nothing.

	A requested value outside the allowed set matches nothing, never everything."""
	if allowed is None:
		return [requested] if requested else None
	if requested:
		return [requested] if requested in allowed else []
	return list(allowed)


# Matches no row of any doctype: every record has a name.
NOTHING = ["name", "is", "not set"]


def _append(conditions, fieldname, values):
	if values is None:
		return conditions
	if not values:
		# Not ["branch", "in", []]: frappe renders that as ifnull(branch, '') in (''),
		# which matches every row whose branch is empty instead of none.
		conditions.append(NOTHING)
	elif len(values) == 1:
		conditions.append([fieldname, "=", values[0]])
	else:
		conditions.append([fieldname, "in", values])
	return conditions


def _company_conditions(conditions, requested_company):
	return _append(conditions, "company", _effective(_allowed_companies(), requested_company))


def _employee_conditions(conditions, requested_company, requested_branch=None):
	"""Company and Branch scoping for a `frappe.get_list("Employee", ...)` call."""
	_company_conditions(conditions, requested_company)
	return _append(conditions, "branch", _effective(_allowed_branches(), requested_branch))


def _scope_sql(alias, requested_company=None, requested_branch=None, company_column=None):
	"""(clauses, params) restricting raw SQL that joins `tabEmployee` as `alias`.

	`company_column` overrides where the company is read from (for example the
	application's own `la.company`); the branch always comes from the employee."""
	clauses, params = [], {}
	for key, column, values in (
		("scope_company", company_column or f"{alias}.company", _effective(_allowed_companies(), requested_company)),
		("scope_branch", f"{alias}.branch", _effective(_allowed_branches(), requested_branch)),
	):
		if values is None:
			continue
		if not values:
			clauses.append("1 = 0")
		else:
			clauses.append(f"{column} IN %({key})s")
			params[key] = tuple(values)
	return clauses, params
