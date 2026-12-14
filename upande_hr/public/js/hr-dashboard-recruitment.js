(function () {
	"use strict";
	if (!window.HRDash) return;
	var H = window.HRDash;
	var PAGE_LENGTH = 50;
	var DEFAULT_SUBTITLE = "Requisitions, openings, the applicant pipeline and what needs attention";
	var DATE_FORMAT_ERROR = "Enter both dates as dd-mm-yyyy";
	var DATE_ORDER_ERROR = "The From date must be on or before the To date";
	var OPTIONS_ERROR = "Could not load filter options. Please refresh and try again.";
	var LOAD_ERROR = "Could not load recruitment data. Please refresh and try again.";
	var TABLE_ERROR = "Could not load this list. Try again.";
	var NO_PERIOD = "Enter a valid period to see this.";

	// Cards: [id, label, subtitle, panel to scroll to (clickable), key card]. Current state first, then the period.
	// No card links to a list: each card's definition differs from the list nearest to it, so a click would show another number.
	var ROWS = [
		[["open_requisitions", "Open requisitions", "", null, true], ["open_openings", "Open openings", ""],
			["in_pipeline", "In pipeline", "applicants Open or Shortlisted"], ["interviews_awaiting", "Interviews awaiting feedback", "Pending or under review"],
			["offers_awaiting", "Offers awaiting reply", ""]],
		[["applicants", "Applicants", "applied in the period", null, true], ["hires", "Hires", "joined in the period"],
			["avg_time_to_fill", "Average time to fill", "requisition posted to filled"], ["avg_time_to_hire", "Average time to hire", "applied to joined"]],
	];
	var FLOW_CARDS = ["applicants", "hires", "avg_time_to_fill", "avg_time_to_hire"];
	var PANELS = [
		["funnel", "Pipeline funnel"], ["sources", "Applicant sources"], ["status", "Applicants by status"],
		["weekly", "Applicants per week"], ["interviews", "Interview results by opening"], ["fill", "Days to fill, by requisition"],
	];
	var WATCH = [
		["overdue_openings", "Openings past their closing date", "Still Open after the closing date", "No openings are past their closing date"],
		["stale_interviews", "Stale interviews", "Scheduled in the past and still Pending", "No stale interviews"],
		["waiting_offers", "Offers awaiting reply for over 7 days", "Awaiting Response more than 7 days after the offer date", "No offers have been waiting over 7 days"],
		["pending_onboarding", "Pending onboarding", "Submitted onboarding that is Pending or In Process", "No onboarding is pending"],
		["overdue_requisitions", "Overdue requisitions", "Pending or Open & Approved, past the expected date", "No requisitions are overdue"],
		["rehire_pool", "Rehire pool", "Leavers whose last designation matches an Open opening", "No former employees match an open opening"],
	];
	var SCOPED = ["department", "designation", "opening"];

	var els = {};
	var state = {
		start: 0, total: 0, summaryId: 0, openingsId: 0, staffingId: 0, optionsRequestId: 0, detailId: 0,
		optionsFailed: false, summaryFailed: false, openingsFailed: false, staffingFailed: false,
		lastFocus: null, watchIds: {}, watch: {},
	};

	function $(id) { return document.getElementById(id); }

	function setSubtitle(text, isError) {
		els.subtitle.textContent = text;
		els.subtitle.classList.toggle("is-error", !!isError);
	}

	function refreshSubtitle() {
		if (state.optionsFailed) setSubtitle(OPTIONS_ERROR, true);
		else if (state.summaryFailed || state.openingsFailed || state.staffingFailed) setSubtitle(LOAD_ERROR, true);
		else setSubtitle(DEFAULT_SUBTITLE, false);
	}

	function num(v) {
		var n = Number(v);
		if (!isFinite(n)) return "0";
		return n.toLocaleString("en-US", { maximumFractionDigits: 1 });
	}
	function days(v) { return v === null || v === undefined ? "–" : num(v) + " d"; }
	function pct(v) { return v === null || v === undefined ? "–" : Number(v).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "%"; }
	function years(v) {
		if (v === null || v === undefined) return "–";
		return Number(v).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + " y";
	}
	function money(v) { return Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: 0 }); }
	function plural(n, one, many) { return num(n) + " " + (Number(n) === 1 ? one : many); }
	function peopleFmt(n) { return plural(n, "person", "people"); }
	function applicantsFmt(n) { return plural(n, "applicant", "applicants"); }

	// ---- dates -------------------------------------------------------------
	function pad2(n) { return (n < 10 ? "0" : "") + n; }
	function isoOf(d) { return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()); }
	function isoValue(el) { return H.parseDate(el.value) || ""; }
	function showDate(el, iso) { el.value = iso ? H.formatDate(iso) : ""; }
	function date(v) { return H.esc(H.formatDate(v)); }

	function chipRange(chip) {
		var t = new Date();
		var today = new Date(t.getFullYear(), t.getMonth(), t.getDate());
		if (chip === "this_year") return [isoOf(new Date(today.getFullYear(), 0, 1)), isoOf(today)];
		if (chip === "last_year") return [isoOf(new Date(today.getFullYear() - 1, 0, 1)), isoOf(new Date(today.getFullYear() - 1, 11, 31))];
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
		Array.prototype.forEach.call(document.querySelectorAll("#hrr-filters .hra-chip"), function (b) {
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
		return { company: els.company.value, department: els.department.value, designation: els.designation.value, opening: els.opening.value };
	}

	function periodParams(p) {
		p.from_date = isoValue(els.from);
		p.to_date = isoValue(els.to);
		return p;
	}

	function reload() {
		// current-state cards and watch lists do not depend on the period, so they always load
		loadWatchlists();
		markChips();
		if (!datesValid()) {
			state.openingsId++;
			state.staffingId++;
			state.openingsFailed = false;
			state.staffingFailed = false;
			clearCharts();
			clearOpenings(NO_PERIOD);
			clearStaffing(NO_PERIOD);
			loadSummary(false);
			return;
		}
		loadSummary(true);
		loadOpenings(0);
		loadStaffing();
	}

	// ---- cards -------------------------------------------------------------
	function buildCards() {
		els.cards.innerHTML = ROWS.map(function (row) {
			return '<div class="hra-row hrt-row hrt-row--' + row.length + '">' + row.map(function (c) {
				var inner = '<div class="kpi__label">' + H.esc(c[1]) + '</div><div class="kpi__value" id="hrr-val-' + c[0] + '">–</div>' +
					'<div class="kpi__unit" id="hrr-sub-' + c[0] + '">' + H.esc(c[2]) + "</div>";
				var cls = "kpi hra-card" + (c[4] ? " hra-card--key" : "");
				return '<div class="hrt-slot">' + (c[3]
					? '<button type="button" class="' + cls + '" data-list="' + c[3] + '" id="hrr-card-' + c[0] + '">' + inner + "</button>"
					: '<div class="' + cls + '" id="hrr-card-' + c[0] + '">' + inner + "</div>") + "</div>";
			}).join("") + "</div>";
		}).join("");
		Array.prototype.forEach.call(els.cards.querySelectorAll("button[data-list]"), function (b) {
			b.addEventListener("click", function () { scrollTo(b.getAttribute("data-list")); });
		});
	}

	function scrollTo(name) {
		var panel = $("hrr-" + name);
		if (!panel) return;
		if (panel.scrollIntoView) panel.scrollIntoView({ behavior: "smooth", block: "start" });
		panel.focus({ preventScroll: true });
	}

	function put(id, text) { $("hrr-val-" + id).textContent = text; }
	function sub(id, text) { $("hrr-sub-" + id).textContent = text; }

	function renderCards(data, withFlow) {
		var c = data.cards || {};
		put("open_requisitions", num(c.open_requisitions));
		sub("open_requisitions", plural(c.positions_requested, "position", "positions") + " requested");
		put("open_openings", num(c.open_openings));
		sub("open_openings", plural(c.vacancies, "vacancy", "vacancies"));
		put("in_pipeline", num(c.in_pipeline));
		put("interviews_awaiting", num(c.interviews_awaiting));
		put("offers_awaiting", num(c.offers_awaiting));
		sub("offers_awaiting", "Awaiting Response");
		if (!withFlow) return;
		put("applicants", num(c.applicants));
		put("hires", num(c.hires));
		put("avg_time_to_fill", days(c.avg_time_to_fill));
		put("avg_time_to_hire", days(c.avg_time_to_hire));
	}

	function clearFlowCards() { FLOW_CARDS.forEach(function (k) { put(k, "–"); }); }

	function clearAllCards() {
		ROWS.forEach(function (row) { row.forEach(function (d) { put(d[0], "–"); }); });
		["open_requisitions", "open_openings", "offers_awaiting"].forEach(function (k) { sub(k, ""); });
	}

	function loadSummary(periodOk) {
		var id = ++state.summaryId;
		state.summaryFailed = false;
		var p = scopeParams();
		if (periodOk) periodParams(p);
		else {
			// the current-state cards do not depend on the period, so ask for a default one and use only those
			var r = chipRange("last12");
			p.from_date = r[0];
			p.to_date = r[1];
			clearFlowCards();
		}
		H.apiCall("hr_dashboard_recruitment.get_recruitment_summary", p)
			.then(function (data) {
				if (id !== state.summaryId) return;
				data = data || {};
				renderCards(data, periodOk);
				if (periodOk) renderCharts(data);
				refreshSubtitle();
			})
			.catch(function () {
				if (id !== state.summaryId) return;
				state.summaryFailed = true;
				clearAllCards();
				clearCharts();
				refreshSubtitle();
			});
	}

	// ---- charts ------------------------------------------------------------
	function buildCharts() {
		els.charts.innerHTML = '<div class="lv-charts hrt-charts">' + PANELS.map(function (p) {
			return '<div class="card lv-panel" id="hrr-panel-' + p[0] + '"><h3 class="lv-panel__title">' + H.esc(p[1]) + "</h3>" +
				'<div class="lv-panel__sub" id="hrr-sub-chart-' + p[0] + '"></div><div class="lv-panel__chart" id="hrr-chart-' + p[0] + '"></div></div>';
		}).join("") + "</div>";
	}

	function chartSub(key, text) { $("hrr-sub-chart-" + key).textContent = text; }
	function chartEl(key) { return $("hrr-chart-" + key); }

	function clearCharts() {
		PANELS.forEach(function (p) {
			chartSub(p[0], "");
			chartEl(p[0]).innerHTML = "";
		});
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
		var period = H.formatDate(isoValue(els.from)) + " to " + H.formatDate(isoValue(els.to));

		chartSub("funnel", "Applicants in " + period + " who reached each stage, with conversion from the previous stage");
		C.funnel(chartEl("funnel"), ch.funnel, { valueFormat: num, emptyText: "No applicants in this period", tableCaption: "Pipeline funnel" });

		chartSub("sources", "Where applicants in " + period + " came from");
		C.hbar(chartEl("sources"), ch.sources, { valueFormat: applicantsFmt, emptyText: "No applicants in this period", tableCaption: "Applicant sources" });

		chartSub("status", "Applicants in " + period + " by current status");
		C.hbar(chartEl("status"), ch.applicants_by_status, { valueFormat: applicantsFmt, emptyText: "No applicants in this period", tableCaption: "Applicants by status" });

		chartSub("weekly", "Applicants who applied each week, " + period + ". Each label is the Monday of the week (dd-mm).");
		C.column(chartEl("weekly"), ch.applicants_by_week, { valueFormat: applicantsFmt, emptyText: "No applicants in this period", tableCaption: "Applicants per week" });

		chartSub("interviews", "Share of interview feedback with result Cleared, for interviews scheduled in " + period);
		C.hbar(chartEl("interviews"), withNotes(ch.interview_results, function (p) {
			return num(p.cleared) + " of " + num(p.total) + " cleared";
		}), { valueFormat: pct, emptyText: "No interview feedback in this period", tableCaption: "Interview results by opening" });

		chartSub("fill", "Days from posting to completion, for requisitions posted in " + period + " and now Filled");
		C.hbar(chartEl("fill"), ch.days_to_fill, { valueFormat: days, emptyText: "No requisitions filled in this period", tableCaption: "Days to fill, by requisition" });
	}

	// ---- links and cells ---------------------------------------------------
	function link(doctype, name, text) {
		if (!name) return "–";
		return '<a class="rowlink" href="/app/' + doctype + "/" + encodeURIComponent(name) + '" target="_blank" rel="noopener" title="' + H.esc(name) + '">' +
			H.esc(text || name) + "</a>";
	}

	function textCell(v) {
		if (v === null || v === undefined || v === "") return "<td>–</td>";
		return '<td title="' + H.esc(v) + '">' + H.esc(v) + "</td>";
	}

	function linkCell(doctype, name, text) {
		return name ? '<td title="' + H.esc(text || name) + '">' + link(doctype, name, text) + "</td>" : "<td>–</td>";
	}

	function numCell(v) { return '<td class="num">' + (v === null || v === undefined ? "–" : num(v)) + "</td>"; }

	function basisText(r) {
		if (r.exit_basis === "recorded") return "Recorded";
		if (r.exit_basis === "estimated") return "Estimated";
		return "Before records";
	}

	function ratingText(v) {
		var n = Number(v);
		if (!n) return "–";
		return (n <= 1 ? Math.round(n * 50) / 10 : n) + " / 5";
	}

	// ---- openings table ----------------------------------------------------
	function setPager(rows) {
		var first = rows ? state.start + 1 : 0;
		var last = state.start + (rows || 0);
		els.pageLabel.textContent = rows ? first + "–" + last + " of " + num(state.total) : "0 of 0";
		els.prev.disabled = state.start <= 0;
		els.next.disabled = !rows || last >= state.total;
	}

	function openingRow(r) {
		var status = H.esc(r.status || "–") + (r.overdue ? '<span class="hra-tag">Overdue</span>' : "");
		return '<tr tabindex="0" data-opening="' + H.esc(r.name) + '"><td title="' + H.esc(r.job_title + " · " + r.name) + '">' + link("job-opening", r.name, r.job_title) + "</td>" +
			textCell(r.company) + textCell(r.department) + "<td>" + date(r.posted_on) + "</td><td>" + date(r.closes_on) + "</td>" +
			numCell(r.days_open) + numCell(r.vacancies) + numCell(r.applicants) + numCell(r.shortlisted) + numCell(r.interviewed) +
			numCell(r.offered) + numCell(r.joined) + '<td title="' + H.esc(r.status || "") + (r.overdue ? " (overdue)" : "") + '">' + status + "</td></tr>";
	}

	function renderOpenings(data) {
		var rows = data.rows || [];
		state.total = data.total || 0;
		els.body.innerHTML = rows.map(openingRow).join("");
		els.empty.textContent = "No openings are open or were posted in this period.";
		els.empty.hidden = rows.length > 0;
		els.openingsTotal.textContent = num(state.total);
		setPager(rows.length);
	}

	function clearOpenings(message) {
		state.total = 0;
		state.start = 0;
		els.body.innerHTML = "";
		els.empty.textContent = message;
		els.empty.hidden = false;
		els.openingsTotal.textContent = "";
		setPager(0);
	}

	function loadOpenings(start) {
		var id = ++state.openingsId;
		state.openingsFailed = false;
		var p = periodParams(scopeParams());
		p.start = start;
		p.page_length = PAGE_LENGTH;
		H.apiCall("hr_dashboard_recruitment.get_recruitment_openings", p)
			.then(function (data) {
				if (id !== state.openingsId) return;
				state.start = start;
				renderOpenings(data || {});
				refreshSubtitle();
			})
			.catch(function () {
				if (id !== state.openingsId) return;
				state.openingsFailed = true;
				clearOpenings(TABLE_ERROR);
				refreshSubtitle();
			});
	}

	// ---- staffing plan -----------------------------------------------------
	function clearStaffing(message) {
		els.staffingBody.innerHTML = '<div class="empty-state">' + H.esc(message) + "</div>";
	}

	function tableHtml(heads, rows, rowFn, widths) {
		return '<table class="roster roster--watch roster--rec"><colgroup>' + widths.map(function (w) {
			return "<col" + (w ? ' style="width:' + w + '"' : "") + ">";
		}).join("") + "</colgroup><thead><tr>" + heads.map(function (h) {
			return "<th" + (h[1] ? ' class="num"' : "") + (h[2] ? ' title="' + H.esc(h[2]) + '"' : "") + ">" + H.esc(h[0]) + "</th>";
		}).join("") + "</tr></thead><tbody>" + rows.map(rowFn).join("") + "</tbody></table>";
	}

	function renderStaffing(data) {
		var rows = data.rows || [];
		if (!rows.length) { clearStaffing("No staffing plan covers this period"); return; }
		els.staffingBody.innerHTML = tableHtml(
			[["Plan"], ["Company"], ["Plan period"], ["Designation"], ["Planned", 1], ["Live", 1, "Active employees today"], ["Gap", 1, "Planned minus live"], ["Open vac.", 1, "Open vacancies"], ["Est. cost", 1]],
			rows,
			function (r) {
				var period = H.formatDate(r.from_date) + " to " + H.formatDate(r.to_date);
				return "<tr>" + linkCell("staffing-plan", r.plan) + textCell(r.company) + '<td title="' + H.esc(period) + '">' + H.esc(period) + "</td>" +
					textCell(r.designation) + numCell(r.planned) + numCell(r.live_headcount) + numCell(r.gap) + numCell(r.open_vacancies) +
					'<td class="num">' + money(r.estimated_cost) + "</td></tr>";
			}, ["190px", "13%", "210px", "14%", "80px", "70px", "70px", "92px", "11%"]);
	}

	function loadStaffing() {
		var id = ++state.staffingId;
		state.staffingFailed = false;
		var s = scopeParams();
		var p = periodParams({ company: s.company, designation: s.designation });
		H.apiCall("hr_dashboard_recruitment.get_staffing_plan", p)
			.then(function (data) {
				if (id !== state.staffingId) return;
				renderStaffing(data || {});
				refreshSubtitle();
			})
			.catch(function () {
				if (id !== state.staffingId) return;
				state.staffingFailed = true;
				clearStaffing(TABLE_ERROR);
				refreshSubtitle();
			});
	}

	// ---- watch lists -------------------------------------------------------
	function buildWatch() {
		els.watch.innerHTML = WATCH.map(function (w) {
			var n = w[0];
			state.watch[n] = { start: 0, total: 0 };
			state.watchIds[n] = 0;
			return '<div class="card hra-panel" id="hrr-watch-' + n + '" tabindex="-1"><h3 class="lv-panel__title">' + H.esc(w[1]) +
				'<span class="hrt-total" id="hrr-total-' + n + '"></span></h3>' +
				'<div class="lv-panel__sub">' + H.esc(w[2]) + '</div>' +
				'<div class="tablewrap" id="hrr-watch-body-' + n + '"></div>' +
				'<div class="pagination" id="hrr-pager-' + n + '" hidden><button type="button" data-dir="-1">Previous</button>' +
				'<span class="pagination__label" id="hrr-label-' + n + '"></span><button type="button" data-dir="1">Next</button></div></div>';
		}).join("");
		WATCH.forEach(function (w) {
			Array.prototype.forEach.call($("hrr-pager-" + w[0]).querySelectorAll("button"), function (b) {
				b.addEventListener("click", function () {
					var s = state.watch[w[0]];
					loadWatch(w[0], Math.max(0, s.start + Number(b.getAttribute("data-dir")) * PAGE_LENGTH));
				});
			});
		});
	}

	function openingLinks(names) {
		return (names || []).map(function (n) { return link("job-opening", n); }).join(", ") || "–";
	}

	var WATCH_VIEWS = {
		overdue_openings: function (rows) {
			return tableHtml([["Opening"], ["Company"], ["Department"], ["Designation"], ["Vacancies", 1], ["Closed on"], ["Days overdue", 1]], rows, function (r) {
				return "<tr>" + linkCell("job-opening", r.name, r.job_title) + textCell(r.company) + textCell(r.department) + textCell(r.designation) +
					numCell(r.vacancies) + "<td>" + date(r.closes_on) + "</td>" + numCell(r.days_overdue) + "</tr>";
			}, ["19%", "14%", "14%", "16%", "90px", "108px", "110px"]);
		},
		stale_interviews: function (rows) {
			return tableHtml([["Interview"], ["Applicant"], ["Opening"], ["Status"], ["Scheduled"], ["Days late", 1]], rows, function (r) {
				return "<tr>" + linkCell("interview", r.name) + linkCell("job-applicant", r.job_applicant, r.applicant_name) +
					linkCell("job-opening", r.job_opening, r.opening_title) + textCell(r.status) + "<td>" + date(r.scheduled_on) + "</td>" + numCell(r.days_late) + "</tr>";
			}, ["190px", "22%", "22%", "11%", "108px", "100px"]);
		},
		waiting_offers: function (rows) {
			return tableHtml([["Offer"], ["Applicant"], ["Designation"], ["Company"], ["Offer date"], ["Days waiting", 1]], rows, function (r) {
				return "<tr>" + linkCell("job-offer", r.name) + linkCell("job-applicant", r.job_applicant, r.applicant_name) + textCell(r.designation) +
					textCell(r.company) + "<td>" + date(r.offer_date) + "</td>" + numCell(r.days_waiting) + "</tr>";
			}, ["190px", "21%", "18%", "15%", "108px", "110px"]);
		},
		pending_onboarding: function (rows) {
			return tableHtml([["Onboarding"], ["Employee"], ["Designation"], ["Department"], ["Joined"], ["Status"], ["Days waiting", 1]], rows, function (r) {
				return "<tr>" + linkCell("employee-onboarding", r.name) + linkCell("employee", r.employee, r.employee_name) + textCell(r.designation) +
					textCell(r.department) + "<td>" + date(r.date_of_joining) + "</td>" + textCell(r.boarding_status) + numCell(r.days_waiting) + "</tr>";
			}, ["200px", "18%", "14%", "12%", "108px", "12%", "100px"]);
		},
		overdue_requisitions: function (rows) {
			return tableHtml([["Requisition"], ["Designation"], ["Department"], ["Positions", 1], ["Requested by"], ["Expected by"], ["Days overdue", 1]], rows, function (r) {
				return "<tr>" + linkCell("job-requisition", r.name) + textCell(r.designation) + textCell(r.department) + numCell(r.no_of_positions) +
					textCell(r.requested_by_name) + "<td>" + date(r.expected_by) + "</td>" + numCell(r.days_overdue) + "</tr>";
			}, ["190px", "15%", "13%", "90px", "15%", "108px", "110px"]);
		},
		rehire_pool: function (rows) {
			return tableHtml([["Employee"], ["Name"], ["Designation"], ["Department"], ["Exit date"], ["Basis"], ["Tenure", 1], ["Open openings"]], rows, function (r) {
				var b = basisText(r);
				return "<tr>" + linkCell("employee", r.employee) + textCell(r.employee_name) + textCell(r.designation) + textCell(r.department) +
					"<td>" + date(r.exit_date) + '</td><td title="' + H.esc(b) + '">' + H.esc(b) + '</td><td class="num">' + years(r.tenure_at_exit) + "</td>" +
					"<td>" + openingLinks(r.openings) + "</td></tr>";
			}, ["12%", "16%", "14%", "13%", "10%", "11%", "8%", "16%"]);
		},
	};

	function renderWatch(name, data) {
		var rows = data.rows || [];
		var s = state.watch[name];
		s.total = data.total || 0;
		var w = WATCH.filter(function (x) { return x[0] === name; })[0];
		$("hrr-total-" + name).textContent = num(s.total);
		$("hrr-watch-body-" + name).innerHTML = rows.length
			? WATCH_VIEWS[name](rows)
			: '<div class="empty-state">' + H.esc(w[3]) + "</div>";
		var first = rows.length ? s.start + 1 : 0;
		var last = s.start + rows.length;
		$("hrr-pager-" + name).hidden = s.total <= PAGE_LENGTH;
		$("hrr-label-" + name).textContent = rows.length ? first + "–" + last + " of " + num(s.total) : "0 of 0";
		var buttons = $("hrr-pager-" + name).querySelectorAll("button");
		buttons[0].disabled = s.start <= 0;
		buttons[1].disabled = !rows.length || last >= s.total;
	}

	function loadWatch(name, start) {
		var id = ++state.watchIds[name];
		var p = scopeParams();
		p.list_name = name;
		p.start = start;
		p.page_length = PAGE_LENGTH;
		H.apiCall("hr_dashboard_recruitment.get_recruitment_watchlist", p)
			.then(function (data) {
				if (id !== state.watchIds[name]) return;
				state.watch[name].start = start;
				renderWatch(name, data || {});
			})
			.catch(function () {
				if (id !== state.watchIds[name]) return;
				state.watch[name].total = 0;
				$("hrr-total-" + name).textContent = "";
				$("hrr-pager-" + name).hidden = true;
				$("hrr-watch-body-" + name).innerHTML = '<div class="empty-state">' + H.esc(TABLE_ERROR) + "</div>";
			});
	}

	function loadWatchlists() {
		WATCH.forEach(function (w) { loadWatch(w[0], 0); });
	}

	// ---- options -----------------------------------------------------------
	function populateOpenings(list) {
		var current = els.opening.value;
		els.opening.innerHTML = "";
		function add(value, label) {
			var o = document.createElement("option");
			o.value = value;
			o.textContent = label;
			els.opening.appendChild(o);
		}
		add("", "All Openings");
		(list || []).forEach(function (o) { add(o.name, (o.job_title || o.name) + " · " + o.name); });
		var has = Array.prototype.some.call(els.opening.options, function (o) { return o.value === current; });
		if (current && has) els.opening.value = current;
	}

	function applyScopedOptions(o) {
		H.populateSelect(els.department, o.departments, "All Departments");
		H.populateSelect(els.designation, o.designations, "All Designations");
		populateOpenings(o.openings);
	}

	function refreshScopedOptions() {
		var id = ++state.optionsRequestId;
		var company = els.company.value;
		return H.apiCall("hr_dashboard_recruitment.get_recruitment_filter_options", company ? { company: company } : {})
			.then(function (o) {
				if (id !== state.optionsRequestId) return false;
				applyScopedOptions(o || {});
				return true;
			})
			.catch(function () {
				if (id === state.optionsRequestId) {
					state.optionsFailed = true;
					refreshSubtitle();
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

	function stageBlock(s) {
		var rows = s.applicants || [];
		var body = rows.length
			? '<table class="hra-punches"><thead><tr><th>Applicant</th><th>Source</th><th>Applied</th><th>Rating</th></tr></thead><tbody>' +
				rows.map(function (a) {
					return "<tr><td>" + link("job-applicant", a.name, a.applicant_name || a.name) + "</td><td>" + H.dash(a.source) + "</td><td>" +
						date(a.creation) + "</td><td>" + H.esc(ratingText(a.applicant_rating)) + "</td></tr>";
				}).join("") + "</tbody></table>"
			: '<div class="pagehead__sub">None.</div>';
		return '<div class="lv-block"><h3 class="lv-block__title">' + H.esc(s.label) + " · " + num(rows.length) + "</h3>" + body + "</div>";
	}

	function poolBlock(rows, total) {
		var n = total == null ? rows.length : total;
		var count = n > rows.length ? num(rows.length) + " of " + num(n) : num(n);
		var head = '<h3 class="lv-block__title">Rehire pool · ' + count + "</h3>";
		if (!rows.length) return '<div class="lv-block">' + head + '<div class="pagehead__sub">No former employees with this designation.</div></div>';
		return '<div class="lv-block">' + head + '<table class="hra-punches"><thead><tr><th>Employee</th><th>Name</th><th>Department</th><th>Exit date</th><th>Basis</th><th>Tenure</th></tr></thead><tbody>' +
			rows.map(function (r) {
				return "<tr><td>" + link("employee", r.employee) + "</td><td>" + H.dash(r.employee_name) + "</td><td>" + H.dash(r.department) + "</td><td>" +
					date(r.exit_date) + "</td><td>" + H.esc(basisText(r)) + "</td><td>" + years(r.tenure_at_exit) + "</td></tr>";
			}).join("") + "</tbody></table></div>";
	}

	function renderDetail(d) {
		var o = d.opening || {};
		els.drawerTitle.textContent = o.job_title || o.name || "";
		els.drawerSub.textContent = (o.name || "") + " · " + (o.status || "");
		var html = block("Opening", [
			["Opening", link("job-opening", o.name, o.name)], ["Status", H.dash(o.status)], ["Company", H.dash(o.company)],
			["Department", H.dash(o.department)], ["Designation", H.dash(o.designation)], ["Vacancies", H.esc(num(o.vacancies))],
			["Posted", date(o.posted_on)], ["Closes", date(o.closes_on)], ["Closed", date(o.closed_on)],
		]);
		var r = d.requisition;
		html += r
			? block("Requisition", [
				["Requisition", link("job-requisition", r.name)], ["Status", H.dash(r.status)], ["Positions", H.esc(num(r.no_of_positions))],
				["Requested by", H.dash(r.requested_by_name)], ["Posted", date(r.posting_date)], ["Expected by", date(r.expected_by)],
				["Completed", date(r.completed_on)],
			])
			: '<div class="lv-block"><h3 class="lv-block__title">Requisition</h3><div class="pagehead__sub">No linked requisition.</div></div>';
		html += (d.stages || []).map(stageBlock).join("") + poolBlock(d.rehire_pool || [], d.rehire_total);
		els.drawerBody.innerHTML = html;
	}

	function openDetail(name, trigger) {
		var id = ++state.detailId;
		state.lastFocus = trigger || document.activeElement;
		els.drawerTitle.textContent = name;
		els.drawerSub.textContent = "";
		els.drawerBody.innerHTML = "";
		els.drawerEmpty.hidden = true;
		els.backdrop.hidden = false;
		els.drawerClose.focus();
		H.apiCall("hr_dashboard_recruitment.get_opening_detail", { name: name })
			.then(function (d) {
				if (id !== state.detailId) return;
				renderDetail(d || {});
			})
			.catch(function () {
				if (id !== state.detailId) return;
				els.drawerEmpty.textContent = "Could not load this opening. Please try again.";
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
		root.id = "hrr-section";
		els = {
			subtitle: $("hrr-subtitle"), company: $("hrr-company"), department: $("hrr-department"), designation: $("hrr-designation"),
			opening: $("hrr-opening"), from: $("hrr-from"), to: $("hrr-to"), dateError: $("hrr-date-error"), clear: $("hrr-clear"),
			cards: $("hrr-cards"), charts: $("hrr-charts"), watch: $("hrr-watch"),
			body: $("hrr-body"), empty: $("hrr-empty"), openingsTotal: $("hrr-openings-total"), staffingBody: $("hrr-staffing-body"),
			prev: $("hrr-prev"), next: $("hrr-next"), pageLabel: $("hrr-page-label"),
			backdrop: $("hrr-drawer-backdrop"), drawerTitle: $("hrr-drawer-title"), drawerSub: $("hrr-drawer-sub"),
			drawerBody: $("hrr-drawer-body"), drawerEmpty: $("hrr-drawer-empty"), drawerClose: $("hrr-drawer-close"),
		};
		buildCards();
		buildCharts();
		buildWatch();

		SCOPED.forEach(function (k) { els[k].addEventListener("change", reload); });
		[els.from, els.to].forEach(function (el) {
			H.attachDatePicker(el);
			el.addEventListener("change", onDateChange);
			el.addEventListener("keydown", function (e) {
				if (e.key === "Enter") { e.preventDefault(); onDateChange({ target: el }); }
			});
		});
		els.company.addEventListener("change", onCompanyChange);
		els.clear.addEventListener("click", clearFilters);
		els.prev.addEventListener("click", function () { loadOpenings(Math.max(0, state.start - PAGE_LENGTH)); });
		els.next.addEventListener("click", function () { loadOpenings(state.start + PAGE_LENGTH); });
		Array.prototype.forEach.call(document.querySelectorAll("#hrr-filters .hra-chip"), function (b) {
			b.addEventListener("click", function () { setChip(b.getAttribute("data-chip")); reload(); });
		});
		els.body.addEventListener("click", function (e) {
			if (e.target.closest && e.target.closest("a")) return;
			var tr = e.target.closest ? e.target.closest("tr[data-opening]") : null;
			if (tr) openDetail(tr.getAttribute("data-opening"), tr);
		});
		els.body.addEventListener("keydown", function (e) {
			if (e.key !== "Enter" && e.key !== " ") return;
			if (e.target.tagName !== "TR") return;
			e.preventDefault();
			openDetail(e.target.getAttribute("data-opening"), e.target);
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
		applyScopedOptions({});

		H.apiCall("hr_dashboard_recruitment.get_recruitment_filter_options")
			.then(function (o) {
				o = o || {};
				H.populateSelect(els.company, o.companies, "All Companies");
				applyScopedOptions(o);
			})
			.catch(function () {
				state.optionsFailed = true;
				refreshSubtitle();
			})
			.then(reload);
	}

	H.registerSection("recruitment", { init: init });
})();
