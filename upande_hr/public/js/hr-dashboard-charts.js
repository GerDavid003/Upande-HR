(function () {
	"use strict";

	var HRDash = window.HRDash;
	var NS = "http://www.w3.org/2000/svg";
	var BAR_H = 18;
	var BAR_GAP = 2;
	var RADIUS = 4;
	var CHAR_W = 6.2; // approx glyph width at 11px, for label truncation
	var states = typeof WeakMap === "function" ? new WeakMap() : null;

	function svgEl(name, attrs, parent) {
		var node = document.createElementNS(NS, name);
		Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
		if (parent) parent.appendChild(node);
		return node;
	}

	function text(parent, x, y, str, anchor) {
		var t = svgEl("text", { x: x, y: y, "text-anchor": anchor || "start", "class": "hrd-chart__text" }, parent);
		t.textContent = str;
		return t;
	}

	function truncate(label, maxPx) {
		label = String(label === null || label === undefined ? "" : label);
		var max = Math.max(1, Math.floor(maxPx / CHAR_W));
		return label.length > max ? label.slice(0, Math.max(1, max - 1)) + "…" : label;
	}

	function defaultFormat(n) {
		return Number(n).toLocaleString("en-US", { maximumFractionDigits: 2 });
	}

	function pctStr(p) {
		return Number(p).toFixed(1);
	}

	// Axis ticks from 0: step from {1,2,2.5,5} x 10^k, smallest with <= 5 intervals;
	// integer data never gets a fractional step. Axis max = last tick >= data max.
	function ticks(max, allInteger) {
		if (!(max > 0)) return [0, 1];
		var mults = [1, 2, 2.5, 5];
		for (var k = Math.floor(Math.log(max) / Math.LN10) - 2; k < 400; k++) {
			for (var m = 0; m < mults.length; m++) {
				var step = Math.round(mults[m] * Math.pow(10, k) * 1e10) / 1e10;
				if (allInteger && (step < 1 || step !== Math.floor(step))) continue;
				var n = Math.ceil(max / step - 1e-9);
				if (n <= 5) {
					var out = [];
					for (var i = 0; i <= Math.max(1, n); i++) out.push(Math.round(i * step * 1e10) / 1e10);
					return out;
				}
			}
		}
		return [0, 1];
	}

	function exactFmt(n) {
		return Number(n).toLocaleString("en-US", { maximumFractionDigits: 10 });
	}

	function allInts(rows) {
		return rows.every(function (r) { return Number(r.value) === Math.floor(Number(r.value)); });
	}

	// Path for a bar anchored to its baseline: only the data end is rounded.
	// dir: "right" (hbar) or "up" (column). (x, y, w, h) is the bar's bounding box.
	function barPath(x, y, w, h, dir) {
		if (dir === "right") {
			var r = Math.min(RADIUS, w, h / 2);
			return "M" + x + "," + y + " H" + (x + w - r) + " A" + r + "," + r + " 0 0 1 " + (x + w) + "," + (y + r) +
				" V" + (y + h - r) + " A" + r + "," + r + " 0 0 1 " + (x + w - r) + "," + (y + h) + " H" + x + " Z";
		}
		var c = Math.min(RADIUS, h, w / 2);
		return "M" + x + "," + (y + h) + " V" + (y + c) + " A" + c + "," + c + " 0 0 1 " + (x + c) + "," + y +
			" H" + (x + w - c) + " A" + c + "," + c + " 0 0 1 " + (x + w) + "," + (y + c) + " V" + (y + h) + " Z";
	}

	function hasData(rows) {
		return (rows || []).some(function (r) { return Number(r.value) > 0; });
	}

	function tableHtml(rows, opts, withPct) {
		var esc = HRDash.esc;
		var html = '<table class="roster">';
		if (opts.tableCaption) html += "<caption>" + esc(opts.tableCaption) + "</caption>";
		html += "<thead><tr><th>Label</th><th>Value</th>" + (withPct ? "<th>%</th>" : "") + "</tr></thead><tbody>";
		rows.forEach(function (r) {
			html += "<tr><td>" + esc(r.label) + (r.note ? " (" + esc(r.note) + ")" : "") + "</td><td>" + esc(opts.fmt(r.value)) + "</td>" +
				(withPct ? "<td>" + esc(r.pct === undefined || r.pct === null ? "" : pctStr(r.pct) + "%") + "</td>" : "") + "</tr>";
		});
		return html + "</tbody></table>";
	}

	// Shared lifecycle: render shell, empty state, table toggle, resize re-render.
	// draw(ctx) builds the svg into ctx.svg and wires marks via ctx.mark().
	function mount(el, rows, opts, kind, draw, withPct) {
		if (!el) return;
		opts = opts || {};
		rows = rows || [];
		opts.fmt = opts.valueFormat || defaultFormat;

		var prev = states && states.get(el);
		if (prev) prev.dispose();

		var state = { asTable: !!(prev && prev.asTable), width: 0 };
		var observer = null;
		state.dispose = function () {
			if (observer) observer.disconnect();
		};
		if (states) states.set(el, state);

		function render() {
			el.innerHTML = "";
			if (!(opts._has || hasData)(rows)) {
				var empty = document.createElement("div");
				empty.className = "empty-state";
				empty.textContent = opts.emptyText || "No data for this selection";
				el.appendChild(empty);
				return;
			}
			var wrap = document.createElement("div");
			wrap.className = "hrd-chart hrd-chart--" + kind;
			var bar = document.createElement("div");
			bar.className = "hrd-chart__bar";
			var toggle = document.createElement("button");
			toggle.type = "button";
			toggle.className = "hrd-chart__toggle";
			bar.appendChild(toggle);
			var box = document.createElement("div");
			box.className = "hrd-chart__box";
			var tableBox = document.createElement("div");
			tableBox.className = "hrd-chart__table";
			tableBox.innerHTML = typeof withPct === "function" ? withPct(rows, opts) : tableHtml(rows, opts, withPct);
			wrap.appendChild(bar);
			wrap.appendChild(box);
			wrap.appendChild(tableBox);
			el.appendChild(wrap);

			function sync() {
				box.hidden = state.asTable;
				tableBox.hidden = !state.asTable;
				toggle.textContent = state.asTable ? "View as chart" : "View as table";
			}
			toggle.addEventListener("click", function () { state.asTable = !state.asTable; sync(); });
			sync();

			var width = Math.max(240, Math.round(el.clientWidth || 600));
			state.width = el.clientWidth;
			var tip = document.createElement("div");
			tip.className = "hrd-chart__tip";
			tip.hidden = true;
			var svg = svgEl("svg", { "class": "hrd-chart__svg", role: "group", "aria-label": opts.tableCaption || "Chart" });
			box.appendChild(svg);
			box.appendChild(tip);

			var marks = [];
			var ctx = {
				svg: svg, width: width, rows: rows, opts: opts, fmt: opts.fmt, setActive: null,
				// Register a transparent hit target for row i, covering its full band.
				mark: function (i, x, y, w, h, tipHtml) {
					var r = rows[i];
					var hit = svgEl("rect", {
						x: x, y: y, width: Math.max(0, w), height: h, fill: "transparent",
						"class": "hrd-chart__hit", tabindex: "0",
						role: opts.onClick ? "button" : "img",
						"aria-label": r.aria || (r.label + ": " + opts.fmt(r.value) + (r.pct !== undefined && r.pct !== null ? " (" + pctStr(r.pct) + "%)" : ""))
					}, svg);
					if (opts.onClick) hit.style.cursor = "pointer";
					function show(cx, cy) {
						ctx.setActive(i);
						tip.innerHTML = tipHtml;
						tip.hidden = false;
						var br = box.getBoundingClientRect();
						var left = Math.min(Math.max(cx - br.left, 0), Math.max(0, br.width - tip.offsetWidth));
						var top = cy - br.top - tip.offsetHeight - 8;
						tip.style.left = left + "px";
						tip.style.top = Math.max(0, top) + "px";
					}
					function hide() { ctx.setActive(-1); tip.hidden = true; }
					hit.addEventListener("mouseenter", function (e) { show(e.clientX, e.clientY); });
					hit.addEventListener("mousemove", function (e) { show(e.clientX, e.clientY); });
					hit.addEventListener("mouseleave", hide);
					hit.addEventListener("focus", function () {
						var b = hit.getBoundingClientRect();
						show(b.left + b.width / 2, b.top);
					});
					hit.addEventListener("blur", hide);
					if (opts.onClick) {
						hit.addEventListener("click", function () { opts.onClick(r); });
						hit.addEventListener("keydown", function (e) {
							if (e.key === "Enter") { e.preventDefault(); opts.onClick(r); }
						});
					}
					marks.push(hit);
				}
			};
			draw(ctx);
		}

		render();

		if (typeof ResizeObserver === "function") {
			var onResize = HRDash.debounce(function () {
				if (Math.abs(el.clientWidth - state.width) >= 1 && states && states.get(el) === state) render();
			}, 120);
			observer = new ResizeObserver(onResize);
			observer.observe(el);
		}
	}

	function tipRow(r, fmt) {
		var esc = HRDash.esc;
		return "<strong>" + esc(r.label) + "</strong><br>" + esc(fmt(r.value)) +
			(r.pct !== undefined && r.pct !== null ? " · " + esc(pctStr(r.pct)) + "%" : "") +
			(r.note ? "<br>" + esc(r.note) : "");
	}

	function setSvg(svg, w, h) {
		svg.setAttribute("viewBox", "0 0 " + w + " " + h);
		svg.setAttribute("width", "100%");
		svg.style.height = "auto";
		svg.style.maxWidth = w + "px";
	}

	function hbar(el, rows, opts) {
		mount(el, rows, opts, "hbar", function (ctx) {
			var W = ctx.width, band = BAR_H + BAR_GAP, padR = 64;
			var labelW = Math.min(180, Math.round(W * 0.38));
			var H = rows.length * band;
			var max = Math.max.apply(null, rows.map(function (r) { return Number(r.value) || 0; }));
			var topIdx = rows.map(function (r) { return Number(r.value) || 0; }).indexOf(max);
			var plotW = Math.max(20, W - labelW - padR);
			setSvg(ctx.svg, W, H);
			var bars = [], vals = [];
			rows.forEach(function (r, i) {
				var y = i * band, v = Number(r.value) || 0;
				var w = v > 0 ? Math.max(2, Math.round((v / max) * plotW)) : 0;
				var lab = text(ctx.svg, labelW - 8, y + BAR_H / 2 + 4, truncate(r.label, labelW - 12), "end");
				var t = svgEl("title", {}, lab);
				t.textContent = r.label;
				var path = null;
				if (w > 0) {
					path = svgEl("path", { d: barPath(labelW, y, w, BAR_H, "right"), "class": "hrd-chart__mark" }, ctx.svg);
				}
				var vt = text(ctx.svg, labelW + w + 6, y + BAR_H / 2 + 4, ctx.fmt(v), "start");
				vt.setAttribute("class", "hrd-chart__text hrd-chart__val hrd-chart__halo");
				bars.push(path);
				vals.push(vt);
			});
			ctx.setActive = function (a) {
				bars.forEach(function (p, i) {
					if (p) p.style.fillOpacity = a === i ? 1 : 0.85;
				});
				vals.forEach(function (v, i) { v.style.display = (i === a || i === topIdx) ? "" : "none"; });
			};
			ctx.setActive(-1);
			rows.forEach(function (r, i) { ctx.mark(i, 0, i * band, W, band, tipRow(r, ctx.fmt)); });
		});
	}

	function axisY(ctx, left, top, plotH, tk) {
		var n = tk.length - 1;
		tk.forEach(function (t, k) {
			var y = top + plotH - (plotH * k) / n;
			svgEl("line", { x1: left, x2: ctx.width - 8, y1: y, y2: y, "class": "hrd-chart__grid" }, ctx.svg);
			text(ctx.svg, left - 6, y + 4, exactFmt(t), "end");
		});
	}

	function column(el, rows, opts) {
		mount(el, rows, opts, "column", function (ctx) {
			var W = ctx.width, H = 220, left = 40, bottom = 26;
			var markers = (opts && opts.markers) || [];
			var top = markers.length ? 34 : 12;
			var plotW = W - left - 8, plotH = H - top - bottom;
			var tk = ticks(Math.max.apply(null, rows.map(function (r) { return Number(r.value) || 0; })), allInts(rows)), max = tk[tk.length - 1];
			setSvg(ctx.svg, W, H);
			axisY(ctx, left, top, plotH, tk);
			var band = plotW / rows.length;
			var bw = Math.max(2, Math.min(band - BAR_GAP, 36));
			var bars = [];
			// When full labels would collide, show every k-th one at full text.
			var longest = Math.max.apply(null, rows.map(function (r) { return String(r.label).length; }));
			var labelStep = Math.max(1, Math.ceil((longest * CHAR_W + 8) / band));
			rows.forEach(function (r, i) {
				var v = Number(r.value) || 0, h = v > 0 ? Math.max(2, Math.round((v / max) * plotH)) : 0;
				var x = left + i * band + (band - bw) / 2;
				bars.push(h > 0 ? svgEl("path", { d: barPath(x, top + plotH - h, bw, h, "up"), "class": "hrd-chart__mark" }, ctx.svg) : null);
				if (i % labelStep === 0) {
					var lab = text(ctx.svg, left + i * band + band / 2, H - 8, labelStep > 1 ? (r.label == null ? "" : String(r.label)) : truncate(r.label, band - 4), "middle");
					var t = svgEl("title", {}, lab);
					t.textContent = r.label;
				}
			});
			// Dashed rule at the centre of the band labelled marker.at; unknown labels are ignored.
			var staggered = 0;
			markers.forEach(function (m) {
				var idx = -1;
				rows.forEach(function (r, i) { if (idx < 0 && r.label === m.at) idx = i; });
				if (idx < 0) return;
				var x = left + idx * band + band / 2;
				svgEl("line", { x1: x, x2: x, y1: top - 4, y2: top + plotH, "class": "hrd-chart__marker" }, ctx.svg);
				var anchor = x > W - 70 ? "end" : (x < left + 50 ? "start" : "middle");
				// Keep the label inside the chart edges and no wider than the plot.
				var avail = anchor === "middle" ? 2 * Math.min(x, W - x) : (anchor === "start" ? W - x : x);
				var lt = text(ctx.svg, x, 12 + (staggered++ % 2) * 12, truncate(m.label, Math.max(40, Math.min(avail, plotW))), anchor);
				var lt2 = svgEl("title", {}, lt);
				lt2.textContent = m.label;
				lt.setAttribute("class", "hrd-chart__text hrd-chart__marker-label");
			});
			ctx.setActive = function (a) {
				bars.forEach(function (p, i) { if (p) p.style.fillOpacity = a === i ? 1 : 0.85; });
			};
			ctx.setActive(-1);
			rows.forEach(function (r, i) { ctx.mark(i, left + i * band, top, band, plotH + bottom, tipRow(r, ctx.fmt)); });
		});
	}

	function line(el, points, opts) {
		mount(el, points, opts, "line", function (ctx) {
			var W = ctx.width, H = 220, left = 40, top = 16, bottom = 26, right = 28;
			var plotW = W - left - right, plotH = H - top - bottom, n = points.length;
			var tk = ticks(Math.max.apply(null, points.map(function (p) { return Number(p.value) || 0; })), allInts(points)), max = tk[tk.length - 1];
			setSvg(ctx.svg, W, H);
			axisY(ctx, left, top, plotH, tk);
			function px(i) { return n === 1 ? left + plotW / 2 : left + (plotW * i) / (n - 1); }
			function py(v) { return top + plotH - ((Number(v) || 0) / max) * plotH; }
			svgEl("path", {
				d: points.map(function (p, i) { return (i ? "L" : "M") + px(i) + "," + py(p.value); }).join(" "),
				"class": "hrd-chart__line", fill: "none"
			}, ctx.svg);
			var step = Math.ceil(n / 8);
			points.forEach(function (p, i) {
				if (i % step === 0) { // thin ticks to <= 8 labels
					text(ctx.svg, px(i), H - 8, truncate(p.label, Math.max(40, plotW / Math.min(n, 8))), "middle");
				}
			});
			var last = n - 1;
			// Label on the side with room: above in the lower half of the plot, below otherwise.
			var lastY = py(points[last].value);
			var ly = lastY > top + plotH / 2 ? lastY - 10 : lastY + 16;
			ly = Math.max(top + 10, Math.min(top + plotH - 3, ly));
			var lv = text(ctx.svg, px(last) - 4, ly, ctx.fmt(points[last].value), "end");
			lv.setAttribute("class", "hrd-chart__text hrd-chart__val hrd-chart__halo");
			var dot = svgEl("circle", { r: 5, "class": "hrd-chart__dot", style: "display:none" }, ctx.svg);
			ctx.setActive = function (a) {
				if (a < 0) { dot.style.display = "none"; return; }
				dot.setAttribute("cx", px(a));
				dot.setAttribute("cy", py(points[a].value));
				dot.style.display = "";
			};
			var bandW = n === 1 ? plotW : plotW / (n - 1);
			points.forEach(function (p, i) {
				var x0 = Math.max(0, px(i) - bandW / 2), x1 = Math.min(W, px(i) + bandW / 2);
				ctx.mark(i, x0, top, x1 - x0, plotH + bottom, tipRow(p, ctx.fmt));
			});
		});
	}

	function funnel(el, steps, opts) {
		mount(el, steps, opts, "funnel", function (ctx) {
			var W = ctx.width, band = 36, labelW = Math.min(160, Math.round(W * 0.3));
			var valTexts = steps.map(function (s) {
				return ctx.fmt(Number(s.value) || 0) + (s.pct !== undefined && s.pct !== null ? " \u00b7 " + pctStr(s.pct) + "%" : "");
			});
			// Reserve the estimated (bold) label width so the value/pct text is never clipped.
			var valW = Math.ceil(Math.max.apply(null, valTexts.map(function (t) { return t.length; })) * (CHAR_W + 0.8)) + 14;
			var plotW = Math.max(40, W - labelW - valW), H = steps.length * band;
			var max = Math.max.apply(null, steps.map(function (s) { return Number(s.value) || 0; }));
			setSvg(ctx.svg, W, H);
			var bars = [];
			steps.forEach(function (s, i) {
				var y = i * band, cy = y + band / 2, v = Number(s.value) || 0;
				var w = Math.round((v / max) * plotW);
				var lab = text(ctx.svg, 0, cy + 4, truncate(s.label, labelW - 8), "start");
				var t = svgEl("title", {}, lab);
				t.textContent = s.label;
				bars.push(w > 0 ? svgEl("rect", {
					x: labelW + (plotW - w) / 2, y: cy - BAR_H / 2, width: w, height: BAR_H, rx: RADIUS, "class": "hrd-chart__mark"
				}, ctx.svg) : null);
				var vt = text(ctx.svg, labelW + plotW + 10, cy + 4, valTexts[i], "start");
				vt.setAttribute("class", "hrd-chart__text hrd-chart__val hrd-chart__halo");
			});
			ctx.setActive = function (a) {
				bars.forEach(function (p, i) { if (p) p.style.fillOpacity = a === i ? 1 : 0.85; });
			};
			ctx.setActive(-1);
			steps.forEach(function (s, i) { ctx.mark(i, 0, i * band, W, band, tipRow(s, ctx.fmt)); });
		}, true);
	}

	var uid = 0;
	var MINUS = "−";

	function signed(n) {
		n = Number(n) || 0;
		return (n > 0 ? "+" : n < 0 ? MINUS : "") + exactFmt(Math.abs(n));
	}

	function legendHtml(items) {
		var esc = HRDash.esc;
		return items.map(function (it) {
			return '<span class="hrd-chart__legend-item"><span class="hrd-chart__swatch ' + it.cls + '"></span>' + esc(it.label) + "</span>";
		}).join("");
	}

	function addLegend(ctx, items) {
		var lg = document.createElement("div");
		lg.className = "hrd-chart__legend";
		lg.innerHTML = legendHtml(items);
		ctx.svg.parentNode.insertBefore(lg, ctx.svg);
	}

	// Rows shaped for mount: value/label for hit targets, orig for callbacks.
	function withOrig(opts) {
		var o = {};
		Object.keys(opts || {}).forEach(function (k) { o[k] = opts[k]; });
		if (opts && opts.onClick) o.onClick = function (r) { opts.onClick(r.orig); };
		return o;
	}

	function segClass(key) {
		return "hrd-chart__seg--" + (key === "female" || key === "male" || key === "not_recorded" ? key : "other");
	}

	function stackedHbar(el, rows, opts) {
		opts = opts || {};
		var share = opts.mode === "share";
		var esc = HRDash.esc;
		rows = rows || [];
		var keys = [], keyLabel = {};
		rows.forEach(function (r) {
			(r.segments || []).forEach(function (sg) {
				if (keyLabel[sg.key] === undefined) { keys.push(sg.key); keyLabel[sg.key] = sg.label; }
			});
		});
		function segOf(r, k) {
			var v = 0;
			(r.segments || []).forEach(function (sg) { if (sg.key === k) v = Number(sg.value) || 0; });
			return v;
		}
		function pct(v, total) { return total > 0 ? (v / total) * 100 : 0; }
		var adapted = rows.map(function (r) {
			var total = Number(r.total) || 0;
			return {
				label: r.label, value: total, orig: r,
				aria: r.label + ": " + (r.segments || []).map(function (sg) {
					return sg.label + " " + defaultFormat(sg.value) + " (" + pctStr(pct(Number(sg.value) || 0, total)) + "%)";
				}).join(", ") + "; total " + defaultFormat(total)
			};
		});
		var o = withOrig(opts);
		var fmt = opts.valueFormat || defaultFormat;
		o.fmt = fmt;
		function table(rs, op) {
			var html = '<table class="roster">';
			if (op.tableCaption) html += "<caption>" + esc(op.tableCaption) + "</caption>";
			html += "<thead><tr><th>Label</th>" + keys.map(function (k) { return "<th>" + esc(keyLabel[k]) + "</th>"; }).join("") +
				"<th>Total</th>" + (keys.length ? "<th>" + esc(keyLabel[keys[0]]) + " %</th>" : "") + "</tr></thead><tbody>";
			rs.forEach(function (a) {
				var r = a.orig, total = a.value;
				html += "<tr><td>" + esc(r.label) + "</td>" + keys.map(function (k) { return "<td>" + esc(fmt(segOf(r, k))) + "</td>"; }).join("") +
					"<td>" + esc(fmt(total)) + "</td>" +
					(keys.length ? "<td>" + esc(pctStr(pct(segOf(r, keys[0]), total)) + "%") + "</td>" : "") + "</tr>";
			});
			return html + "</tbody></table>";
		}
		mount(el, adapted, o, "stacked", function (ctx) {
			var W = ctx.width, band = BAR_H + BAR_GAP + 4, padR = share ? 8 : 64;
			var labelW = Math.min(180, Math.round(W * 0.38));
			var H = adapted.length * band;
			var max = Math.max.apply(null, adapted.map(function (a) { return a.value; }));
			var plotW = Math.max(20, W - labelW - padR);
			setSvg(ctx.svg, W, H);
			if (opts.legend) {
				addLegend(ctx, keys.map(function (k) { return { cls: segClass(k), label: keyLabel[k] }; }));
			}
			var groups = [];
			adapted.forEach(function (a, i) {
				var r = a.orig, y = i * band + 2, total = a.value;
				var lab = text(ctx.svg, labelW - 8, y + BAR_H / 2 + 4, truncate(r.label, labelW - 12), "end");
				svgEl("title", {}, lab).textContent = r.label;
				var g = svgEl("g", { "class": "hrd-chart__stack" }, ctx.svg);
				groups.push(g);
				var barW = total > 0 ? (share ? plotW : Math.max(2, Math.round((total / max) * plotW))) : 0;
				var x = labelW;
				keys.forEach(function (k) {
					var v = segOf(r, k);
					if (!(v > 0) || !(total > 0)) return;
					var w = (v / total) * barW;
					svgEl("rect", { x: x, y: y, width: w, height: BAR_H, "class": "hrd-chart__seg " + segClass(k) }, g);
					var str = share ? pctStr(pct(v, total)) + "%" : fmt(v);
					if (w >= str.length * CHAR_W + 8) {
						var t = text(g, x + w / 2, y + BAR_H / 2 + 4, str, "middle");
						t.setAttribute("class", "hrd-chart__text hrd-chart__segval " + segClass(k) + "-text");
					}
					x += w;
				});
				if (!share) {
					var vt = text(ctx.svg, labelW + barW + 6, y + BAR_H / 2 + 4, fmt(total), "start");
					vt.setAttribute("class", "hrd-chart__text hrd-chart__val hrd-chart__halo");
				}
				a.tip = "<strong>" + esc(r.label) + "</strong>" + (r.segments || []).map(function (sg) {
					var v = Number(sg.value) || 0;
					return "<br>" + esc(sg.label) + ": " + esc(fmt(v)) + " · " + esc(pctStr(pct(v, total))) + "%";
				}).join("") + "<br>Total: " + esc(fmt(total));
			});
			ctx.setActive = function (act) {
				groups.forEach(function (g, i) { g.style.opacity = act < 0 || act === i ? 1 : 0.55; });
			};
			ctx.setActive(-1);
			adapted.forEach(function (a, i) { ctx.mark(i, 0, i * band, W, band, a.tip); });
		}, table);
	}

	function waterfall(el, steps, opts) {
		opts = opts || {};
		steps = steps || [];
		var esc = HRDash.esc;
		var fmt = opts.valueFormat || defaultFormat;
		// Running sums: totals reset to their value, others move it.
		var run = 0;
		var adapted = steps.map(function (s) {
			var v = Number(s.value) || 0, from, to;
			if (s.kind === "total") { from = 0; to = v; run = v; }
			else { from = run; to = run + v; run = to; }
			return { label: s.label, value: v, kind: s.kind, from: from, to: to, orig: s,
				aria: s.label + ": " + (s.kind === "total" ? fmt(v) : signed(v)) + ", running total " + fmt(to) };
		});
		var o = withOrig(opts);
		o.fmt = fmt;
		o._has = function (rs) { return rs.some(function (a) { return a.value !== 0; }); };
		function valStr(a) { return a.kind === "total" ? fmt(a.value) : signed(a.value); }
		function table(rs, op) {
			var html = '<table class="roster">';
			if (op.tableCaption) html += "<caption>" + esc(op.tableCaption) + "</caption>";
			html += "<thead><tr><th>Step</th><th>Value</th><th>Running total</th></tr></thead><tbody>";
			rs.forEach(function (a) {
				html += "<tr><td>" + esc(a.label) + "</td><td>" + esc(valStr(a)) + "</td><td>" + esc(fmt(a.to)) + "</td></tr>";
			});
			return html + "</tbody></table>";
		}
		mount(el, adapted, o, "waterfall", function (ctx) {
			var W = ctx.width, H = 240, left = 48, top = 22, bottom = 26;
			var plotW = W - left - 8, plotH = H - top - bottom;
			var hi = Math.max.apply(null, adapted.map(function (a) { return Math.max(a.from, a.to, 0); }));
			var tk = ticks(hi, adapted.every(function (a) { return a.value === Math.floor(a.value); })), max = tk[tk.length - 1];
			setSvg(ctx.svg, W, H);
			axisY(ctx, left, top, plotH, tk);
			var id = "hrd-hatch-" + (++uid);
			var defs = svgEl("defs", {}, ctx.svg);
			var pat = svgEl("pattern", { id: id, width: 4, height: 4, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
			svgEl("rect", { width: 4, height: 4, "class": "hrd-chart__hatch-bg" }, pat);
			svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 4, "class": "hrd-chart__hatch-line" }, pat);
			function py(v) { return top + plotH - (Math.max(0, v) / max) * plotH; }
			var n = adapted.length, band = plotW / n;
			var bw = Math.max(4, Math.min(band - 8, 56));
			var longest = Math.max.apply(null, adapted.map(function (a) { return String(a.label).length; }));
			var labelStep = Math.max(1, Math.ceil((longest * CHAR_W + 8) / band));
			var bars = [];
			adapted.forEach(function (a, i) {
				var cx = left + i * band + band / 2;
				var isAdj = a.kind === "adjust";
				var w = isAdj ? Math.max(4, Math.round(bw * 0.4)) : bw;
				var y1 = py(Math.max(a.from, a.to)), y2 = py(Math.min(a.from, a.to));
				var h = Math.max(2, y2 - y1);
				var cls = "hrd-chart__wf hrd-chart__wf--" + (["total", "up", "down", "adjust"].indexOf(a.kind) >= 0 ? a.kind : "up");
				var attrs = { x: cx - w / 2, y: y1, width: w, height: h, "class": cls };
				if (isAdj) attrs.fill = "url(#" + id + ")";
				bars.push(svgEl("rect", attrs, ctx.svg));
				if (i < n - 1) {
					var ny = py(a.to);
					svgEl("line", { x1: cx + w / 2, x2: cx + band - Math.min(bw, 56) / 2, y1: ny, y2: ny, "class": "hrd-chart__marker" }, ctx.svg);
				}
				var vt = text(ctx.svg, cx, Math.max(12, y1 - 5), valStr(a), "middle");
				vt.setAttribute("class", "hrd-chart__text hrd-chart__val hrd-chart__halo");
				if (i % labelStep === 0) {
					var lab = text(ctx.svg, cx, H - 8, labelStep > 1 ? String(a.label) : truncate(a.label, band - 4), "middle");
					svgEl("title", {}, lab).textContent = a.label;
				}
				a.tip = "<strong>" + esc(a.label) + "</strong><br>" + esc(valStr(a)) +
					(a.kind === "total" ? "" : "<br>Running total: " + esc(fmt(a.to)));
			});
			ctx.setActive = function (act) {
				bars.forEach(function (b, i) { b.style.opacity = act < 0 || act === i ? 1 : 0.6; });
			};
			ctx.setActive(-1);
			adapted.forEach(function (a, i) { ctx.mark(i, left + i * band, top, band, plotH + bottom, a.tip); });
		}, table);
	}

	function mirror(el, rows, opts) {
		opts = opts || {};
		rows = rows || [];
		var esc = HRDash.esc;
		var upLabel = opts.upLabel || "Up", downLabel = opts.downLabel || "Down";
		var fmt = opts.valueFormat || defaultFormat;
		var adapted = rows.map(function (r) {
			var up = Number(r.up) || 0, down = Number(r.down) || 0;
			return { label: r.label, value: up + down, up: up, down: down, orig: r,
				aria: r.label + ": " + upLabel + " " + defaultFormat(up) + ", " + downLabel + " " + defaultFormat(down) };
		});
		var o = withOrig(opts);
		o.fmt = fmt;
		function table(rs, op) {
			var html = '<table class="roster">';
			if (op.tableCaption) html += "<caption>" + esc(op.tableCaption) + "</caption>";
			html += "<thead><tr><th>Label</th><th>" + esc(upLabel) + "</th><th>" + esc(downLabel) + "</th></tr></thead><tbody>";
			rs.forEach(function (a) {
				html += "<tr><td>" + esc(a.label) + "</td><td>" + esc(fmt(a.up)) + "</td><td>" + esc(fmt(a.down)) + "</td></tr>";
			});
			return html + "</tbody></table>";
		}
		mount(el, adapted, o, "mirror", function (ctx) {
			var W = ctx.width, H = 260, left = 40, top = 12, bottom = 26;
			var plotW = W - left - 8, plotH = H - top - bottom, half = plotH / 2, mid = top + half;
			var maxV = Math.max.apply(null, adapted.map(function (a) { return Math.max(a.up, a.down); }));
			var tk = ticks(maxV, adapted.every(function (a) { return a.up === Math.floor(a.up) && a.down === Math.floor(a.down); }));
			var max = tk[tk.length - 1], n = tk.length - 1;
			setSvg(ctx.svg, W, H);
			addLegend(ctx, [{ cls: "hrd-chart__seg--up", label: upLabel }, { cls: "hrd-chart__seg--down", label: downLabel }]);
			tk.forEach(function (t, k) {
				[-1, 1].forEach(function (sgn) {
					if (k === 0 && sgn === -1) return;
					var y = mid - sgn * (half * k) / n;
					svgEl("line", { x1: left, x2: W - 8, y1: y, y2: y, "class": k === 0 ? "hrd-chart__axis" : "hrd-chart__grid" }, ctx.svg);
					text(ctx.svg, left - 6, y + 4, exactFmt(t), "end");
				});
			});
			var band = plotW / adapted.length, bw = Math.max(2, Math.min(band - BAR_GAP * 2, 28));
			var longest = Math.max.apply(null, adapted.map(function (a) { return String(a.label).length; }));
			var labelStep = Math.max(1, Math.ceil((longest * CHAR_W + 8) / band));
			var showVals = band >= 30;
			var bars = [];
			adapted.forEach(function (a, i) {
				var x = left + i * band + (band - bw) / 2, cx = left + i * band + band / 2;
				var hu = a.up > 0 ? Math.max(2, Math.round((a.up / max) * half)) : 0;
				var hd = a.down > 0 ? Math.max(2, Math.round((a.down / max) * half)) : 0;
				var pair = [];
				if (hu) {
					pair.push(svgEl("path", { d: barPath(x, mid - hu, bw, hu, "up"), "class": "hrd-chart__seg--up" }, ctx.svg));
					if (showVals) {
						var ut = text(ctx.svg, cx, mid - hu - 4, fmt(a.up), "middle");
						ut.setAttribute("class", "hrd-chart__text hrd-chart__val hrd-chart__halo");
					}
				}
				if (hd) {
					var c = Math.min(RADIUS, hd, bw / 2), y = mid;
					pair.push(svgEl("path", {
						d: "M" + x + "," + y + " V" + (y + hd - c) + " A" + c + "," + c + " 0 0 0 " + (x + c) + "," + (y + hd) +
							" H" + (x + bw - c) + " A" + c + "," + c + " 0 0 0 " + (x + bw) + "," + (y + hd - c) + " V" + y + " Z",
						"class": "hrd-chart__seg--down"
					}, ctx.svg));
					if (showVals) {
						var dt = text(ctx.svg, cx, mid + hd + 12, fmt(a.down), "middle");
						dt.setAttribute("class", "hrd-chart__text hrd-chart__val hrd-chart__halo");
					}
				}
				bars.push(pair);
				if (i % labelStep === 0) {
					var lab = text(ctx.svg, cx, H - 8, labelStep > 1 ? String(a.label) : truncate(a.label, band - 4), "middle");
					svgEl("title", {}, lab).textContent = a.label;
				}
				a.tip = "<strong>" + esc(a.label) + "</strong><br>" + esc(upLabel) + ": " + esc(fmt(a.up)) +
					"<br>" + esc(downLabel) + ": " + esc(fmt(a.down));
			});
			ctx.setActive = function (act) {
				bars.forEach(function (pair, i) { pair.forEach(function (p) { p.style.opacity = act < 0 || act === i ? 1 : 0.6; }); });
			};
			ctx.setActive(-1);
			adapted.forEach(function (a, i) { ctx.mark(i, left + i * band, top, band, plotH + bottom, a.tip); });
		}, table);
	}

	HRDash.charts = { hbar: hbar, column: column, line: line, funnel: funnel, stackedHbar: stackedHbar, waterfall: waterfall, mirror: mirror, _ticks: ticks };
})();
