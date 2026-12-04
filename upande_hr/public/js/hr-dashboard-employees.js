// Stub: Task 4 replaces this with the Employees section.
(function () {
	"use strict";
	if (!window.HRDash) return;
	window.HRDash.registerSection("employees", {
		init: function (root) {
			root.innerHTML = '<div class="card"><div class="empty-state">Loading…</div></div>';
		},
	});
})();
