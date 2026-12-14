(function () {
	"use strict";
	if (!window.HRDash) return;
	var H = window.HRDash;
	var PAGE_LENGTH = 50;
	var DEFAULT_SUBTITLE = "Full employee roster across your companies";

	var DEFAULT_SORT = { by: "full_name", order: "asc" };
	var els = {};
	var NOT_ASSIGNED_LABEL = "Not assigned";
	var state = {
		start: 0, total: 0, holidayLists: [], requestId: 0,
		holidayApplied: "", sortBy: DEFAULT_SORT.by, sortOrder: DEFAULT_SORT.order, optionsRequestId: 0, notAssigned: H.NOT_ASSIGNED, optionsFailed: false,
	};

	function $(id) { return document.getElementById(id); }

	function pct(part, total) {
		return total ? Math.round((part / total) * 100) + "% of total" : "0% of total";
	}

	function setSubtitle(text, isError) {
		els.subtitle.textContent = text;
		els.subtitle.classList.toggle("is-error", !!isError);
	}

	function holidayParam() {
		return state.holidayApplied === NOT_ASSIGNED_LABEL ? state.notAssigned : state.holidayApplied;
	}

	function params(start) {
		return {
			company: els.company.value,
			status: els.status.value,
			designation: els.designation.value,
			department: els.department.value,
			employment_type: els.employmentType.value,
			farm: els.farm.value,
			unit: els.unit.value,
			branch: els.branch.value,
			shift: els.shift.value,
			holiday_list: holidayParam(),
			search: els.search.value.trim(),
			sort_by: state.sortBy,
			sort_order: state.sortOrder,
			start: start,
			page_length: PAGE_LENGTH,
		};
	}

	function exportExcel() {
		var p = params(0);
		delete p.start;
		delete p.page_length;
		var query = Object.keys(p)
			.filter(function (k) { return p[k] !== undefined && p[k] !== null && p[k] !== ""; })
			.map(function (k) { return encodeURIComponent(k) + "=" + encodeURIComponent(p[k]); })
			.join("&");
		window.location.href = "/api/method/upande_hr.api.hr_dashboard_employees.export_employees?" + query;
	}

	function link(name, label) {
		return '<a class="rowlink" href="/app/employee/' + encodeURIComponent(name) +
			'" target="_blank" rel="noopener">' + H.dash(label) + "</a>";
	}

	function serviceLabel(s) {
		if (!s) return "–";
		return s.years + (s.years === 1 ? " yr " : " yrs ") + s.months + (s.months === 1 ? " mo" : " mos");
	}

	function updateSortHeaders() {
		Array.prototype.forEach.call(document.querySelectorAll("table.roster--employees .sortbtn"), function (btn) {
			var active = btn.getAttribute("data-sort") === state.sortBy;
			btn.querySelector(".sortbtn__arrow").textContent = active ? (state.sortOrder === "desc" ? "▼" : "▲") : "↕";
			btn.classList.toggle("is-active", active);
			btn.parentNode.setAttribute("aria-sort", active ? (state.sortOrder === "desc" ? "descending" : "ascending") : "none");
		});
	}

	function onSort(key) {
		if (state.sortBy === key) {
			state.sortOrder = state.sortOrder === "asc" ? "desc" : "asc";
		} else {
			state.sortBy = key;
			state.sortOrder = "asc";
		}
		updateSortHeaders();
		reload();
	}

	function rowHtml(r) {
		var shift = r.shift ? H.esc(r.shift) + (r.shift_is_default ? " (default)" : "") : "–";
		var cells = [
			link(r.name, r.name),
			link(r.name, r.employee_name),
			H.dash(r.company),
			H.dash(r.gender),
			H.formatDate(r.date_of_birth),
			r.age === null || r.age === undefined ? "–" : H.esc(String(r.age)),
			H.formatDate(r.date_of_joining),
			serviceLabel(r.years_of_service),
			r.status ? H.statusPill(r.status) : "–",
			H.dash(r.designation),
			H.dash(r.department),
			H.dash(r.employment_type),
			H.dash(r.custom_category),
			H.dash(r.custom_farm),
			H.dash(r.custom_unit),
			H.dash(r.branch),
			H.dash(r.holiday_list),
			shift,
			H.dash(r.custom_national_id_no),
			H.dash(r.custom_kra_pin),
			H.dash(r.custom_sha_no),
			H.dash(r.custom_nssf_no),
			H.formatDate(r.relieving_date),
			H.dash(r.custom_separation_type),
		];
		return "<tr>" + cells.map(function (c) { return "<td>" + c + "</td>"; }).join("") + "</tr>";
	}

	function render(data) {
		var rows = data.employees || [];
		var cards = data.cards || { total: 0, male: 0, female: 0 };
		state.total = data.total || 0;
		els.total.textContent = cards.total;
		els.male.textContent = cards.male;
		els.female.textContent = cards.female;
		els.malePct.textContent = pct(cards.male, cards.total);
		els.femalePct.textContent = pct(cards.female, cards.total);
		els.body.innerHTML = rows.map(rowHtml).join("");
		els.empty.hidden = rows.length > 0;

		var first = rows.length ? state.start + 1 : 0;
		var last = state.start + rows.length;
		els.pageLabel.textContent = rows.length ? first + "–" + last + " of " + state.total : "0 of 0";
		els.prev.disabled = state.start <= 0;
		els.next.disabled = last >= state.total;
	}

	function load(start) {
		var id = ++state.requestId;
		H.apiCall("hr_dashboard_employees.get_employees", params(start))
			.then(function (data) {
				if (id !== state.requestId) return; // stale response
				state.start = start; // commit the offset only once the page loaded
				if (!state.optionsFailed) setSubtitle(DEFAULT_SUBTITLE, false);
				render(data || {});
			})
			.catch(function () {
				if (id !== state.requestId) return;
				setSubtitle("Could not load employees. Please refresh and try again.", true);
			});
	}

	function reload() {
		load(0);
	}

	function applyHolidayList() {
		var value = els.holiday.value.trim();
		if (value === "" || state.holidayLists.indexOf(value) !== -1) {
			els.holiday.value = value;
			state.holidayApplied = value;
			reload();
		} else {
			els.holiday.value = state.holidayApplied; // unmatched text: revert
		}
	}

	var OPTIONS_ERROR = "Could not load filter options. Please refresh and try again.";
	var SCOPED_SELECTS = ["department", "farm", "unit", "designation", "branch", "shift"];

	function clearFilters() {
		["company", "status", "designation", "department", "employmentType", "farm", "unit", "branch", "shift"].forEach(function (k) {
			els[k].value = "";
		});
		els.holiday.value = "";
		state.holidayApplied = "";
		els.search.value = "";
		state.sortBy = DEFAULT_SORT.by;
		state.sortOrder = DEFAULT_SORT.order;
		updateSortHeaders();
		refreshScopedOptions().then(function (ok) {
			if (!ok) {
				// Lists may still be scoped to the old company: don't filter data to nothing.
				SCOPED_SELECTS.forEach(function (k) { els[k].value = ""; });
				els.holiday.value = "";
				state.holidayApplied = "";
			}
			reload();
		});
	}

	function populateHolidayLists(names) {
		state.holidayLists = (names || []).slice();
		els.holidayOptions.innerHTML = "";
		[NOT_ASSIGNED_LABEL].concat(state.holidayLists).forEach(function (name) {
			var opt = document.createElement("option");
			opt.value = name;
			els.holidayOptions.appendChild(opt);
		});
		state.holidayLists.push(NOT_ASSIGNED_LABEL);
	}

	// Repopulate the company-dependent filters (Department, Farm, Unit/Division, Designation,
	// Branch, Shift, Holiday List). Resolves true when applied, false on failure or when
	// superseded by a newer request.
	function refreshScopedOptions() {
		var id = ++state.optionsRequestId;
		var company = els.company.value;
		return H.apiCall("hr_dashboard_employees.get_employee_filter_options", company ? { company: company } : {})
			.then(function (o) {
				if (id !== state.optionsRequestId) return false; // stale: a newer company change owns the lists
				o = o || {};
				H.populateSelect(els.department, o.departments, "All Departments");
				H.populateSelect(els.farm, o.farms, "All Farms");
				H.populateSelect(els.unit, o.units, "All Units/Divisions");
				H.populateSelect(els.designation, o.designations, "All Designations");
				H.populateSelect(els.branch, o.branches, "All Branches");
				H.populateSelect(els.shift, o.shifts, "All Shifts", state.notAssigned);
				populateHolidayLists(o.holiday_lists);
				if (state.holidayApplied !== "" && state.holidayLists.indexOf(state.holidayApplied) === -1) {
					els.holiday.value = "";
					state.holidayApplied = "";
				}
				return true;
			})
			.catch(function () {
				if (id === state.optionsRequestId) {
					state.optionsFailed = true; // keeps the error subtitle through the following reload
					setSubtitle(OPTIONS_ERROR, true);
				}
				return false; // keep current lists
			});
	}

	function onCompanyChange() {
		var id = state.optionsRequestId + 1;
		refreshScopedOptions().then(function () {
			if (id === state.optionsRequestId) reload(); // a newer change will reload itself
		});
	}

	function loadOptions() {
		return H.apiCall("hr_dashboard_employees.get_employee_filter_options").then(function (o) {
			o = o || {};
			state.notAssigned = o.not_assigned || H.NOT_ASSIGNED;
			H.populateSelect(els.company, o.companies, "All Companies");
			H.populateSelect(els.status, o.statuses, "All Statuses");
			H.populateSelect(els.designation, o.designations, "All Designations");
			H.populateSelect(els.department, o.departments, "All Departments");
			H.populateSelect(els.employmentType, o.employment_types, "All Employment Types");
			H.populateSelect(els.farm, o.farms, "All Farms");
			H.populateSelect(els.unit, o.units, "All Units/Divisions");
			H.populateSelect(els.branch, o.branches, "All Branches");
			H.populateSelect(els.shift, o.shifts, "All Shifts", state.notAssigned);
			populateHolidayLists(o.holiday_lists);
		});
	}

	function init() {
		els = {
			subtitle: $("emp-subtitle"),
			total: $("emp-card-total"), male: $("emp-card-male"), female: $("emp-card-female"),
			malePct: $("emp-card-male-pct"), femalePct: $("emp-card-female-pct"),
			search: $("emp-search"), company: $("emp-company"), status: $("emp-status"),
			designation: $("emp-designation"), department: $("emp-department"),
			employmentType: $("emp-employment-type"), farm: $("emp-farm"), unit: $("emp-unit"), branch: $("emp-branch"),
			shift: $("emp-shift"), holiday: $("emp-holiday-list"), holidayOptions: $("emp-holiday-list-options"),
			clear: $("emp-clear"), exportBtn: $("emp-export"), body: $("emp-body"), empty: $("emp-empty"),
			prev: $("emp-prev"), next: $("emp-next"), pageLabel: $("emp-page-label"),
		};

		["status", "designation", "department", "employmentType", "farm", "unit", "branch", "shift"].forEach(function (k) {
			els[k].addEventListener("change", reload);
		});
		els.company.addEventListener("change", onCompanyChange);
		els.search.addEventListener("input", H.debounce(reload, 300));
		els.holiday.addEventListener("change", applyHolidayList);
		els.clear.addEventListener("click", clearFilters);
		els.exportBtn.addEventListener("click", exportExcel);
		Array.prototype.forEach.call(document.querySelectorAll("table.roster--employees .sortbtn"), function (btn) {
			btn.addEventListener("click", function () { onSort(btn.getAttribute("data-sort")); });
		});
		updateSortHeaders();
		els.prev.addEventListener("click", function () {
			load(Math.max(0, state.start - PAGE_LENGTH));
		});
		els.next.addEventListener("click", function () {
			load(state.start + PAGE_LENGTH);
		});

		loadOptions()
			.then(function () {
				els.status.value = "Active";
				if (els.status.value !== "Active") els.status.value = "";
			})
			.catch(function () {
				state.optionsFailed = true;
				setSubtitle(OPTIONS_ERROR, true);
			})
			.then(reload);
	}

	H.registerSection("employees", { init: init });
})();
