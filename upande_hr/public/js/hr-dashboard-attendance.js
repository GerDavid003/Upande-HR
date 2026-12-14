(function () {
	"use strict";
	if (!window.HRDash) return;
	var H = window.HRDash;
	var PAGE_LENGTH = 50;
	var ABSENTEE_PAGE = 50;
	var NO_SHIFT = "__no_shift__";
	var DEFAULT_SUBTITLE = "Daily roll call: who is expected, who clocked in, and who needs follow-up";
	var DATE_FORMAT_ERROR = "Enter a date as dd-mm-yyyy";
	var OPTIONS_ERROR = "Could not load filter options. Please refresh and try again.";
	var LOAD_ERROR = "Could not load attendance data. Please refresh and try again.";
	var TABLE_ERROR = "Could not load this list. Try again.";
	var NOT_MARKED = "Marked after each shift ends";
	var NO_PUNCHES_YET = "No punches yet";
	var KINDS = ["no_clock_in", "no_clock_out", "late", "left_early", "absent", "no_shift", "day_off_clock_in", "week_off", "on_leave"];
	var KIND_LABELS = {
		no_clock_in: "No clock-in", no_clock_out: "No clock-out", late: "Late", left_early: "Left early", absent: "Absent",
		no_shift: "No shift assigned", day_off_clock_in: "Clocked in on a day off", week_off: "On week off", on_leave: "On leave",
	};
	var EMPTY_TEXT = {
		no_clock_in: "Everyone expected has clocked in.", no_clock_out: "Nobody is waiting to clock out.",
		late: "No late arrivals.", left_early: "No early exits.", absent: "Nobody is marked absent.",
		no_shift: "Everyone has a shift.", day_off_clock_in: "Nobody clocked in on a day off.",
		week_off: "Nobody is on a week off.", on_leave: "Nobody is on leave.",
	};
	var BUCKET_LABELS = { expected: "Expected", on_leave: "On leave", week_off: "Week off", holiday: "Public holiday" };
	// Three rows, read left to right. kind = exceptions tab opened by a click; sub = subtitle.
	var ROWS = [
		[["active", "Active", "active employees"], ["on_leave", "On leave", "approved leave", "on_leave"],
			["week_off", "Week off", "weekly off", "week_off"], ["holiday", "Public holiday", "holiday list"],
			["expected", "Expected", "should be at work", null, true]],
		[["clocked_in", "Clocked in", "with an IN punch"], ["clocked_out", "Clocked out", "with an OUT punch"],
			["no_clock_in", "No clock-in", "expected, no IN punch", "no_clock_in"],
			["no_clock_out", "No clock-out", "clocked in, no OUT punch", "no_clock_out"],
			["day_off_clock_in", "Clocked in on a day off", "leave, week off or holiday", "day_off_clock_in"]],
		[["present", "Present", "", null], ["absent", "Absent", "", "absent"],
			["late", "Late", "late entry", "late"], ["left_early", "Left early", "early exit", "left_early"],
			["no_shift", "No shift assigned", "no shift on this day", "no_shift"]],
	];

	var els = {};
	var state = {
		start: 0, total: 0, kind: KINDS[0], date: "", isToday: false,
		requestId: 0, summaryId: 0, watchId: 0, optionsRequestId: 0, detailId: 0, watchFailed: false, absStart: 0, absTotal: 0,
		optionsFailed: false, summaryFailed: false, tableFailed: false, lastFocus: null,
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

	function pct(v) { return v === null || v === undefined ? "–" : num(v) + "%"; }

	// ---- dates -------------------------------------------------------------
	function pad2(n) { return (n < 10 ? "0" : "") + n; }
	function isoOf(d) { return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()); }
	function isoValue() { return H.parseDate(els.date.value) || ""; }
	function showDate(iso) { els.date.value = iso ? H.formatDate(iso) : ""; }

	function chipDate(chip) {
		var d = new Date();
		if (chip === "yesterday") d.setDate(d.getDate() - 1);
		return isoOf(d);
	}

	function dayNumber(iso) {
		var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
		return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) / 86400000 : NaN;
	}

	// "2026-10-14 06:03:12.5" -> "06:03", with +1 / −1 when its date is not `day`.
	function timeHtml(stamp, day) {
		if (!stamp) return "–";
		var s = String(stamp);
		var out = H.esc(s.slice(11, 16));
		var diff = dayNumber(s.slice(0, 10)) - dayNumber(day);
		if (isFinite(diff) && diff !== 0) {
			out += '<span class="hra-marker" title="' + H.esc(H.formatDate(s.slice(0, 10))) + '">' + (diff > 0 ? "+" : "−") + Math.abs(diff) + "</span>";
		}
		return out;
	}

	function datesValid() {
		var ok = !!isoValue();
		els.dateError.textContent = DATE_FORMAT_ERROR;
		els.dateError.hidden = ok;
		return ok;
	}

	function markChips() {
		var iso = isoValue();
		Array.prototype.forEach.call(document.querySelectorAll("#hra-filters .hra-chip"), function (b) {
			var on = chipDate(b.getAttribute("data-chip")) === iso;
			b.classList.toggle("is-active", on);
			b.setAttribute("aria-pressed", on ? "true" : "false");
		});
	}

	function onDateChange(e) {
		var iso = H.parseDate(e.target.value);
		if (iso) showDate(iso);
		reload();
	}

	// ---- filters -----------------------------------------------------------
	function filterParams() {
		return {
			date: isoValue(),
			company: els.company.value,
			farm: els.farm.value,
			branch: els.branch.value,
			department: els.department.value,
			designation: els.designation.value,
			shift: els.shift.value,
			search: els.search.value.trim(),
		};
	}

	function setSelect(select, value) {
		select.value = value;
		if (select.value !== value) { select.value = ""; return false; }
		return true;
	}

	function reload() {
		if (!datesValid()) return;
		markChips();
		loadSummary();
		loadWatchlists();
		loadTable(0);
	}

	// ---- summary: cards + coverage ----------------------------------------
	function buildCards() {
		els.cards.innerHTML = ROWS.map(function (row) {
			return '<div class="hra-row">' + row.map(function (c) {
				var inner = '<div class="kpi__label">' + H.esc(c[1]) + '</div><div class="kpi__value" id="hra-val-' + c[0] + '">–</div>' +
					'<div class="kpi__unit" id="hra-sub-' + c[0] + '">' + H.esc(c[2]) + "</div>";
				var cls = "kpi hra-card" + (c[4] ? " hra-card--key" : "");
				return '<div class="hra-slot">' + (c[3]
					? '<button type="button" class="' + cls + '" data-kind="' + c[3] + '" id="hra-card-' + c[0] + '">' + inner + "</button>"
					: '<div class="' + cls + '" id="hra-card-' + c[0] + '">' + inner + "</div>") + "</div>";
			}).join("") + "</div>";
		}).join("");
		Array.prototype.forEach.call(els.cards.querySelectorAll("button[data-kind]"), function (b) {
			b.addEventListener("click", function () { openKind(b.getAttribute("data-kind"), true); });
		});
	}

	function buildTabs() {
		els.tabs.innerHTML = KINDS.map(function (k) {
			return '<button type="button" class="hra-tab" role="tab" data-kind="' + k + '" id="hra-tab-' + k + '">' +
				H.esc(KIND_LABELS[k]) + '<span class="hra-tab__count" id="hra-count-' + k + '">–</span></button>';
		}).join("");
		Array.prototype.forEach.call(els.tabs.querySelectorAll(".hra-tab"), function (b) {
			b.addEventListener("click", function () { openKind(b.getAttribute("data-kind"), false); });
		});
		markTabs();
	}

	function markTabs() {
		KINDS.forEach(function (k) {
			var on = k === state.kind;
			var tab = $("hra-tab-" + k);
			tab.setAttribute("aria-selected", on ? "true" : "false");
			tab.tabIndex = on ? 0 : -1;
			var card = $("hra-card-" + k);
			if (card) {
				card.classList.toggle("is-active", on);
				card.setAttribute("aria-pressed", on ? "true" : "false");
			}
		});
	}

	function openKind(kind, scroll) {
		state.kind = kind;
		markTabs();
		loadTable(0);
		if (scroll && els.exceptions.scrollIntoView) els.exceptions.scrollIntoView({ behavior: "smooth", block: "start" });
	}

	function put(id, value) { $("hra-val-" + id).textContent = num(value); }
	function sub(id, text) { $("hra-sub-" + id).textContent = text; }

	function renderCards(data) {
		var c = data.cards || {};
		ROWS.forEach(function (row) { row.forEach(function (d) { put(d[0], c[d[0]]); }); });
		KINDS.forEach(function (k) { $("hra-count-" + k).textContent = num(c[k]); });
		state.isToday = !!data.is_today;
		sub("no_clock_out", "clocked in, no OUT punch" + (data.is_today ? " so far" : ""));
		if (data.is_future) {
			sub("present", NO_PUNCHES_YET);
			sub("absent", NO_PUNCHES_YET);
		} else if (data.marked) {
			sub("present", "WFH " + num(c.present_wfh) + " · Half day " + num(c.present_half_day) + " · " + num(c.present_day_off) + " on a day off");
			sub("absent", pct(c.absence_rate) + " of expected");
		} else {
			sub("present", NOT_MARKED);
			sub("absent", NOT_MARKED);
		}
	}

	function awayTitle(r) {
		return "On leave " + num(r.on_leave) + " · Week off " + num(r.week_off) + " · Holiday " + num(r.holiday);
	}

	function coverageRow(r) {
		var name = r.shift === NO_SHIFT ? "No shift" : r.shift;
		var times = r.start && r.end ? H.esc(r.start + "–" + r.end) : "–";
		return "<tr><td><button type=\"button\" class=\"hra-shiftlink\" data-shift=\"" + H.esc(r.shift) + "\">" + H.esc(name) + "</button></td>" +
			"<td>" + times + '</td><td class="num">' + num(r.assigned) +
			'</td><td class="num"><span class="hra-away" title="' + H.esc(awayTitle(r)) + '" tabindex="0">' + num(r.away) + "</span>" +
			'</td><td class="num">' + num(r.expected) + '</td><td class="num">' + num(r.clocked_in) +
			'</td><td class="num">' + num(r.no_clock_in) + '</td><td class="num">' + num(r.present) +
			'</td><td class="num">' + num(r.absent) + '</td><td class="num">' + num(r.late) +
			'</td><td class="num">' + pct(r.attendance_rate) + "</td></tr>";
	}

	function renderCoverage(rows) {
		els.coverageBody.innerHTML = (rows || []).map(coverageRow).join("");
		ensureShiftOptions(rows);
		els.coverageEmpty.textContent = "No employees match the current filters.";
		els.coverageEmpty.hidden = !!(rows && rows.length);
	}

	function clearSummary() {
		ROWS.forEach(function (row) { row.forEach(function (d) { $("hra-val-" + d[0]).textContent = "–"; }); });
		KINDS.forEach(function (k) { $("hra-count-" + k).textContent = "–"; });
		els.coverageBody.innerHTML = "";
	}

	function loadSummary() {
		var id = ++state.summaryId;
		state.summaryFailed = false;
		H.apiCall("hr_dashboard_attendance.get_attendance_summary", filterParams())
			.then(function (data) {
				if (id !== state.summaryId) return;
				data = data || {};
				state.date = data.date || isoValue();
				renderCards(data);
				renderCoverage(data.coverage);
				renderCharts(data);
				if (!state.optionsFailed && !state.tableFailed) setSubtitle(DEFAULT_SUBTITLE, false);
			})
			.catch(function () {
				if (id !== state.summaryId) return;
				state.summaryFailed = true;
				clearSummary();
				clearCharts();
				els.coverageEmpty.textContent = LOAD_ERROR;
				els.coverageEmpty.hidden = false;
				setSubtitle(LOAD_ERROR, true);
			});
	}

	// ---- charts ------------------------------------------------------------
	var PANELS = [
		["arrival", "Arrival curve"], ["trend", "Attendance rate, last 30 days"],
		["absence-farm", "Absence rate by farm"], ["absence-department", "Absence rate by department"],
		["late", "Late arrivals by shift"], ["early", "Early exits by shift"],
		["hours", "Average hours by shift"], ["devices", "Punches by clocking device"],
	];
	var NOT_CLICKABLE = ["Other", "(None)"];
	var NOT_MARKED_CHART = "Attendance not yet marked for this day";

	function buildCharts() {
		els.charts.innerHTML = '<div class="lv-charts">' + PANELS.map(function (p) {
			return '<div class="card lv-panel" id="hra-panel-' + p[0] + '"><h3 class="lv-panel__title">' + H.esc(p[1]) + "</h3>" +
				'<div class="lv-panel__sub" id="hra-sub-chart-' + p[0] + '"></div><div class="lv-panel__chart" id="hra-chart-' + p[0] + '"></div></div>';
		}).join("") + "</div>";
	}

	function chartSub(key, text) { $("hra-sub-chart-" + key).textContent = text; }
	function chartEl(key) { return $("hra-chart-" + key); }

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

	function hoursFmt(n) { return num(n) + " h"; }
	function pctFmt(n) { return num(n) + "%"; }
	function peopleFmt(n) { return num(n) + (Number(n) === 1 ? " person" : " people"); }
	function punchFmt(n) { return num(n) + (Number(n) === 1 ? " punch" : " punches"); }

	function renderCharts(summary) {
		var C = H.charts;
		var ch = summary.charts || {};
		var day = H.formatDate(summary.date || state.date);
		var marked = !!summary.marked;
		var notMarked = { emptyText: NOT_MARKED_CHART };

		var arrival = ch.arrival || {};
		chartSub("arrival", "People by first clock-in, 30-minute slots, " + day + ". Dashed lines mark shift start times.");
		C.column(chartEl("arrival"), arrival.points, {
			valueFormat: peopleFmt, markers: arrival.markers || [], emptyText: summary.is_future ? NO_PUNCHES_YET : "Nobody has clocked in on " + day,
			tableCaption: "Arrival curve",
		});

		var t = ch.trend || {};
		var skipped = (t.skipped_days || []).length;
		chartSub("trend", "Attendance rate among expected, " + H.formatDate(t.from) + " to " + H.formatDate(t.to) +
			(skipped ? ". " + num(skipped) + (skipped === 1 ? " day" : " days") + " skipped (not marked)" : ""));
		C.line(chartEl("trend"), t.points, { valueFormat: pctFmt, emptyText: "No marked attendance in this window", tableCaption: "Attendance rate trend" });

		[["absence-farm", "absence_by_farm", "farm", els.farm], ["absence-department", "absence_by_department", "department", els.department]]
			.forEach(function (d) {
				chartSub(d[0], "Absent as % of expected, " + day);
				C.hbar(chartEl(d[0]), marked ? ch[d[1]] : [], {
					valueFormat: pctFmt, emptyText: marked ? "Nobody is absent" : NOT_MARKED_CHART,
					tableCaption: "Absence rate by " + d[2], onClick: filterClick(d[3]),
				});
			});

		var shiftClick = function (row) { onShiftClick(row.label === "(No shift)" ? NO_SHIFT : row.label); };
		chartSub("late", "Late entries, " + day);
		C.hbar(chartEl("late"), ch.late_by_shift, { valueFormat: peopleFmt, emptyText: "No late arrivals", tableCaption: "Late arrivals by shift", onClick: shiftClick });
		chartSub("early", "Early exits, " + day);
		C.hbar(chartEl("early"), ch.early_by_shift, { valueFormat: peopleFmt, emptyText: "No early exits", tableCaption: "Early exits by shift", onClick: shiftClick });
		chartSub("hours", "Average working hours of people present, " + day);
		C.hbar(chartEl("hours"), ch.hours_by_shift, {
			valueFormat: hoursFmt, emptyText: marked ? "No working hours recorded" : notMarked.emptyText, tableCaption: "Average hours by shift",
		});
		chartSub("devices", "Check-ins by device, " + day);
		C.hbar(chartEl("devices"), ch.punches_by_device, { valueFormat: punchFmt, emptyText: "No punches on " + day, tableCaption: "Punches by clocking device" });
	}

	// ---- watch lists -------------------------------------------------------
	var WATCH = [
		["absentees", "Frequent absentees", "Three or more absences in the 30 days to the selected date", "No frequent absentees"],
		["requests", "Pending attendance requests", "Draft requests overlapping the last 30 days and the next 7", "No pending attendance requests"],
		["reasons", "Special marking reasons", "Attendance marked with a reason in the last 30 days", "No special markings"],
	];

	function buildWatch() {
		els.watch.innerHTML = WATCH.map(function (w) {
			return '<div class="card hra-panel" id="hra-watch-' + w[0] + '"><h3 class="lv-panel__title">' + H.esc(w[1]) + "</h3>" +
				'<div class="lv-panel__sub">' + H.esc(w[2]) + '</div><div class="tablewrap" id="hra-watch-body-' + w[0] + '"></div>' +
				(w[0] === "absentees"
					? '<div class="pagination" id="hra-abs-pager" hidden><button type="button" id="hra-abs-prev">Previous</button>' +
						'<span class="pagination__label" id="hra-abs-label"></span><button type="button" id="hra-abs-next">Next</button></div>'
					: "") + "</div>";
		}).join("");
	}

	function empLink(id) {
		return '<a class="rowlink" href="/app/employee/' + encodeURIComponent(id) + '" target="_blank" rel="noopener">' + H.esc(id) + "</a>";
	}

	function watchTable(heads, rows, rowFn, emptyText) {
		if (!rows.length) return '<div class="empty-state">' + H.esc(emptyText) + "</div>";
		return '<table class="roster roster--watch"><thead><tr>' + heads.map(function (h) {
			return "<th" + (h[1] ? ' class="num"' : "") + ">" + H.esc(h[0]) + "</th>";
		}).join("") + "</tr></thead><tbody>" + rows.map(rowFn).join("") + "</tbody></table>";
	}

	function setAbsPager(shown) {
		var first = shown ? state.absStart + 1 : 0;
		var last = state.absStart + shown;
		$("hra-abs-pager").hidden = state.absTotal <= ABSENTEE_PAGE;
		$("hra-abs-label").textContent = shown ? first + "–" + last + " of " + num(state.absTotal) : "0 of 0";
		$("hra-abs-prev").disabled = state.absStart <= 0;
		$("hra-abs-next").disabled = !shown || last >= state.absTotal;
	}

	function renderWatchlists(data) {
		state.absTotal = data.absentees_total || 0;
		var cells = {
			absentees: watchTable([["Employee ID"], ["Name"], ["Farm"], ["Department"], ["Absences", 1], ["Last absent"]], data.absentees || [], function (r) {
				return "<tr><td>" + empLink(r.employee) + "</td><td>" + H.dash(r.employee_name) + "</td><td>" + H.dash(r.farm) + "</td><td>" +
					H.dash(r.department) + '</td><td class="num">' + num(r.count) + "</td><td>" + H.esc(H.formatDate(r.last_absent)) + "</td></tr>";
			}, WATCH[0][3]),
			requests: watchTable([["Request"], ["Employee"], ["Reason"], ["From–To"], ["State"], ["Approver"], ["Days waiting", 1]], data.requests || [], function (r) {
				var range = r.from_date === r.to_date ? H.formatDate(r.from_date) : H.formatDate(r.from_date) + "–" + H.formatDate(r.to_date);
				return '<tr><td><a class="rowlink" href="/app/attendance-request/' + encodeURIComponent(r.name) + '" target="_blank" rel="noopener">' + H.esc(r.name) + "</a></td><td>" +
					H.esc((r.employee_name || r.employee || "") + (r.employee_name ? " (" + r.employee + ")" : "")) + "</td><td>" + H.dash(r.reason) + "</td><td>" +
					H.esc(range) + "</td><td>" + H.dash(r.workflow_state) + "</td><td>" + H.dash(r.approver) + '</td><td class="num">' + num(r.days_waiting) + "</td></tr>";
			}, WATCH[1][3]),
			reasons: watchTable([["Employee"], ["Date"], ["Status"], ["Reason"]], data.reasons || [], function (r) {
				return "<tr><td>" + H.esc((r.employee_name || r.employee || "") + (r.employee_name ? " (" + r.employee + ")" : "")) + "</td><td>" + H.esc(H.formatDate(r.date)) +
					"</td><td>" + H.dash(r.status) + '</td><td class="hra-wrap">' + H.dash(r.reason) + "</td></tr>";
			}, WATCH[2][3]),
		};
		WATCH.forEach(function (w) { $("hra-watch-body-" + w[0]).innerHTML = cells[w[0]]; });
		setAbsPager((data.absentees || []).length);
	}

	function loadWatchlists(absStart) {
		if (!datesValid()) return;
		var id = ++state.watchId;
		state.watchFailed = false;
		var p = filterParams();
		if (absStart > 0 && state.date) p.date = state.date;
		p.absentee_start = absStart || 0;
		p.absentee_length = ABSENTEE_PAGE;
		H.apiCall("hr_dashboard_attendance.get_attendance_watchlists", p)
			.then(function (data) {
				if (id !== state.watchId) return;
				state.absStart = p.absentee_start;
				renderWatchlists(data || {});
			})
			.catch(function () {
				if (id !== state.watchId) return;
				state.watchFailed = true;
				$("hra-abs-pager").hidden = true;
				WATCH.forEach(function (w) {
					$("hra-watch-body-" + w[0]).innerHTML = '<div class="empty-state">Could not load this list. Try again.</div>';
				});
			});
	}

	// ---- exceptions table --------------------------------------------------
	// Shift name with its start–end times underneath.
	function shiftCell(r) {
		if (!r.shift) return "–";
		var times = r.shift_start && r.shift_end ? H.esc(r.shift_start + "–" + r.shift_end) : "–";
		return H.esc(r.shift) + (r.shift_is_default ? '<span class="hra-default">(default)</span>' : "") +
			'<span class="hra-shifttime">' + times + "</span>";
	}

	// Ellipsized text cell; the full text stays available as a tooltip.
	function textCell(v) {
		if (v === null || v === undefined || v === "") return "<td>–</td>";
		return '<td title="' + H.esc(v) + '">' + H.esc(v) + "</td>";
	}

	function statusCell(r) {
		var out = r.attendance_status ? H.esc(r.attendance_status) : "–";
		if (r.half_day_leave) {
			out += '<span class="hra-tag"' + (r.leave_type ? ' title="' + H.esc(r.leave_type) + '"' : "") + ">half-day leave</span>";
		}
		return out;
	}

	function rowHtml(r) {
		return '<tr tabindex="0" data-emp="' + H.esc(r.employee) + '">' +
			'<td><a class="rowlink" href="/app/employee/' + encodeURIComponent(r.employee) + '" target="_blank" rel="noopener">' + H.esc(r.employee) + "</a></td>" +
			textCell(r.employee_name) + '<td class="hra-shiftcell">' + shiftCell(r) + "</td>" +
			textCell(r.farm) + textCell(r.department) + textCell(r.designation) +
			"<td>" + timeHtml(r.first_in, state.date) + "</td><td>" + timeHtml(r.last_out, state.date) +
			'</td><td class="hra-statuscell">' + statusCell(r) + "</td></tr>";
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
		els.body.innerHTML = rows.map(rowHtml).join("");
		els.empty.textContent = EMPTY_TEXT[state.kind] || "Nothing to show.";
		els.empty.hidden = rows.length > 0;
		setPager(rows.length);
	}

	function loadTable(start) {
		if (!datesValid()) return;
		var id = ++state.requestId;
		state.tableFailed = false;
		// paging keeps the date the cards show, even if the input was edited since
		state.date = (start > 0 && state.date) || isoValue();
		var p = filterParams();
		p.date = state.date;
		p.kind = state.kind;
		p.start = start;
		p.page_length = PAGE_LENGTH;
		H.apiCall("hr_dashboard_attendance.get_attendance_exceptions", p)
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
				els.body.innerHTML = "";
				els.empty.textContent = TABLE_ERROR;
				els.empty.hidden = false;
				setPager(0);
				setSubtitle(LOAD_ERROR, true);
			});
	}

	// ---- options -----------------------------------------------------------
	function populateShift(shifts) {
		var current = els.shift.value;
		els.shift.innerHTML = "";
		function add(value, label) {
			var el = document.createElement("option");
			el.value = value;
			el.textContent = label;
			els.shift.appendChild(el);
		}
		add("", "All Shifts");
		(shifts || []).forEach(function (s) { add(s.value, s.label); });
		setSelect(els.shift, current);
	}

	// the options list is built for today; add any shift that was effective on the chosen date
	function ensureShiftOptions(rows) {
		var have = {};
		Array.prototype.forEach.call(els.shift.options, function (o) { have[o.value] = true; });
		(rows || []).forEach(function (r) {
			if (!r.shift || r.shift === NO_SHIFT || have[r.shift]) return;
			var el = document.createElement("option");
			el.value = r.shift;
			el.textContent = r.shift;
			els.shift.appendChild(el);
			have[r.shift] = true;
		});
	}

	function applyScopedOptions(o) {
		H.populateSelect(els.farm, o.farms, "All Farms");
		H.populateSelect(els.branch, o.branches, "All Branches");
		H.populateSelect(els.department, o.departments, "All Departments");
		H.populateSelect(els.designation, o.designations, "All Designations");
		populateShift(o.shifts);
	}

	function refreshScopedOptions() {
		var id = ++state.optionsRequestId;
		var company = els.company.value;
		return H.apiCall("hr_dashboard_attendance.get_attendance_filter_options", company ? { company: company } : {})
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
		["farm", "branch", "department", "designation", "shift"].forEach(function (k) { els[k].value = ""; });
		showDate(chipDate("today"));
		refreshScopedOptions().then(function (ok) {
			if (!ok) ["farm", "branch", "department", "designation", "shift"].forEach(function (k) { els[k].value = ""; });
			reload();
		});
	}

	function onShiftClick(value) {
		if (!setSelect(els.shift, value)) return;
		reload();
	}

	// ---- drawer ------------------------------------------------------------
	function block(title, pairs) {
		return '<div class="lv-block"><h3 class="lv-block__title">' + H.esc(title) + '</h3><dl class="lv-dl">' +
			pairs.map(function (p) { return "<dt>" + H.esc(p[0]) + "</dt><dd>" + p[1] + "</dd>"; }).join("") + "</dl></div>";
	}

	function punchTable(d) {
		var punches = d.punches || [];
		if (!punches.length) return '<div class="lv-block"><h3 class="lv-block__title">Punches</h3><div class="pagehead__sub">No punches for this day.</div></div>';
		return '<div class="lv-block"><h3 class="lv-block__title">Punches</h3><table class="hra-punches"><thead><tr>' +
			"<th>Time</th><th>IN/OUT</th><th>Device</th><th>Shift</th><th>Attendance</th></tr></thead><tbody>" +
			punches.map(function (p) {
				var att = p.attendance
					? '<a class="rowlink" href="/app/attendance/' + encodeURIComponent(p.attendance) + '" target="_blank" rel="noopener">' + H.esc(p.attendance) + "</a>"
					: "–";
				return "<tr><td>" + timeHtml(p.time, d.date) + "</td><td>" + H.dash(p.log_type) + "</td><td>" + H.dash(p.device_id) + "</td><td>" + H.dash(p.shift) + "</td><td>" + att + "</td></tr>";
			}).join("") + "</tbody></table></div>";
	}

	function renderDetail(d) {
		var e = d.employee || {};
		var s = d.shift;
		var a = d.attendance;
		var bucket = BUCKET_LABELS[d.bucket] || d.bucket || "";
		if (d.half_day_leave) bucket += " (half-day leave" + (d.leave_type ? ": " + d.leave_type : "") + ")";
		els.drawerTitle.textContent = e.employee_name || e.name || "";
		els.drawerSub.textContent = (e.name || "") + " · " + H.formatDate(d.date);
		var html =
			block("Employee", [
				["Name", H.dash(e.employee_name)],
				["Employee ID", '<a class="rowlink" href="/app/employee/' + encodeURIComponent(e.name) + '" target="_blank" rel="noopener">' + H.esc(e.name) + "</a>"],
				["Company", H.dash(e.company)], ["Farm", H.dash(e.farm)],
				["Department", H.dash(e.department)], ["Designation", H.dash(e.designation)],
			]) +
			block("Day", [["Bucket", H.esc(bucket)]]);
		html += s
			? block("Shift", [
				["Shift", H.esc(s.name) + (s.is_default ? '<span class="hra-default">(default)</span>' : "")],
				["Start–End", H.esc((s.start_time || "–") + "–" + (s.end_time || "–"))],
				["Late entry grace", num(s.late_entry_grace_period) + " min"],
				["Early exit grace", num(s.early_exit_grace_period) + " min"],
			])
			: block("Shift", [["Shift", "No shift assigned"]]);
		html += punchTable(d);
		html += a
			? block("Attendance", [
				["Record", '<a class="rowlink" href="/app/attendance/' + encodeURIComponent(a.name) + '" target="_blank" rel="noopener">' + H.esc(a.name) + "</a>"],
				["Status", H.dash(a.status)],
				["Late entry", Number(a.late_entry) ? "Yes" : "No"], ["Early exit", Number(a.early_exit) ? "Yes" : "No"],
				["Working hours", a.working_hours ? num(a.working_hours) : "–"],
				["Marking reason", H.dash(a.custom_marking_reason)],
			])
			: block("Attendance", [["Record", "Not marked"]]);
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
		H.apiCall("hr_dashboard_attendance.get_employee_day", { employee: emp, date: state.date || isoValue() })
			.then(function (d) {
				if (id !== state.detailId) return;
				renderDetail(d || {});
			})
			.catch(function () {
				if (id !== state.detailId) return;
				els.drawerEmpty.textContent = "Could not load this employee's day. Please try again.";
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
		root.id = "hra-section";
		els = {
			subtitle: $("hra-subtitle"), search: $("hra-search"), company: $("hra-company"), farm: $("hra-farm"), branch: $("hra-branch"),
			department: $("hra-department"), designation: $("hra-designation"), shift: $("hra-shift"),
			date: $("hra-date"), dateError: $("hra-date-error"), clear: $("hra-clear"),
			cards: $("hra-cards"), charts: $("hra-charts"), watch: $("hra-watch"), coverageBody: $("hra-coverage-body"), coverageEmpty: $("hra-coverage-empty"),
			exceptions: $("hra-exceptions"), tabs: $("hra-tabs"),
			body: $("hra-body"), empty: $("hra-empty"), prev: $("hra-prev"), next: $("hra-next"), pageLabel: $("hra-page-label"),
			backdrop: $("hra-drawer-backdrop"), drawerTitle: $("hra-drawer-title"), drawerSub: $("hra-drawer-sub"),
			drawerBody: $("hra-drawer-body"), drawerEmpty: $("hra-drawer-empty"), drawerClose: $("hra-drawer-close"),
		};
		buildCards();
		buildCharts();
		buildWatch();
		buildTabs();

		["farm", "branch", "department", "designation", "shift"].forEach(function (k) { els[k].addEventListener("change", reload); });
		H.attachDatePicker(els.date);
		els.date.addEventListener("change", onDateChange);
		els.date.addEventListener("keydown", function (e) {
			if (e.key === "Enter") { e.preventDefault(); onDateChange({ target: els.date }); }
		});
		els.company.addEventListener("change", onCompanyChange);
		els.search.addEventListener("input", H.debounce(reload, 300));
		els.clear.addEventListener("click", clearFilters);
		els.prev.addEventListener("click", function () { loadTable(Math.max(0, state.start - PAGE_LENGTH)); });
		els.next.addEventListener("click", function () { loadTable(state.start + PAGE_LENGTH); });
		$("hra-abs-prev").addEventListener("click", function () { loadWatchlists(Math.max(0, state.absStart - ABSENTEE_PAGE)); });
		$("hra-abs-next").addEventListener("click", function () { loadWatchlists(state.absStart + ABSENTEE_PAGE); });
		Array.prototype.forEach.call(document.querySelectorAll("#hra-filters .hra-chip"), function (b) {
			b.addEventListener("click", function () { showDate(chipDate(b.getAttribute("data-chip"))); reload(); });
		});
		els.coverageBody.addEventListener("click", function (e) {
			var b = e.target.closest ? e.target.closest("button[data-shift]") : null;
			if (b) onShiftClick(b.getAttribute("data-shift"));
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

		showDate(chipDate("today"));
		H.populateSelect(els.company, [], "All Companies");

		H.apiCall("hr_dashboard_attendance.get_attendance_filter_options")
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
				populateShift([{ value: NO_SHIFT, label: "No shift" }]);
			})
			.then(reload);
	}

	H.registerSection("attendance", { init: init });
})();
