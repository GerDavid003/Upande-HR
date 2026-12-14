// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

// Age and beneficiary total: live feedback only. The server recomputes age and re-checks
// the beneficiary total on validate (upande_hr/upande_hr/employee_details.py), so nothing
// here is authoritative.
//
// Contract & leave: the pop-up on first save and the "Set up Contract & Leave" button.
// The dialog is upande_hr.contract_leave_setup, from public/js/contract_leave_setup.js.

frappe.ui.form.on("Employee", {
	refresh(frm) {
		upande_hr_employee.show_beneficiary_total(frm);
		upande_hr_employee.add_contract_setup_button(frm);
	},

	before_save(frm) {
		frm.__uhr_was_new = frm.is_new();
	},

	// First save of a new Employee: ask for the contract dates and the Leave Policy. The
	// dialog itself lives in contract_leave_setup.js, loaded on this form too.
	after_save(frm) {
		if (!frm.__uhr_was_new) return;
		frm.__uhr_was_new = false;
		if (frm.doc.status !== "Active") return;
		if (!upande_hr.contract_leave_setup.can_use("setup")) return;

		const open_setup = () =>
			upande_hr.contract_leave_setup.open(frm.doc.name, {
				event: "setup",
				on_done: () => frm.reload_doc(),
			});
		// Other apps (e.g. upande_ta's biometric prompt) open their own dialog on first
		// save, asynchronously; give it a moment to appear, then wait for it to close so
		// the two do not stack.
		setTimeout(() => upande_hr_employee.wait_for_dialog_then(open_setup), 1000);
	},

	date_of_birth(frm) {
		frm.set_value("custom_age", upande_hr_employee.age(frm.doc.date_of_birth));
	},
});

frappe.ui.form.on("Employee Beneficiary", {
	allocation_percentage(frm) {
		upande_hr_employee.show_beneficiary_total(frm);
	},
	custom_beneficiaries_add(frm) {
		upande_hr_employee.show_beneficiary_total(frm);
	},
	custom_beneficiaries_remove(frm) {
		upande_hr_employee.show_beneficiary_total(frm);
	},
});

const upande_hr_employee = {
	// Shown while the employee has no contract or no current Leave Policy Assignment.
	add_contract_setup_button(frm) {
		if (frm.is_new() || frm.doc.status !== "Active") return;
		if (!upande_hr.contract_leave_setup.can_use("setup")) return;
		frappe.call({
			method: "upande_hr.contracts.leave_setup.get_setup_context",
			args: { employee: frm.doc.name, event: "setup" },
			callback(r) {
				const ctx = r.message;
				if (!ctx || !(ctx.needs_contract || ctx.needs_leave)) return;
				frm.add_custom_button(__("Set up Contract & Leave"), () =>
					upande_hr.contract_leave_setup.open(frm.doc.name, {
						event: "setup",
						on_done: () => frm.reload_doc(),
					})
				);
			},
		});
	},

	// Run fn once no other dialog is visible; give up waiting after 2 minutes.
	wait_for_dialog_then(fn) {
		const started = Date.now();
		const busy = () => window.cur_dialog && cur_dialog.display && cur_dialog.$wrapper.is(":visible");
		const tick = () => {
			if (busy() && Date.now() - started < 120000) setTimeout(tick, 500);
			else fn();
		};
		tick();
	},

	// Whole years, matching employee_details.calculate_age.
	age(date_of_birth) {
		if (!date_of_birth) return 0;

		const dob = frappe.datetime.str_to_obj(date_of_birth);
		const today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
		if (today < dob) return 0;

		const years = today.getFullYear() - dob.getFullYear();
		const before_birthday =
			today.getMonth() < dob.getMonth() ||
			(today.getMonth() === dob.getMonth() && today.getDate() < dob.getDate());
		return before_birthday ? years - 1 : years;
	},

	show_beneficiary_total(frm) {
		if (!frm.fields_dict.custom_beneficiaries) return;

		const rows = frm.doc.custom_beneficiaries || [];
		let description = "";

		if (rows.length) {
			const total = rows.reduce((sum, row) => sum + flt(row.allocation_percentage), 0);
			const ok = Math.abs(total - 100) <= 0.01;
			const color = ok ? "green" : "red";
			const label = ok
				? __("Total allocation: {0}%", [flt(total, 2)])
				: __("Total allocation: {0}% (must be 100%)", [flt(total, 2)]);
			description = `<span class="indicator ${color}">${label}</span>`;
		}

		frm.set_df_property("custom_beneficiaries", "description", description);
	},
};
