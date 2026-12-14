(function () {
	"use strict";
	if (!window.HRDash) return;
	var H = window.HRDash;
	var PAGE_LENGTH = 50;
	var DEFAULT_LEAVE_TYPE = "Annual Leave";
	var DEFAULT_SUBTITLE = "Leave balances per employee and leave type for the selected period";
	var DATE_FORMAT_ERROR = "Enter dates as dd-mm-yyyy";
	var RANGE_ERROR = "From date cannot be after To date.";
	var OPTIONS_ERROR = "Could not load filter options. Please refresh and try again.";
	var API = "/api/method/upande_hr.api.hr_dashboard_leave_balances.";

	var els = {};
	var state = {
		start: 0, total: 0, requestId: 0, optionsRequestId: 0, drillRequestId: 0,
		defaultFrom: "", defaultTo: "", optionsFailed: false, lastFocus: null,
	};

	function $(id) { return document.getElementById(id); }

	function setSubtitle(text, isError) {
		els.subtitle.textContent = text;
		els.subtitle.classList.toggle("is-error", !!isError);
	}

	function num(v) {
		var n = Number(v);
		if (!isFinite(n)) return "0";
		return String(Math.round(n * 100) / 100);
	}

	function filterParams() {
		return {
			from_date: isoValue(els.from),
			to_date: isoValue(els.to),
			company: els.company.value,
			unit: els.unit.value,
			branch: els.branch.value,
			department: els.department.value,
			leave_type: els.leaveType.value, // "" means all leave types
			search: els.search.value.trim(),
			negative_only: els.negative.checked ? 1 : 0,
		};
	}

	// Own query builder: H.apiCall drops empty values, but leave_type "" must reach the API
	// (omitting it would fall back to the Annual Leave default).
	function query(params) {
		return Object.keys(params)
			.filter(function (k) { return k === "leave_type" || (params[k] !== undefined && params[k] !== null && params[k] !== ""); })
			.map(function (k) { return encodeURIComponent(k) + "=" + encodeURIComponent(params[k]); })
			.join("&");
	}

	function fetchBalances(params) {
		return fetch(API + "get_leave_balances?" + query(params), { headers: { "X-Frappe-CSRF-Token": window.csrf_token || "" } })
			.then(function (res) {
				if (!res.ok) throw new Error("Request failed: " + res.status);
				return res.json();
			})
			.then(function (body) { return body.message; });
	}

	// ISO value of a dd-mm-yyyy text input ("" when empty or invalid).
	function isoValue(input) {
		return H.parseDate(input.value) || "";
	}

	function showDate(input, iso) {
		input.value = iso ? H.formatDate(iso) : "";
	}

	function datesValid() {
		var fromText = els.from.value.trim(), toText = els.to.value.trim();
		var from = isoValue(els.from), to = isoValue(els.to);
		if ((fromText && !from) || (toText && !to)) {
			els.dateError.textContent = DATE_FORMAT_ERROR;
			els.dateError.hidden = false;
			return false;
		}
		var bad = !!(from && to && from > to);
		els.dateError.textContent = RANGE_ERROR;
		els.dateError.hidden = !bad;
		return !bad;
	}

	// Normalise a valid typed date (e.g. 7/1/2026 -> 07-01-2026), then reload.
	function onDateChange(e) {
		var iso = H.parseDate(e.target.value);
		if (iso) showDate(e.target, iso);
		reload();
	}

	function rowHtml(r) {
		var neg = r.is_negative || Number(r.closing_balance) < 0;
		var id = H.esc(r.employee);
		function emp(label) {
			return '<a class="rowlink" href="#" data-employee="' + id + '" data-name="' + H.esc(r.employee_name) + '">' + H.dash(label) + "</a>";
		}
		var closing = num(r.closing_balance) + (neg ? '<span class="pill pill--negative">Negative</span>' : "");
		return "<tr><td>" + emp(r.employee) + "</td><td>" + emp(r.employee_name) + "</td><td>" + H.dash(r.company) +
			"</td><td>" + H.dash(r.custom_farm) + "</td><td>" + H.dash(r.department) + "</td><td>" + H.dash(r.leave_type) +
			'</td><td class="num">' + num(r.opening_balance) + '</td><td class="num">' + num(r.leaves_allocated) +
			'</td><td class="num">' + num(r.leaves_taken) + '</td><td class="num">' + num(r.leaves_expired) +
			'</td><td class="num' + (neg ? " is-negative" : "") + '">' + closing + "</td></tr>";
	}

	function render(data) {
		var rows = data.rows || [];
		state.total = data.total || 0;
		els.body.innerHTML = rows.map(rowHtml).join("");
		els.empty.hidden = rows.length > 0;
		var first = rows.length ? state.start + 1 : 0;
		var last = state.start + rows.length;
		els.pageLabel.textContent = rows.length ? first + "–" + last + " of " + state.total : "0 of 0";
		els.prev.disabled = state.start <= 0;
		els.next.disabled = last >= state.total;
	}

	function load(start) {
		if (!datesValid()) return;
		var id = ++state.requestId;
		var p = filterParams();
		p.start = start;
		p.page_length = PAGE_LENGTH;
		fetchBalances(p)
			.then(function (data) {
				if (id !== state.requestId) return; // stale response
				state.start = start;
				if (!state.optionsFailed) setSubtitle(DEFAULT_SUBTITLE, false);
				render(data || {});
			})
			.catch(function () {
				if (id !== state.requestId) return;
				setSubtitle("Could not load leave balances. Please refresh and try again.", true);
			});
	}

	function reload() { load(0); }

	function applyScopedOptions(o) {
		H.populateSelect(els.unit, o.units, "All Farms");
		H.populateSelect(els.branch, o.branches, "All Branches");
		H.populateSelect(els.department, o.departments, "All Departments");
	}

	// Repopulate Farm/Department for the selected company. Resolves true when applied.
	function refreshScopedOptions() {
		var id = ++state.optionsRequestId;
		var company = els.company.value;
		return H.apiCall("hr_dashboard_leave_balances.get_leave_balance_options", company ? { company: company } : {})
			.then(function (o) {
				if (id !== state.optionsRequestId) return false;
				applyScopedOptions(o || {});
				return true;
			})
			.catch(function () {
				if (id === state.optionsRequestId) {
					state.optionsFailed = true;
					setSubtitle(OPTIONS_ERROR, true);
				}
				return false;
			});
	}

	function onCompanyChange() {
		var id = state.optionsRequestId + 1;
		refreshScopedOptions().then(function () {
			if (id === state.optionsRequestId) reload();
		});
	}

	function setLeaveTypes(types) {
		var current = els.leaveType.value;
		els.leaveType.innerHTML = "";
		function add(value, label) {
			var el = document.createElement("option");
			el.value = value;
			el.textContent = label;
			els.leaveType.appendChild(el);
		}
		add("", "All leave types");
		(types || []).forEach(function (t) { add(t, t); });
		return current;
	}

	function selectLeaveType(value) {
		els.leaveType.value = value;
		if (els.leaveType.value !== value) els.leaveType.value = "";
	}

	function clearFilters() {
		els.search.value = "";
		els.company.value = "";
		els.unit.value = "";
		els.branch.value = "";
		els.department.value = "";
		selectLeaveType(DEFAULT_LEAVE_TYPE);
		showDate(els.from, state.defaultFrom);
		showDate(els.to, state.defaultTo);
		els.negative.checked = false;
		refreshScopedOptions().then(function (ok) {
			if (!ok) {
				els.unit.value = "";
				els.branch.value = "";
				els.department.value = "";
			}
			reload();
		});
	}

	function exportExcel() {
		if (!datesValid()) return;
		window.location.href = API + "export_leave_balances?" + query(filterParams());
	}

	// Drill-down
	function openDrill(employee, name) {
		if (!datesValid()) return;
		var id = ++state.drillRequestId;
		state.lastFocus = document.activeElement;
		els.drawerTitle.textContent = name || employee;
		els.drawerLink.href = "/app/employee/" + encodeURIComponent(employee);
		els.drawerPeriod.textContent = H.formatDate(isoValue(els.from)) + " to " + H.formatDate(isoValue(els.to));
		els.drawerBody.innerHTML = "";
		els.drawerEmpty.hidden = true;
		els.backdrop.hidden = false;
		els.drawerClose.focus();
		H.apiCall("hr_dashboard_leave_balances.get_leave_applications", {
			employee: employee, from_date: isoValue(els.from), to_date: isoValue(els.to),
		}).then(function (data) {
			if (id !== state.drillRequestId) return;
			var apps = (data && data.applications) || [];
			els.drawerBody.innerHTML = apps.map(function (a) {
				return '<tr><td><a class="rowlink" href="/app/leave-application/' + encodeURIComponent(a.name) +
					'" target="_blank" rel="noopener">' + H.esc(a.name) + "</a></td><td>" + H.dash(a.leave_type) +
					"</td><td>" + H.formatDate(a.from_date) + "</td><td>" + H.formatDate(a.to_date) +
					'</td><td class="num">' + num(a.total_leave_days) + '</td><td class="num">' + num(a.days_in_range) + "</td></tr>";
			}).join("");
			els.drawerEmpty.hidden = apps.length > 0;
		}).catch(function () {
			if (id !== state.drillRequestId) return;
			els.drawerEmpty.textContent = "Could not load leave applications. Please try again.";
			els.drawerEmpty.hidden = false;
		});
	}

	function closeDrill() {
		if (els.backdrop.hidden) return;
		state.drillRequestId++;
		els.backdrop.hidden = true;
		els.drawerEmpty.textContent = "No approved leave applications in this period.";
		if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
	}

	function init() {
		els = {
			subtitle: $("lb-subtitle"), search: $("lb-search"), company: $("lb-company"),
			unit: $("lb-unit"), branch: $("lb-branch"), department: $("lb-department"), leaveType: $("lb-leave-type"),
			from: $("lb-from"), to: $("lb-to"), negative: $("lb-negative"), dateError: $("lb-date-error"),
			clear: $("lb-clear"), exportBtn: $("lb-export"), body: $("lb-body"), empty: $("lb-empty"),
			prev: $("lb-prev"), next: $("lb-next"), pageLabel: $("lb-page-label"),
			backdrop: $("lb-hrd-drawer-backdrop"), drawerTitle: $("lb-hrd-drawer-title"), drawerLink: $("lb-hrd-drawer-link"),
			drawerPeriod: $("lb-hrd-drawer-period"), drawerBody: $("lb-hrd-drawer-body"), drawerEmpty: $("lb-hrd-drawer-empty"),
			drawerClose: $("lb-hrd-drawer-close"),
		};

		["unit", "branch", "department", "leaveType", "negative"].forEach(function (k) {
			els[k].addEventListener("change", reload);
		});
		["from", "to"].forEach(function (k) {
			H.attachDatePicker(els[k]);
			els[k].addEventListener("change", onDateChange);
			els[k].addEventListener("keydown", function (e) {
				if (e.key === "Enter") { e.preventDefault(); onDateChange({ target: els[k] }); }
			});
		});
		els.company.addEventListener("change", onCompanyChange);
		els.search.addEventListener("input", H.debounce(reload, 300));
		els.clear.addEventListener("click", clearFilters);
		els.exportBtn.addEventListener("click", exportExcel);
		els.prev.addEventListener("click", function () { load(Math.max(0, state.start - PAGE_LENGTH)); });
		els.next.addEventListener("click", function () { load(state.start + PAGE_LENGTH); });

		els.body.addEventListener("click", function (e) {
			var a = e.target.closest ? e.target.closest("a[data-employee]") : null;
			if (!a) return;
			e.preventDefault();
			openDrill(a.getAttribute("data-employee"), a.getAttribute("data-name"));
		});
		els.drawerClose.addEventListener("click", closeDrill);
		els.backdrop.addEventListener("click", function (e) {
			if (e.target === els.backdrop) closeDrill();
		});
		document.addEventListener("keydown", function (e) {
			var section = document.querySelector('.dash-section[data-section="leave-balances"]');
			if (e.key === "Escape" && !els.backdrop.hidden && section && !section.hidden) closeDrill();
		});
		window.addEventListener("hashchange", closeDrill);

		H.apiCall("hr_dashboard_leave_balances.get_leave_balance_options")
			.then(function (o) {
				o = o || {};
				H.populateSelect(els.company, o.companies, "All Companies");
				applyScopedOptions(o);
				setLeaveTypes(o.leave_types);
				selectLeaveType(DEFAULT_LEAVE_TYPE);
				state.defaultFrom = o.default_from_date || "";
				state.defaultTo = o.default_to_date || "";
				showDate(els.from, state.defaultFrom);
				showDate(els.to, state.defaultTo);
			})
			.catch(function () {
				state.optionsFailed = true;
				setSubtitle(OPTIONS_ERROR, true);
				setLeaveTypes([DEFAULT_LEAVE_TYPE]);
				selectLeaveType(DEFAULT_LEAVE_TYPE);
			})
			.then(reload);
	}

	H.registerSection("leave-balances", { init: init });
})();
