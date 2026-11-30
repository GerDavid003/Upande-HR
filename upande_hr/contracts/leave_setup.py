# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Server side of the contract & leave setup dialog."""

import frappe
from frappe import _
from frappe.utils import add_days, escape_html, add_months, get_last_day, getdate, today

from upande_hr.contracts.sync import get_latest_contract

EVENTS = ("setup", "renewal", "confirmation")
BASES = ("Contract Dates", "Confirmation Date", "Joining Date", "Leave Period")
EXPLICIT_DATE_BASES = ("Contract Dates", "Confirmation Date")


def _submitted_lpas(employee: str) -> list[dict]:
	return frappe.get_all(
		"Leave Policy Assignment",
		filters={"employee": employee, "docstatus": 1},
		fields=["name", "leave_policy", "effective_from", "effective_to"],
		order_by="effective_to desc",
	)


def _gap_adjusted_from(event_date, lpas: list[dict]):
	"""event_date, pushed past the latest submitted LPA that still covers or follows it."""
	ends = [getdate(a.effective_to) for a in lpas if getdate(a.effective_to) >= getdate(event_date)]
	return max(getdate(event_date), add_days(max(ends), 1)) if ends else getdate(event_date)


def _overlaps(period, lpas: list[dict]) -> bool:
	"""True if any submitted LPA overlaps the leave period's dates."""
	return any(
		getdate(a.effective_from) <= getdate(period.to_date) and getdate(a.effective_to) >= getdate(period.from_date)
		for a in lpas
	)


def _load_contract(contract: str | None, employee: str):
	if not contract:
		frappe.throw(_("Contract is required for this event"))
	doc = frappe.get_doc("Employee Contract", contract)
	doc.check_permission("read")
	if doc.employee != employee:
		frappe.throw(_("Contract {0} does not belong to employee {1}").format(frappe.bold(escape_html(contract)), frappe.bold(escape_html(employee))))
	if doc.docstatus != 1:
		frappe.throw(_("Contract {0} is not submitted").format(frappe.bold(escape_html(contract))))
	return doc


def _period_covering(company: str, on_date):
	if not on_date:
		return None
	row = frappe.db.get_value(
		"Leave Period",
		{
			"company": company,
			"is_active": 1,
			"from_date": ("<=", getdate(on_date)),
			"to_date": (">=", getdate(on_date)),
		},
		["name", "from_date", "to_date"],
		order_by="from_date desc",
		as_dict=True,
	)
	return row


@frappe.whitelist()
def get_setup_context(employee: str, event: str = "setup", contract: str | None = None) -> dict:
	if event not in EVENTS:
		frappe.throw(_("Unknown event {0}").format(frappe.bold(escape_html(event))))
	emp = frappe.get_doc("Employee", employee)
	emp.check_permission("read")

	lpas = _submitted_lpas(employee)
	latest = get_latest_contract(employee)
	latest_contract = None
	if latest:
		row = frappe.db.get_value(
			"Employee Contract", latest.name, ["name", "start_date", "end_date", "employment_type"], as_dict=True
		)
		latest_contract = dict(row)

	needs_contract = False
	proposed_from = proposed_to = None
	default_period = None
	today_d = getdate(today())

	if event == "setup":
		needs_contract = not latest and not emp.final_confirmation_date
		if latest_contract:
			proposed_from = _gap_adjusted_from(latest_contract["start_date"], lpas)
			proposed_to = getdate(latest_contract["end_date"])
		needs_leave = not any(getdate(a.effective_to) >= today_d for a in lpas)
		basis_options = ["Contract Dates", "Joining Date", "Leave Period"]
		contract_ok = needs_contract or bool(
			latest_contract
			and latest.status != "Confirmed"
			and proposed_from <= proposed_to
		)
		default_basis = "Contract Dates"
		if not contract_ok:
			# the latest contract cannot drive the dates: do not propose from > to
			proposed_from = proposed_to = None
			default_basis = None  # decided below, once the leave period is known
	elif event == "renewal":
		c = _load_contract(contract, employee)
		if not c.start_date or not c.end_date:
			frappe.throw(_("Contract {0} has no dates").format(frappe.bold(escape_html(contract))))
		proposed_from = _gap_adjusted_from(c.start_date, lpas)
		proposed_to = getdate(c.end_date)
		needs_leave = proposed_from <= proposed_to
		basis_options = ["Contract Dates", "Joining Date", "Leave Period"]
		default_basis = "Contract Dates"
	else:
		confirmation_date = _load_contract(contract, employee).confirmation_date
		if not confirmation_date:
			frappe.throw(_("Contract {0} has no confirmation date").format(frappe.bold(escape_html(contract))))
		proposed_from = _gap_adjusted_from(confirmation_date, lpas)
		period = _period_covering(emp.company, proposed_from)
		proposed_to = (
			getdate(period.to_date) if period else add_days(add_months(proposed_from, 12), -1)
		)
		needs_leave = proposed_from <= proposed_to
		basis_options = ["Confirmation Date", "Leave Period", "Joining Date"]
		default_basis = "Leave Period"

	period = _period_covering(emp.company, proposed_from if proposed_from else today_d)
	default_period = period.name if period else None
	usable_period = bool(period) and not _overlaps(period, lpas)
	if event == "confirmation" and not usable_period:
		default_basis = "Confirmation Date"
	elif event == "setup" and default_basis is None:
		default_basis = "Leave Period" if usable_period else "Contract Dates"

	joining_to = (
		get_last_day(add_months(emp.date_of_joining, 12)) if emp.date_of_joining else None
	)

	return {
		"employee": emp.name,
		"employee_name": emp.employee_name,
		"company": emp.company,
		"date_of_joining": emp.date_of_joining,
		"needs_contract": bool(needs_contract),
		"needs_leave": bool(needs_leave),
		"latest_contract": latest_contract,
		"lpas": [dict(a) for a in lpas],
		"current_lpa": dict(lpas[0]) if lpas else None,
		"leave_covered_until": max((a.effective_to for a in lpas), default=None),
		"basis_options": basis_options,
		"default_basis": default_basis,
		"proposed_from": proposed_from,
		"proposed_to": proposed_to,
		"joining_to": joining_to,
		"default_leave_period": default_period,
	}


