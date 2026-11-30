frappe.provide("upande_hr.contract_leave_setup");

(function () {
	const API = "upande_hr.contracts.leave_setup.";
	const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

	function compute_end(start, months) {
		if (!start || !(months > 0)) return null;
		return frappe.datetime.add_days(frappe.datetime.add_months(start, months), -1);
	}

	// Whether the user can create anything this dialog offers for the event.
	function can_use(event) {
		const lpa = frappe.model.can_create("Leave Policy Assignment");
		return event === "setup" ? lpa || frappe.model.can_create("Employee Contract") : lpa;
	}
	upande_hr.contract_leave_setup.can_use = can_use;

	// Open the dialog. `employee` may be a name or a form object.
	upande_hr.contract_leave_setup.open = function (employee, opts) {
		opts = opts || {};
		const event = opts.event || "setup";
		if (employee && employee.doc) employee = employee.doc.name;
		if (!can_use(event)) return;

		frappe.call({
			method: API + "get_setup_context",
			args: { employee, event, contract: opts.contract },
			freeze: true,
			callback(r) {
				const ctx = r.message;
				if (!ctx) return;
				if (event !== "setup" && !ctx.needs_leave) {
					if (ctx.leave_covered_until) {
						frappe.show_alert({
							message: __("Leave already covered until {0}", [
								frappe.datetime.str_to_user(ctx.leave_covered_until),
							]),
							indicator: "green",
						});
					}
					return;
				}
				show_dialog(employee, event, ctx, opts);
			},
		});
	};

	function show_dialog(employee, event, ctx, opts) {
		const is_setup = event === "setup";
		const can_contract = is_setup && frappe.model.can_create("Employee Contract");
		const can_leave = frappe.model.can_create("Leave Policy Assignment");
		const explicit = "eval:doc.assign_leave && ['Contract Dates','Confirmation Date'].includes(doc.basis)";
		const title = {
			setup: __("Set up Contract & Leave"),
			renewal: __("Assign Leave for Renewed Contract"),
			confirmation: __("Assign Leave on Confirmation"),
		}[event];

		const d = new frappe.ui.Dialog({
			title,
			fields: [
				{ fieldtype: "Section Break", label: __("Contract"), hidden: can_contract ? 0 : 1 },
				{
					fieldname: "create_contract",
					fieldtype: "Check",
					label: __("Create Contract"),
					default: can_contract && ctx.needs_contract ? 1 : 0,
					hidden: can_contract ? 0 : 1,
					onchange: () => refresh_dates(),
				},
				{
					fieldname: "employment_type",
					fieldtype: "Link",
					options: "Employment Type",
					label: __("Employment Type"),
					depends_on: "create_contract",
					mandatory_depends_on: "create_contract",
				},
				{
					fieldname: "start_date",
					fieldtype: "Date",
					label: __("Start Date"),
					default: ctx.date_of_joining,
					depends_on: "create_contract",
					mandatory_depends_on: "create_contract",
					onchange: () => {
						recompute_end();
						refresh_dates();
					},
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "duration_months",
					fieldtype: "Int",
					label: __("Duration (Months)"),
					depends_on: "create_contract",
					mandatory_depends_on: "create_contract",
					onchange: () => {
						recompute_end();
						refresh_dates();
					},
				},
				{
					fieldname: "end_date",
					fieldtype: "Date",
					label: __("End Date"),
					depends_on: "create_contract",
					mandatory_depends_on: "create_contract",
					onchange: () => refresh_dates(),
				},
				{ fieldtype: "Section Break", label: __("Leave"), hidden: can_leave ? 0 : 1 },
				{
					fieldname: "assign_leave",
					fieldtype: "Check",
					label: __("Assign Leave"),
					default: can_leave && (ctx.needs_leave || !is_setup) ? 1 : 0,
					hidden: can_leave && is_setup ? 0 : 1,
				},
				{
					fieldname: "leave_policy",
					fieldtype: "Link",
					options: "Leave Policy",
					label: __("Leave Policy"),
					depends_on: "assign_leave",
					mandatory_depends_on: "assign_leave",
					get_query: () => ({ filters: { docstatus: 1 } }),
				},
				{
					fieldname: "basis",
					fieldtype: "Select",
					label: __("Assignment Based On"),
					options: ctx.basis_options,
					default: ctx.default_basis,
					depends_on: "assign_leave",
					onchange: () => refresh_dates(),
				},
				{
					fieldname: "leave_period",
					fieldtype: "Link",
					options: "Leave Period",
					label: __("Leave Period"),
					default: ctx.default_leave_period,
					depends_on: "eval:doc.assign_leave && doc.basis == 'Leave Period'",
					get_query: () => ({ filters: { company: ctx.company, is_active: 1 } }),
					onchange: () => refresh_dates(),
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "effective_from",
					fieldtype: "Date",
					label: __("Effective From"),
					depends_on: "assign_leave",
					mandatory_depends_on: explicit,
				},
				{
					fieldname: "effective_to",
					fieldtype: "Date",
					label: __("Effective To"),
					depends_on: "assign_leave",
					mandatory_depends_on: explicit,
				},
				{ fieldname: "note", fieldtype: "HTML" },
			],
			primary_action_label: __("Create"),
			primary_action(values) {
				submit(values);
			},
			secondary_action_label: __("Skip"),
			secondary_action() {
				d.hide();
			},
		});

		function recompute_end() {
			const end = compute_end(d.get_value("start_date"), cint(d.get_value("duration_months")));
			if (end) d.set_value("end_date", end);
		}

		function set_note(parts) {
			d.get_field("note").$wrapper.html(parts.filter(Boolean).join(""));
		}

		function refresh_dates() {
			const basis = d.get_value("basis");
			const creating = is_setup && d.get_value("create_contract");
			const ro = (name, val) => d.set_df_property(name, "read_only", val ? 1 : 0);
			const notes = [];

			if (ctx.current_lpa && ["Contract Dates", "Confirmation Date"].includes(basis)) {
				notes.push(
					`<p class="text-muted">${__(
						"Current assignment {0} ({1}) runs to {2}; the new one starts after it.",
						[
							esc(ctx.current_lpa.name),
							esc(ctx.current_lpa.leave_policy),
							esc(frappe.datetime.str_to_user(ctx.current_lpa.effective_to)),
						]
					)}</p>`
				);
			}

			let from, to;
			let readonly = false;
			if (basis === "Contract Dates") {
				from = creating ? d.get_value("start_date") : ctx.proposed_from;
				to = creating ? d.get_value("end_date") : ctx.proposed_to;
				if (creating && from && ctx.leave_covered_until && ctx.leave_covered_until >= from) {
					from = frappe.datetime.add_days(ctx.leave_covered_until, 1);
				}
			} else if (basis === "Confirmation Date") {
				from = ctx.proposed_from;
				to = ctx.proposed_to;
			} else if (basis === "Joining Date") {
				from = ctx.date_of_joining;
				to = ctx.joining_to;
				readonly = true; // From is fixed by HRMS; To stays editable
			} else if (basis === "Leave Period") {
				readonly = true;
				const lp = d.get_value("leave_period");
				if (lp) {
					frappe.db.get_value("Leave Period", lp, ["from_date", "to_date"]).then((res) => {
						// ignore stale responses
						if (d.get_value("leave_period") !== lp || d.get_value("basis") !== "Leave Period") return;
						const m = res.message || {};
						d.set_value("effective_from", m.from_date || null);
						d.set_value("effective_to", m.to_date || null);
						const clash = (ctx.lpas || []).find(
							(a) => a.effective_from <= m.to_date && a.effective_to >= m.from_date
						);
						set_note(
							notes.concat(
								clash
									? [
											`<p class="text-danger">${__(
												"This period overlaps {0} ({1} to {2}). Pick another basis or period.",
												[
													esc(clash.name),
													esc(frappe.datetime.str_to_user(clash.effective_from)),
													esc(frappe.datetime.str_to_user(clash.effective_to)),
												]
											)}</p>`,
									  ]
									: []
							)
						);
					});
				} else {
					d.set_value("effective_from", null);
					d.set_value("effective_to", null);
				}
				ro("effective_from", true);
				ro("effective_to", true);
				set_note(notes);
				return;
			}

			ro("effective_from", readonly);
			ro("effective_to", false);
			d.set_value("effective_from", from || null);
			d.set_value("effective_to", to || null);
			if (from && to && from > to) {
				notes.push(
					`<p class="text-muted">${__(
						"Nothing to assign: leave is already covered up to the end of this period."
					)}</p>`
				);
			}
			set_note(notes);
		}

		function submit(values) {
			const explicit_basis = ["Contract Dates", "Confirmation Date"].includes(values.basis);
			if (
				(values.assign_leave || !is_setup) &&
				explicit_basis &&
				values.effective_from &&
				values.effective_to &&
				values.effective_from > values.effective_to
			) {
				frappe.msgprint(__("Effective From cannot be after Effective To"));
				return;
			}
			const contract = is_setup && values.create_contract
				? {
						employment_type: values.employment_type,
						start_date: values.start_date,
						duration_months: values.duration_months,
						end_date: values.end_date,
				  }
				: null;
			const leave = values.assign_leave || !is_setup
				? {
						leave_policy: values.leave_policy,
						basis: values.basis,
						leave_period: values.basis === "Leave Period" ? values.leave_period : null,
						effective_from: values.effective_from,
						effective_to: values.effective_to,
				  }
				: null;
			if (!contract && !leave) {
				frappe.msgprint(__("Nothing to create"));
				return;
			}
			frappe.call({
				method: API + "setup_contract_and_leave",
				args: { employee, contract, leave },
				freeze: true,
				callback(r) {
					const m = r.message || {};
					const made = [];
					if (m.contract) made.push(__("Contract {0}", [esc(m.contract)]));
					if (m.leave_policy_assignment) {
						made.push(__("Leave Policy Assignment {0}", [esc(m.leave_policy_assignment)]));
					}
					frappe.show_alert({
						message: __("Created: {0}", [made.join(", ")]),
						indicator: "green",
					});
					d.hide();
					if (opts.on_done) opts.on_done(m);
				},
			});
		}

		d.show();
		recompute_end();
		refresh_dates();
	}
})();

// The Employee Contract form loads this file too; nothing to register there.
