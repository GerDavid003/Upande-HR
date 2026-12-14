// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

// Disciplinary Case is a site doctype: upande_hr only adds a Create button for a Show Cause
// Letter, pre-filled with the case and its employee.
frappe.ui.form.on("Disciplinary Case", {
	refresh(frm) {
		if (frm.is_new() || !frappe.model.can_create("Show Cause Letter")) {
			return;
		}
		frm.add_custom_button(
			__("Show Cause Letter"),
			() =>
				frappe.new_doc("Show Cause Letter", {
					employee: frm.doc.employee,
					disciplinary_case: frm.doc.name,
				}),
			__("Create")
		);
	},
});
