(function () {
	"use strict";
	if (!window.HRDash) return;
	var H = window.HRDash;
	var PAGE_LENGTH = 50;
	var REASON_MAX = 40;
	var DEFAULT_SUBTITLE = "Leave applications and where they sit in the Leave Approval workflow";
	var DATE_FORMAT_ERROR = "Enter dates as dd-mm-yyyy";
	var RANGE_ERROR = "From date cannot be after To date.";
	var OPTIONS_ERROR = "Could not load filter options. Please refresh and try again.";
	var TABLE_ERROR = "Could not load applications. Try again.";
	var EMPTY_TEXT = "No leave applications match the current filters.";
	var LOAD_ERROR = "Could not load leave data. Please refresh and try again.";
	var DEFAULT_SORT = { by: "from_date", order: "desc" };
	// Marginpar's Leave Application Workflow: Draft -> Pending Approval -> Approved, plus
	// Rejected and Cancelled. Labels come from the server (statuses); these are fallbacks.
	var BUCKETS = ["pending_approval", "approved", "draft", "rejected", "cancelled"];
	var BUCKET_LABELS = {
		approved: "Approved", pending_approval: "Pending Approval", draft: "Draft", rejected: "Rejected", cancelled: "Cancelled",
	};
	// Chart panels: key -> element suffix.
	var PANELS = ["farm", "department", "designation", "leave-type", "trend", "funnel", "ageing", "next7", "sick"];
	var NOT_CLICKABLE = ["Other", "(None)"];

	var els = {};
	var state = {
		start: 0, total: 0, requestId: 0, summaryId: 0, optionsRequestId: 0, detailId: 0,
		sortBy: DEFAULT_SORT.by, sortOrder: DEFAULT_SORT.order,
		defaultFrom: "", defaultTo: "", periodFrom: "", optionsFailed: false, summaryFailed: false, tableFailed: false, lastFocus: null,
	};

	function $(id) { return document.getElementById(id); }

	function setSubtitle(text, isError) {
		els.subtitle.textContent = text;
		els.subtitle.classList.toggle("is-error", !!isError);
	}

	function num(v) {
		var n = Number(v);
		if (!isFinite(n)) return "0";
		return n.toLocaleString("en-US", { maximumFractionDigits: 2 });
	}

	// ---- dates -------------------------------------------------------------
	function pad2(n) { return (n < 10 ? "0" : "") + n; }
	function isoOf(d) { return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()); }
	function isoValue(input) { return H.parseDate(input.value) || ""; }
	function showDate(input, iso) { input.value = iso ? H.formatDate(iso) : ""; }

	function rangeText(from, to) {
		return from === to ? H.formatDate(from) : H.formatDate(from) + " to " + H.formatDate(to);
	}

	function chipRange(chip) {
		var now = new Date();
		var today = isoOf(now);
		if (chip === "today") return [today, today];
		if (chip === "week") {
			var back = (now.getDay() + 6) % 7; // Monday = 0
			return [isoOf(new Date(now.getFullYear(), now.getMonth(), now.getDate() - back)), today];
		}
		if (chip === "month") return [isoOf(new Date(now.getFullYear(), now.getMonth(), 1)), today];
		return [state.periodFrom || now.getFullYear() + "-01-01", today];
	}

	function datesValid() {
		var from = isoValue(els.from), to = isoValue(els.to);
		if (!from || !to) {
			els.dateError.textContent = DATE_FORMAT_ERROR;
			els.dateError.hidden = false;
			return false;
		}
		var bad = !!(from && to && from > to);
		els.dateError.textContent = RANGE_ERROR;
		els.dateError.hidden = !bad;
		return !bad;
	}

	function markChips() {
		var from = isoValue(els.from), to = isoValue(els.to);
		Array.prototype.forEach.call(document.querySelectorAll("#lv-filters .lv-chip"), function (b) {
			var r = chipRange(b.getAttribute("data-chip"));
			var on = r[0] === from && r[1] === to;
			b.classList.toggle("is-active", on);
			b.setAttribute("aria-pressed", on ? "true" : "false");
		});
	}

	// Normalise a valid typed date (e.g. 7/1/2026 -> 07-01-2026), then reload.
	function onDateChange(e) {
		var iso = H.parseDate(e.target.value);
		if (iso) showDate(e.target, iso);
		reload();
	}

	function onChip(chip) {
		var r = chipRange(chip);
		showDate(els.from, r[0]);
		showDate(els.to, r[1]);
		reload();
	}

	// ---- filters -----------------------------------------------------------
	function filterParams() {
		return {
			from_date: isoValue(els.from),
			to_date: isoValue(els.to),
			company: els.company.value,
			farm: els.farm.value,
			branch: els.branch.value,
			department: els.department.value,
			designation: els.designation.value,
			leave_type: els.leaveType.value,
			status: els.status.value,
			search: els.search.value.trim(),
		};
	}

	// Set a select to `value` if that option exists. Returns whether it applied.
	function setSelect(select, value) {
		select.value = value;
		if (select.value !== value) { select.value = ""; return false; }
		return true;
	}

	function reload() {
		if (!datesValid()) return;
		markChips();
		markCards();
		loadSummary();
		loadTable(0);
	}

	// ---- summary: cards + charts ------------------------------------------
	function markCards() {
		var active = els.status.value;
		Array.prototype.forEach.call(document.querySelectorAll("#lv-section .lv-kpi[data-bucket]"), function (c) {
			var on = c.getAttribute("data-bucket") === active;
			c.classList.toggle("is-active", on);
			c.setAttribute("aria-pressed", on ? "true" : "false");
		});
	}

	function setLoading(on) {
		PANELS.forEach(function (k) { $("lv-panel-" + k).classList.toggle("is-loading", on); });
	}

	function sub(key, text, note) {
		$("lv-sub-" + key).textContent = text + (note ? " (" + note + ")" : "");
	}

	function renderCards(cards, range) {
		function put(id, v) { $("lv-val-" + id).textContent = num(v); }
		put("on-leave", cards.on_leave);
		put("total", cards.total);
		BUCKETS.forEach(function (b) { put(b.replace(/_/g, "-"), cards[b]); });
		$("lv-card-on-leave-sub").textContent = "on leave " + rangeText(range.from, range.to);
	}

	function clickFilter(select) {
		return function (row) {
			if (NOT_CLICKABLE.indexOf(row.label) !== -1) return;
			if (!setSelect(select, row.label)) return;
			reload();
		};
	}

	function daysFmt(n) { return num(n) + (Number(n) === 1 ? " day" : " days"); }

	function renderCharts(charts, range) {
		var C = H.charts;
		var rng = rangeText(range.from, range.to);
		var approved = "Approved leave days, " + rng;
		var days = { valueFormat: daysFmt, emptyText: "No approved leave in this range" };

		[["farm", "by_farm", "Farm", els.farm], ["department", "by_department", "Department", els.department],
			["designation", "by_designation", "Designation", els.designation], ["leave-type", "by_leave_type", "Leave Type", els.leaveType]]
			.forEach(function (d) {
				sub(d[0], approved);
				C.hbar($("lv-chart-" + d[0]), charts[d[1]], {
					valueFormat: daysFmt, emptyText: days.emptyText, tableCaption: "Leave days by " + d[2],
					onClick: clickFilter(d[3]),
				});
			});

		var t = charts.trend || {};
		sub("trend", "Approved leave days per " + (t.granularity === "month" ? "month" : "day") + ", " + rangeText(t.from, t.to), t.note);
		C.line($("lv-chart-trend"), t.points, { valueFormat: daysFmt, emptyText: days.emptyText, tableCaption: "Leave days trend" });

		var f = charts.funnel || {};
		sub("funnel", "Applications overlapping " + rng + ". Submitted = every application that left Draft.");
		C.funnel($("lv-chart-funnel"), f.steps, {
			valueFormat: function (n) { return num(n) + (Number(n) === 1 ? " application" : " applications"); },
			emptyText: "No applications in this range", tableCaption: "Workflow funnel",
		});
		$("lv-funnel-note").textContent = "Rejected: " + num(f.rejected) + " · Cancelled: " + num(f.cancelled);

		sub("ageing", "Days since last change, all applications pending approval");
		C.column($("lv-chart-ageing"), charts.ageing, {
			valueFormat: function (n) { return num(n) + (Number(n) === 1 ? " application" : " applications"); },
			emptyText: "No open applications", tableCaption: "Pending ageing",
		});

		var n7 = charts.next_7_days || {};
		sub("next7", "People on approved leave each day, today and the next 6 days");
		C.column($("lv-chart-next7"), n7.days, {
			valueFormat: function (n) { return num(n) + (Number(n) === 1 ? " person" : " people"); },
			emptyText: "Nobody on approved leave in the next 7 days", tableCaption: "Next 7 days",
		});
		renderPeople(n7);

		var s = charts.sick_by_weekday || {};
		sub("sick", "Approved sick leave days by weekday, " + rangeText(s.from, s.to), s.note);
		C.column($("lv-chart-sick"), s.points, { valueFormat: daysFmt, emptyText: "No approved sick leave in this range", tableCaption: "Sick leave by weekday" });
	}

	function renderPeople(n7) {
		var byDate = {};
		(n7.people || []).forEach(function (p) { (byDate[p.date] = byDate[p.date] || []).push(p); });
		var html = (n7.days || []).filter(function (d) { return byDate[d.date]; }).map(function (d) {
			return '<div class="lv-people__day"><div class="lv-people__date">' + H.esc(d.label) + "</div><ul>" +
				byDate[d.date].map(function (p) {
					return "<li>" + H.esc(p.employee_name || p.employee) + " · " + H.esc(p.leave_type) + "</li>";
				}).join("") + "</ul></div>";
		}).join("");
		$("lv-next7-people").innerHTML = html;
	}

	function loadSummary() {
		var id = ++state.summaryId;
		state.summaryFailed = false;
		setLoading(true);
		H.apiCall("hr_dashboard_leave.get_leave_summary", filterParams())
			.then(function (data) {
				if (id !== state.summaryId) return;
				setLoading(false);
				if (!state.optionsFailed && !state.tableFailed) setSubtitle(DEFAULT_SUBTITLE, false);
				data = data || {};
				var range = data.range || { from: isoValue(els.from), to: isoValue(els.to) };
				renderCards(data.cards || {}, range);
				renderCharts(data.charts || {}, range);
			})
			.catch(function () {
				if (id !== state.summaryId) return;
				setLoading(false);
				state.summaryFailed = true;
				setSubtitle(LOAD_ERROR, true);
			});
	}

	// ---- table -------------------------------------------------------------
	function updateSortIndicators() {
		Array.prototype.forEach.call(document.querySelectorAll("table.roster--leave .sortbtn"), function (btn) {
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
		updateSortIndicators();
		loadTable(0);
	}

	function pill(r) {
		var label = BUCKET_LABELS[r.bucket] || r.bucket;
		return '<span class="pill lv-pill lv-pill--' + H.esc(r.bucket) + '">' + H.esc(label) + "</span>";
	}

	function rowHtml(r) {
		var reason = r.description || "";
		var short = reason.length > REASON_MAX ? reason.slice(0, REASON_MAX) + "…" : reason;
		var half = Number(r.half_day) ? "Yes" + (r.half_day_date ? " (" + H.formatDate(r.half_day_date) + ")" : "") : "–";
		var inRange = r.days_in_range === null || r.days_in_range === undefined ? "–" : num(r.days_in_range);
		return "<tr><td><a class=\"rowlink\" href=\"#\" data-app=\"" + H.esc(r.name) + "\">" + H.esc(r.name) + "</a></td>" +
			'<td><a class="rowlink" href="/app/employee/' + encodeURIComponent(r.employee) + '" target="_blank" rel="noopener">' + H.esc(r.employee) + "</a></td>" +
			"<td>" + H.dash(r.employee_name) + "</td><td>" + H.dash(r.company) + "</td><td>" + H.dash(r.farm) +
			"</td><td>" + H.dash(r.department) + "</td><td>" + H.dash(r.designation) + "</td><td>" + H.dash(r.leave_type) +
			"</td><td>" + H.formatDate(r.from_date) + "</td><td>" + H.formatDate(r.to_date) +
			'</td><td class="num">' + num(r.total_leave_days) + '</td><td class="num">' + inRange +
			"</td><td>" + H.esc(half) + "</td><td>" + pill(r) + '</td><td class="num">' + num(r.days_in_state) +
			"</td><td>" + H.formatDate(r.posting_date) + "</td><td>" + H.dash(r.leave_approver_name || r.leave_approver) +
			'</td><td title="' + H.esc(reason) + '">' + (short ? H.esc(short) : "–") + "</td></tr>";
	}

	function renderTable(data) {
		var rows = data.rows || [];
		state.total = data.total || 0;
		els.body.innerHTML = rows.map(rowHtml).join("");
		els.empty.textContent = EMPTY_TEXT;
		els.empty.hidden = rows.length > 0;
		var first = rows.length ? state.start + 1 : 0;
		var last = state.start + rows.length;
		els.pageLabel.textContent = rows.length ? first + "–" + last + " of " + state.total : "0 of 0";
		els.prev.disabled = state.start <= 0;
		els.next.disabled = last >= state.total;
	}

	function loadTable(start) {
		if (!datesValid()) return;
		var id = ++state.requestId;
		state.tableFailed = false;
		var p = filterParams();
		p.start = start;
		p.page_length = PAGE_LENGTH;
		p.sort_by = state.sortBy;
		p.sort_order = state.sortOrder;
		H.apiCall("hr_dashboard_leave.get_leave_applications", p)
			.then(function (data) {
				if (id !== state.requestId) return; // stale response
				state.start = start;
				renderTable(data || {});
				if (!state.optionsFailed && !state.summaryFailed) setSubtitle(DEFAULT_SUBTITLE, false);
			})
			.catch(function () {
				if (id !== state.requestId) return;
				state.tableFailed = true;
				state.total = 0;
				els.body.innerHTML = "";
				els.empty.textContent = TABLE_ERROR;
				els.empty.hidden = false;
				els.pageLabel.textContent = "0 of 0";
				els.prev.disabled = true;
				els.next.disabled = true;
				setSubtitle(LOAD_ERROR, true);
			});
	}

	// ---- options -----------------------------------------------------------
	function populateStatus(statuses) {
		var current = els.status.value;
		els.status.innerHTML = "";
		function add(value, label) {
			var el = document.createElement("option");
			el.value = value;
			el.textContent = label;
			els.status.appendChild(el);
		}
		add("", "All Statuses");
		(statuses || []).forEach(function (s) { add(s.value, s.label); });
		setSelect(els.status, current);
	}

	function applyScopedOptions(o) {
		H.populateSelect(els.farm, o.farms, "All Farms");
		H.populateSelect(els.branch, o.branches, "All Branches");
		H.populateSelect(els.department, o.departments, "All Departments");
		H.populateSelect(els.designation, o.designations, "All Designations");
		H.populateSelect(els.leaveType, o.leave_types, "All Leave Types");
		populateStatus(o.statuses);
	}

	// Repopulate the company-dependent lists. Resolves true when applied.
	function refreshScopedOptions() {
		var id = ++state.optionsRequestId;
		var company = els.company.value;
		return H.apiCall("hr_dashboard_leave.get_leave_filter_options", company ? { company: company } : {})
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

	function clearFilters() {
		els.search.value = "";
		els.company.value = "";
		["farm", "branch", "department", "designation", "leaveType", "status"].forEach(function (k) { els[k].value = ""; });
		state.sortBy = DEFAULT_SORT.by;
		state.sortOrder = DEFAULT_SORT.order;
		updateSortIndicators();
		showDate(els.from, state.defaultFrom);
		showDate(els.to, state.defaultTo);
		refreshScopedOptions().then(function (ok) {
			if (!ok) ["farm", "branch", "department", "designation", "leaveType"].forEach(function (k) { els[k].value = ""; });
			reload();
		});
	}

	function onCardClick(bucket) {
		els.status.value = els.status.value === bucket ? "" : bucket;
		reload();
	}

	// ---- drawer ------------------------------------------------------------
	function block(title, pairs) {
		return '<div class="lv-block"><h3 class="lv-block__title">' + H.esc(title) + '</h3><dl class="lv-dl">' +
			pairs.map(function (p) { return "<dt>" + H.esc(p[0]) + "</dt><dd>" + p[1] + "</dd>"; }).join("") + "</dl></div>";
	}

	function renderDetail(d) {
		var e = d.employee_block || {};
		var half = Number(d.half_day) ? "Yes" + (d.half_day_date ? " (" + H.formatDate(d.half_day_date) + ")" : "") : "–";
		els.drawerTitle.textContent = d.name;
		els.drawerSub.textContent = BUCKET_LABELS[d.bucket] || d.bucket;
		els.drawerApp.href = "/app/leave-application/" + encodeURIComponent(d.name);
		els.drawerEmp.href = "/app/employee/" + encodeURIComponent(e.name || d.employee);
		els.drawerBody.innerHTML =
			block("Employee", [
				["Name", H.dash(e.employee_name)],
				["Employee ID", '<a class="rowlink" href="/app/employee/' + encodeURIComponent(e.name || d.employee) + '" target="_blank" rel="noopener">' + H.esc(e.name || d.employee) + "</a>"],
				["Company", H.dash(e.company)], ["Farm", H.dash(e.farm)],
				["Department", H.dash(e.department)], ["Designation", H.dash(e.designation)],
			]) +
			block("Leave", [
				["Leave Type", H.dash(d.leave_type)], ["From", H.formatDate(d.from_date)], ["To", H.formatDate(d.to_date)],
				["Total Days", num(d.total_leave_days)], ["Half Day", H.esc(half)],
				["Posting Date", H.formatDate(d.posting_date)],
				["Reason", d.description ? '<span class="lv-reason">' + H.esc(d.description) + "</span>" : "–"],
				["Balance", d.balance === null || d.balance === undefined ? "–" : num(d.balance)],
			]) +
			block("Workflow", [
				["State", pill(d)], ["Days in State", num(d.days_in_state)],
				["Leave Approver", H.dash(d.leave_approver_name || d.leave_approver)],
				["Last Modified", H.formatDate(d.modified)],
			]);
	}

	function openDetail(name, trigger) {
		var id = ++state.detailId;
		state.lastFocus = trigger || document.activeElement;
		els.drawerTitle.textContent = name;
		els.drawerSub.textContent = "";
		els.drawerBody.innerHTML = "";
		els.drawerEmpty.hidden = true;
		els.drawerApp.href = "/app/leave-application/" + encodeURIComponent(name);
		els.drawerEmp.removeAttribute("href");
		els.backdrop.hidden = false;
		els.drawerClose.focus();
		H.apiCall("hr_dashboard_leave.get_leave_application_detail", { name: name })
			.then(function (d) {
				if (id !== state.detailId) return;
				renderDetail(d || { name: name });
			})
			.catch(function () {
				if (id !== state.detailId) return;
				els.drawerEmpty.textContent = "Could not load application details. Please try again.";
				els.drawerEmpty.hidden = false;
			});
	}

	function closeDetail() {
		if (els.backdrop.hidden) return;
		state.detailId++;
		els.backdrop.hidden = true;
		if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
	}

	// ---- init --------------------------------------------------------------
	function init(root) {
		root.id = "lv-section";
		els = {
			subtitle: $("lv-subtitle"), search: $("lv-search"), company: $("lv-company"), farm: $("lv-farm"), branch: $("lv-branch"),
			department: $("lv-department"), designation: $("lv-designation"), leaveType: $("lv-leave-type"),
			status: $("lv-status"), from: $("lv-from"), to: $("lv-to"), dateError: $("lv-date-error"),
			clear: $("lv-clear"), body: $("lv-body"), empty: $("lv-empty"),
			prev: $("lv-prev"), next: $("lv-next"), pageLabel: $("lv-page-label"),
			backdrop: $("lv-drawer-backdrop"), drawerTitle: $("lv-drawer-title"), drawerSub: $("lv-drawer-sub"),
			drawerBody: $("lv-drawer-body"), drawerEmpty: $("lv-drawer-empty"), drawerClose: $("lv-drawer-close"),
			drawerApp: $("lv-drawer-app"), drawerEmp: $("lv-drawer-emp"),
		};

		["farm", "branch", "department", "designation", "leaveType", "status"].forEach(function (k) {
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
		els.prev.addEventListener("click", function () { loadTable(Math.max(0, state.start - PAGE_LENGTH)); });
		els.next.addEventListener("click", function () { loadTable(state.start + PAGE_LENGTH); });
		Array.prototype.forEach.call(document.querySelectorAll("#lv-filters .lv-chip"), function (b) {
			b.addEventListener("click", function () { onChip(b.getAttribute("data-chip")); });
		});
		Array.prototype.forEach.call(root.querySelectorAll(".lv-kpi[data-bucket]"), function (c) {
			c.addEventListener("click", function () { onCardClick(c.getAttribute("data-bucket")); });
		});
		Array.prototype.forEach.call(document.querySelectorAll("table.roster--leave .sortbtn"), function (btn) {
			btn.addEventListener("click", function () { onSort(btn.getAttribute("data-sort")); });
		});
		els.body.addEventListener("click", function (e) {
			var a = e.target.closest ? e.target.closest("a[data-app]") : null;
			if (!a) return;
			e.preventDefault();
			openDetail(a.getAttribute("data-app"), a);
		});
		els.drawerClose.addEventListener("click", closeDetail);
		els.backdrop.addEventListener("click", function (e) {
			if (e.target === els.backdrop) closeDetail();
		});
		document.addEventListener("keydown", function (e) {
			if (e.key === "Escape" && !els.backdrop.hidden && !root.hidden) closeDetail();
		});
		window.addEventListener("hashchange", closeDetail);
		updateSortIndicators();

		var today = isoOf(new Date());
		state.defaultFrom = today;
		state.defaultTo = today;
		showDate(els.from, today);
		showDate(els.to, today);
		H.populateSelect(els.company, [], "All Companies");

		// The leave period start comes from Leave Balances' options; a failure only
		// affects the "Leave period" chip, which then falls back to 01-01.
		H.apiCall("hr_dashboard_leave_balances.get_leave_balance_options")
			.then(function (o) { state.periodFrom = (o && o.default_from_date) || ""; markChips(); })
			.catch(function () {});

		H.apiCall("hr_dashboard_leave.get_leave_filter_options")
			.then(function (o) {
				o = o || {};
				H.populateSelect(els.company, o.companies, "All Companies");
				applyScopedOptions(o);
			})
			.catch(function () {
				state.optionsFailed = true;
				setSubtitle(OPTIONS_ERROR, true);
				H.populateSelect(els.farm, [], "All Farms");
				H.populateSelect(els.branch, [], "All Branches");
				H.populateSelect(els.department, [], "All Departments");
				H.populateSelect(els.designation, [], "All Designations");
				H.populateSelect(els.leaveType, [], "All Leave Types");
				populateStatus(BUCKETS.map(function (b) { return { value: b, label: BUCKET_LABELS[b] }; }));
			})
			.then(reload);
	}

	H.registerSection("leave", { init: init });
})();
