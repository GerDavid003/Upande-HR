import frappe

from upande_hr.upande_hr.doctype.extra_shift_compensation.extra_shift_compensation import (
	MOD_OFF_LEAVE_TYPE,
)

# Copied from Compensatory Off Day as configured on TSH.
SETTINGS = {
	"is_compensatory": 1,
	"is_lwp": 0,
	"include_holiday": 0,
	"allow_negative": 0,
	"allow_encashment": 0,
	"is_carry_forward": 0,
}


def execute():
	"""Leave Type credited by an approved MOD Off row on Extra Shift Compensation."""
	if frappe.db.exists("Leave Type", MOD_OFF_LEAVE_TYPE):
		return

	frappe.get_doc(
		{"doctype": "Leave Type", "leave_type_name": MOD_OFF_LEAVE_TYPE, **SETTINGS}
	).insert(ignore_permissions=True)
