// Run fn once no other dialog is visible; give up waiting after 2 minutes.
function wait_for_dialog_then(fn) {
	const started = Date.now();
	const busy = () => window.cur_dialog && cur_dialog.display && cur_dialog.$wrapper.is(":visible");
	const tick = () => {
		if (busy() && Date.now() - started < 120000) setTimeout(tick, 500);
		else fn();
	};
	tick();
}

frappe.ui.form.on("Employee", {
	before_save(frm) {
		frm.__uhr_was_new = frm.is_new();
	},

	after_save(frm) {
		if (frm.__uhr_was_new && frm.doc.status === "Active") {
			frm.__uhr_was_new = false;
			if (!upande_hr.contract_leave_setup.can_use("setup")) return;
			const open_setup = () =>
				upande_hr.contract_leave_setup.open(frm.doc.name, {
					event: "setup",
					on_done: () => frm.reload_doc(),
				});
			// Other apps (e.g. upande_ta biometric prompt) open their own dialog on first
			// save; wait for it to close so the two do not stack. Their dialog opens
			// asynchronously, so give it a moment to appear first.
			setTimeout(() => wait_for_dialog_then(open_setup), 1000);
		}
	},

	refresh(frm) {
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
});
