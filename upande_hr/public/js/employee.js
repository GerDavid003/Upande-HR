// Probation tab: live preview of the end date. The server recalculates it on save
// (upande_hr/employee/probation.py, calculate_end_date); keep the rule identical.
// Inclusive: 3 months from 1 Jan ends 31 Mar. moment's add(n, "months") clamps like the
// server's add_months, so 1 month from 31 Jan ends 27 Feb (28 Feb - 1 day).
// Over 12 months is refused on save, so no end date is shown for it.

function upande_hr_set_probation_end_date(frm) {
	const start = frm.doc.custom_probation_start_date || frm.doc.date_of_joining;
	const months = cint(frm.doc.custom_probation_period_months);
	const end =
		start && months > 0 && months <= 12
			? moment(start).add(months, "months").subtract(1, "days").format("YYYY-MM-DD")
			: null;

	if ((frm.doc.custom_probation_end_date || null) !== end) {
		frm.set_value("custom_probation_end_date", end);
	}
}

frappe.ui.form.on("Employee", {
	custom_probation_start_date: upande_hr_set_probation_end_date,
	custom_probation_period_months: upande_hr_set_probation_end_date,
	date_of_joining: upande_hr_set_probation_end_date,
});