@frappe.whitelist()
def setup_contract_and_leave(
	employee: str, contract: dict | str | None = None, leave: dict | str | None = None
) -> dict:
	contract = frappe.parse_json(contract) if contract else None
	leave = frappe.parse_json(leave) if leave else None
	if not contract and not leave:
		frappe.throw(_("Nothing to create: provide a contract and/or a leave assignment"))

	if leave:
		basis = leave.get("basis")
		if basis not in BASES:
			frappe.throw(_("Unknown leave basis {0}").format(frappe.bold(escape_html(basis))))
		if not leave.get("leave_policy"):
			frappe.throw(_("Leave Policy is required"))
		if basis in EXPLICIT_DATE_BASES and not (leave.get("effective_from") and leave.get("effective_to")):
			frappe.throw(_("Effective From and Effective To are required for {0}").format(_(basis)))
		if (
			basis in EXPLICIT_DATE_BASES
			and getdate(leave["effective_from"]) > getdate(leave["effective_to"])
		):
			frappe.throw(_("Effective From cannot be after Effective To"))
		if basis == "Leave Period" and not leave.get("leave_period"):
			frappe.throw(_("Leave Period is required"))

	frappe.db.savepoint("uhr_setup")
	try:
		contract_name = lpa_name = None
		if contract:
			doc = frappe.get_doc(
				{
					"doctype": "Employee Contract",
					"employee": employee,
					"employment_type": contract.get("employment_type"),
					"start_date": contract.get("start_date"),
					"duration_months": contract.get("duration_months"),
					"end_date": contract.get("end_date"),
				}
			)
			doc.insert()
			doc.submit()
			contract_name = doc.name
		if leave:
			basis = leave["basis"]
			lpa = frappe.get_doc(
				{
					"doctype": "Leave Policy Assignment",
					"employee": employee,
					"leave_policy": leave["leave_policy"],
					"assignment_based_on": "" if basis in EXPLICIT_DATE_BASES else basis,
					"leave_period": leave.get("leave_period") if basis == "Leave Period" else None,
					"effective_from": leave.get("effective_from") if basis != "Leave Period" else None,
					"effective_to": leave.get("effective_to") if basis != "Leave Period" else None,
				}
			)
			if basis == "Joining Date":
				lpa.effective_from = None
			lpa.insert()
			lpa.submit()
			lpa_name = lpa.name
		return {"contract": contract_name, "leave_policy_assignment": lpa_name}
	except Exception:
		frappe.db.rollback(save_point="uhr_setup")
		raise
