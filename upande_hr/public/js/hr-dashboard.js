(function () {
	"use strict";

	var NOT_ASSIGNED = "__not_assigned__";
	var DEFAULT_KEY = "employees";
	var KEYS = ["overview", "employees", "leave-balances", "leave", "attendance", "recruitment", "tenure"];
	var sections = {};
	var initialised = {};

	function esc(value) {
		if (value === null || value === undefined) return "";
		return String(value)
			.replace(/&/g, "&amp;")
			.replace(/</g, "&lt;")
			.replace(/>/g, "&gt;")
			.replace(/"/g, "&quot;");
	}

	function dash(value) {
		return value ? esc(value) : "–";
	}

	function pad2(n) {
		return (n < 10 ? "0" : "") + n;
	}

	function validYmd(y, m, d) {
		if (!(y >= 1 && m >= 1 && m <= 12 && d >= 1)) return false;
		var leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
		var days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1];
		return d <= days;
	}

	// ISO "YYYY-MM-DD" (or "YYYY-MM-DD HH:MM:SS") -> "dd-mm-yyyy". Parsed as text, not via Date.
	function formatDate(value) {
		if (!value) return "–";
		var m = /^(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?$/.exec(String(value).trim());
		if (!m) return esc(value);
		return m[3] + "-" + m[2] + "-" + m[1];
	}

	// "dd-mm-yyyy" (also d-m-yyyy, "/" or "." separators) -> "YYYY-MM-DD", or null if invalid.
	function parseDate(text) {
		var m = /^(\d{1,2})[-\/.](\d{1,2})[-\/.](\d{4})$/.exec(String(text === null || text === undefined ? "" : text).trim());
		if (!m) return null;
		var d = Number(m[1]), mo = Number(m[2]), y = Number(m[3]);
		if (!validYmd(y, mo, d)) return null;
		return String(y).padStart(4, "0") + "-" + pad2(mo) + "-" + pad2(d);
	}

	// Wrap a dd-mm-yyyy text input with a calendar button + hidden native date input.
	// Picking a date writes dd-mm-yyyy into the text field and dispatches a bubbling
	// "change" event on it (the same event typing + blur fires), so sections reload as usual.
	function attachDatePicker(text) {
		if (!text || text.getAttribute("data-hrd-datepick")) return;
		text.setAttribute("data-hrd-datepick", "1");
		var wrap = document.createElement("span");
		wrap.className = "hrd-datepick";
		text.parentNode.insertBefore(wrap, text);
		wrap.appendChild(text);
		var native = document.createElement("input");
		native.type = "date";
		native.className = "hrd-datepick__native";
		native.tabIndex = -1;
		native.setAttribute("aria-hidden", "true");
		native.setAttribute("tabindex", "-1");
		var btn = document.createElement("button");
		btn.type = "button";
		btn.className = "hrd-datepick__btn";
		btn.setAttribute("aria-label", "Open calendar");
		btn.innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 9.5h17M8 3v4M16 3v4"/></svg>';
		wrap.appendChild(native);
		wrap.appendChild(btn);
		function open() {
			native.value = parseDate(text.value) || "";
			try {
				if (typeof native.showPicker === "function") native.showPicker();
				else { native.focus(); native.click(); }
			} catch (e) {
				try { native.focus(); native.click(); } catch (e2) { /* no picker available */ }
			}
		}
		text.addEventListener("click", open);
		btn.addEventListener("click", function (e) { e.preventDefault(); open(); });
		native.addEventListener("change", function () {
			if (!native.value) return;
			text.value = formatDate(native.value);
			text.dispatchEvent(new Event("change", { bubbles: true }));
		});
	}

	function statusPill(status) {
		var cls = "status-" + String(status || "").toLowerCase();
		return '<span class="pill ' + esc(cls) + '">' + esc(status) + "</span>";
	}

	function debounce(fn, wait) {
		var timer;
		return function () {
			var args = arguments;
			clearTimeout(timer);
			timer = setTimeout(function () { fn.apply(null, args); }, wait);
		};
	}

	// method is relative to "upande_hr.api." e.g. "hr_dashboard_employees.get_employees"
	function apiCall(method, params) {
		params = params || {};
		var query = Object.keys(params)
			.filter(function (k) { return params[k] !== undefined && params[k] !== null && params[k] !== ""; })
			.map(function (k) { return encodeURIComponent(k) + "=" + encodeURIComponent(params[k]); })
			.join("&");
		var url = "/api/method/upande_hr.api." + method + (query ? "?" + query : "");
		return fetch(url, { headers: { "X-Frappe-CSRF-Token": window.csrf_token || "" } })
			.then(function (res) {
				if (!res.ok) throw new Error("Request failed: " + res.status);
				return res.json();
			})
			.then(function (body) { return body.message; });
	}

	function populateSelect(select, options, placeholder, notAssignedValue) {
		var current = select.value;
		select.innerHTML = "";
		function add(value, label) {
			var el = document.createElement("option");
			el.value = value;
			el.textContent = label;
			select.appendChild(el);
		}
		add("", placeholder);
		if (notAssignedValue) add(notAssignedValue, "Not assigned");
		(options || []).forEach(function (opt) { add(opt, opt); });
		var values = Array.prototype.map.call(select.options, function (o) { return o.value; });
		if (current && values.indexOf(current) !== -1) select.value = current;
	}

	function registerSection(key, section) {
		sections[key] = section;
		// If the router already showed this section before it registered, init now.
		var root = sectionRoot(key);
		if (root && !root.hidden && !initialised[key]) runInit(key);
	}

	function sectionRoot(key) {
		return document.querySelector('.dash-section[data-section="' + key + '"]');
	}

	function runInit(key) {
		var section = sections[key];
		var root = sectionRoot(key);
		if (!section || !root || initialised[key]) return;
		initialised[key] = true;
		if (typeof section.init === "function") section.init(root);
	}

	function currentKey() {
		var key = (window.location.hash || "").replace(/^#/, "");
		return KEYS.indexOf(key) !== -1 ? key : DEFAULT_KEY;
	}

	function route() {
		var key = currentKey();
		Array.prototype.forEach.call(document.querySelectorAll(".dash-section"), function (el) {
			el.hidden = el.getAttribute("data-section") !== key;
		});
		Array.prototype.forEach.call(document.querySelectorAll("[data-nav]"), function (a) {
			a.classList.toggle("on", a.getAttribute("data-nav") === key);
		});
		runInit(key);
	}

	window.HRDash = {
		NOT_ASSIGNED: NOT_ASSIGNED,
		esc: esc,
		dash: dash,
		formatDate: formatDate,
		parseDate: parseDate,
		attachDatePicker: attachDatePicker,
		statusPill: statusPill,
		debounce: debounce,
		apiCall: apiCall,
		populateSelect: populateSelect,
		registerSection: registerSection,
	};

	document.addEventListener("DOMContentLoaded", function () {
		var emailEl = document.getElementById("topbar-user");
		var avatarEl = document.getElementById("topbar-avatar");
		if (emailEl && avatarEl) {
			var email = emailEl.textContent.trim();
			avatarEl.textContent = email.split("@")[0].split(/[._-]/).map(function (p) { return p[0] || ""; }).slice(0, 2).join("").toUpperCase();
		}
		if (!document.querySelector(".dash-section")) return; // access-denied state
		window.addEventListener("hashchange", route);
		route();
	});
})();
