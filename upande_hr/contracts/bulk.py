# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Renew many Employee Contracts at once (seasonal staff renew monthly).

Each selected contract is renewed in its own savepoint: one that fails a check or a
validation is rolled back and reported with its reason, and the rest still go through.
Submitting goes through the normal on_submit path, which marks the previous contract
Renewed and syncs the Employee.

Normal Frappe permissions apply (create, and submit when chosen). No role names here.
The leave pop-up is not opened for bulk renewals.
"""

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, get_url_to_list, getdate, strip_html

from upande_hr.contracts.sync import get_latest_contract
from upande_hr.upande_hr.doctype.employee_contract.employee_contract import has_confirmed_contract

# More than this many and the work moves to a background job.
INLINE_LIMIT = 50
REALTIME_EVENT = "upande_hr_bulk_renewal_done"


@frappe.whitelist()
def renew_contracts(contracts: str | list, duration_months: int | str, submit: int | str = 1) -> dict:
	contracts = frappe.parse_json(contracts) if isinstance(contracts, str) else contracts
	contracts = list(dict.fromkeys(contracts or []))
	duration_months = cint(duration_months)
	submit = cint(submit)

	if not contracts:
		frappe.throw(_("Select at least one contract to renew"))
	if duration_months < 1:
		frappe.throw(_("Duration must be at least 1 month"))
	frappe.has_permission("Employee Contract", "create", throw=True)

	if len(contracts) > INLINE_LIMIT:
		frappe.enqueue(
			"upande_hr.contracts.bulk.run_in_background",
			queue="long",
			timeout=3600,
			contracts=contracts,
			duration_months=duration_months,
			submit=submit,
			user=frappe.session.user,
		)
		return {"queued": True, "count": len(contracts)}

	return {"queued": False, **_renew_all(contracts, duration_months, submit)}


def run_in_background(contracts, duration_months, submit, user):
	result = _renew_all(contracts, duration_months, submit)
	frappe.db.commit()  # nosemgrep: the job's work must be saved before the user is told it is done
	_notify(user, result)
	return result


def _renew_all(contracts, duration_months, submit):
	created, skipped = [], []
	for name in contracts:
		frappe.db.savepoint("bulk_renewal")
		try:
			new_name = renew_one(name, duration_months, submit)
			created.append({"contract": name, "renewal": new_name})
		except Exception as e:
			frappe.db.rollback(save_point="bulk_renewal")
			skipped.append({"contract": name, "reason": strip_html(str(e)) or e.__class__.__name__})
		finally:
			# Errors are reported in the summary; do not let them pile up as message popups.
			frappe.clear_messages()
	return {"created": created, "skipped": skipped, "submitted": bool(submit)}


def renew_one(name: str, duration_months: int, submit: bool) -> str:
	if not frappe.db.exists("Employee Contract", name):
		frappe.throw(_("Contract not found"))
	source = frappe.get_doc("Employee Contract", name)
	source.check_permission("read")

	if source.docstatus != 1:
		frappe.throw(_("Contract is not submitted"))
	latest = get_latest_contract(source.employee)
	if not latest or latest.name != source.name:
		frappe.throw(_("Not the employee's latest contract (latest is {0})").format(latest.name if latest else "-"))
	if source.status not in ("Active", "Expired"):
		frappe.throw(_("Status is {0}; only Active or Expired contracts can be renewed").format(source.status))
	if frappe.db.get_value("Employee", source.employee, "status") == "Left":
		frappe.throw(_("Employee has left"))
	if has_confirmed_contract(source.employee):
		frappe.throw(_("Employee is already Confirmed as permanent"))
	draft = frappe.db.get_value("Employee Contract", {"previous_contract": source.name, "docstatus": 0}, "name")
	if draft:
		frappe.throw(_("A draft renewal already exists: {0}").format(draft))

	start_date = add_days(getdate(source.end_date), 1)
	doc = frappe.get_doc(
		{
			"doctype": "Employee Contract",
			"employee": source.employee,
			"employment_type": source.employment_type,
			"previous_contract": source.name,
			"start_date": start_date,
			"duration_months": duration_months,
			"end_date": add_days(add_months(start_date, duration_months), -1),
		}
	)
	doc.insert()
	if submit:
		doc.submit()
	return doc.name


def _notify(user, result):
	created, skipped = len(result["created"]), len(result["skipped"])
	subject = _("Bulk contract renewal finished: {0} renewed, {1} skipped").format(created, skipped)
	lines = [f"<p>{subject}</p>"]
	if result["skipped"]:
		lines.append("<ul>")
		lines += [
			f"<li>{frappe.utils.escape_html(s['contract'])}: {frappe.utils.escape_html(s['reason'])}</li>"
			for s in result["skipped"]
		]
		lines.append("</ul>")
	frappe.get_doc(
		{
			"doctype": "Notification Log",
			"type": "Alert",
			"for_user": user,
			"subject": subject,
			"email_content": "".join(lines),
			"document_type": "Employee Contract",
			"link": get_url_to_list("Employee Contract"),
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep
	frappe.publish_realtime(REALTIME_EVENT, result, user=user)
