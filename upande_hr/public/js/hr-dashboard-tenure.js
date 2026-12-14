(function () {
	"use strict";
	if (!window.HRDash) return;
	var H = window.HRDash;
	var PAGE_LENGTH = 50;
	var DEFAULT_SUBTITLE = "How long people stay, who is leaving, and which dates need attention";
	var DATE_FORMAT_ERROR = "Enter both dates as dd-mm-yyyy";
	var DATE_ORDER_ERROR = "The From date must be on or before the To date";
	var OPTIONS_ERROR = "Could not load filter options. Please refresh and try again.";
	var LOAD_ERROR = "Could not load tenure data. Please refresh and try again.";
	var TABLE_ERROR = "Could not load this list. Try again.";
	var NOT_CLICKABLE = ["Not set", "Unknown"];
	var SOURCE_LABELS = { last_checkin: "last check-in", last_attendance: "last attendance", last_salary_slip: "last salary slip" };

	// Cards: [id, label, subtitle, target watch list (clickable), key]. Two rows: snapshot, then period.
	var ROWS = [
		[["active", "Active", "employees today", null, true], ["median_tenure", "Median tenure", ""], ["under_1y", "Under 1 year", ""],
			["over_10y", "10+ years", ""]],
		[["exits", "Exits in period", ""], ["turnover_rate", "Turnover rate", "of average headcount", null, true], ["joiners", "Joiners in period", "joined in the period"],
			["undated_exits", "Exits without a leaving date", "click to review the list", "cleanup"],
			["contracts_due", "Contracts ending ≤ 60 days", "includes overdue", "contracts"]],
	];
	var PANELS = [
		["bands", "Tenure bands"], ["joiners", "Joiners per month"], ["leavers", "Leavers per month"],
		["age", "Age bands"], ["stay", "How long leavers stayed"], ["still", "Still with us, by month joined"],
		["etype", "Median tenure by employment type"], ["department", "Median tenure by department"],
	];
	var WATCH = [
		["anniversaries", "Work anniversaries, next 30 days", "Milestones of 5, 10, 15, 20, 25, 30 and 35 years", "No milestones in the next 30 days"],
		["contracts", "Contracts ending or overdue", "Active employees whose contract ends within 60 days or already ended", "No contracts ending soon"],
		["retirements", "Retirements, next 24 months", "Active employees by retirement date", "No retirements in the next 24 months"],
		["cleanup", "Leavers without a leaving date (clean-up)", "Left or Inactive with no Relieving Date. Set Relieving Date in ERPNext and the exit becomes recorded.", "Every leaver has a recorded leaving date"],
	];
	var TABS = [["active", "Active by tenure"], ["leavers", "Leavers"]];
	var TAB_EMPTY = { active: "No active employees match the current filters.", leavers: "No leavers match the current filters." };

	var els = {};
	var state = {
		start: 0, total: 0, kind: "active", sort: { active: "tenure_desc", leavers: "exit_desc" }, requestId: 0, summaryId: 0, optionsRequestId: 0, detailId: 0,
		optionsFailed: false, summaryFailed: false, tableFailed: false, lastFocus: null, watchIds: {}, watch: {},
	};

	function $(id) { return document.getElementById(id); }

	function setSubtitle(text, isError) {
		els.subtitle.textContent = text;
		els.subtitle.classList.toggle("is-error", !!isError);
	}

	function num(v) {
		var n = Number(v);
		if (!isFinite(n)) return "0";
		return n.toLocaleString("en-US", { maximumFractionDigits: 1 });
	}

	function years(v) {
		if (v === null || v === undefined) return "–";
		return Number(v).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + " y";
	}
	function pct(v) { return v === null || v === undefined ? "–" : Number(v).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "%"; }
	function plural(n, one, many) { return num(n) + " " + (Number(n) === 1 ? one : many); }
	function peopleFmt(n) { return plural(n, "person", "people"); }

	// ---- dates -------------------------------------------------------------
	function pad2(n) { return (n < 10 ? "0" : "") + n; }
	function isoOf(d) { return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()); }
	function isoValue(el) { return H.parseDate(el.value) || ""; }
	function showDate(el, iso) { el.value = iso ? H.formatDate(iso) : ""; }

	function chipRange(chip) {
		var t = new Date();
		var today = new Date(t.getFullYear(), t.getMonth(), t.getDate());
		if (chip === "this_year") return [isoOf(new Date(today.getFullYear(), 0, 1)), isoOf(today)];
		if (chip === "last_year") return [isoOf(new Date(today.getFullYear() - 1, 0, 1)), isoOf(new Date(today.getFullYear() - 1, 11, 31))];
		// last 12 months: today minus 12 months, plus one day
		var from = new Date(today.getFullYear() - 1, today.getMonth(), today.getDate() + 1);
		return [isoOf(from), isoOf(today)];
	}

	function setChip(chip) {
		var r = chipRange(chip);
		showDate(els.from, r[0]);
		showDate(els.to, r[1]);
	}

	function markChips() {
		var from = isoValue(els.from), to = isoValue(els.to);
		Array.prototype.forEach.call(document.querySelectorAll("#hrt-filters .hra-chip"), function (b) {
			var r = chipRange(b.getAttribute("data-chip"));
			var on = r[0] === from && r[1] === to;
			b.classList.toggle("is-active", on);
			b.setAttribute("aria-pressed", on ? "true" : "false");
		});
	}

	function datesValid() {
		var from = isoValue(els.from), to = isoValue(els.to);
		var msg = "";
		if (!from || !to) msg = DATE_FORMAT_ERROR;
		else if (from > to) msg = DATE_ORDER_ERROR;
		els.dateError.textContent = msg;
		els.dateError.hidden = !msg;
		return !msg;
	}

	function onDateChange(e) {
		var iso = H.parseDate(e.target.value);
		if (iso) showDate(e.target, iso);
		reload();
	}

	// ---- filters -----------------------------------------------------------
	function scopeParams() {
		return {
			company: els.company.value,
			farm: els.farm.value,
			branch: els.branch.value,
			department: els.department.value,
			designation: els.designation.value,
			employment_type: els.employmentType.value,
			search: els.search.value.trim(),
		};
	}

	function summaryParams() {
		var p = scopeParams();
		p.from_date = isoValue(els.from);
		p.to_date = isoValue(els.to);
		return p;
	}

	function setSelect(select, value) {
		select.value = value;
		if (select.value !== value) { select.value = ""; return false; }
		return true;
	}

	function reload() {
		// the employee list and watch lists do not depend on the period, so they always load
		loadWatchlists();
		loadTable(0);
		markChips();
		if (!datesValid()) {
			// do not leave the previous period's numbers under the error message
			state.summaryId++;
			state.summaryFailed = false;
			clearSummary();
			clearCharts();
			return;
		}
		loadSummary();
	}

	// ---- cards -------------------------------------------------------------
	function buildCards() {
		els.cards.innerHTML = ROWS.map(function (row, i) {
			return '<div class="hra-row hrt-row hrt-row--' + row.length + '">' + row.map(function (c) {
				var inner = '<div class="kpi__label">' + H.esc(c[1]) + '</div><div class="kpi__value" id="hrt-val-' + c[0] + '">–</div>' +
					'<div class="kpi__unit" id="hrt-sub-' + c[0] + '">' + H.esc(c[2]) + "</div>";
				var cls = "kpi hra-card" + (c[4] ? " hra-card--key" : "");
				return '<div class="hrt-slot">' + (c[3]
					? '<button type="button" class="' + cls + '" data-list="' + c[3] + '" id="hrt-card-' + c[0] + '">' + inner + "</button>"
					: '<div class="' + cls + '" id="hrt-card-' + c[0] + '">' + inner + "</div>") + "</div>";
			}).join("") + "</div>";
		}).join("");
		Array.prototype.forEach.call(els.cards.querySelectorAll("button[data-list]"), function (b) {
			b.addEventListener("click", function () { openList(b.getAttribute("data-list")); });
		});
	}

	function openList(name) {
		var panel = $("hrt-watch-" + name);
		if (!panel) return;
		if (panel.scrollIntoView) panel.scrollIntoView({ behavior: "smooth", block: "start" });
		panel.focus({ preventScroll: true });
	}

	function put(id, text) { $("hrt-val-" + id).textContent = text; }
	function sub(id, text) { $("hrt-sub-" + id).textContent = text; }

	function renderCards(data) {
		var c = data.cards || {};
		put("active", num(c.active));
		put("median_tenure", years(c.median_tenure));
		sub("median_tenure", "average " + years(c.avg_tenure));
		put("under_1y", num(c.under_1y));
		sub("under_1y", pct(c.under_1y_pct) + " of active");
		put("over_10y", num(c.over_10y));
		sub("over_10y", pct(c.over_10y_pct) + " of active");
		var cover = data.period && data.period.coverage;
		var from = H.formatDate(data.records_start);
		if (cover === "none") {
			put("exits", "–");
			sub("exits", "before records began (" + from + ")");
			put("turnover_rate", "–");
			sub("turnover_rate", "before records began (" + from + ")");
		} else {
			put("exits", num(c.exits));
			sub("exits", num(c.exits_recorded) + " recorded · " + num(c.exits_estimated) + " estimated" +
				(cover === "partial" ? " · dated from " + from + "; earlier exits unknown" : ""));
			put("turnover_rate", pct(c.turnover_rate));
			sub("turnover_rate", cover === "partial" ? "of average headcount · dated from " + from : "of average headcount");
		}
		put("joiners", num(c.joiners));
		put("undated_exits", num(c.undated_exits));
		put("contracts_due", num(c.contracts_due));
	}

	function clearSummary() {
		ROWS.forEach(function (row) { row.forEach(function (d) { put(d[0], "–"); }); });
		["median_tenure", "under_1y", "over_10y", "exits"].forEach(function (k) { sub(k, ""); });
	}

	function loadSummary() {
		var id = ++state.summaryId;
		state.summaryFailed = false;
		H.apiCall("hr_dashboard_tenure.get_tenure_summary", summaryParams())
			.then(function (data) {
				if (id !== state.summaryId) return;
				data = data || {};
				renderCards(data);
				renderCharts(data);
				if (!state.optionsFailed && !state.tableFailed) setSubtitle(DEFAULT_SUBTITLE, false);
			})
			.catch(function () {
				if (id !== state.summaryId) return;
				state.summaryFailed = true;
				clearSummary();
				clearCharts();
				setSubtitle(LOAD_ERROR, true);
			});
	}

	// ---- charts ------------------------------------------------------------
	function buildCharts() {
		els.charts.innerHTML = '<div class="lv-charts hrt-charts">' + PANELS.map(function (p) {
			return '<div class="card lv-panel" id="hrt-panel-' + p[0] + '"><h3 class="lv-panel__title">' + H.esc(p[1]) + "</h3>" +
				'<div class="lv-panel__sub" id="hrt-sub-chart-' + p[0] + '"></div><div class="lv-panel__chart" id="hrt-chart-' + p[0] + '"></div></div>';
		}).join("") + "</div>";
	}

	function chartSub(key, text) { $("hrt-sub-chart-" + key).textContent = text; }
	function chartEl(key) { return $("hrt-chart-" + key); }

	function clearCharts() {
		PANELS.forEach(function (p) {
			chartSub(p[0], "");
			chartEl(p[0]).innerHTML = "";
		});
	}

	function filterClick(select) {
		return function (row) {
			if (NOT_CLICKABLE.indexOf(row.label) !== -1) return;
			if (!setSelect(select, row.label)) return;
			reload();
		};
	}

	function withNotes(points, fn) {
		return (points || []).map(function (p) {
			var q = {};
			Object.keys(p).forEach(function (k) { q[k] = p[k]; });
			q.note = fn(p);
			return q;
		});
	}

	function renderCharts(summary) {
		var C = H.charts;
		var ch = summary.charts || {};
		var notes = summary.notes || {};
		var period = (summary.period ? H.formatDate(summary.period.from) + " to " + H.formatDate(summary.period.to) : "the period");
		var today = H.formatDate(summary.today);

		chartSub("bands", "Active employees by time since joining, as of " + today);
		C.hbar(chartEl("bands"), ch.tenure_bands, { valueFormat: peopleFmt, emptyText: "No active employees", tableCaption: "Tenure bands" });

		chartSub("joiners", "People who joined each month, " + period);
		C.column(chartEl("joiners"), ch.joiners_by_month, { valueFormat: peopleFmt, emptyText: "Nobody joined in this period", tableCaption: "Joiners per month" });

		var hidden = Number(notes.before_records_hidden) || 0;
		chartSub("leavers", "Exits with a recorded or estimated date, " + period +
			(hidden > 0 ? ". " + num(hidden) + " left before records (not shown)" : ""));
		var leaverPoints = (ch.leavers_by_month || []).filter(function (p) { return p.value !== null && p.value !== undefined; });
		C.column(chartEl("leavers"), summary.period && summary.period.coverage === "none" ? [] : withNotes(leaverPoints, function (p) {
			return num(p.recorded) + " recorded · " + num(p.estimated) + " estimated";
		}), {
			valueFormat: peopleFmt, tableCaption: "Leavers per month",
			emptyText: summary.period && summary.period.coverage === "none" ? "Before records began (" + H.formatDate(summary.records_start) + ")" : "No exits in this period",
		});

		chartSub("department", "Median years of service of active employees, as of " + today + ". Click a bar to filter.");
		C.hbar(chartEl("department"), withNotes(ch.tenure_by_department, function (p) { return plural(p.count, "person", "people"); }), {
			valueFormat: years, emptyText: "No active employees", tableCaption: "Median tenure by department", onClick: filterClick(els.department),
		});

		chartSub("etype", "Median years of service of active employees, as of " + today + ". Click a bar to filter.");
		C.hbar(chartEl("etype"), withNotes(ch.tenure_by_employment_type, function (p) { return plural(p.count, "person", "people"); }), {
			valueFormat: years, emptyText: "No active employees", tableCaption: "Median tenure by employment type", onClick: filterClick(els.employmentType),
		});

		chartSub("age", "Active employees by age, as of " + today);
		C.column(chartEl("age"), ch.age_bands, { valueFormat: peopleFmt, emptyText: "No active employees", tableCaption: "Age bands" });

		var negative = Number(notes.negative_stay_excluded) || 0;
		chartSub("stay", "Time from joining to leaving, all dated exits" +
			(negative > 0 ? ". " + plural(negative, "row", "rows") + " excluded: leaving date before joining date" : ""));
		C.column(chartEl("stay"), ch.stay_before_leaving, { valueFormat: peopleFmt, emptyText: "No dated exits", tableCaption: "How long leavers stayed" });

		chartSub("still", "Share of each month's joiners who are still active today, last 18 months");
		C.column(chartEl("still"), withNotes(ch.still_with_us, function (p) {
			return num(p.active) + " of " + num(p.joined) + " still active";
		}), { valueFormat: pct, emptyText: "No joiners in the last 18 months", tableCaption: "Still with us, by month joined" });
	}

	// ---- employee list -----------------------------------------------------
	function buildTabs() {
		els.tabs.innerHTML = TABS.map(function (t) {
			return '<button type="button" class="hra-tab" role="tab" data-kind="' + t[0] + '" id="hrt-tab-' + t[0] + '">' + H.esc(t[1]) + "</button>";
		}).join("");
		Array.prototype.forEach.call(els.tabs.querySelectorAll(".hra-tab"), function (b) {
			b.addEventListener("click", function () { openKind(b.getAttribute("data-kind")); });
		});
		markTabs();
	}

	function markTabs() {
		TABS.forEach(function (t) {
			var on = t[0] === state.kind;
			var tab = $("hrt-tab-" + t[0]);
			tab.setAttribute("aria-selected", on ? "true" : "false");
			tab.tabIndex = on ? 0 : -1;
		});
	}

	function openKind(kind) {
		if (kind === state.kind) return;
		state.kind = kind;
		markTabs();
		loadTable(0);
	}

	function textCell(v) {
		if (v === null || v === undefined || v === "") return "<td>–</td>";
		return '<td title="' + H.esc(v) + '">' + H.esc(v) + "</td>";
	}

	function basisText(r) {
		if (r.basis === "recorded") return "Recorded";
		if (r.basis === "estimated") return "Estimated" + (SOURCE_LABELS[r.source] ? " (" + SOURCE_LABELS[r.source] + ")" : "");
		return "Before records";
	}

	function empLink(id) {
		return '<a class="rowlink" href="/app/employee/' + encodeURIComponent(id) + '" target="_blank" rel="noopener">' + H.esc(id) + "</a>";
	}

	function headHtml(kind) {
		var cols = kind === "active"
			? ["Employee ID", "Name", "Farm", "Department", "Designation", "Employment type", "Joined", "Tenure"]
			: ["Employee ID", "Name", "Farm", "Department", "Designation", "Joined", "Left", "Basis", "Tenure"];
		var cur = state.sort[kind];
		return "<tr>" + cols.map(function (c) {
			var sortKey = c === "Tenure" ? "tenure" : (kind === "leavers" && c === "Left" ? "exit" : "");
			if (!sortKey) return "<th>" + H.esc(c) + "</th>";
			var on = cur.indexOf(sortKey) === 0;
			var dir = on ? (/_asc$/.test(cur) ? "ascending" : "descending") : "none";
			var arrow = on ? (dir === "ascending" ? " ▲" : " ▼") : "";
			return '<th aria-sort="' + dir + '"' + (c === "Tenure" ? ' class="num"' : "") + '><button type="button" class="hrt-sort" data-sort="' + sortKey + '">' +
				H.esc(c) + arrow + "</button></th>";
		}).join("") + "</tr>";
	}

	function rowHtml(r) {
		var out = '<tr tabindex="0" data-emp="' + H.esc(r.employee) + '"><td>' + empLink(r.employee) + "</td>" +
			textCell(r.employee_name) + textCell(r.farm) + textCell(r.department) + textCell(r.designation);
		if (state.kind === "active") out += textCell(r.employment_type) + "<td>" + H.esc(H.formatDate(r.date_of_joining)) + "</td>";
		else {
			var basis = basisText(r);
			out += "<td>" + H.esc(H.formatDate(r.date_of_joining)) + "</td><td>" + H.esc(H.formatDate(r.exit_date)) + "</td>" +
				'<td title="' + H.esc(basis) + '">' + H.esc(basis) + "</td>";
		}
		return out + '<td class="num">' + years(r.tenure_years) + "</td></tr>";
	}

	function setPager(rows) {
		var first = rows ? state.start + 1 : 0;
		var last = state.start + (rows || 0);
		els.pageLabel.textContent = rows ? first + "–" + last + " of " + num(state.total) : "0 of 0";
		els.prev.disabled = state.start <= 0;
		els.next.disabled = !rows || last >= state.total;
	}

	function renderTable(data) {
		var rows = data.rows || [];
		state.total = data.total || 0;
		els.table.className = "roster roster--attendance roster--tenure roster--tenure-" + state.kind;
		els.head.innerHTML = headHtml(state.kind);
		els.body.innerHTML = rows.map(rowHtml).join("");
		els.empty.textContent = TAB_EMPTY[state.kind];
		els.empty.hidden = rows.length > 0;
		setPager(rows.length);
	}

	function onSort(key) {
		var cur = state.sort[state.kind];
		// first click: longest/latest first; clicking the active tenure column again flips direction
		state.sort[state.kind] = key === "exit" ? "exit_desc" : (cur === "tenure_desc" ? "tenure_asc" : "tenure_desc");
		loadTable(0);
	}

	function loadTable(start) {
		var id = ++state.requestId;
		state.tableFailed = false;
		var p = scopeParams();
		p.kind = state.kind;
		p.start = start;
		p.page_length = PAGE_LENGTH;
		p.sort = state.sort[state.kind];
		H.apiCall("hr_dashboard_tenure.get_tenure_employees", p)
			.then(function (data) {
				if (id !== state.requestId) return;
				state.start = start;
				renderTable(data || {});
				if (!state.optionsFailed && !state.summaryFailed) setSubtitle(DEFAULT_SUBTITLE, false);
			})
			.catch(function () {
				if (id !== state.requestId) return;
				state.tableFailed = true;
				state.total = 0;
				els.head.innerHTML = headHtml(state.kind);
				els.body.innerHTML = "";
				els.empty.textContent = TABLE_ERROR;
				els.empty.hidden = false;
				setPager(0);
				setSubtitle(LOAD_ERROR, true);
			});
	}

	// ---- watch lists -------------------------------------------------------
	function buildWatch() {
		els.watch.innerHTML = WATCH.map(function (w) {
			var n = w[0];
			state.watch[n] = { start: 0, total: 0 };
			state.watchIds[n] = 0;
			return '<div class="card hra-panel" id="hrt-watch-' + n + '" tabindex="-1"><h3 class="lv-panel__title">' + H.esc(w[1]) +
				'<span class="hrt-total" id="hrt-total-' + n + '"></span></h3>' +
				'<div class="lv-panel__sub" id="hrt-watch-sub-' + n + '">' + H.esc(w[2]) + '</div>' +
				'<div class="tablewrap" id="hrt-watch-body-' + n + '"></div>' +
				'<div class="pagination" id="hrt-pager-' + n + '" hidden><button type="button" data-dir="-1">Previous</button>' +
				'<span class="pagination__label" id="hrt-label-' + n + '"></span><button type="button" data-dir="1">Next</button></div></div>';
		}).join("");
		WATCH.forEach(function (w) {
			Array.prototype.forEach.call($("hrt-pager-" + w[0]).querySelectorAll("button"), function (b) {
				b.addEventListener("click", function () {
					var s = state.watch[w[0]];
					loadWatch(w[0], Math.max(0, s.start + Number(b.getAttribute("data-dir")) * PAGE_LENGTH));
				});
			});
		});
	}

	function watchTable(heads, rows, rowFn, cls) {
		return '<table class="roster roster--watch roster--tenure-watch ' + cls + '"><thead><tr>' + heads.map(function (h) {
			return "<th" + (h[1] ? ' class="num"' : "") + ">" + H.esc(h[0]) + "</th>";
		}).join("") + "</tr></thead><tbody>" + rows.map(rowFn).join("") + "</tbody></table>";
	}

	// The employee's latest submitted Employee Contract, which keeps contract_end_date in step.
	function contractLink(name) {
		if (!name) return "–";
		return '<a class="rowlink" href="/app/employee-contract/' + encodeURIComponent(name) + '" target="_blank" rel="noopener">' + H.esc(name) + "</a>";
	}

	function who(r) { return "<td>" + empLink(r.employee) + "</td>" + textCell(r.employee_name) + textCell(r.farm) + textCell(r.department); }

	var WATCH_VIEWS = {
		anniversaries: function (rows) {
			return watchTable([["Employee ID"], ["Name"], ["Farm"], ["Department"], ["Date"], ["Years", 1]], rows, function (r) {
				return "<tr>" + who(r) + "<td>" + H.esc(H.formatDate(r.date)) + '</td><td class="num">' + years(r.years) + "</td></tr>";
			}, "roster--w6");
		},
		contracts: function (rows) {
			return watchTable([["Employee ID"], ["Name"], ["Farm"], ["Department"], ["Contract ends"], ["Days", 1], ["Contract"]], rows, function (r) {
				var days = r.overdue
					? '<span class="hra-tag">Overdue ' + num(Math.abs(r.days_left)) + " d</span>"
					: num(r.days_left);
				return "<tr>" + who(r) + "<td>" + H.esc(H.formatDate(r.contract_end_date)) + '</td><td class="num">' + days + "</td><td>" + contractLink(r.employee_contract) + "</td></tr>";
			}, "roster--w7");
		},
		retirements: function (rows) {
			return watchTable([["Employee ID"], ["Name"], ["Farm"], ["Department"], ["Retires on"]], rows, function (r) {
				return "<tr>" + who(r) + "<td>" + H.esc(H.formatDate(r.date_of_retirement)) + "</td></tr>";
			}, "roster--w5");
		},
		cleanup: function (rows) {
			return watchTable([["Employee ID"], ["Name"], ["Status"], ["Joined"], ["Estimated exit"], ["Basis"], ["Farm"], ["Department"]], rows, function (r) {
				var basis = basisText(r);
				return "<tr><td>" + empLink(r.employee) + "</td>" + textCell(r.employee_name) + "<td>" + H.dash(r.status) + "</td><td>" +
					H.esc(H.formatDate(r.date_of_joining)) + "</td><td>" + H.esc(H.formatDate(r.exit_date)) + '</td><td title="' + H.esc(basis) + '">' + H.esc(basis) +
					"</td>" + textCell(r.farm) + textCell(r.department) + "</tr>";
			}, "roster--w8");
		},
	};

	function renderWatch(name, data) {
		var rows = data.rows || [];
		var s = state.watch[name];
		s.total = data.total || 0;
		var w = WATCH.filter(function (x) { return x[0] === name; })[0];
		$("hrt-total-" + name).textContent = num(s.total);
		var sub = w[2];
		if (name === "retirements" && data.no_retirement_date !== undefined) {
			sub += ". " + plural(data.no_retirement_date, "active employee has", "active employees have") + " no retirement date";
		}
		if (name === "cleanup") sub += " Rows link to the Employee record: set Relieving Date in ERPNext.";
		$("hrt-watch-sub-" + name).textContent = sub;
		$("hrt-watch-body-" + name).innerHTML = rows.length
			? WATCH_VIEWS[name](rows)
			: '<div class="empty-state">' + H.esc(w[3]) + "</div>";
		var first = rows.length ? s.start + 1 : 0;
		var last = s.start + rows.length;
		$("hrt-pager-" + name).hidden = s.total <= PAGE_LENGTH;
		$("hrt-label-" + name).textContent = rows.length ? first + "–" + last + " of " + num(s.total) : "0 of 0";
		var buttons = $("hrt-pager-" + name).querySelectorAll("button");
		buttons[0].disabled = s.start <= 0;
		buttons[1].disabled = !rows.length || last >= s.total;
	}

	function loadWatch(name, start) {
		var id = ++state.watchIds[name];
		var p = scopeParams();
		p.list_name = name;
		p.start = start;
		p.page_length = PAGE_LENGTH;
		H.apiCall("hr_dashboard_tenure.get_tenure_watchlist", p)
			.then(function (data) {
				if (id !== state.watchIds[name]) return;
				state.watch[name].start = start;
				renderWatch(name, data || {});
			})
			.catch(function () {
				if (id !== state.watchIds[name]) return;
				state.watch[name].total = 0;
				$("hrt-total-" + name).textContent = "";
				$("hrt-pager-" + name).hidden = true;
				$("hrt-watch-body-" + name).innerHTML = '<div class="empty-state">' + H.esc(TABLE_ERROR) + "</div>";
			});
	}

	function loadWatchlists() {
		WATCH.forEach(function (w) { loadWatch(w[0], 0); });
	}

	// ---- options -----------------------------------------------------------
	function applyScopedOptions(o) {
		H.populateSelect(els.farm, o.farms, "All Farms");
		H.populateSelect(els.branch, o.branches, "All Branches");
		H.populateSelect(els.department, o.departments, "All Departments");
		H.populateSelect(els.designation, o.designations, "All Designations");
		H.populateSelect(els.employmentType, o.employment_types, "All Employment Types");
	}

	function refreshScopedOptions() {
		var id = ++state.optionsRequestId;
		var company = els.company.value;
		return H.apiCall("hr_dashboard_tenure.get_tenure_filter_options", company ? { company: company } : {})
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

	var SCOPED = ["farm", "branch", "department", "designation", "employmentType"];

	function clearFilters() {
		els.search.value = "";
		els.company.value = "";
		SCOPED.forEach(function (k) { els[k].value = ""; });
		setChip("last12");
		refreshScopedOptions().then(function (ok) {
			if (!ok) SCOPED.forEach(function (k) { els[k].value = ""; });
			reload();
		});
	}

	// ---- drawer ------------------------------------------------------------
	function block(title, pairs) {
		return '<div class="lv-block"><h3 class="lv-block__title">' + H.esc(title) + '</h3><dl class="lv-dl">' +
			pairs.map(function (p) { return "<dt>" + H.esc(p[0]) + "</dt><dd>" + p[1] + "</dd>"; }).join("") + "</dl></div>";
	}

	function historyTable(rows) {
		if (!rows.length) return '<div class="lv-block"><h3 class="lv-block__title">Work history</h3><div class="pagehead__sub">No internal work history.</div></div>';
		return '<div class="lv-block"><h3 class="lv-block__title">Work history</h3><table class="hra-punches"><thead><tr>' +
			"<th>Branch</th><th>Department</th><th>Designation</th><th>From</th><th>To</th></tr></thead><tbody>" +
			rows.map(function (r) {
				return "<tr><td>" + H.dash(r.branch) + "</td><td>" + H.dash(r.department) + "</td><td>" + H.dash(r.designation) + "</td><td>" +
					H.esc(H.formatDate(r.from_date)) + "</td><td>" + H.esc(H.formatDate(r.to_date)) + "</td></tr>";
			}).join("") + "</tbody></table></div>";
	}

	function renderDetail(d) {
		var e = d.employee || {};
		els.drawerTitle.textContent = e.employee_name || e.employee || "";
		els.drawerSub.textContent = (e.employee || "") + " · " + (e.status || "");
		var html = block("Employee", [
			["Name", H.dash(e.employee_name)], ["Employee ID", empLink(e.employee)], ["Status", H.dash(e.status)],
			["Company", H.dash(e.company)], ["Farm", H.dash(e.farm)], ["Department", H.dash(e.department)],
			["Designation", H.dash(e.designation)], ["Employment type", H.dash(d.employment_type)],
		]) + block("Tenure", [
			["Joined", H.esc(H.formatDate(e.date_of_joining))], ["Tenure", years(d.tenure_years)],
			["Date of birth", H.esc(H.formatDate(e.date_of_birth))],
			["Contract ends", H.esc(H.formatDate(d.contract_end_date))], ["Latest contract", contractLink(d.employee_contract)],
			["Retirement date", H.esc(H.formatDate(d.date_of_retirement))],
		]);
		var x = d.exit_info;
		if (x) {
			html += block("Exit", [
				["Leaving date", H.esc(H.formatDate(x.exit_date))], ["Basis", H.esc(basisText(x))],
				["Last check-in", H.esc(H.formatDate(x.last_checkin))], ["Last attendance", H.esc(H.formatDate(x.last_attendance))],
				["Last salary slip", H.esc(H.formatDate(x.last_salary_slip))],
			]);
		}
		html += historyTable(d.work_history || []);
		els.drawerBody.innerHTML = html;
	}

	function openDetail(emp, trigger) {
		var id = ++state.detailId;
		state.lastFocus = trigger || document.activeElement;
		els.drawerTitle.textContent = emp;
		els.drawerSub.textContent = "";
		els.drawerBody.innerHTML = "";
		els.drawerEmpty.hidden = true;
		els.backdrop.hidden = false;
		els.drawerClose.focus();
		H.apiCall("hr_dashboard_tenure.get_tenure_employee", { employee: emp })
			.then(function (d) {
				if (id !== state.detailId) return;
				renderDetail(d || {});
			})
			.catch(function () {
				if (id !== state.detailId) return;
				els.drawerEmpty.textContent = "Could not load this employee. Please try again.";
				els.drawerEmpty.hidden = false;
			});
	}

	function closeDetail() {
		if (els.backdrop.hidden) return;
		state.detailId++;
		els.backdrop.hidden = true;
		var f = state.lastFocus;
		if (f && f.focus && document.body.contains(f)) f.focus();
	}

	// ---- init --------------------------------------------------------------
	function init(root) {
		root.id = "hrt-section";
		els = {
			subtitle: $("hrt-subtitle"), search: $("hrt-search"), company: $("hrt-company"), farm: $("hrt-farm"), branch: $("hrt-branch"),
			department: $("hrt-department"), designation: $("hrt-designation"), employmentType: $("hrt-employment-type"),
			from: $("hrt-from"), to: $("hrt-to"), dateError: $("hrt-date-error"), clear: $("hrt-clear"),
			cards: $("hrt-cards"), charts: $("hrt-charts"), watch: $("hrt-watch"), tabs: $("hrt-tabs"),
			table: $("hrt-table"), head: $("hrt-head"), body: $("hrt-body"), empty: $("hrt-empty"),
			prev: $("hrt-prev"), next: $("hrt-next"), pageLabel: $("hrt-page-label"),
			backdrop: $("hrt-drawer-backdrop"), drawerTitle: $("hrt-drawer-title"), drawerSub: $("hrt-drawer-sub"),
			drawerBody: $("hrt-drawer-body"), drawerEmpty: $("hrt-drawer-empty"), drawerClose: $("hrt-drawer-close"),
		};
		buildCards();
		buildCharts();
		buildWatch();
		buildTabs();

		SCOPED.forEach(function (k) { els[k].addEventListener("change", reload); });
		[els.from, els.to].forEach(function (el) {
			H.attachDatePicker(el);
			el.addEventListener("change", onDateChange);
			el.addEventListener("keydown", function (e) {
				if (e.key === "Enter") { e.preventDefault(); onDateChange({ target: el }); }
			});
		});
		els.company.addEventListener("change", onCompanyChange);
		els.search.addEventListener("input", H.debounce(reload, 300));
		els.clear.addEventListener("click", clearFilters);
		els.prev.addEventListener("click", function () { loadTable(Math.max(0, state.start - PAGE_LENGTH)); });
		els.next.addEventListener("click", function () { loadTable(state.start + PAGE_LENGTH); });
		Array.prototype.forEach.call(document.querySelectorAll("#hrt-filters .hra-chip"), function (b) {
			b.addEventListener("click", function () { setChip(b.getAttribute("data-chip")); reload(); });
		});
		els.head.addEventListener("click", function (e) {
			var b = e.target.closest ? e.target.closest("button[data-sort]") : null;
			if (b) onSort(b.getAttribute("data-sort"));
		});
		els.body.addEventListener("click", function (e) {
			if (e.target.closest && e.target.closest("a")) return;
			var tr = e.target.closest ? e.target.closest("tr[data-emp]") : null;
			if (tr) openDetail(tr.getAttribute("data-emp"), tr);
		});
		els.body.addEventListener("keydown", function (e) {
			if (e.key !== "Enter" && e.key !== " ") return;
			if (e.target.tagName !== "TR") return;
			e.preventDefault();
			openDetail(e.target.getAttribute("data-emp"), e.target);
		});
		els.drawerClose.addEventListener("click", closeDetail);
		els.backdrop.addEventListener("click", function (e) {
			if (e.target === els.backdrop) closeDetail();
		});
		document.addEventListener("keydown", function (e) {
			if (e.key === "Escape" && !els.backdrop.hidden && !root.hidden) closeDetail();
		});
		window.addEventListener("hashchange", closeDetail);

		setChip("last12");
		H.populateSelect(els.company, [], "All Companies");

		H.apiCall("hr_dashboard_tenure.get_tenure_filter_options")
			.then(function (o) {
				o = o || {};
				H.populateSelect(els.company, o.companies, "All Companies");
				applyScopedOptions(o);
			})
			.catch(function () {
				state.optionsFailed = true;
				setSubtitle(OPTIONS_ERROR, true);
				applyScopedOptions({});
			})
			.then(reload);
	}

	H.registerSection("tenure", { init: init });
})();
