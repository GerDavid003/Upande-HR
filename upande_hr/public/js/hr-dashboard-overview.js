(function () {
	"use strict";
	if (!window.HRDash) return;
	var H = window.HRDash;
	var DEFAULT_SUBTITLE = "Workforce at a glance: headcount, movement, attendance and recruitment";
	var DATE_FORMAT_ERROR = "Enter both dates as dd-mm-yyyy";
	var DATE_ORDER_ERROR = "The From date must be on or before the To date";
	var OPTIONS_ERROR = "Could not load filter options. Please refresh and try again.";
	var LOAD_ERROR = "Could not load the overview. Please refresh and try again.";
	var NO_FARM = "(No farm)";
	var ADJUST_LABEL = "Left before records / undated";
	var ADJUST_NOTE = ADJUST_LABEL + ": leavers with no leaving date and no activity since records began are counted in the start but never as dated exits.";

	// Tiles in spec order: [key, label, kind, arrow direction]. dir: "bad_up" = up is red, "good_up" = up is green.
	var TILES = [
		["headcount", "Active headcount", "num", null, true],
		["pct_female", "Female", "count"],
		["pct_male", "Male", "count"],
		["joiners", "Joiners", "num"],
		["exits", "Exits", "num", "bad_up"],
		["turnover", "Turnover rate", "pct", "bad_up"],
		["attendance_rate", "Attendance rate", "pct", "good_up"],
		["on_leave_today", "On leave today", "num"],
		["open_vacancies", "Open vacancies", "num"],
		["median_tenure", "Median tenure", "years"],
	];
	// Scorecard columns: [key, label, kind, heat]. heat: "low" = low needs attention, "high" = high needs attention, "mag" = magnitude only.
	var COLS = [
		["headcount", "Headcount", "num", null],
		["pct_female", "% Female", "pct", "mag"],
		["pct_male", "% Male", "pct", "mag"],
		["attendance_rate", "Attendance", "pct", "low"],
		["on_leave_today", "On leave", "num", "mag"],
		["joiners", "Joiners", "num", "mag"],
		["exits", "Exits", "num", "high"],
		["turnover", "Turnover", "pct", "high"],
		["median_tenure", "Median tenure", "years", "mag"],
		["open_vacancies", "Vacancies", "num", "mag"],
	];
	var PANELS = [
		["bridge", "Headcount bridge", "Open Tenure →", "#tenure"],
		["flow", "Joiners and exits per month", "Open Tenure →", "#tenure"],
		["attendance", "Attendance rate by farm", "Open Attendance →", "#attendance"],
		["leave", "Leave days per employee, by farm", "Open Leave →", "#leave"],
		["funnel", "Recruitment funnel", "Open Recruitment →", "#recruitment"],
		["bands", "Tenure bands", "Open Tenure →", "#tenure"],
	];
	var DISTRIBUTION = [["farm", "By farm"], ["designation", "By designation"], ["department", "By department"]];

	var els = {};
	var state = { farm: "", mode: "count", data: null, requestId: 0, optionsRequestId: 0, optionsFailed: false, loadFailed: false, farms: [] };

	function $(id) { return document.getElementById(id); }

	function setSubtitle(text, isError) {
		els.subtitle.textContent = text;
		els.subtitle.classList.toggle("is-error", !!isError);
	}

	// ---- formatting --------------------------------------------------------
	var MINUS = "−";
	function isNone(v) { return v === null || v === undefined; }
	function num(v) {
		var n = Number(v);
		return isFinite(n) ? n.toLocaleString("en-US", { maximumFractionDigits: 1 }) : "0";
	}
	function pct(v) { return Number(v).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "%"; }
	function years(v) { return Number(v).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + " y"; }
	var FORMAT = { num: num, pct: pct, years: years, count: num };
	function fmt(kind, v) { return isNone(v) ? "–" : FORMAT[kind](v); }
	function peopleFmt(n) { return num(n) + " " + (Number(n) === 1 ? "person" : "people"); }

	function signed(kind, d) {
		var abs = Math.abs(d);
		var body = kind === "pct" ? num(Math.round(abs * 10) / 10) + " pts" : kind === "years" ? num(Math.round(abs * 10) / 10) + " y" : num(abs);
		return (d > 0 ? "+" : d < 0 ? MINUS : "") + body;
	}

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
		if (chip === "last30") return [isoOf(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 29)), isoOf(today)];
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
		Array.prototype.forEach.call(document.querySelectorAll("#hro-filters .hra-chip"), function (b) {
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

	// ---- farm filter -------------------------------------------------------
	function renderFarmChip() {
		els.farmChip.hidden = !state.farm;
		els.farmChipLabel.textContent = state.farm ? "Farm: " + state.farm : "";
		// The Farm select and the row/bar clicks drive the same filter. The select is the
		// only way to reach Test Farm, which the Overview hides until it is picked.
		els.farm.value = state.farm;
	}

	// Test employees (Branch / Farm "Test Farm") are left out unless picked under Farm.
	function testFarmNote(notes) {
		var n = notes && notes.test_farm_hidden;
		// setSubtitle sets textContent, so no HTML escaping here.
		return n ? " · " + n + " active in " + notes.test_farm + " not counted (pick it under Farm to see them)" : "";
	}

	function populateScopeSelects(o) {
		H.populateSelect(els.farm, state.farms, "All Farms");
		H.populateSelect(els.branch, (o && o.branches) || [], "All Branches");
		els.farm.value = state.farm;
	}

	function onFarmSelect() {
		state.farm = els.farm.value;
		renderFarmChip();
		reload();
	}

	function setFarm(farm) {
		if (!farm || farm === NO_FARM || farm === state.farm) return;
		state.farm = farm;
		renderFarmChip();
		reload();
	}

	function clearFarm() {
		state.farm = "";
		renderFarmChip();
		reload();
	}

	function farmClick(row) { setFarm(row.label); }

	// ---- tiles -------------------------------------------------------------
	function buildTiles() {
		els.tiles.innerHTML = TILES.map(function (t) {
			return '<div class="hra-card kpi hro-tile' + (t[4] ? " hra-card--key" : "") + '"><div class="kpi__label">' + H.esc(t[1]) +
				'</div><div class="kpi__value" id="hro-val-' + t[0] + '">–</div>' +
				'<div class="kpi__unit" id="hro-sub-' + t[0] + '"></div><div class="hro-cmp" id="hro-cmp-' + t[0] + '"></div></div>';
		}).join("");
	}

	function arrowClass(dir, d) {
		if (!dir || d === 0) return "hro-delta--flat";
		var good = dir === "good_up" ? d > 0 : d < 0;
		return good ? "hro-delta--good" : "hro-delta--bad";
	}

	// The compare line: "vs N" and a signed change with an arrow. Returns HTML.
	function compareHtml(t, tile, period) {
		// no period (invalid dates) or no current value: there is nothing to compare
		if (!period || !tile || !("previous" in tile) || isNone(tile.value)) return "";
		if (isNone(tile.previous)) return '<span class="hro-vs">no earlier records</span>';
		var vs = '<span class="hro-vs">vs ' + H.esc(fmt(t[2], tile.previous)) + "</span>";
		var d = Number(tile.value) - Number(tile.previous);
		if (t[2] === "pct") d = Math.round(d * 10) / 10;
		var arrow = d > 0 ? "▲ " : d < 0 ? "▼ " : "";
		return vs + ' <span class="hro-delta ' + arrowClass(t[3], d) + '">' + arrow + H.esc(d === 0 ? "no change" : signed(t[2], d)) + "</span>";
	}

	function partialNote(period) {
		return "dated from " + H.formatDate(period.records_start) + "; earlier exits unknown";
	}

	function subText(t, tile, period) {
		if (t[2] === "count") return isNone(tile.value) ? "" : pct(tile.value) + " of active";
		var cover = period && period.coverage;
		if ((t[0] === "exits" || t[0] === "turnover") && tile && cover === "none") return "before records began (" + H.formatDate(period.records_start) + ")";
		if (t[0] === "exits" && tile && !isNone(tile.value)) {
			return num(tile.recorded) + " recorded · " + num(tile.estimated) + " estimated" + (cover === "partial" ? " · " + partialNote(period) : "");
		}
		if (t[0] === "turnover" && tile && cover === "partial") return partialNote(period);
		if (t[0] === "attendance_rate" && tile && period) {
			var to = H.formatDate(period.att_to);
			return isNone(tile.value) ? "no marked attendance in the 30 days to " + to : "of marked attendance, 30 days to " + to;
		}
		if (t[0] === "open_vacancies" && state.farm && tile) return tile.attributable ? "attributable to this farm" : "none attributable to this farm";
		if (t[0] === "headcount") return "active today";
		return "";
	}

	function renderTiles(tiles, period) {
		TILES.forEach(function (t) {
			var tile = tiles[t[0]];
			var value = tile ? (t[2] === "count" ? tile.count : tile.value) : null;
			if (t[0] === "open_vacancies" && state.farm && tile && !tile.attributable) value = null;
			$("hro-val-" + t[0]).textContent = fmt(t[2], value);
			$("hro-sub-" + t[0]).textContent = tile ? subText(t, tile, period) : "";
			$("hro-cmp-" + t[0]).innerHTML = compareHtml(t, tile, period);
		});
	}

	function clearTiles() { renderTiles({}); }

	// ---- scorecard ---------------------------------------------------------
	function heatStyle(col, value, range) {
		if (!col[3] || isNone(value) || !range || range.max === range.min) return "";
		var t = (Number(value) - range.min) / (range.max - range.min);
		if (col[3] === "low") t = 1 - t;
		return ' style="background:color-mix(in srgb,var(--signal) ' + Math.round(6 + 34 * t) + '%,transparent)"';
	}

	function renderScorecard(sc) {
		var rows = (sc && sc.rows) || [];
		var total = sc && sc.total;
		var ranges = {};
		COLS.forEach(function (c) {
			var vals = rows.map(function (r) { return r[c[0]]; }).filter(function (v) { return !isNone(v); }).map(Number);
			ranges[c[0]] = vals.length ? { min: Math.min.apply(null, vals), max: Math.max.apply(null, vals) } : null;
		});
		function cells(r, heat) {
			return COLS.map(function (c) {
				return '<td class="num"' + (heat ? heatStyle(c, r[c[0]], ranges[c[0]]) : "") + ">" + H.esc(fmt(c[2], r[c[0]])) + "</td>";
			}).join("");
		}
		var body = rows.map(function (r) {
			var clickable = r.farm !== NO_FARM;
			return "<tr" + (clickable ? ' tabindex="0" role="button" data-farm="' + H.esc(r.farm) + '" aria-label="Filter to ' + H.esc(r.farm) + '"' : "") + ">" +
				'<td title="' + H.esc(r.farm) + '">' + H.esc(r.farm) + "</td>" + cells(r, true) + "</tr>";
		}).join("");
		if (total) body += '<tr class="hro-total-row"><td>Total</td>' + cells(total, false) + "</tr>";
		els.scBody.innerHTML = body;
		els.scEmpty.hidden = rows.length > 0;
		els.scTable.hidden = rows.length === 0;
	}

	// ---- charts ------------------------------------------------------------
	function buildPanels() {
		els.charts.innerHTML = PANELS.map(function (p) {
			return '<div class="card lv-panel" id="hro-panel-' + p[0] + '"><div class="hro-panelhead"><h3 class="lv-panel__title">' + H.esc(p[1]) +
				'</h3><a class="rowlink hro-open" href="' + p[3] + '">' + H.esc(p[2]) + "</a></div>" +
				'<div class="lv-panel__sub" id="hro-sub-chart-' + p[0] + '"></div><div class="lv-panel__chart" id="hro-chart-' + p[0] + '"></div></div>';
		}).join("");
		els.dist.innerHTML = DISTRIBUTION.map(function (d) {
			return '<div class="card lv-panel" id="hro-panel-dist-' + d[0] + '"><h3 class="lv-panel__title">' + H.esc(d[1]) + "</h3>" +
				'<div class="lv-panel__chart" id="hro-chart-dist-' + d[0] + '"></div></div>';
		}).join("");
	}

	function chartSub(key, text) { $("hro-sub-chart-" + key).textContent = text; }
	function chartEl(key) { return $("hro-chart-" + key); }

	function clearPanel(key) {
		chartSub(key, "");
		chartEl(key).innerHTML = "";
	}

	function renderDistribution() {
		var dist = (state.data && state.data.distribution) || {};
		var share = state.mode === "share";
		DISTRIBUTION.forEach(function (d) {
			var opts = { mode: state.mode, legend: true, valueFormat: num, emptyText: "No active employees", tableCaption: "Active employees " + d[1].toLowerCase() + ", by gender" };
			if (d[0] === "farm") opts.onClick = farmClick;
			H.charts.stackedHbar($("hro-chart-dist-" + d[0]), dist[d[0]] || [], opts);
		});
		Array.prototype.forEach.call(els.toggle.querySelectorAll("button"), function (b) {
			var on = b.getAttribute("data-mode") === state.mode;
			b.classList.toggle("is-active", on);
			b.setAttribute("aria-pressed", on ? "true" : "false");
		});
		els.distSub.textContent = "Active employees today by gender" + (share ? ", as a share of each group" : "") + (state.farm ? ", " + state.farm : "") + ". Farm bars set the farm filter.";
	}

	function renderCharts(data) {
		var C = H.charts;
		var ch = data.charts || {};
		var p = data.period;
		var flowOn = !!p;
		var period = flowOn ? H.formatDate(p.from) + " to " + H.formatDate(p.to) : "";

		// bridge
		if (flowOn && ch.bridge) {
			var b = ch.bridge;
			var steps = [
				{ label: "Start", value: b.start, kind: "total" },
				{ label: "Joiners", value: b.joiners, kind: "up" },
				{ label: "Exits", value: -Math.abs(Number(b.exits) || 0), kind: "down" },
			];
			if (Number(b.adjustment)) steps.push({ label: ADJUST_LABEL, value: b.adjustment, kind: "adjust" });
			steps.push({ label: "End", value: b.end, kind: "total" });
			var sub = "Headcount on " + H.formatDate(p.prev_to) + " (day before From) to " + H.formatDate(p.to) + " (To). ";
			if (p.coverage === "partial") sub += "Dated from " + H.formatDate(p.records_start) + "; earlier exits unknown. ";
			chartSub("bridge", sub + ADJUST_NOTE);
			C.waterfall(chartEl("bridge"), steps, { valueFormat: num, emptyText: "No headcount in this period", tableCaption: "Headcount bridge" });
		} else if (flowOn && p.coverage === "none") {
			chartSub("bridge", period);
			C.waterfall(chartEl("bridge"), [], { emptyText: "Before records began (" + H.formatDate(p.records_start) + ")", tableCaption: "Headcount bridge" });
		} else clearPanel("bridge");

		// joiners and leavers per month
		if (flowOn && ch.flow_by_month) {
			chartSub("flow", "People who joined and who left (exits) each month, " + period);
			C.mirror(chartEl("flow"), ch.flow_by_month.map(function (r) { return { label: r.label, up: r.joiners, down: r.exits }; }), {
				upLabel: "Joiners", downLabel: "Exits", valueFormat: num, emptyText: "No joiners or leavers in this period", tableCaption: "Joiners and exits per month",
			});
		} else clearPanel("flow");

		// attendance by farm
		if (flowOn && ch.attendance_by_farm) {
			chartSub("attendance", "Rate of marked attendance, last 30 days to " + H.formatDate(p.att_to) + ". Click a bar to filter.");
			C.hbar(chartEl("attendance"), ch.attendance_by_farm.filter(function (r) { return !isNone(r.value); }), {
				valueFormat: pct, emptyText: "No marked attendance in the last 30 days", tableCaption: "Attendance rate by farm", onClick: farmClick,
			});
		} else clearPanel("attendance");

		// leave days per employee by farm
		if (flowOn && ch.leave_by_farm) {
			chartSub("leave", "Approved leave days per active employee, " + period);
			C.hbar(chartEl("leave"), ch.leave_by_farm.slice().sort(function (a, b) {
				return (Number(b.headcount) > 0) - (Number(a.headcount) > 0) || (Number(b.value) || 0) - (Number(a.value) || 0);
			}), { valueFormat: num, emptyText: "No approved leave in this period", tableCaption: "Leave days per employee, by farm" });
		} else clearPanel("leave");

		// funnel
		if (flowOn && ch.funnel) {
			chartSub("funnel", (state.farm ? "All farms. " : "") + "Applicants in " + period + " who reached each stage");
			C.funnel(chartEl("funnel"), ch.funnel, { valueFormat: num, emptyText: "No applicants in this period", tableCaption: "Recruitment funnel" });
		} else clearPanel("funnel");

		// tenure bands (state)
		chartSub("bands", "Active employees by time since joining, today");
		C.hbar(chartEl("bands"), ch.tenure_bands || [], { valueFormat: peopleFmt, emptyText: "No active employees", tableCaption: "Tenure bands" });

		renderDistribution();
	}

	function clearAll() {
		clearTiles();
		renderScorecard({ rows: [] });
		PANELS.forEach(function (p) { clearPanel(p[0]); });
		DISTRIBUTION.forEach(function (d) { $("hro-chart-dist-" + d[0]).innerHTML = ""; });
		state.data = null;
	}

	// ---- loading -----------------------------------------------------------
	function reload() {
		markChips();
		var valid = datesValid();
		var id = ++state.requestId;
		state.loadFailed = false;
		var params = { company: els.company.value, farm: state.farm, branch: els.branch.value };
		if (valid) {
			params.from_date = isoValue(els.from);
			params.to_date = isoValue(els.to);
		} else {
			params.state_only = 1;
		}
		H.apiCall("hr_dashboard_overview.get_overview", params)
			.then(function (data) {
				if (id !== state.requestId) return;
				state.data = data || {};
				renderTiles(state.data.tiles || {}, state.data.period);
				renderScorecard(state.data.scorecard);
				renderCharts(state.data);
				if (!state.optionsFailed) setSubtitle(DEFAULT_SUBTITLE + testFarmNote(state.data.notes), false);
			})
			.catch(function () {
				if (id !== state.requestId) return;
				state.loadFailed = true;
				clearAll();
				setSubtitle(LOAD_ERROR, true);
			});
	}

	function refreshFarms() {
		var id = ++state.optionsRequestId;
		return H.apiCall("hr_dashboard_overview.get_overview_filter_options", { company: els.company.value })
			.then(function (o) {
				if (id !== state.optionsRequestId) return false;
				state.optionsFailed = false;
				state.farms = (o && o.farms) || [];
				populateScopeSelects(o);
				return true;
			})
			.catch(function () {
				if (id !== state.optionsRequestId) return false;
				state.optionsFailed = true;
				setSubtitle(OPTIONS_ERROR, true);
				return false;
			});
	}

	function onCompanyChange() {
		var id = state.optionsRequestId + 1;
		refreshFarms().then(function (ok) {
			if (id !== state.optionsRequestId) return;
			// a farm outside the new company would filter to nothing
			if (ok && state.farm && state.farms.indexOf(state.farm) === -1) {
				state.farm = "";
				renderFarmChip();
			}
			reload();
		});
	}

	function clearFilters() {
		els.company.value = "";
		els.branch.value = "";
		state.farm = "";
		renderFarmChip();
		setChip("last12");
		refreshFarms().then(reload);
	}

	// ---- init --------------------------------------------------------------
	function init(root) {
		root.id = "hro-section";
		els = {
			subtitle: $("hro-subtitle"), from: $("hro-from"), to: $("hro-to"), dateError: $("hro-date-error"), company: $("hro-company"),
			farm: $("hro-farm"), branch: $("hro-branch"), farmChip: $("hro-farm-chip"), farmChipLabel: $("hro-farm-chip-label"), farmChipClear: $("hro-farm-chip-clear"), clear: $("hro-clear"),
			tiles: $("hro-tiles"), scTable: $("hro-sc-table"), scBody: $("hro-sc-body"), scEmpty: $("hro-sc-empty"),
			dist: $("hro-dist"), distSub: $("hro-dist-sub"), toggle: $("hro-toggle"), charts: $("hro-charts"),
		};
		buildTiles();
		buildPanels();

		[els.from, els.to].forEach(function (el) {
			H.attachDatePicker(el);
			el.addEventListener("change", onDateChange);
			el.addEventListener("keydown", function (e) {
				if (e.key === "Enter") { e.preventDefault(); onDateChange({ target: el }); }
			});
		});
		Array.prototype.forEach.call(document.querySelectorAll("#hro-filters .hra-chip"), function (b) {
			b.addEventListener("click", function () { setChip(b.getAttribute("data-chip")); reload(); });
		});
		els.company.addEventListener("change", onCompanyChange);
		els.farm.addEventListener("change", onFarmSelect);
		els.branch.addEventListener("change", reload);
		els.clear.addEventListener("click", clearFilters);
		els.farmChipClear.addEventListener("click", clearFarm);
		els.toggle.addEventListener("click", function (e) {
			var b = e.target.closest ? e.target.closest("button[data-mode]") : null;
			if (!b || b.getAttribute("data-mode") === state.mode) return;
			state.mode = b.getAttribute("data-mode");
			renderDistribution();
		});
		function rowFarm(e) {
			var tr = e.target.closest ? e.target.closest("tr[data-farm]") : null;
			return tr ? tr.getAttribute("data-farm") : "";
		}
		els.scBody.addEventListener("click", function (e) { setFarm(rowFarm(e)); });
		els.scBody.addEventListener("keydown", function (e) {
			if ((e.key !== "Enter" && e.key !== " ") || e.target.tagName !== "TR") return;
			e.preventDefault();
			setFarm(rowFarm(e));
		});

		setChip("last12");
		H.populateSelect(els.company, [], "All Companies");
		populateScopeSelects({});
		renderFarmChip();
		H.apiCall("hr_dashboard_overview.get_overview_filter_options", {})
			.then(function (o) {
				o = o || {};
				H.populateSelect(els.company, o.companies, "All Companies");
				state.farms = o.farms || [];
				populateScopeSelects(o);
			})
			.catch(function () {
				state.optionsFailed = true;
				setSubtitle(OPTIONS_ERROR, true);
			})
			.then(reload);
	}

	H.registerSection("overview", { init: init });
})();
