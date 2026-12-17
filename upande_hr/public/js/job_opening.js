// Farm-aware staffing plan lookup. Stock's designation handler runs first and
// looks up company-wide plans; frappe.after_ajax lets ours land after it.

frappe.ui.form.on("Job Opening", {
	setup(frm) {
		frm.set_query("staffing_plan", () => {
			// a farm with no plan of its own is governed by a company-wide plan
			const filters = { company: frm.doc.company };
			if (frm.doc.custom_farm && !frm.__has_farm_plan) {
				filters.custom_is_farm_plan = ["in", [0, 1]];
				filters.custom_farm = ["in", [frm.doc.custom_farm, ""]];
			} else if (frm.doc.custom_farm) {
				filters.custom_is_farm_plan = 1;
				filters.custom_farm = frm.doc.custom_farm;
			} else {
				filters.custom_is_farm_plan = 0;
			}
			return { filters };
		});
	},

	designation(frm) {
		frappe.after_ajax(() => upande_job_opening.lookup_plan(frm));
	},

	custom_farm(frm) {
		upande_job_opening.lookup_plan(frm);
	},
});

window.upande_job_opening = {
	lookup_plan(frm) {
		if (!frm.doc.designation || !frm.doc.company) return;
		const today = frappe.datetime.now_date();
		frappe.call({
			method: "upande_hr.staffing.counts.get_active_plans",
			args: {
				company: frm.doc.company,
				designation: frm.doc.designation,
				farm: frm.doc.custom_farm || null,
				from_date: today,
				to_date: today,
				company_wide_fallback: 1,
			},
			callback(r) {
				const plans = r.message || [];
				frm.__has_farm_plan = plans.some((p) => p.custom_is_farm_plan);
				if (plans.length) {
					frm.set_value("staffing_plan", plans[0].name);
					frm.set_value("planned_vacancies", plans[0].vacancies);
					return;
				}
				frm.set_value("staffing_plan", "");
				frm.set_value("planned_vacancies", 0);
				if (frm.doc.custom_farm) {
					frappe.show_alert({
						indicator: "orange",
						message: __("No Staffing Plan found for this Designation on farm {0}", [frm.doc.custom_farm]),
					});
				} else {
					frappe.call({
						method: "upande_hr.staffing.counts.has_farm_plans",
						args: {
							company: frm.doc.company,
							designation: frm.doc.designation,
							from_date: today,
							to_date: today,
						},
						callback(res) {
							frappe.show_alert({
								indicator: "orange",
								message: res.message
									? __("This designation is planned per farm. Please set a Farm.")
									: __("No Staffing Plans found for this Designation"),
							});
						},
					});
				}
			},
		});
	},
};
