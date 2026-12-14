frappe.listview_settings["Employee Contract"] = {
	add_fields: ["status", "employment_type"],
	get_indicator(doc) {
		const colors = {
			Draft: "red",
			Active: "green",
			Renewed: "blue",
			Confirmed: "purple",
			Expired: "orange",
			Cancelled: "gray",
		};
		return [__(doc.status), colors[doc.status] || "gray", "status,=," + doc.status];
	},

	onload(listview) {
		// Shortcut to the contracts HR renews in bulk every month.
		listview.page.add_inner_button(__("Active Seasonal"), () => {
			listview.filter_area.clear(false).then(() =>
				listview.filter_area.add([
					["Employee Contract", "employment_type", "=", "Seasonal"],
					["Employee Contract", "status", "=", "Active"],
					["Employee Contract", "docstatus", "=", 1],
				])
			);
		});

		if (frappe.model.can_create("Employee Contract")) {
			listview.page.add_actions_menu_item(__("Renew Selected"), () =>
				upande_hr_bulk_renewal.open(listview)
			);
		}

		if (!upande_hr_bulk_renewal.listening) {
			upande_hr_bulk_renewal.listening = true;
			frappe.realtime.on("upande_hr_bulk_renewal_done", (result) => {
				upande_hr_bulk_renewal.show_summary(result);
				if (cur_list && cur_list.doctype === "Employee Contract") cur_list.refresh();
			});
		}
	},
};

const upande_hr_bulk_renewal = {
	listening: false,

	open(listview) {
		const names = listview.get_checked_items(true);
		if (!names.length) {
			frappe.msgprint(__("Select the contracts to renew first."));
			return;
		}

		const d = new frappe.ui.Dialog({
			title: __("Renew {0} Contract(s)", [names.length]),
			fields: [
				{
					fieldname: "duration_months",
					fieldtype: "Int",
					label: __("Duration (Months)"),
					default: 1,
					reqd: 1,
				},
				{
					fieldname: "note",
					fieldtype: "HTML",
					options: `<p class="text-muted">${__(
						"Each new contract starts the day after the current one ends."
					)}</p>`,
				},
				{
					fieldname: "submit",
					fieldtype: "Check",
					label: __("Submit immediately"),
					default: 1,
				},
			],
			primary_action_label: __("Renew"),
			primary_action(values) {
				if (cint(values.duration_months) < 1) {
					frappe.msgprint(__("Duration must be at least 1 month."));
					return;
				}
				d.hide();
				frappe.call({
					method: "upande_hr.contracts.bulk.renew_contracts",
					args: {
						contracts: names,
						duration_months: values.duration_months,
						submit: values.submit ? 1 : 0,
					},
					freeze: true,
					freeze_message: __("Renewing contracts..."),
					callback(r) {
						const m = r.message || {};
						if (m.queued) {
							frappe.msgprint({
								title: __("Renewal queued"),
								message: __(
									"{0} contracts are being renewed in the background. You will be notified when it finishes.",
									[m.count]
								),
								indicator: "blue",
							});
							return;
						}
						listview.clear_checked_items();
						listview.refresh();
						upande_hr_bulk_renewal.show_summary(m);
					},
				});
			},
		});
		d.show();
	},

	show_summary(result) {
		const esc = frappe.utils.escape_html;
		const created = result.created || [];
		const skipped = result.skipped || [];
		const link = (name) =>
			`<a href="/app/employee-contract/${encodeURIComponent(name)}">${esc(name)}</a>`;

		let html = `<p>${__("{0} renewed ({1}), {2} skipped.", [
			created.length,
			result.submitted ? __("submitted") : __("saved as draft"),
			skipped.length,
		])}</p>`;
		if (created.length) {
			html += `<p><b>${__("Renewed")}</b></p><ul>${created
				.map((c) => `<li>${link(c.contract)} &rarr; ${link(c.renewal)}</li>`)
				.join("")}</ul>`;
		}
		if (skipped.length) {
			html += `<p><b>${__("Skipped")}</b></p><ul>${skipped
				.map((s) => `<li>${link(s.contract)}: ${esc(s.reason)}</li>`)
				.join("")}</ul>`;
		}
		html += `<p class="text-muted">${__(
			"Leave Policy Assignments are not created by bulk renewal."
		)}</p>`;

		frappe.msgprint({
			title: __("Bulk Renewal"),
			message: html,
			indicator: skipped.length ? "orange" : "green",
		});
	},
};
