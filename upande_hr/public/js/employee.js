frappe.ui.form.on("Employee", {
	before_save(frm) {
		frm.__uhr_was_new = frm.is_new();
	},

	after_save(frm) {
		if (frm.__uhr_was_new && frm.doc.status === "Active") {
			frm.__uhr_was_new = false;
			upande_hr.contract_leave_setup.open(frm.doc.name, {
				event: "setup",
				on_done: () => frm.reload_doc(),
			});
		}
	},

	refresh(frm) {
		if (frm.is_new() || frm.doc.status !== "Active") return;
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
});
