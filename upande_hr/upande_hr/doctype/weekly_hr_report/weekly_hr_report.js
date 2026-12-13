// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("Weekly HR Report", {
	refresh(frm) {
		frm.set_intro(__("CONFIDENTIAL – INTERNAL MANAGEMENT USE"), "red");
		if (frm.doc.docstatus !== 0 || frm.is_new()) {
			return;
		}
		frm.add_custom_button(__("Fetch Figures"), () =>
			run(frm, "fetch_figures", __("Fetching figures…"))
		);
		frm.add_custom_button(__("Copy Open Actions from Previous Week"), () =>
			run(frm, "copy_open_actions", __("Copying actions…"), (r) =>
				frappe.show_alert({
					message: __("{0} action(s) copied", [r.message.copied]),
					indicator: r.message.copied ? "green" : "orange",
				})
			)
		);
		if (!frm.doc.figures_fetched_on) {
			frm.dashboard.set_headline(
				__("Click Fetch Figures to fill in the system figures for this week.")
			);
		}
	},

	week_start(frm) {
		if (frm.doc.week_start) {
			frm.set_value("week_end", frappe.datetime.add_days(frm.doc.week_start, 6));
		}
	},
});

function run(frm, method, message, after) {
	// Save first, so the server works on what is on screen (manual edits included).
	const call = () =>
		frappe.call({
			method: `upande_hr.weekly_hr_report.${method}`,
			args: { name: frm.doc.name },
			freeze: true,
			freeze_message: message,
			callback: (r) => {
				frm.reload_doc();
				if (after) after(r);
			},
		});
	frm.is_dirty() ? frm.save().then(call) : call();
}
