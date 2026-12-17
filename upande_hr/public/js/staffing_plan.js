// Farm-scoped staffing plans with a budget guide. The server recomputes
// everything on save; this script only gives live feedback.

frappe.ui.form.on("Staffing Plan", {
	setup(frm) {
		frm.set_query("custom_budget", () => {
			const filters = {
				company: frm.doc.company,
				from_date: frm.doc.from_date,
				to_date: frm.doc.to_date,
			};
			if (frm.doc.custom_is_farm_plan && frm.doc.custom_farm) {
				filters.farm = frm.doc.custom_farm;
			}
			return { query: "upande_hr.staffing.budget.budget_query", filters };
		});
	},

	refresh(frm) {
		frm._saved_budget = frm.doc.custom_budget || null;
		upande_staffing.set_budget_alert(frm);
	},

	custom_is_farm_plan(frm) {
		if (!frm.doc.custom_is_farm_plan && frm.doc.custom_farm) {
			frm.set_value("custom_farm", null); // triggers custom_farm handler
		} else {
			upande_staffing.refetch_all(frm);
		}
	},

	custom_farm(frm) {
		upande_staffing.refetch_all(frm);
	},

	custom_budget(frm) {
		upande_staffing.set_budget_alert(frm);
	},
});

frappe.ui.form.on("Staffing Plan Detail", {
	designation(frm, cdt, cdn) {
		// Company plans keep stock HRMS behaviour untouched.
		if (frm.doc.custom_is_farm_plan) upande_staffing.queue_fetch(frm, locals[cdt][cdn]);
	},

	vacancies(frm, cdt, cdn) {
		// Stock handler recounts company-wide; redo farm-aware afterwards.
		if (frm.doc.custom_is_farm_plan) upande_staffing.queue_fetch(frm, locals[cdt][cdn]);
		else upande_staffing.update_cost(frm, locals[cdt][cdn]);
	},

	number_of_positions(frm, cdt, cdn) {
		upande_staffing.update_cost(frm, locals[cdt][cdn]);
	},

	estimated_cost_per_position(frm, cdt, cdn) {
		upande_staffing.update_cost(frm, locals[cdt][cdn]);
	},

	current_count(frm, cdt, cdn) {
		if (frm.doc.custom_is_farm_plan) upande_staffing.queue_fetch(frm, locals[cdt][cdn]);
		else upande_staffing.update_cost(frm, locals[cdt][cdn]);
	},
});

const upande_staffing = {
	queue_fetch(frm, row) {
		if (!frm.doc.company || !row || !row.designation) return;
		// Land after the stock company-wide call so our values win.
		frappe.after_ajax(() => upande_staffing.fetch(frm, row));
	},

	fetch(frm, row) {
		const farm = frm.doc.custom_is_farm_plan ? frm.doc.custom_farm : null;
		const designation = row.designation;
		return frappe
			.call({
				method: "upande_hr.staffing.counts.get_designation_counts",
				args: { designation: row.designation, company: frm.doc.company, farm: farm },
			})
			.then((r) => {
				// Ignore stale responses.
				const cur = frm.doc.custom_is_farm_plan ? frm.doc.custom_farm : null;
				if (row.designation !== designation || (cur || null) !== (farm || null)) return;
				const m = r.message || {};
				const count = cint(m.employee_count);
				// Set directly (no events) so stock handlers do not recount company-wide.
				row.current_count = count;
				row.current_openings = cint(m.job_openings);
				row.number_of_positions = count + cint(row.vacancies);
				upande_staffing.update_cost(frm, row);
			});
	},

	refetch_all(frm) {
		(frm.doc.staffing_details || []).forEach((row) => upande_staffing.queue_fetch(frm, row));
	},

	update_cost(frm, row) {
		row.custom_headcount_cost =
			flt(row.number_of_positions) * flt(row.estimated_cost_per_position);
		let total = 0;
		(frm.doc.staffing_details || []).forEach((d) => (total += flt(d.custom_headcount_cost)));
		frm.doc.custom_total_headcount_cost = total;
		frm.refresh_field("staffing_details");
		frm.refresh_field("custom_total_headcount_cost");
		upande_staffing.set_budget_alert(frm);
	},

	set_budget_alert(frm) {
		frm.dashboard.clear_headline();
		if (!frm.doc.custom_budget) return;
		if (frm.doc.custom_budget === frm._saved_budget && frm.doc.custom_budget_amount == null) return;
		if ((frm.doc.custom_budget || null) !== (frm._saved_budget || null)) {
			frm.dashboard.set_headline(__("Budget figures update when you save"));
			return;
		}
		const currency = frappe.get_doc(":Company", frm.doc.company)?.default_currency
			|| frappe.boot.sysdefaults.currency;
		const fmt = (v) => format_currency(v, currency);
		const balance =
			flt(frm.doc.custom_budget_amount) -
			flt(frm.doc.custom_budget_committed) -
			flt(frm.doc.custom_total_headcount_cost);
		const msg = __("Budget {0}, committed {1}, this plan {2}, balance {3}", [
			fmt(frm.doc.custom_budget_amount),
			fmt(frm.doc.custom_budget_committed),
			fmt(frm.doc.custom_total_headcount_cost),
			fmt(balance),
		]);
		frm.dashboard.set_headline_alert(msg, balance < 0 ? "red" : "green");
	},
};
