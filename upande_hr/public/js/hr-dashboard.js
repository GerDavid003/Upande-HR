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

	function formatDate(value) {
		if (!value) return "–";
		var d = new Date(value);
		if (isNaN(d.getTime())) return esc(value);
		return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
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
