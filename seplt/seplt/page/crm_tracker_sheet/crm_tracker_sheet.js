// CRM Tracker – one screen for the whole CRM, laid out like the team's Excel
// workbook (CRM Tracker 2026). Every cell edit and every action button saves a
// standard ERPNext document (Lead, Customer, Opportunity, Event, Issue, ToDo,
// Item) through seplt.crm.tracker.

const API = "seplt.crm.tracker.";

frappe.pages["crm-tracker-sheet"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("CRM Tracker"), single_column: true });
	wrapper.crm_tracker = new CRMTracker(page, wrapper);
	frappe.pages["crm-tracker-sheet"].crm_tracker = wrapper.crm_tracker;
};

frappe.pages["crm-tracker-sheet"].on_page_show = function (wrapper) {
	const t = wrapper.crm_tracker;
	if (t && t.ready) t.apply_route();
};

// The sheets are opened from the CRM sidebar (CRM Tracker / CRM Tracker Reports), one route
// each: /desk/crm-tracker-sheet/<sheet>. Moving between them stays on this page, so follow the
// route here as well as on page show.
frappe.router.on("change", () => {
	if (frappe.get_route()[0] !== "crm-tracker-sheet") return;
	const t = frappe.pages["crm-tracker-sheet"].crm_tracker;
	if (t && t.ready) t.apply_route();
});

const SHEETS = [
	{ key: "inquiries", label: __("Inquiry Tracker"), kind: "grid", icon: "📋" },
	{ key: "communications", label: __("Communication Log"), kind: "grid", icon: "💬" },
	{ key: "requests", label: __("Request & Response"), kind: "grid", icon: "📨" },
	{ key: "followups", label: __("Follow-ups Due"), kind: "grid", icon: "⏰" },
	{ key: "customers", label: __("Customer Master"), kind: "grid", icon: "🏢" },
	{ key: "products", label: __("Product Master"), kind: "grid", icon: "📦" },
	{ key: "dashboard", label: __("Dashboard"), kind: "report", icon: "📊" },
	{ key: "daily", label: __("Daily Report"), kind: "report", icon: "📅" },
	{ key: "weekly", label: __("Weekly Report"), kind: "report", icon: "🗓" },
	{ key: "monthly", label: __("Monthly MIS"), kind: "report", icon: "📈" },
	{ key: "product_summary", label: __("Product Summary"), kind: "report", icon: "🧪" },
	{ key: "customer_summary", label: __("Customer Summary"), kind: "report", icon: "👥" },
	{ key: "customer_360", label: __("Customer 360"), kind: "report", icon: "🔎" },
];

class CRMTracker {
	constructor(page, wrapper) {
		this.page = page;
		this.wrapper = $(wrapper);
		this.filters = { market: "", owner: "" };
		this.sheet = "inquiries";
		this.sort = {};
		this.search = "";
		this.cache = {};
		this.make_layout();
		frappe.call(API + "get_boot").then((r) => {
			this.boot = r.message;
			this.filters.date = this.boot.today;
			this.products = this.boot.products;
			this.make_toolbar();
			this.ready = true;
			this.apply_route();
		});
	}

	// ------------------------------------------------------------------ layout
	make_layout() {
		this.page.main.addClass("crm-tracker");
		this.$bar = $(`<div class="ct-bar"></div>`).appendTo(this.page.main);
		this.$help = $(`<div class="ct-help"></div>`).appendTo(this.page.main);
		this.$body = $(`<div class="ct-body"></div>`).appendTo(this.page.main);
		this.page.set_primary_action(__("Log Interaction"), () => this.dialog_log({}), "add");
		this.page.add_inner_button(__("New Inquiry"), () => this.dialog_inquiry({}));
		this.page.add_inner_button(__("New Customer Request"), () => this.dialog_request({}));
		this.page.add_inner_button(__("New Customer / Lead"), () => this.dialog_party());
		this.page.add_menu_item(__("Download current sheet (CSV)"), () => this.download());
		this.page.add_menu_item(__("Import CRM Tracker Excel"), () => this.dialog_import());
		this.page.add_menu_item(__("Print / Save report as PDF"), () => window.print());
		this.page.add_menu_item(__("Refresh"), () => this.refresh());
	}

	make_toolbar() {
		const b = this.boot;
		const opt = (list, all) => [`<option value="">${all}</option>`].concat(list.map((x) => {
			const v = typeof x === "object" ? x.name : x;
			const l = typeof x === "object" ? x.full_name || x.name : x;
			return `<option value="${frappe.utils.escape_html(v)}">${frappe.utils.escape_html(l)}</option>`;
		})).join("");
		this.$bar.html(`
			<div class="ct-filter"><label>${__("Market")}</label><select data-f="market">${opt(["Domestic", "Export"], __("All"))}</select></div>
			<div class="ct-filter"><label>${__("Sales Owner")}</label><select data-f="owner">${opt(b.owners, __("Everyone"))}</select></div>
			<div class="ct-filter ct-date"><label>${__("Report Date")}</label><input type="date" data-f="date" value="${b.today}"></div>
			<div class="ct-filter ct-range"><label>${__("From")}</label><input type="date" data-f="from_date"></div>
			<div class="ct-filter ct-range"><label>${__("To")}</label><input type="date" data-f="to_date"></div>
			<div class="ct-filter ct-group"><label>${__("Stage Group")}</label><select data-f="stage_group">${opt(["Open", "Won", "Lost", "Dormant"], __("All"))}</select></div>
			<div class="ct-filter ct-check ct-pending"><label><input type="checkbox" data-f="pending_only"> ${__("Pending only")}</label></div>
			<div class="ct-filter ct-check ct-planned"><label><input type="checkbox" data-f="include_planned"> ${__("Include planned")}</label></div>
			<div class="ct-filter ct-check ct-attention"><label><input type="checkbox" data-f="needs_attention"> ${__("Needs attention only")}</label></div>
			<div class="ct-filter ct-party"></div>
			<div class="ct-filter ct-search"><label>${__("Search")}</label><input type="text" placeholder="${__("Type to filter rows…")}"></div>
			<div class="ct-new"></div>`);
		this.$bar.find("[data-f]").on("change", (e) => {
			const el = e.currentTarget;
			this.filters[el.dataset.f] = el.type === "checkbox" ? (el.checked ? 1 : 0) : el.value;
			this.refresh();
		});
		this.$bar.find(".ct-search input").on("input", frappe.utils.debounce((e) => {
			this.search = (e.target.value || "").toLowerCase();
			this.render();
		}, 250));
		// customer picker for Customer 360
		this.party_field = frappe.ui.form.make_control({
			parent: this.$bar.find(".ct-party"),
			df: {
				fieldtype: "Autocomplete", fieldname: "party", label: __("Customer"), placeholder: __("Pick a customer"),
				get_query: null,
				change: () => {
					const v = this.party_field.get_value();
					if (v && v !== this.filters.party_key) {
						this.filters.party_key = v;
						this.refresh();
					}
				},
			},
			render_input: true,
		});
		this.load_parties();
	}

	load_parties() {
		return frappe.call(API + "get_sheet", { sheet: "customers", filters: {} }).then((r) => {
			this.parties = r.message.rows;
			const opts = this.parties.map((p) => ({ label: `${p.party_name} (${p.party_type === "Lead" ? __("Lead") : __("Customer")} · ${p.market})`, value: `${p.party_type}::${p.party}` }));
			this.party_field.set_data(opts);
			this.party_options = opts;
		});
	}

	apply_route() {
		const opts = frappe.route_options || {};
		frappe.route_options = null;
		if (opts.party) this.filters.party_key = `${opts.party_type || "Lead"}::${opts.party}`;
		const known = (k) => k && SHEETS.some((s) => s.key === k);
		const sub0 = frappe.get_route()[1];
		// a drill-down filter lasts until the user opens another sheet themselves
		if (this.drill && !this.drilling && sub0 && sub0 !== this.drill.sheet) this.drill = this.prev_sheet = null;
		this.drilling = false;
		const sub = frappe.get_route()[1];
		const tab = known(sub) ? sub : known(opts.tab) ? opts.tab : sub ? this.sheet : "inquiries";
		// on_page_show and the router both fire for one navigation: draw once
		const now = Date.now();
		const same = tab === this.sheet && this.last_apply && now - this.last_apply < 500;
		this.last_apply = now;
		if (!same || !this.shown) this.show(tab);
		this.shown = true;
		if (opts.action === "log") this.dialog_log({});
		if (opts.action === "inquiry") this.dialog_inquiry({});
		if (opts.action === "request") this.dialog_request({});
		if (opts.action === "customer") this.dialog_party();
	}

	// set filters and show them in the filter bar
	set_filters(values, refresh = true) {
		Object.assign(this.filters, values);
		Object.entries(values).forEach(([k, v]) => {
			const $el = this.$bar.find(`[data-f="${k}"]`);
			if ($el.is(":checkbox")) $el.prop("checked", !!v);
			else $el.val(v);
		});
		if (refresh) this.refresh();
	}

	// open another sheet through its route, so the CRM sidebar highlights it
	go(key) {
		frappe.set_route("crm-tracker-sheet", key);
	}

	show(key) {
		this.sheet = key;
		const def = SHEETS.find((s) => s.key === key);
		this.page.set_title(def.label);
		frappe.utils.set_title(def.label);
		const vis = (sel, on) => this.$bar.find(sel).toggle(!!on);
		vis(".ct-date", ["daily", "weekly", "monthly", "followups"].includes(key));
		vis(".ct-range", key === "communications");
		vis(".ct-group", key === "inquiries");
		vis(".ct-pending", key === "requests");
		vis(".ct-planned", key === "communications");
		vis(".ct-attention", key === "customer_summary");
		vis(".ct-party", key === "customer_360");
		vis(".ct-search", SHEETS.find((s) => s.key === key).kind === "grid" || ["product_summary", "customer_summary"].includes(key));
		this.$bar.find(".ct-date label").text(key === "followups" ? __("Due up to") : __("Report Date"));
		if (key === "customer_360" && this.filters.party_key) this.party_field.set_value(this.filters.party_key);
		const nb = this.$bar.find(".ct-new").empty();
		const add = (label, fn) => $(`<button class="btn btn-sm btn-primary">+ ${label}</button>`).appendTo(nb).on("click", fn);
		if (key === "inquiries") add(__("New Inquiry"), () => this.dialog_inquiry({}));
		if (key === "communications") add(__("Log Interaction"), () => this.dialog_log({}));
		if (key === "requests") add(__("New Request"), () => this.dialog_request({}));
		if (key === "customers") add(__("New Customer / Lead"), () => this.dialog_party());
		if (key === "products") add(__("New Product"), () => frappe.new_doc("Item", { item_group: "Tubes" }));
		this.$help.html((HELP[key] || "") + (def.kind === "report" ? ` <b>${__("Click any tile, number, bar, slice or customer name to open the records behind it.")}</b>` : ""));
		this.refresh();
	}

	refresh() {
		const f = Object.assign({}, this.filters);
		if (this.sheet === "customer_360") {
			if (!f.party_key) {
				this.data = null;
				this.$body.html(`<div class="ct-empty">${__("Pick a customer above to see the full profile, every interaction and every request.")}</div>`);
				return;
			}
			[f.party_type, f.party] = f.party_key.split("::");
		}
		delete f.party_key;
		const sheet = this.sheet;
		this.$body.html(`<div class="ct-loading">${__("Loading…")}</div>`);
		// the period reports are compared with the period before (yesterday / last week / last month)
		const pf = prev_filters(sheet, f, this.boot.today);
		return Promise.all([
			frappe.call({ method: API + "get_sheet", args: { sheet, filters: f } }),
			pf ? frappe.xcall(API + "get_sheet", { sheet, filters: pf }).catch(() => null) : null,
		]).then(([r, prev]) => {
			if (sheet !== this.sheet) return;
			this.data = r.message;
			if (this.data) this.data.prev = prev;
			// show the default date window the server applied
			const $fd = this.$bar.find('[data-f="from_date"]');
			if (this.data && this.data.from_date && $fd.length && !$fd.val()) $fd.val(this.data.from_date);
			this.render();
		});
	}

	render() {
		if (!this.data) return;
		const def = SHEETS.find((s) => s.key === this.sheet);
		if (def.kind === "grid") this.render_grid(GRIDS[this.sheet](this), this.data.rows);
		else this.render_report(this.data);
	}

	// ------------------------------------------------------------------ grid
	render_grid(columns, rows) {
		this.columns = columns;
		let list = rows.slice();
		if (this.search) {
			list = list.filter((r) => columns.some((c) => String(r[c.field] ?? "").toLowerCase().includes(this.search)));
		}
		const dr = this.drill && this.drill.sheet === this.sheet ? this.drill : null;
		if (dr) list = list.filter((r) => drill_match(r, dr.where));
		const s = this.sort[this.sheet];
		if (s) {
			list.sort((a, b) => {
				const x = a[s.field] ?? "", y = b[s.field] ?? "";
				return (x > y ? 1 : x < y ? -1 : 0) * (s.asc ? 1 : -1);
			});
		}
		this.visible_rows = list;
		const head = columns.map((c, i) => `<th data-i="${i}" class="${c.editable ? "ct-edit-h" : c.calc ? "ct-calc-h" : ""}" style="min-width:${c.width || 110}px" title="${c.help || ""}">${c.label}${s && s.field === c.field ? (s.asc ? " ▲" : " ▼") : ""}</th>`).join("");
		const body = list.map((r, ri) => `<tr data-ri="${ri}" class="${(this.row_class && this.row_class(r)) || ""}">${columns.map((c, ci) => this.cell_html(c, r, ci)).join("")}</tr>`).join("");
		this.$body.html(`
			${this.drill_chip()}
			<div class="ct-count">${__("{0} rows", [list.length])}${list.length !== rows.length ? " " + __("(filtered from {0})", [rows.length]) : ""}
				<span class="ct-legend"><span class="ct-sw ct-sw-edit"></span>${__("Click to edit")} <span class="ct-sw ct-sw-calc"></span>${__("Calculated")} <span class="ct-sw ct-sw-red"></span>${__("Needs attention")}</span></div>
			<div class="ct-scroll"><table class="ct-grid"><thead><tr>${head}</tr></thead><tbody>${body || `<tr><td colspan="${columns.length}" class="ct-empty">${__("No rows")}</td></tr>`}</tbody></table></div>`);
		this.$body.find("th").on("click", (e) => {
			const c = columns[e.currentTarget.dataset.i];
			if (!c.field || c.actions) return;
			const cur = this.sort[this.sheet];
			this.sort[this.sheet] = { field: c.field, asc: cur && cur.field === c.field ? !cur.asc : true };
			this.render();
		});
		this.bind_drill_chip(this.$body);
		this.$body.find("td.ct-editable").on("click", (e) => this.start_edit($(e.currentTarget)));
		this.$body.find("[data-act]").on("click", (e) => {
			e.stopPropagation();
			const el = e.currentTarget;
			const row = this.visible_rows[$(el).closest("tr").data("ri")];
			ACTIONS[el.dataset.act](this, row);
		});
	}

	cell_html(c, r, ci) {
		if (c.actions) {
			return `<td class="ct-actions">${c.actions(r).map((a) => `<button class="ct-act" data-act="${a[0]}" title="${a[2]}">${a[1]}</button>`).join("")}</td>`;
		}
		const editable = c.editable && (!c.can_edit || c.can_edit(r));
		const cls = [editable ? "ct-editable" : "", c.calc ? "ct-calc" : "", c.cls ? c.cls(r) : "", c.wrap ? "ct-wrap" : ""].join(" ");
		return `<td class="${cls}" data-ci="${ci}">${this.format(c, r)}</td>`;
	}

	format(c, r) {
		const v = r[c.field];
		if (c.render) return c.render(r, this);
		if (v === null || v === undefined || v === "") return "";
		switch (c.type) {
			case "Date": return frappe.datetime.str_to_user(v);
			case "Currency": return format_currency(v, c.currency ? c.currency(r) : "INR", 0);
			case "Float": return frappe.format(v, { fieldtype: "Float" }, { inline: true });
			case "Int": return cint(v);
			case "Check": return v ? __("Yes") : __("No");
			default: return frappe.utils.escape_html(String(v));
		}
	}

	start_edit($td) {
		if ($td.find(".ct-input").length) return;
		const c = this.columns[$td.data("ci")];
		const row = this.visible_rows[$td.closest("tr").data("ri")];
		const cur = row[c.field] ?? "";
		const options = typeof c.options === "function" ? c.options(this, row) : c.options;
		let $in;
		if (options) {
			$in = $(`<select class="ct-input">${["", ...options].map((o) => {
				const v = typeof o === "object" ? o.value : o, l = typeof o === "object" ? o.label : o;
				return `<option value="${frappe.utils.escape_html(String(v))}" ${String(v) === String(cur) ? "selected" : ""}>${frappe.utils.escape_html(String(l))}</option>`;
			}).join("")}</select>`);
		} else if (c.type === "Date") {
			$in = $(`<input type="date" class="ct-input" value="${cur || ""}">`);
		} else if (["Float", "Int", "Currency"].includes(c.type)) {
			$in = $(`<input type="number" step="any" class="ct-input" value="${cur}">`);
		} else if (c.datalist) {
			const id = "ct-dl-" + c.field;
			$in = $(`<input type="text" class="ct-input" list="${id}" value="${frappe.utils.escape_html(String(cur))}"><datalist id="${id}">${c.datalist(this).map((o) => `<option value="${frappe.utils.escape_html(o.value)}">${frappe.utils.escape_html(o.label || "")}</option>`).join("")}</datalist>`);
		} else if (c.long) {
			$in = $(`<textarea class="ct-input" rows="3">${frappe.utils.escape_html(String(cur))}</textarea>`);
		} else {
			$in = $(`<input type="text" class="ct-input" value="${frappe.utils.escape_html(String(cur))}">`);
		}
		$td.addClass("ct-editing").html($in);
		const input = $td.find(".ct-input").first();
		input.focus();
		let done = false;
		const finish = (save) => {
			if (done) return;
			done = true;
			let val = input.val();
			if (!save || String(val ?? "") === String(cur ?? "")) {
				$td.removeClass("ct-editing").html(this.format(c, row));
				return;
			}
			if (c.type === "Check") val = val === __("Yes") || val === "1" ? 1 : 0;
			const e = c.editable(row);
			$td.html(`<span class="text-muted">${__("Saving…")}</span>`);
			frappe.call({ method: API + (e.method || "update_cell"), args: Object.assign({ doctype: e.doctype, name: e.name, fieldname: e.fieldname, value: val }, e.args || {}) })
				.then((r) => {
					row[c.field] = c.type === "Check" ? val : val;
					if (e.after) e.after(row, val);
					$td.removeClass("ct-editing").html(this.format(c, row)).addClass("ct-saved");
					setTimeout(() => $td.removeClass("ct-saved"), 1500);
					frappe.show_alert({ message: __("Saved"), indicator: "green" }, 2);
					const m = r.message || {};
					if (m.make_sales_order) this.offer_sales_order(m.make_sales_order);
					if (c.reload) this.refresh();
				})
				.catch(() => $td.removeClass("ct-editing").html(this.format(c, row)));
		};
		input.on("blur", () => finish(true));
		input.on("change", () => { if (input.is("select") || input.attr("type") === "date") finish(true); });
		input.on("keydown", (ev) => {
			if (ev.key === "Escape") finish(false);
			// Enter saves (Excel-like); Shift+Enter adds a line in long text
			if (ev.key === "Enter" && !(ev.shiftKey && input.is("textarea"))) {
				ev.preventDefault();
				finish(true);
			}
		});
	}

	offer_sales_order(quotation) {
		frappe.confirm(__("Inquiry marked as Order Confirmed. Create the Sales Order from Quotation {0} now?", [quotation.bold()]), () => {
			frappe.model.with_doc("Quotation", quotation).then(() => {
				frappe.model.open_mapped_doc({ method: "erpnext.selling.doctype.quotation.quotation.make_sales_order", source_name: quotation });
			});
		});
	}

	// ------------------------------------------------------------------ reports
	render_report(data) {
		const $r = $(`<div class="ct-report">
			<div class="ct-report-head"><h3 class="ct-report-title">${frappe.utils.escape_html(data.title || "")}</h3>
			<span class="ct-report-meta">${this.filters.market ? __("Market: {0}", [__(this.filters.market)]) : __("All markets")}${data.prev ? " · " + __("compared with {0}", [PREV_LABEL[this.sheet]]) : ""}</span></div></div>`);
		this.report_tables = [];
		this.pending_charts = [];
		this.block_parts = [];
		this.drills = [];
		$r.append(this.drill_chip());
		const view = REPORT_VIEWS[this.sheet];
		this.view = view ? new ReportView(this, data, $r) : null;
		if (view) view(this.view);
		const $detail = $(`<div class="ct-detail"></div>`).appendTo($r);
		if (view) $detail.before(`<div class="ct-detail-head">${__("Detail")}</div>`);
		(data.sections || []).forEach((section) => {
			const $row = $(`<div class="ct-section ct-cols-${section.length}"></div>`).appendTo($detail);
			section.forEach((part) => $row.append(this.render_part(part)));
		});
		this.$body.empty().append($r);
		this.draw_charts();
		$r.find("[data-act]").on("click", (e) => {
			const el = e.currentTarget;
			const t = this.report_tables[el.dataset.t];
			ACTIONS[el.dataset.act](this, t.rows[el.dataset.ri]);
		});
		$r.find("[data-go]").on("click", (e) => {
			const el = e.currentTarget;
			const f = el.dataset.filter ? JSON.parse(el.dataset.filter) : null;
			if (el.dataset.go === this.sheet) return f && this.set_filters(f);
			if (f) this.set_filters(f, false);
			this.go(el.dataset.go);
		});
		this.bind_drill_chip($r);
		// every number in a report opens the records behind it
		$r.find("table.ct-block").on("click", "td", (e) => {
			const $td = $(e.currentTarget), $tr = $td.closest("tr");
			const part = this.block_parts[$tr.closest("table").data("bi")];
			const row = part && part.rows[$tr.data("ri")];
			if (!row) return;
			const market = [null, "Domestic", "Export"][$td.index()] || null;
			const d = block_drill(this, part, row, market);
			if (d) this.drill_to(d);
		});
		$r.find("[data-drill]").on("click", (e) => {
			e.preventDefault();
			const d = this.drills[e.currentTarget.dataset.drill];
			if (d) this.drill_to(d);
		});
	}

	draw_charts() {
		// charts of the previous render listen to window resize: let them go
		(this.charts || []).forEach((c) => { try { c.unbindWindowEvents && c.unbindWindowEvents(); } catch (e) { /* already gone */ } });
		this.charts = [];
		(this.pending_charts || []).forEach(({ el, opts, drill, colors }) => {
			try {
				const horizontal = opts.barOptions && opts.barOptions.horizontal;
				this.charts.push(new frappe.Chart(el, Object.assign({ height: horizontal ? undefined : 240, animate: 0, truncateLegends: 1, axisOptions: { xAxisMode: "tick", xIsSeries: 0, shortenYAxisNumbers: 1 }, tooltipOptions: {} }, opts)));
				if (drill) this.bind_chart_drill(el, opts, drill);
			} catch (e) {
				$(el).html(`<div class="ct-empty">${__("Chart could not be drawn")}</div>`);
			}
		});
		this.pending_charts = [];
	}

	render_part(p) {
		if (p.type === "block") return this.render_block(p);
		if (p.type === "kv") {
			return $(`<div class="ct-card"><div class="ct-card-title">${p.title}</div><table class="ct-kv">${p.rows.map((r) => `<tr><th>${r.label}</th><td>${r.value === null || r.value === undefined ? "" : r.fieldtype === "Date" ? frappe.datetime.str_to_user(r.value) : frappe.utils.escape_html(String(r.value))}</td></tr>`).join("")}</table></div>`);
		}
		return this.render_table(p);
	}

	render_block(p) {
		const f = (v, r) => {
			if (v === null || v === undefined || v === "") return "–";
			if (r.fmt === "Currency") return format_currency(v, "INR", 0);
			if (r.fmt === "Percent") return `${flt(v, 1)}%`;
			if (r.fmt === "Float") return flt(v, 1);
			return flt(v) % 1 ? flt(v, 1) : cint(v);
		};
		// categorical tables (by stage, by channel, ...) get a heat tint; measure tables get rule colours
		const categorical = p.label !== "Measure";
		const body = p.rows.filter((r) => !r.is_total);
		const max = Math.max(1, ...body.map((r) => Math.max(flt(r.Domestic), flt(r.Export))));
		const maxt = Math.max(1, ...body.map((r) => flt(r.total)));
		const heat = (v, m) => (categorical && flt(v) > 0 ? `style="background: rgba(59, 111, 182, ${(0.06 + 0.3 * flt(v) / m).toFixed(2)})"` : "");
		const prev = this.prev_block(p.title);
		const bi = this.block_parts.push(p) - 1;
		const rows = p.rows.map((r, ri) => {
			const rule = categorical ? null : measure_status(r);
			const bad = (r.highlight === "bad" && flt(r.total) > 0) || rule === "bad";
			const st = rule && rule !== "bad" ? `ct-st-${rule}` : "";
			const dim = categorical && !r.is_total && !flt(r.total) ? "ct-zero" : "";
			let delta = "";
			if (prev) {
				const pr = prev[r.measure];
				delta = `<td class="ct-delta">${pr ? delta_html(r.total, pr.total, r) : ""}</td>`;
			}
			const can = !!block_drill(this, p, r, null);
			return `<tr data-ri="${ri}" class="${can ? "ct-drillable" : ""} ${r.is_total ? "ct-total" : ""} ${bad ? "ct-red" : ""} ${st} ${dim} ${r.measure.startsWith("   ") ? "ct-sub" : ""}" ${can ? `title="${__("Click to open these records")}"` : ""}>
				<td>${frappe.utils.escape_html(r.measure.trim())}</td>
				<td ${r.is_total ? "" : heat(r.Domestic, max)}>${f(r.Domestic, r)}</td>
				<td ${r.is_total ? "" : heat(r.Export, max)}>${f(r.Export, r)}</td>
				<td ${r.is_total ? "" : heat(r.total, maxt)}><b>${f(r.total, r)}</b></td>${delta}</tr>`;
		}).join("");
		return $(`<div class="ct-card"><div class="ct-card-title">${p.title}</div>
			<table class="ct-block" data-bi="${bi}"><thead><tr><th>${p.label}</th><th>${__("Domestic")}</th><th>${__("Export")}</th><th>${__("Total")}</th>${prev ? `<th>${__("vs {0}", [PREV_LABEL[this.sheet]])}</th>` : ""}</tr></thead><tbody>${rows}</tbody></table></div>`);
	}

	// rows of a block of the previous period, by measure
	prev_block(title) {
		const prev = this.data && this.data.prev;
		if (!prev) return null;
		const strip = (t) => (t || "").replace(/\s*\(.*\)\s*$/, "");
		for (const sec of prev.sections || []) {
			for (const part of sec) {
				if (part.type === "block" && strip(part.title) === strip(title)) {
					return Object.fromEntries(part.rows.map((r) => [r.measure, r]));
				}
			}
		}
		return null;
	}

	render_table(p) {
		const ti = this.report_tables.length;
		let rows = p.rows || [];
		const dr = this.drill && this.drill.sheet === this.sheet ? this.drill : null;
		if (dr && rows.some((r) => dr.where.every((w) => w.field in r))) rows = rows.filter((r) => drill_match(r, dr.where));
		if (this.search && ["product_summary", "customer_summary"].includes(this.sheet)) {
			rows = rows.filter((r) => p.columns.some((c) => String(r[c.fieldname] ?? "").toLowerCase().includes(this.search)));
		}
		this.report_tables.push({ rows, columns: p.columns, title: p.title });
		const fmt = (c, r) => {
			const v = r[c.fieldname];
			if (v === null || v === undefined || v === "") return "";
			const [ft, target] = c.fieldtype.split(":");
			if (ft === "Link" && target) {
				return `<a href="/app/${frappe.router.slug(target)}/${encodeURIComponent(v)}" target="_blank">${frappe.utils.escape_html(v)}</a>`;
			}
			const d = table_drill(this, c, r);
			if (d) return `<a class="ct-drill-link" data-drill="${this.drills.push(d) - 1}" title="${frappe.utils.escape_html(d.label || "")}">${frappe.utils.escape_html(String(v))}</a>`;
			const pill = cond_pill(c.fieldname, v, this.boot);
			if (pill) return pill;
			let out;
			if (ft === "Date") out = frappe.datetime.str_to_user(v);
			else if (ft === "Currency") out = format_currency(v, "INR", 0);
			else if (ft === "Percent") out = `${flt(v, 1)}%`;
			else if (ft === "Float") out = flt(v, 2);
			else out = frappe.utils.escape_html(String(v));
			const mx = bars[c.fieldname];
			if (mx && flt(v) > 0) out = `<span class="ct-bar-cell"><span class="ct-databar" style="width:${Math.max(4, Math.round(100 * flt(v) / mx))}%"></span><span class="ct-bar-val">${out}</span></span>`;
			return out;
		};
		const cell_cls = (c, r) => [c.fieldname === "summary" ? "ct-wrap" : "", cond_cell(c, r, this.boot.today)].join(" ");
		// Excel-style data bars on the volume columns
		const bars = {};
		p.columns.forEach((c) => {
			if (DATABAR_FIELDS.includes(c.fieldname)) bars[c.fieldname] = Math.max(0, ...rows.map((r) => flt(r[c.fieldname])));
		});
		const acts = p.actions || [];
		const act_html = (r, ri) => acts.map((a) => {
			const m = REPORT_ACTIONS[a];
			if (!m || (m.show && !m.show(r))) return "";
			return `<button class="ct-act" data-t="${ti}" data-ri="${ri}" data-act="${m.act}" title="${m.title}">${m.icon}</button>`;
		}).join("");
		const red = (r) => r.missed || r.needs_attention || (r.overdue_days > 0) || r.verdict === "Overdue";
		const html = `<div class="ct-card ct-wide"><div class="ct-card-title">${p.title} <span class="text-muted">(${rows.length})</span></div>
			<div class="ct-scroll ct-scroll-sm"><table class="ct-grid ct-report-grid"><thead><tr>${acts.length ? `<th>${__("Actions")}</th>` : ""}${p.columns.map((c) => `<th>${c.label}</th>`).join("")}</tr></thead>
			<tbody>${rows.map((r, ri) => `<tr class="${red(r) ? "ct-row-red" : ""}">${acts.length ? `<td class="ct-actions">${act_html(r, ri)}</td>` : ""}${p.columns.map((c) => `<td class="${cell_cls(c, r)}">${fmt(c, r)}</td>`).join("")}</tr>`).join("") || `<tr><td colspan="${p.columns.length + (acts.length ? 1 : 0)}" class="ct-empty">${__("Nothing to show")}</td></tr>`}</tbody></table></div>
			${p.note ? `<div class="ct-note">${p.note}</div>` : ""}</div>`;
		return $(html);
	}

	// ------------------------------------------------------------------ dialogs
	party_df(defaults) {
		return {
			fieldtype: "Autocomplete", fieldname: "party_key", label: __("Customer"), reqd: 1,
			options: this.party_options || [], default: defaults.party ? `${defaults.party_type}::${defaults.party}` : undefined,
		};
	}

	opp_query(d) {
		return () => {
			const key = d.get_value("party_key") || "";
			const party = key.split("::")[1];
			return { filters: party ? { party_name: party } : {} };
		};
	}

	split_party(v) {
		const [party_type, party] = (v.party_key || "").split("::");
		delete v.party_key;
		return Object.assign(v, { party_type, party });
	}

	stage_options() {
		return this.boot.stages.map((s) => s.stage);
	}

	dialog_log(defaults) {
		const b = this.boot;
		const d = new frappe.ui.Dialog({
			title: __("Log Interaction (Communication Log)"),
			size: "large",
			fields: [
				this.party_df(defaults),
				{ fieldtype: "Link", fieldname: "opportunity", label: __("Inquiry ID"), options: "Opportunity", default: defaults.opportunity },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Date", fieldname: "date", label: __("Date"), default: frappe.datetime.get_today(), reqd: 1 },
				{ fieldtype: "Section Break" },
				{ fieldtype: "Select", fieldname: "channel", label: __("Communication Type"), options: ["", ...b.channels], reqd: 1 },
				{ fieldtype: "Select", fieldname: "direction", label: __("Direction"), options: ["", ...b.directions], default: "Outgoing" },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Data", fieldname: "contact_person", label: __("Contact Person Spoken To") },
				{ fieldtype: "Select", fieldname: "outcome", label: __("Outcome"), options: ["", ...b.outcomes] },
				{ fieldtype: "Section Break" },
				{ fieldtype: "Small Text", fieldname: "summary", label: __("Discussion / Message Summary"), reqd: 1 },
				{ fieldtype: "Section Break", label: __("Next Step") },
				{ fieldtype: "Data", fieldname: "next_action", label: __("Next Action"), default: defaults.next_action },
				{ fieldtype: "Date", fieldname: "next_follow_up", label: __("Next Follow-up Date"), description: __("Leave blank to use the customer's follow-up cycle. A follow-up ToDo is created automatically.") },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "stage", label: __("Update Inquiry Stage"), options: ["", ...this.stage_options()], depends_on: "opportunity", description: __("Optional – moves the inquiry to this stage") },
			],
			primary_action_label: __("Save"),
			primary_action: (v) => {
				v = this.split_party(v);
				v.todo = defaults.todo;
				frappe.call({ method: API + "log_interaction", args: { values: v }, freeze: true }).then(() => {
					d.hide();
					frappe.show_alert({ message: __("Interaction logged"), indicator: "green" });
					this.refresh();
				});
			},
		});
		d.fields_dict.opportunity.get_query = this.opp_query(d);
		d.show();
	}

	dialog_inquiry(defaults) {
		const b = this.boot;
		const d = new frappe.ui.Dialog({
			title: __("New Inquiry (Inquiry Tracker)"),
			size: "extra-large",
			fields: [
				this.party_df(defaults),
				{ fieldtype: "Date", fieldname: "date", label: __("Inquiry Date"), default: frappe.datetime.get_today(), reqd: 1 },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "stage", label: __("Inquiry Stage"), options: this.stage_options(), default: "New Inquiry" },
				{ fieldtype: "Select", fieldname: "priority", label: __("Priority"), options: ["", ...b.priorities] },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Link", fieldname: "owner", label: __("Sales Owner"), options: "User", default: frappe.session.user },
				{ fieldtype: "Section Break", label: __("Product") },
				{ fieldtype: "Link", fieldname: "item_code", label: __("Product Code"), options: "Item", description: __("GEN-01 if not decided yet") },
				{ fieldtype: "Data", fieldname: "spec", label: __("Size / Specification") },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Float", fieldname: "qty", label: __("Qty Required") },
				{ fieldtype: "Select", fieldname: "uom", label: __("UOM"), options: ["", ...b.uoms] },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Float", fieldname: "rate", label: __("Rate (per UOM)") },
				{ fieldtype: "Section Break", label: __("Commercial") },
				{ fieldtype: "Select", fieldname: "currency", label: __("Currency"), options: ["", ...b.currencies], description: __("Blank = customer's currency") },
				{ fieldtype: "Float", fieldname: "conversion_rate", label: __("Exchange Rate to INR"), description: __("Blank = fetched automatically") },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Float", fieldname: "value", label: __("Quoted Value (Currency)"), description: __("Blank = Qty × Rate") },
				{ fieldtype: "Select", fieldname: "incoterm", label: __("Incoterm"), options: ["", ...b.incoterms] },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "payment_terms", label: __("Payment Terms"), options: ["", ...b.payment_terms] },
				{ fieldtype: "Data", fieldname: "destination", label: __("Destination Port / City") },
				{ fieldtype: "Section Break", label: __("Follow-up") },
				{ fieldtype: "Date", fieldname: "next_follow_up", label: __("Next Follow-up Date") },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Data", fieldname: "next_action", label: __("Next Action Planned") },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Small Text", fieldname: "remarks", label: __("Current Status Remarks") },
			],
			primary_action_label: __("Create Inquiry"),
			primary_action: (v) => {
				v = this.split_party(v);
				frappe.call({ method: API + "new_inquiry", args: { values: v }, freeze: true }).then((r) => {
					d.hide();
					frappe.show_alert({ message: __("Inquiry {0} created", [r.message.name]), indicator: "green" });
					if (this.sheet !== "inquiries") this.go("inquiries"); else this.refresh();
				});
			},
		});
		d.show();
	}

	dialog_request(defaults) {
		const b = this.boot;
		const d = new frappe.ui.Dialog({
			title: __("New Customer Request (Request & Response)"),
			size: "large",
			fields: [
				this.party_df(defaults),
				{ fieldtype: "Link", fieldname: "opportunity", label: __("Inquiry ID"), options: "Opportunity", default: defaults.opportunity },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Date", fieldname: "date", label: __("Request Date"), default: frappe.datetime.get_today(), reqd: 1 },
				{ fieldtype: "Select", fieldname: "issue_type", label: __("Request Type"), options: ["", ...b.request_types.map((t) => t.name)], reqd: 1,
					change: () => {
						const t = b.request_types.find((x) => x.name === d.get_value("issue_type"));
						d.set_df_property("issue_type", "description", t && t.target ? __("Target: respond within {0} day(s)", [t.target]) : "");
					} },
				{ fieldtype: "Section Break" },
				{ fieldtype: "Data", fieldname: "subject", label: __("What the Customer Asked For"), reqd: 1 },
				{ fieldtype: "Select", fieldname: "received_via", label: __("Received Via"), options: ["", ...b.channels] },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Date", fieldname: "committed_date", label: __("Committed / Promised Date") },
				{ fieldtype: "Select", fieldname: "priority", label: __("Priority"), options: ["", ...b.priorities], default: "Medium" },
			],
			primary_action_label: __("Create Request"),
			primary_action: (v) => {
				v = this.split_party(v);
				frappe.call({ method: API + "new_request", args: { values: v }, freeze: true }).then((r) => {
					d.hide();
					frappe.show_alert({ message: __("Request {0} created – SLA applied", [r.message.name]), indicator: "green" });
					this.refresh();
				});
			},
		});
		d.fields_dict.opportunity.get_query = this.opp_query(d);
		d.show();
	}

	dialog_respond(row) {
		const b = this.boot;
		const d = new frappe.ui.Dialog({
			title: __("Mark Responded – {0}", [row.name]),
			fields: [
				{ fieldtype: "HTML", options: `<p><b>${frappe.utils.escape_html(row.party_name || "")}</b> – ${frappe.utils.escape_html(row.subject || row.issue_type || "")}</p>` },
				{ fieldtype: "Date", fieldname: "response_date", label: __("Response Date"), default: frappe.datetime.get_today(), reqd: 1 },
				{ fieldtype: "Select", fieldname: "responded_via", label: __("Responded Via"), options: ["", ...b.channels] },
				{ fieldtype: "Small Text", fieldname: "reply_summary", label: __("What We Sent / Replied"), reqd: 1 },
				{ fieldtype: "Link", fieldname: "responded_by", label: __("Responded By"), options: "User", default: frappe.session.user },
				{ fieldtype: "Check", fieldname: "resolve", label: __("Request fully resolved (close it)") },
			],
			primary_action_label: __("Save Response"),
			primary_action: (v) => {
				frappe.call({ method: API + "mark_responded", args: Object.assign({ issue: row.name }, v), freeze: true }).then(() => {
					d.hide();
					frappe.show_alert({ message: __("Response recorded"), indicator: "green" });
					this.refresh();
				});
			},
		});
		d.show();
	}

	dialog_party() {
		const b = this.boot;
		const d = new frappe.ui.Dialog({
			title: __("New Customer / Lead (Customer Master)"),
			size: "extra-large",
			fields: [
				{ fieldtype: "Data", fieldname: "company_name", label: __("Customer Name (Company)"), reqd: 1 },
				{ fieldtype: "Select", fieldname: "market", label: __("Market"), options: ["Domestic", "Export"], default: "Domestic" },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Link", fieldname: "country", label: __("Country"), options: "Country", default: "India" },
				{ fieldtype: "Data", fieldname: "city", label: __("City") },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Data", fieldname: "state", label: __("State") },
				{ fieldtype: "Select", fieldname: "segment", label: __("Segment"), options: ["", ...b.segments] },
				{ fieldtype: "Section Break", label: __("Contact") },
				{ fieldtype: "Data", fieldname: "first_name", label: __("Contact Person"), reqd: 1 },
				{ fieldtype: "Data", fieldname: "designation", label: __("Designation") },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Data", fieldname: "phone", label: __("Phone / Mobile"), options: "Phone" },
				{ fieldtype: "Data", fieldname: "email", label: __("Email"), options: "Email" },
				{ fieldtype: "Section Break", label: __("Commercial Defaults") },
				{ fieldtype: "Select", fieldname: "currency", label: __("Currency"), options: ["", ...b.currencies] },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "incoterm", label: __("Default Incoterm"), options: ["", ...b.incoterms] },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "payment_terms", label: __("Default Payment Terms"), options: ["", ...b.payment_terms] },
				{ fieldtype: "Section Break", label: __("Classification") },
				{ fieldtype: "Select", fieldname: "source", label: __("Lead Source"), options: ["", ...b.sources] },
				{ fieldtype: "Link", fieldname: "owner", label: __("Sales Owner"), options: "User", default: frappe.session.user },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "temperature", label: __("Customer Status"), options: ["", ...b.statuses], default: "Warm" },
				{ fieldtype: "Select", fieldname: "priority", label: __("Priority"), options: ["", ...b.priorities], default: "Medium" },
				{ fieldtype: "Column Break" },
				{ fieldtype: "Select", fieldname: "cycle", label: __("Follow-up Cycle (Days)"), options: ["", ...b.cycles.map(String)], default: "7" },
				{ fieldtype: "Small Text", fieldname: "remarks", label: __("Remarks") },
			],
			primary_action_label: __("Create"),
			primary_action: (v) => {
				frappe.call({ method: API + "new_party", args: { values: v }, freeze: true }).then((r) => {
					d.hide();
					frappe.show_alert({ message: __("Lead {0} created", [r.message.name]), indicator: "green" });
					this.load_parties();
					if (this.sheet === "customers") this.refresh();
					frappe.confirm(__("Create an inquiry for this customer now?"), () => this.dialog_inquiry({ party_type: "Lead", party: r.message.name }));
				});
			},
		});
		d.show();
	}

	dialog_import() {
		const d = new frappe.ui.Dialog({
			title: __("Import CRM Tracker Excel"),
			fields: [
				{ fieldtype: "HTML", options: `<p>${__("Upload the CRM Tracker workbook (.xlsx). Products, customers, inquiries, the communication log and requests are created as standard documents. Existing customers are matched by name, email or mobile; rows already imported are skipped.")}</p>` },
				{ fieldtype: "Attach", fieldname: "file_url", label: __("CRM Tracker .xlsx"), reqd: 1, options: { restrictions: { allowed_file_types: [".xlsx"] } } },
				{ fieldtype: "Check", fieldname: "dry_run", label: __("Dry run (check only, save nothing)"), default: 1 },
			],
			primary_action_label: __("Import"),
			primary_action: (v) => {
				frappe.call({ method: "seplt.crm.tracker_import.import_tracker", args: v, freeze: true, freeze_message: __("Importing…") }).then((r) => {
					const m = r.message;
					const lines = Object.entries(m.counts).map(([k, c]) => `<tr><td>${k}</td><td>${c.created} ${__("created")}</td><td>${c.matched || 0} ${__("matched")}</td><td>${c.skipped || 0} ${__("skipped")}</td></tr>`).join("");
					const errs = (m.errors || []).map((e) => `<li>${frappe.utils.escape_html(e)}</li>`).join("");
					frappe.msgprint({ title: m.dry_run ? __("Dry run result") : __("Import result"), indicator: m.errors.length ? "orange" : "green",
						message: `<table class="table table-bordered">${lines}</table>${errs ? `<p><b>${__("Warnings")}</b></p><ul>${errs}</ul>` : ""}` });
					if (!m.dry_run) { d.hide(); this.load_parties(); this.refresh(); }
				});
			},
		});
		d.show();
	}

	// open a sheet (or a report, Customer 360, an ERPNext list) showing only the records behind a number
	drill_to(d) {
		if (d.list) {
			frappe.route_options = d.route_options || {};
			return frappe.set_route("List", d.list);
		}
		if (d.party) {
			this.filters.party_key = `${d.party_type}::${d.party}`;
			this.drill = null;
			return d.sheet === this.sheet || this.sheet === "customer_360" ? this.go_or_refresh("customer_360") : this.go("customer_360");
		}
		if (d.sheet !== this.sheet) this.prev_sheet = this.sheet;
		this.drill = (d.where && d.where.length) || d.label ? { sheet: d.sheet, where: d.where || [], label: d.label } : null;
		if (d.filters) this.set_filters(d.filters, false);
		this.drilling = true;
		this.go_or_refresh(d.sheet);
	}

	go_or_refresh(sheet) {
		if (sheet === this.sheet) {
			this.drilling = false;
			return this.refresh();
		}
		this.go(sheet);
	}

	drill_chip() {
		const dr = this.drill && this.drill.sheet === this.sheet ? this.drill : null;
		if (!dr) return "";
		return `<div class="ct-drill-chip"><span>${__("Showing only")}: <b>${frappe.utils.escape_html(dr.label || "")}</b></span>
			<button class="btn btn-xs btn-default ct-drill-clear">✕ ${__("Show all")}</button>
			${this.prev_sheet ? `<button class="btn btn-xs btn-default ct-drill-back">← ${__("Back to {0}", [SHEETS.find((s) => s.key === this.prev_sheet).label])}</button>` : ""}</div>`;
	}

	bind_drill_chip($el) {
		$el.find(".ct-drill-clear").on("click", () => {
			this.drill = this.prev_sheet = null;
			this.render();
		});
		$el.find(".ct-drill-back").on("click", () => window.history.back());
	}

	// a chart's bars, slices and legend open the records behind them
	bind_chart_drill(el, opts, drill) {
		const $el = $(el).addClass("ct-chart-drill");
		const n = opts.data.labels.length;
		const ds_of = (target) => {
			const fill = ((target.getAttribute("style") || "").match(/fill:\s*([^;]+)/) || [])[1];
			const colors = (opts.colors || []).map((c) => String(c).toLowerCase());
			const i = fill ? colors.indexOf(fill.trim().toLowerCase()) : -1;
			return i >= 0 && opts.data.datasets.length > 1 ? i : null;
		};
		const fire = (i, ds) => {
			if (i === null || i === undefined || i < 0 || i >= n) return;
			const d = drill(i, ds);
			if (d) this.drill_to(d);
		};
		el.addEventListener("click", (e) => {
			const t = e.target;
			// legend entries, in data order
			const $leg = $(t).closest("g").find(".legend-dot");
			if ($leg.length === 1 && !$(t).is("path")) return fire($el.find(".legend-dot").index($leg[0]), null);
			if ($(t).is(".pie-path, .donut-path")) return fire($el.find(`.${t.getAttribute("class")}`).index(t), null);
			if (opts.barOptions && opts.barOptions.horizontal) {
				// the row nearest to the click
				const labels = $el.find('text[text-anchor="end"]').toArray().slice(0, n);
				let best = -1, dist = 1e9;
				labels.forEach((l, i) => {
					const r = l.getBoundingClientRect();
					const dd = Math.abs(r.top + r.height / 2 - e.clientY);
					if (dd < dist) { dist = dd; best = i; }
				});
				if (dist < 24) fire(best, $(t).is("path.bar") ? ds_of(t) : null);
			} else if (["bar", "line"].includes(opts.type)) {
				// vertical charts: the x-axis column nearest to the click
				const ticks = $el.find(".x.axis > g > line").toArray();
				let best = -1, dist = 1e9;
				ticks.forEach((l, i) => {
					const dd = Math.abs(l.getBoundingClientRect().left - e.clientX);
					if (dd < dist) { dist = dd; best = i; }
				});
				const step = ticks.length > 1 ? Math.abs(ticks[1].getBoundingClientRect().left - ticks[0].getBoundingClientRect().left) : 60;
				if (best >= 0 && dist <= step / 2 + 2) fire(best, $(t).is("path.bar") ? ds_of(t) : null);
			}
		});
	}

	download() {
		let rows = [], cols = [];
		if (SHEETS.find((s) => s.key === this.sheet).kind === "grid") {
			cols = this.columns.filter((c) => c.field && !c.actions).map((c) => ({ f: c.field, l: c.label }));
			rows = this.visible_rows || [];
		} else {
			const out = [];
			(this.data.sections || []).forEach((sec) => sec.forEach((p) => {
				out.push([p.title]);
				if (p.type === "block") {
					out.push([p.label, "Domestic", "Export", "Total"]);
					p.rows.forEach((r) => out.push([r.measure.trim(), r.Domestic, r.Export, r.total]));
				} else if (p.type === "kv") {
					p.rows.forEach((r) => out.push([r.label, r.value]));
				} else {
					out.push(p.columns.map((c) => c.label));
					p.rows.forEach((r) => out.push(p.columns.map((c) => r[c.fieldname] ?? "")));
				}
				out.push([]);
			}));
			frappe.tools.downloadify(out, null, this.sheet);
			return;
		}
		frappe.tools.downloadify([cols.map((c) => c.l), ...rows.map((r) => cols.map((c) => r[c.f] ?? ""))], null, this.sheet);
	}
}

// ---------------------------------------------------------------------- actions
const open_form = (doctype, name) => window.open(`/app/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}`, "_blank");

const ACTIONS = {
	log: (t, r) => t.dialog_log({ party_type: r.party_type, party: r.party, opportunity: r.opportunity || (r.custom_opportunity) || (t.sheet === "inquiries" ? r.name : undefined), todo: r.todo }),
	inquiry: (t, r) => t.dialog_inquiry({ party_type: r.party_type, party: r.party }),
	request: (t, r) => t.dialog_request({ party_type: r.party_type, party: r.party, opportunity: t.sheet === "inquiries" ? r.name : undefined }),
	respond: (t, r) => t.dialog_respond(r),
	quotation: (t, r) => {
		if (r.quotation) return open_form("Quotation", r.quotation);
		frappe.model.with_doc("Opportunity", r.name).then(() => {
			frappe.model.open_mapped_doc({ method: "erpnext.crm.doctype.opportunity.opportunity.make_quotation", source_name: r.name });
		});
	},
	open360: (t, r) => { t.filters.party_key = `${r.party_type}::${r.party}`; t.go("customer_360"); },
	open_opp: (t, r) => open_form("Opportunity", r.name || r.opportunity),
	open_party: (t, r) => open_form(r.party_type, r.party),
	open_event: (t, r) => open_form(r.doctype || "Event", r.name),
	open_issue: (t, r) => open_form("Issue", r.name),
	open_item: (t, r) => open_form("Item", r.name),
	done: (t, r) => {
		frappe.call({ method: API + "close_followup", args: { todo: r.todo, opportunity: r.kind === "Inquiry" ? r.opportunity : null } }).then(() => {
			frappe.show_alert({ message: __("Follow-up marked done"), indicator: "green" });
			t.refresh();
		});
	},
};

const REPORT_ACTIONS = {
	log: { act: "log", icon: "💬", title: __("Log interaction") },
	done: { act: "done", icon: "✔", title: __("Mark follow-up done") },
	respond: { act: "respond", icon: "↩", title: __("Mark responded"), show: (r) => r.status_label === "Pending" || r.verdict === "Overdue" || r.verdict === "Within Target" },
	open360: { act: "open360", icon: "🔎", title: __("Customer 360") },
};

// ---------------------------------------------------------------------- grid definitions
const sel = (key) => (t) => t.boot[key];
const ed = (doctype, fieldname, namefn) => (r) => ({ doctype: typeof doctype === "function" ? doctype(r) : doctype, name: namefn ? namefn(r) : r.name, fieldname });
const party_link = (r) => r.party ? `<a href="/app/${frappe.router.slug(r.party_type)}/${encodeURIComponent(r.party)}" target="_blank">${frappe.utils.escape_html(r.party_name || r.party)}</a> <span class="ct-badge ct-b-${(r.party_type || "").toLowerCase()}">${r.party_type === "Lead" ? __("Lead") : __("Cust")}</span>` : "";
const id_link = (doctype, field = "name") => (r) => r[field] ? `<a href="/app/${frappe.router.slug(doctype)}/${encodeURIComponent(r[field])}" target="_blank">${frappe.utils.escape_html(r[field])}</a>` : "";
const owners = (t) => t.boot.owners.map((o) => ({ value: o.name, label: o.full_name || o.name }));
const stage_cls = (r) => `ct-stage ct-g-${(r.stage_group || "").toLowerCase()}`;

const GRIDS = {
	inquiries: (t) => {
		t.row_class = (r) => (r.stage_group === "Open" && (r.days_since === null || r.days_since > 10) ? "ct-row-red" : "");
		const opp = (field, extra = {}) => Object.assign({ editable: ed("Opportunity", field) }, extra);
		return [
			{ actions: (r) => [["log", "💬", __("Log interaction")], ["request", "📨", __("New customer request")], ["quotation", r.quotation ? "📄" : "➕", r.quotation ? __("Open quotation") : __("Create quotation")], ["open360", "🔎", __("Customer 360")]], label: __("Actions"), width: 120 },
			{ field: "name", label: __("Inquiry ID"), render: id_link("Opportunity"), width: 150 },
			{ field: "transaction_date", label: __("Inquiry Date"), type: "Date", ...opp("transaction_date") },
			{ field: "party_name", label: __("Customer"), render: party_link, width: 220 },
			{ field: "market", label: __("Market"), calc: 1, width: 80 },
			{ field: "country", label: __("Country"), calc: 1, width: 90 },
			{ field: "item_code", label: __("Product Code"), ...opp("item_code"), datalist: (tt) => (tt.products || []).map((p) => ({ value: p.name, label: p.item_name })), render: (r) => r.item_code ? `${frappe.utils.escape_html(r.item_code)}${r.more_items ? ` <span class="ct-badge">+${r.more_items}</span>` : ""}` : "", reload: 1, can_edit: (r) => !r.more_items },
			{ field: "item_name", label: __("Product Name"), calc: 1, width: 180 },
			{ field: "category", label: __("Category"), calc: 1 },
			{ field: "custom_size_specification", label: __("Size / Specification"), ...opp("custom_size_specification"), can_edit: (r) => !r.more_items && r.item_code, width: 140 },
			{ field: "qty", label: __("Qty Required"), type: "Float", ...opp("qty"), can_edit: (r) => !r.more_items && r.item_code, reload: 1 },
			{ field: "uom", label: __("UOM"), options: sel("uoms"), ...opp("uom"), can_edit: (r) => !r.more_items && r.item_code, width: 80 },
			{ field: "stage", label: __("Inquiry Stage"), options: (tt) => tt.stage_options(), ...opp("stage"), cls: stage_cls, width: 210, reload: 1 },
			{ field: "stage_group", label: __("Stage Group"), calc: 1, cls: stage_cls, width: 90 },
			{ field: "custom_priority", label: __("Priority"), options: sel("priorities"), ...opp("custom_priority"), cls: (r) => (r.custom_priority === "High" ? "ct-high" : ""), width: 80 },
			{ field: "opportunity_owner", label: __("Sales Owner"), options: owners, ...opp("opportunity_owner"), width: 150 },
			{ field: "currency", label: __("Currency"), options: sel("currencies"), ...opp("currency"), width: 80, reload: 1 },
			{ field: "conversion_rate", label: __("Exchange Rate"), type: "Float", ...opp("conversion_rate"), reload: 1, can_edit: (r) => r.currency && r.currency !== "INR" },
			{ field: "opportunity_amount", label: __("Quoted Value (Currency)"), type: "Currency", currency: (r) => r.currency, ...opp("opportunity_amount"), reload: 1, width: 130 },
			{ field: "inr", label: __("Quoted Value (INR)"), type: "Currency", calc: 1, width: 130 },
			{ field: "incoterm", label: __("Incoterm"), options: sel("incoterms"), ...opp("incoterm"), width: 80 },
			{ field: "payment_terms_template", label: __("Payment Terms"), options: sel("payment_terms"), ...opp("payment_terms_template"), width: 170 },
			{ field: "named_place", label: __("Destination Port / City"), ...opp("named_place"), width: 140 },
			{ field: "last_contact", label: __("Last Contact Date"), type: "Date", calc: 1 },
			{ field: "days_since", label: __("Days Since Last Contact"), type: "Int", calc: 1, cls: (r) => (r.days_since > 10 && r.stage_group === "Open" ? "ct-red" : "") },
			{ field: "custom_next_follow_up_date", label: __("Next Follow-up Date"), type: "Date", ...opp("custom_next_follow_up_date"), cls: (r) => (r.custom_next_follow_up_date && r.custom_next_follow_up_date < t.boot.today && r.stage_group === "Open" ? "ct-red" : "") },
			{ field: "custom_next_action", label: __("Next Action Planned"), ...opp("custom_next_action"), long: 1, wrap: 1, width: 200 },
			{ field: "custom_status_remarks", label: __("Current Status Remarks"), ...opp("custom_status_remarks"), long: 1, wrap: 1, width: 220 },
		];
	},
	communications: (t) => {
		t.row_class = (r) => (r.status && !["Completed", "Closed"].includes(r.status) ? "ct-row-planned" : "");
		const ev = (field, extra = {}) => Object.assign({ editable: ed("Event", field), can_edit: (r) => r.doctype === "Event" }, extra);
		return [
			{ actions: (r) => [["log", "💬", __("Log next interaction")], ["open_event", "↗", __("Open")]], label: __("Actions"), width: 80 },
			{ field: "date", label: __("Date"), type: "Date", width: 95 },
			{ field: "party_name", label: __("Customer"), render: party_link, width: 210 },
			{ field: "market", label: __("Market"), calc: 1, width: 80 },
			{ field: "opportunity", label: __("Inquiry ID"), render: id_link("Opportunity", "opportunity"), width: 140 },
			{ field: "channel", label: __("Communication Type"), options: sel("channels"), ...ev("custom_channel"), width: 170 },
			{ field: "direction", label: __("Direction"), options: sel("directions"), ...ev("custom_direction"), width: 90 },
			{ field: "contact_person", label: __("Contact Person Spoken To"), ...ev("custom_contact_person"), width: 140 },
			{ field: "summary", label: __("Discussion / Message Summary"), ...ev("description"), long: 1, wrap: 1, width: 320 },
			{ field: "outcome", label: __("Outcome"), options: sel("outcomes"), ...ev("custom_outcome"), width: 170, cls: (r) => (r.outcome && r.outcome.startsWith("Positive") ? "ct-good" : r.outcome && (r.outcome.startsWith("Negative") || r.outcome === "No Response") ? "ct-red" : "") },
			{ field: "next_action", label: __("Next Action"), ...ev("custom_next_action"), long: 1, wrap: 1, width: 180 },
			{ field: "next_follow_up", label: __("Next Follow-up Date"), type: "Date", ...ev("custom_next_follow_up_date") },
			{ field: "owner", label: __("Logged By"), calc: 1, width: 150 },
		];
	},
	requests: (t) => {
		t.row_class = (r) => (r.verdict === "Overdue" ? "ct-row-red" : "");
		const is = (field, extra = {}) => Object.assign({ editable: ed("Issue", field) }, extra);
		return [
			{ actions: (r) => [r.status_label === "Pending" ? ["respond", "↩", __("Mark responded")] : null, ["log", "💬", __("Log interaction")], ["open_issue", "↗", __("Open")]].filter(Boolean), label: __("Actions"), width: 100 },
			{ field: "name", label: __("Request ID"), render: id_link("Issue"), width: 130 },
			{ field: "party_name", label: __("Customer"), render: party_link, width: 210 },
			{ field: "market", label: __("Market"), calc: 1, width: 80 },
			{ field: "custom_opportunity", label: __("Inquiry ID"), render: id_link("Opportunity", "custom_opportunity"), width: 140 },
			{ field: "subject", label: __("What the Customer Asked For"), ...is("subject"), long: 1, wrap: 1, width: 220 },
			{ field: "issue_type", label: __("Request Type"), options: (tt) => tt.boot.request_types.map((x) => x.name), ...is("issue_type"), reload: 1, width: 170 },
			{ field: "request_date", label: __("Request Date"), type: "Date", ...is("opening_date"), reload: 1 },
			{ field: "custom_received_via", label: __("Received Via"), options: sel("channels"), ...is("custom_received_via"), width: 140 },
			{ field: "custom_committed_date", label: __("Committed / Promised Date"), type: "Date", ...is("custom_committed_date") },
			{ field: "response_date", label: __("Response Date"), type: "Date", ...is("response_date"), reload: 1 },
			{ field: "custom_responded_via", label: __("Responded Via"), options: sel("channels"), ...is("custom_responded_via"), width: 140 },
			{ field: "custom_reply_summary", label: __("What We Sent / Replied"), ...is("custom_reply_summary"), long: 1, wrap: 1, width: 220 },
			{ field: "custom_responded_by", label: __("Responded By"), options: owners, ...is("custom_responded_by"), width: 140 },
			{ field: "status_label", label: __("Status"), calc: 1, cls: (r) => (r.status_label === "Pending" ? "ct-amber" : "ct-good"), width: 90 },
			{ field: "days", label: __("Response Time (Calendar Days)"), type: "Int", calc: 1 },
			{ field: "working_days", label: __("Response Time (Working Days)"), type: "Int", calc: 1 },
			{ field: "target", label: __("Target Days"), type: "Int", calc: 1 },
			{ field: "verdict", label: __("On Time?"), calc: 1, render: (r) => r.verdict ? `<span class="ct-verdict ct-v-${r.verdict.replace(/ /g, "-").toLowerCase()}">${r.verdict}</span>` : "", width: 110 },
		];
	},
	followups: (t) => {
		t.row_class = (r) => (r.overdue_days > 0 ? "ct-row-red" : "");
		return [
			{ actions: () => [["log", "💬", __("Log interaction (closes this follow-up)")], ["done", "✔", __("Mark done")], ["open360", "🔎", __("Customer 360")]], label: __("Actions"), width: 110 },
			{ field: "due", label: __("Due Date"), type: "Date", editable: (r) => (r.kind === "Inquiry" ? { doctype: "Opportunity", name: r.opportunity, fieldname: "custom_next_follow_up_date" } : { doctype: "ToDo", name: r.todo, fieldname: "date" }), reload: 1 },
			{ field: "overdue_days", label: __("Days Overdue"), type: "Int", calc: 1, cls: (r) => (r.overdue_days > 0 ? "ct-red" : "") },
			{ field: "opportunity", label: __("Inquiry ID"), render: id_link("Opportunity", "opportunity"), width: 140 },
			{ field: "party_name", label: __("Customer"), render: party_link, width: 220 },
			{ field: "market", label: __("Market"), calc: 1, width: 80 },
			{ field: "stage", label: __("Current Stage"), calc: 1, width: 200 },
			{ field: "next_action", label: __("Next Action Planned"), editable: (r) => (r.kind === "Inquiry" ? { doctype: "Opportunity", name: r.opportunity, fieldname: "custom_next_action" } : { doctype: "ToDo", name: r.todo, fieldname: "description" }), long: 1, wrap: 1, width: 280 },
			{ field: "owner", label: __("Sales Owner"), calc: 1, width: 160 },
		];
	},
	customers: (t) => {
		const pe = (field, extra = {}) => Object.assign({ editable: (r) => ({ doctype: r.party_type, name: r.party, fieldname: field }) }, extra);
		const lead_only = (r) => r.party_type === "Lead";
		return [
			{ actions: () => [["log", "💬", __("Log interaction")], ["inquiry", "➕", __("New inquiry")], ["request", "📨", __("New request")], ["open360", "🔎", __("Customer 360")]], label: __("Actions"), width: 130 },
			{ field: "party_name", label: __("Customer Name"), render: party_link, width: 230, ...pe("party_name"), can_edit: lead_only },
			{ field: "market", label: __("Market"), calc: 1, width: 80 },
			{ field: "country", label: __("Country"), ...pe("country"), can_edit: lead_only, options: sel("countries") },
			{ field: "city", label: __("City / State"), calc: 1, width: 140 },
			{ field: "segment", label: __("Segment"), options: sel("segments"), ...pe("segment"), width: 160 },
			{ field: "contact_person", label: __("Contact Person"), calc: 1, width: 150 },
			{ field: "designation", label: __("Designation"), ...pe("designation"), can_edit: lead_only },
			{ field: "phone", label: __("Phone / Mobile"), ...pe("phone"), can_edit: lead_only, width: 130 },
			{ field: "email", label: __("Email"), ...pe("email"), can_edit: lead_only, width: 190 },
			{ field: "currency", label: __("Currency"), options: sel("currencies"), ...pe("currency"), width: 80 },
			{ field: "incoterm", label: __("Default Incoterm"), options: sel("incoterms"), ...pe("incoterm"), width: 90 },
			{ field: "payment_terms", label: __("Default Payment Terms"), options: sel("payment_terms"), ...pe("payment_terms"), width: 170 },
			{ field: "source", label: __("Lead Source"), options: sel("sources"), ...pe("source"), can_edit: lead_only, width: 140 },
			{ field: "owner", label: __("Sales Owner"), options: owners, ...pe("owner"), width: 150 },
			{ field: "temperature", label: __("Customer Status"), options: sel("statuses"), ...pe("temperature"), cls: (r) => (r.temperature === "Hot / Active" ? "ct-high" : ""), width: 120 },
			{ field: "priority", label: __("Priority"), options: sel("priorities"), ...pe("priority"), width: 80 },
			{ field: "cycle", label: __("Follow-up Cycle (Days)"), options: (tt) => tt.boot.cycles.map(String), ...pe("cycle"), width: 90 },
			{ field: "first_contact", label: __("First Contact Date"), type: "Date", calc: 1 },
			{ field: "remarks", label: __("Remarks"), ...pe("remarks"), long: 1, wrap: 1, width: 260 },
		];
	},
	products: (t) => {
		t.row_class = (r) => (r.category === "Out of Scope" ? "ct-row-muted" : "");
		const it = (field, extra = {}) => Object.assign({ editable: ed("Item", field) }, extra);
		return [
			{ actions: () => [["open_item", "↗", __("Open item")]], label: "", width: 40 },
			{ field: "name", label: __("Product Code"), render: id_link("Item"), width: 110 },
			{ field: "item_name", label: __("Product Name"), ...it("item_name"), width: 220 },
			{ field: "item_group", label: __("Category"), options: (tt) => tt.boot.categories.filter((c) => c !== "Out of Scope"), ...it("item_group"), width: 150 },
			{ field: "custom_standard_sizes", label: __("Standard Sizes / Fill Capacity"), ...it("custom_standard_sizes"), long: 1, wrap: 1, width: 220 },
			{ field: "custom_specification", label: __("Diameter / Specification"), ...it("custom_specification"), long: 1, wrap: 1, width: 200 },
			{ field: "custom_typical_application", label: __("Typical Application"), ...it("custom_typical_application"), long: 1, wrap: 1, width: 200 },
			{ field: "customs_tariff_number", label: __("HS Code"), ...it("customs_tariff_number"), width: 100 },
			{ field: "custom_export_pack_details", label: __("Export Pack Details"), ...it("custom_export_pack_details"), long: 1, wrap: 1, width: 180 },
			{ field: "custom_in_scope", label: __("In Scope"), type: "Check", options: () => [__("Yes"), __("No")], ...it("custom_in_scope"), reload: 1, width: 80 },
			{ field: "description", label: __("Remarks / Description"), ...it("description"), long: 1, wrap: 1, width: 240 },
		];
	},
};

const HELP = {
	inquiries: __("One row per inquiry. Light-yellow cells are editable – click, change, press Enter. Changing the Inquiry Stage to a Lost stage declares the inquiry lost with that reason; Order Confirmed marks it converted and offers the Sales Order. Red rows: open inquiries with no contact for more than 10 days."),
	communications: __("One row per interaction (call, WhatsApp, email, sample, visit). Use <b>Log Interaction</b> – never overwrite an old row. The next follow-up date creates a ToDo automatically and updates the inquiry. Quotations and sample dispatches submitted in ERPNext are logged here automatically."),
	requests: __("One row per thing the customer asked for. Record the response with ↩ (or type the Response Date). Response time, target and the On Time / Delayed / Overdue verdict calculate themselves; the SLA alerts the owner when a reply is overdue."),
	followups: __("Your call list: every inquiry or ToDo due up to the selected date. 💬 logs the call and closes the follow-up, ✔ just marks it done. Edit the date to reschedule."),
	customers: __("One row per company (Leads and converted Customers). Market, currency, incoterm and payment terms set here flow into every new inquiry."),
	products: __("Every product you offer. Untick In Scope for products you do not make – inquiries for them show as Out of Scope."),
	dashboard: __("Live position split Domestic / Export / Total."),
	daily: __("Pick any date. Work the follow-up call list at the bottom with the action buttons."),
	weekly: __("Pick any date inside the week – it snaps to Monday–Sunday. Red rows in the customer table were not contacted this week."),
	monthly: __("Pick any date inside the month."),
	product_summary: __("Inquiries per product split Domestic / Export, with pipeline position, quotations, quantity and value."),
	customer_summary: __("Every customer with their history to date. Red rows: no contact within their follow-up cycle."),
	customer_360: __("Full profile, every interaction and every request-and-response cycle for one customer."),
};

// ======================================================================
// Report view: KPI tiles, "action needed" alerts and charts above each report,
// and condition colours in the report tables. Built from the same data as the
// detail tables, so the picture and the numbers always agree.
// ======================================================================

const PREV_LABEL = { daily: __("previous day"), weekly: __("last week"), monthly: __("last month") };

function prev_filters(sheet, f, today) {
	if (!PREV_LABEL[sheet]) return null;
	const d = f.date || today;
	const shift = { daily: () => frappe.datetime.add_days(d, -1), weekly: () => frappe.datetime.add_days(d, -7), monthly: () => frappe.datetime.add_months(d, -1) };
	return Object.assign({}, f, { date: shift[sheet]() });
}

const C = { dom: "#4c8ce4", exp: "#f0a04b", green: "#48bb74", red: "#e5605e", amber: "#ecb42e", grey: "#a3adbb", purple: "#8a6fd6", cyan: "#3fb8c6", blue: "#4c8ce4", pink: "#e47ab0" };
const PALETTE = [C.blue, C.exp, C.green, C.purple, C.cyan, C.red, C.amber, C.pink, C.grey];

// lower is better for these measures (a rise is shown in red)
const LOWER_IS_BETTER = /overdue|pending|late|not answered|no response|lost|slowest|average response|avg response|negative|days since|idle/i;

// condition rules for the measure tables: good / warn / bad on the total
function measure_status(r) {
	const m = (r.measure || "").trim(), v = r.total;
	if (v === null || v === undefined || r.is_total) return null;
	const n = flt(v);
	const pct = (good, warn) => (n >= good ? "good" : n >= warn ? "warn" : "bad");
	if (/call connect rate/i.test(m)) return pct(60, 40);
	if (/on-time response rate/i.test(m)) return pct(90, 75);
	if (/conversion rate/i.test(m)) return pct(25, 10);
	if (/follow-ups (due|overdue)|pending beyond target|responded late/i.test(m)) return n > 0 ? "bad" : "good";
	if (/requests still pending|requests pending|no response|calls not answered|^lost$|inquiries lost/i.test(m)) return n > 0 ? "warn" : null;
	if (/positive outcomes|orders confirmed|inquiries won|won \/ converted|responded on time/i.test(m)) return n > 0 ? "good" : null;
	return null;
}

function delta_html(cur, prev, r) {
	if (prev === null || prev === undefined || cur === null || cur === undefined) return "";
	const d = flt(cur) - flt(prev);
	if (!d) return `<span class="ct-dl ct-dl-flat">=</span>`;
	const lower = LOWER_IS_BETTER.test(r.measure || r.label || "");
	const good = lower ? d < 0 : d > 0;
	const txt = r.fmt === "Currency" ? format_currency(Math.abs(d), "INR", 0) : r.fmt === "Percent" ? `${flt(Math.abs(d), 1)} pts` : flt(Math.abs(d), 1);
	return `<span class="ct-dl ${good ? "ct-dl-good" : "ct-dl-bad"}">${d > 0 ? "▲" : "▼"} ${txt}</span>`;
}

const PILLS = {
	outcome: (v) => (/^positive/i.test(v) ? "green" : /^negative/i.test(v) ? "red" : /no response/i.test(v) ? "orange" : /neutral/i.test(v) ? "blue" : "grey"),
	temperature: (v) => ({ "Hot / Active": "green", Warm: "orange", Cold: "blue", Converted: "green", Lost: "red" })[v] || "grey",
	market: (v) => (v === "Export" ? "orange" : v === "Domestic" ? "blue" : "grey"),
	in_scope: (v) => (v === "Yes" ? "green" : "grey"),
	verdict: (v) => ({ "On Time": "green", "Within Target": "blue", Delayed: "orange", Overdue: "red" })[v] || "grey",
};

function cond_pill(fieldname, v, boot) {
	if (v === null || v === undefined || v === "") return "";
	let colour = null;
	if (fieldname === "stage") {
		const g = ((boot.stages || []).find((s) => s.stage === v) || {}).group;
		colour = { Open: "blue", Won: "green", Lost: "red", Dormant: "grey" }[g];
	} else if (fieldname === "status" || fieldname === "temperature") {
		colour = PILLS.temperature(v);
		if (["Open"].includes(v)) colour = "blue";
		if (["Completed", "Closed", "Cancelled"].includes(v)) colour = "grey";
	} else if (PILLS[fieldname]) {
		colour = PILLS[fieldname](v);
	}
	return colour ? `<span class="ct-pill ct-pill-${colour}">${frappe.utils.escape_html(String(v))}</span>` : "";
}

const DATE_DUE_FIELDS = ["next_follow_up", "due", "custom_next_follow_up_date", "custom_committed_date"];
const DATABAR_FIELDS = ["total", "dom", "exp", "value", "qty", "interactions", "calls", "messages", "emails", "quoted", "received", "responded", "inq_dom", "inq_exp", "connected", "quotes", "inquiries", "samples_quotes", "open", "inr"];

function cond_cell(c, r, today) {
	const v = r[c.fieldname];
	if (v === null || v === undefined || v === "") return "";
	const n = flt(v);
	switch (c.fieldname) {
		case "overdue_days": return n >= 7 ? "ct-c-bad" : n > 0 ? "ct-c-warn" : "";
		case "days_idle": return n > 30 ? "ct-c-bad" : n > 10 ? "ct-c-warn" : "ct-c-good";
		case "days": return r.target === null || r.target === undefined ? "" : n > r.target ? "ct-c-bad" : n === r.target ? "ct-c-warn" : "ct-c-good";
		case "pending": return n > 0 ? "ct-c-warn" : "";
		case "avg_response": case "avg_days": return n > 5 ? "ct-c-bad" : n > 2 ? "ct-c-warn" : "ct-c-good";
		case "on_time_pct": return n >= 90 ? "ct-c-good" : n >= 75 ? "ct-c-warn" : "ct-c-bad";
		case "won": return n > 0 ? "ct-c-good" : "";
		case "lost": return n > 0 && n >= flt(r.won) ? "ct-c-bad" : n > 0 ? "ct-c-warn" : "";
	}
	if (DATE_DUE_FIELDS.includes(c.fieldname) && today) {
		if (r.status_label === "Done" || r.verdict === "On Time" || r.verdict === "Delayed") return "";
		return v < today ? "ct-c-bad" : v === today ? "ct-c-warn" : "";
	}
	return "";
}

class ReportView {
	constructor(t, data, $r) {
		this.t = t;
		this.data = data;
		this.$r = $r;
		this.today = t.boot.today;
	}

	static parts(data, type) {
		const out = [];
		((data && data.sections) || []).forEach((sec) => sec.forEach((p) => { if (!type || p.type === type) out.push(p); }));
		return out;
	}

	find(title, type, data) {
		const strip = (s) => (s || "").replace(/\s*\(.*\)\s*$/, "").toLowerCase();
		return ReportView.parts(data || this.data, type).find((p) => strip(p.title).startsWith(strip(title)));
	}

	// a block as {measure: row}; measures are trimmed
	block(title, data) {
		const p = this.find(title, "block", data);
		return p ? Object.fromEntries(p.rows.map((r) => [r.measure.trim(), r])) : {};
	}

	rows(title) {
		const p = this.find(title);
		return (p && p.rows) || [];
	}

	val(title, measure, col = "total", data) {
		const r = this.block(title, data)[measure];
		return r ? r[col] : null;
	}

	pval(title, measure, col = "total") {
		return this.data.prev ? this.val(title, measure, col, this.data.prev) : null;
	}

	tiles(list) {
		const $t = $(`<div class="ct-tiles"></div>`).appendTo(this.$r);
		list.filter(Boolean).forEach((k) => {
			const v = k.value;
			const shown = v === null || v === undefined ? "–" : k.fmt === "Currency" ? format_currency(v, "INR", 0) : k.fmt === "Percent" ? `${flt(v, 1)}%` : flt(v) % 1 ? flt(v, 1) : cint(v);
			const dl = k.prev !== undefined && k.prev !== null ? delta_html(v, k.prev, { measure: k.lower ? "pending" : "", fmt: k.fmt }) : "";
			const $k = $(`<div class="ct-tile ct-tile-${k.status || "neutral"} ${k.go || k.on ? "ct-click" : ""}">
				<div class="ct-tile-label">${k.label}</div>
				<div class="ct-tile-value ${String(shown).length > 9 ? "ct-tile-long" : ""}">${shown}</div>
				<div class="ct-tile-foot">${dl}${dl && k.sub ? " · " : ""}${k.sub ? `<span>${k.sub}</span>` : ""}</div></div>`).appendTo($t);
			if (k.go) $k.attr("data-go", k.go).attr("data-filter", k.filter ? JSON.stringify(k.filter) : null);
			if (k.on) $k.on("click", k.on);
			if (k.drill) $k.addClass("ct-click").on("click", () => this.t.drill_to(k.drill));
		});
	}

	alerts(list) {
		list = list.filter(Boolean);
		const $a = $(`<div class="ct-alerts"><div class="ct-alerts-title">${__("What needs a decision")}</div></div>`).appendTo(this.$r);
		if (!list.length) list = [{ level: "good", text: __("Nothing needs attention – everything is within target.") }];
		const icon = { bad: "●", warn: "●", good: "✓", info: "●" };
		list.forEach((a) => {
			const $i = $(`<div class="ct-alert ct-alert-${a.level}"><span class="ct-alert-dot">${icon[a.level]}</span><span class="ct-alert-text">${a.text}</span>${a.cta ? `<button class="btn btn-xs btn-default ct-alert-btn">${a.cta}</button>` : ""}</div>`).appendTo($a);
			const $b = $i.find(".ct-alert-btn");
			if (a.go) $b.attr("data-go", a.go).attr("data-filter", a.filter ? JSON.stringify(a.filter) : null);
			if (a.on) $b.on("click", a.on);
		});
	}

	// charts: [{title, sub, type, labels, datasets, colors, wide, ...frappe chart options}]
	charts(list) {
		list = list.filter((c) => c && c.labels && c.labels.length && c.datasets.some((d) => d.values.some((x) => flt(x))));
		if (!list.length) return;
		const $g = $(`<div class="ct-charts"></div>`).appendTo(this.$r);
		list.forEach((c) => {
			const $c = $(`<div class="ct-chart-card ${c.wide ? "ct-chart-wide" : ""}"><div class="ct-chart-title">${c.title}${c.sub ? `<span>${c.sub}</span>` : ""}</div><div class="ct-chart"></div></div>`).appendTo($g);
			const opts = Object.assign({}, c, { data: { labels: c.labels, datasets: c.datasets } });
			["title", "sub", "labels", "datasets", "wide", "horizontal", "drill"].forEach((k) => delete opts[k]);
			if (c.type === "donut" || c.type === "pie" || c.type === "percentage") opts.height = c.height || 230;
			if (c.horizontal) {
				// long names (stages, products, customers) stay readable as horizontal bars
				opts.barOptions = Object.assign({}, c.barOptions, { horizontal: 1, labelWidth: c.labelWidth || (c.wide ? 230 : 170) });
			}
			if (c.drill) $c.find(".ct-chart-title").append(`<span class="ct-click-hint">${__("click to open")}</span>`);
			this.t.pending_charts.push({ el: $c.find(".ct-chart")[0], opts, drill: c.drill });
		});
	}

	// non-zero rows of a categorical block as chart data, Domestic / Export stacked
	split(title, filter, limit) {
		let rows = Object.values(this.block(title)).filter((r) => !r.is_total && flt(r.total) > 0 && (!filter || filter(r.measure.trim())));
		rows.sort((a, b) => flt(b.total) - flt(a.total));
		if (limit) rows = rows.slice(0, limit);
		const market = this.t.filters.market;
		const datasets = [];
		if (market !== "Export") datasets.push({ name: __("Domestic"), values: rows.map((r) => flt(r.Domestic)) });
		if (market !== "Domestic") datasets.push({ name: __("Export"), values: rows.map((r) => flt(r.Export)) });
		const colors = [], markets = [];
		if (market !== "Export") { colors.push(C.dom); markets.push("Domestic"); }
		if (market !== "Domestic") { colors.push(C.exp); markets.push("Export"); }
		const keys = rows.map((r) => r.measure);
		return { labels: rows.map((r) => short(r.measure.trim(), 30)), datasets, colors, barOptions: { stacked: 1, spaceRatio: 0.4 }, horizontal: 1, drill: this.bdrill(title, keys, markets) };
	}

	totals(title, filter, limit) {
		let rows = Object.values(this.block(title)).filter((r) => !r.is_total && flt(r.total) > 0 && (!filter || filter(r.measure.trim())));
		rows.sort((a, b) => flt(b.total) - flt(a.total));
		if (limit) rows = rows.slice(0, limit);
		return { labels: rows.map((r) => short(r.measure.trim(), 30)), datasets: [{ name: __("Total"), values: rows.map((r) => flt(r.total)) }], drill: this.bdrill(title, rows.map((r) => r.measure)) };
	}

	// a chart built from a block opens what the matching table row opens
	bdrill(title, keys, markets) {
		const part = this.find(title, "block");
		if (!part) return null;
		return (i, ds) => {
			const row = part.rows.find((r) => r.measure === keys[i]);
			return block_drill(this.t, part, row, markets && ds !== null && ds !== undefined ? markets[ds] : null);
		};
	}

	// this period vs the one before, for a list of measures of one block
	compare(title, measures) {
		if (!this.data.prev) return null;
		const cur = this.block(title), prev = this.block(title, this.data.prev);
		measures = measures.filter((m) => cur[m] && (flt(cur[m].total) || (prev[m] && flt(prev[m].total))));
		return {
			labels: measures.map((m) => short(m.replace(/^of which /, "Calls ").replace(/^Calls attempted$/, "Calls made"), 30)),
			datasets: [
				{ name: PREV_LABEL[this.t.sheet].replace(/^./, (x) => x.toUpperCase()), values: measures.map((m) => flt((prev[m] || {}).total)) },
				{ name: __("This period"), values: measures.map((m) => flt(cur[m].total)) },
			],
			colors: [C.grey, C.blue],
			barOptions: { spaceRatio: 0.35 },
			horizontal: 1,
			drill: (i) => measure_drill(this.t, measures[i], null),
		};
	}
}

function short(s, n = 22) {
	s = String(s || "");
	return s.length > n ? s.slice(0, n - 1) + "…" : s;
}

const sum = (rows, f) => rows.reduce((a, r) => a + flt(typeof f === "function" ? f(r) : r[f]), 0);
const pct_of = (a, b) => (flt(b) ? (100 * flt(a)) / flt(b) : null);
const ACT_MEASURES = ["Calls attempted", "of which connected", "of which not answered", "WhatsApp / SMS messages", "Emails sent", "Samples dispatched", "Quotations / PI sent", "Visits / meetings", "New inquiries received"];
const MIX_MEASURES = ["of which connected", "of which not answered", "WhatsApp / SMS messages", "Emails sent", "Samples dispatched", "Quotations / PI sent", "Visits / meetings"];

// ---------------------------------------------------------------------- drill-down
// Every number, bar, slice and name in a report opens the records behind it: the sheet
// (Inquiry Tracker, Communication Log, ...) filtered to just those rows, Customer 360, or an
// ERPNext list.

function drill_match(r, where) {
	return where.every((w) => {
		const v = r[w.field];
		if (w.op === "prefix") return String(v || "").startsWith(w.value);
		if (w.op === "between") return !!v && String(v) >= w.value[0] && String(v) <= w.value[1];
		if (w.op === "range") return v !== null && v !== undefined && v !== "" && flt(v) >= w.value[0] && flt(v) <= w.value[1];
		const vals = Array.isArray(w.value) ? w.value : [w.value];
		return vals.map(String).includes(String(v === null || v === undefined ? "" : v));
	});
}

// the report's own period, so a drill shows the same records the number counted
function period_of(t) {
	const d = t.filters.date || t.boot.today;
	const m = moment(d);
	const f = (x) => x.format("YYYY-MM-DD");
	if (t.sheet === "daily") return [d, d];
	if (t.sheet === "weekly") {
		const p = t.data && t.data.period;
		return p && p.from ? [p.from, p.to] : [f(m.clone().isoWeekday(1)), f(m.clone().isoWeekday(7))];
	}
	if (t.sheet === "monthly") return [f(m.clone().startOf("month")), f(m.clone().endOf("month"))];
	return null;
}

const CALLS = ["Call - Connected", "Call - Not Answered", "Call - Busy / Call Back"];
const MEASURE_CHANNELS = {
	"Calls attempted": CALLS,
	"of which connected": ["Call - Connected"],
	"of which not answered": ["Call - Not Answered", "Call - Busy / Call Back"],
	"Calls not answered": ["Call - Not Answered", "Call - Busy / Call Back"],
	"Call connect rate (%)": CALLS,
	"WhatsApp / SMS messages": ["WhatsApp Message", "SMS / Text Message"],
	"Emails sent": ["Email"],
	"Samples dispatched": ["Sample Dispatched"],
	"Quotations / PI sent": ["Quotation Sent", "Proforma Invoice Sent"],
	"Visits / meetings": ["Personal Visit / Meeting", "Virtual Meeting"],
};

const with_market = (where, market) => (market ? where.concat([{ field: "market", value: market }]) : where);
const mlabel = (label, market) => (market ? `${label} · ${__(market)}` : label);

function comm_drill(t, where, label, win) {
	win = win === undefined ? period_of(t) : win;
	return { sheet: "communications", where, label, filters: win ? { from_date: win[0], to_date: win[1], include_planned: 0 } : { from_date: "2000-01-01", to_date: "", include_planned: 0 } };
}
const inq_drill = (where, label) => ({ sheet: "inquiries", where, label, filters: { stage_group: "" } });
const req_drill = (where, label, pending) => ({ sheet: "requests", where, label, filters: { pending_only: pending ? 1 : 0 } });

function measure_drill(t, m, market) {
	const win = period_of(t);
	const W = (w) => with_market(w, market);
	const L = (l) => mlabel(l, market);
	if (MEASURE_CHANNELS[m]) return comm_drill(t, W([{ field: "channel", value: MEASURE_CHANNELS[m] }]), L(m.replace(/^of which /, "Calls ")));
	if (/^total interactions|^interactions logged$/i.test(m)) return comm_drill(t, W([]), L(__("All interactions")));
	if (m === "Positive outcomes") return comm_drill(t, W([{ field: "outcome", value: "Positive - Moving Ahead" }]), L(m));
	if (m === "No response") return comm_drill(t, W([{ field: "outcome", value: "No Response" }]), L(m));
	if (m === "Open inquiries") return inq_drill(W([{ field: "stage_group", value: "Open" }]), L(m));
	if (/won|orders confirmed|conversion rate/i.test(m)) return inq_drill(W([{ field: "stage_group", value: "Won" }]), L(__("Won inquiries")));
	if (/^lost$|inquiries lost/i.test(m)) return inq_drill(W([{ field: "stage_group", value: "Lost" }]), L(__("Lost inquiries")));
	if (m === "Dormant") return inq_drill(W([{ field: "stage_group", value: "Dormant" }]), L(m));
	if (/new inquiries|inquiries logged/i.test(m)) return inq_drill(W(win ? [{ field: "transaction_date", op: "between", value: win }] : []), L(m));
	if (/follow-ups/i.test(m)) return { sheet: "followups" };
	if (/pending beyond target/i.test(m)) return req_drill(W([{ field: "verdict", value: "Overdue" }]), L(m), 1);
	if (/pending/i.test(m)) return req_drill(W([]), L(m), 1);
	if (/requests received/i.test(m)) return req_drill(W(win ? [{ field: "request_date", op: "between", value: win }] : []), L(m));
	if (/responded late/i.test(m)) return req_drill(W([{ field: "verdict", value: "Delayed" }].concat(win ? [{ field: "response_date", op: "between", value: win }] : [])), L(m));
	if (/responded on time/i.test(m)) return req_drill(W([{ field: "verdict", value: "On Time" }].concat(win ? [{ field: "response_date", op: "between", value: win }] : [])), L(m));
	if (/responses sent|response time|response rate|fastest|slowest/i.test(m)) return req_drill(W(win ? [{ field: "response_date", op: "between", value: win }] : [{ field: "status_label", value: "Responded" }]), L(__("Answered requests")));
	if (/customers in master/i.test(m)) return { sheet: "customers", where: W([]), label: L(m) };
	if (/quotations submitted|value quoted/i.test(m)) return { list: "Quotation", route_options: { docstatus: 1 } };
	return null;
}

function block_drill(t, part, row, market) {
	if (!part || !row) return null;
	const title = (part.title || "").replace(/\s*\(.*\)\s*$/, "");
	const m = row.measure.trim();
	const W = (w) => with_market(w, market);
	const L = (l) => mlabel(l, market);
	if (row.is_total) {
		if (/Pipeline|Product Category/.test(title)) return inq_drill(W([]), L(__("All inquiries")));
		if (/Lost Reason/.test(title)) return inq_drill(W([{ field: "stage_group", value: "Lost" }]), L(__("Lost inquiries")));
		if (/Communication Type|Outcome/.test(title)) return comm_drill(t, W([]), L(__("All interactions")));
		return null;
	}
	if (/^Pipeline by Inquiry Stage|^Lost Reason Analysis/.test(title)) return inq_drill(W([{ field: "stage", value: m }]), L(m));
	if (/^Activity by Communication Type/.test(title)) return comm_drill(t, W([{ field: "channel", value: m }]), L(m));
	if (/^Inquiries by Product Category/.test(title)) return inq_drill(W([{ field: "category", value: m === "Product not yet mapped" ? "" : m }]), L(m));
	if (/^Outcome of/.test(title)) return comm_drill(t, W([{ field: "outcome", value: m }]), L(m));
	if (/^Inquiry Funnel/.test(title)) {
		if (m === "Open inquiries") return inq_drill(W([{ field: "stage_group", value: "Open" }]), L(m));
		const f = (t.boot.funnel || []).find((x) => x.label === m);
		return f ? inq_drill(W([{ field: "stage", value: f.stages }]), L(m)) : null;
	}
	if (part.label === "Measure") return measure_drill(t, m, market);
	return null;
}

function table_drill(t, c, r) {
	if (c.fieldname === "party_name" && r.party) return { party: r.party, party_type: r.party_type, sheet: "customer_360", label: __("Customer 360") };
	if (c.fieldname === "item_name" && r.item_code) return inq_drill([{ field: "item_code", value: r.item_code }], r.item_name || r.item_code);
	if (c.fieldname === "issue_type" && t.sheet !== "requests") return req_drill([{ field: "issue_type", value: r.issue_type }], r.issue_type);
	if (c.fieldname === "month" && r.month) {
		const m = moment(r.month, "MMM YYYY");
		if (m.isValid()) return comm_drill(t, [], r.month, [m.clone().startOf("month").format("YYYY-MM-DD"), m.clone().endOf("month").format("YYYY-MM-DD")]);
	}
	return null;
}

const REPORT_VIEWS = {
	dashboard(v) {
		const K = "Key Numbers";
		const open = v.val(K, "Open inquiries"), won = v.val(K, "Won / converted"), lost = v.val(K, "Lost");
		const due = v.val(K, "Follow-ups due or overdue today"), pend = v.val(K, "Requests pending");
		const conv = v.val(K, "Conversion rate (Won / Inquiries) %");
		const calls_na = v.val(K, "Calls not answered"), inter = v.val(K, "Interactions logged");
		v.tiles([
			{ label: __("Open inquiries"), value: open, status: "neutral", sub: __("in the pipeline"), go: "inquiries", filter: { stage_group: "Open" } },
			{ label: __("Value quoted"), value: v.val(K, "Value quoted (INR)"), fmt: "Currency", status: "neutral", sub: __("{0} quotations", [cint(v.val(K, "Quotations submitted"))]), drill: measure_drill(v.t, "Value quoted (INR)") },
			{ label: __("Won / converted"), value: won, status: won ? "good" : "neutral", sub: __("{0} lost", [cint(lost)]), drill: measure_drill(v.t, "Won / converted") },
			{ label: __("Conversion rate"), value: conv, fmt: "Percent", status: conv === null ? "neutral" : conv >= 25 ? "good" : conv >= 10 ? "warn" : "bad", sub: __("won ÷ inquiries"), drill: measure_drill(v.t, "Won / converted") },
			{ label: __("Follow-ups due"), value: due, status: flt(due) ? "bad" : "good", sub: __("call today"), go: "followups" },
			{ label: __("Requests pending"), value: pend, status: flt(pend) ? "warn" : "good", sub: __("awaiting our reply"), go: "requests", filter: { pending_only: 1 } },
		]);
		const lost_split = Object.values(v.block("Pipeline by Inquiry Stage")).filter((r) => /^Lost/.test(r.measure) && flt(r.total)).sort((a, b) => flt(b.total) - flt(a.total));
		v.alerts([
			flt(due) && { level: "bad", text: __("<b>{0}</b> follow-ups are due or overdue. Call these customers today.", [cint(due)]), cta: __("Open Follow-ups Due"), go: "followups" },
			flt(pend) && { level: "warn", text: __("<b>{0}</b> customer requests are waiting for our reply.", [cint(pend)]), cta: __("Open Requests"), go: "requests", filter: { pending_only: 1 } },
			flt(lost) > flt(won) && { level: "warn", text: __("More inquiries lost (<b>{0}</b>) than won (<b>{1}</b>). Main reason: <b>{2}</b>.", [cint(lost), cint(won), lost_split[0] ? lost_split[0].measure.replace("Lost - ", "") : "–"]), cta: __("See Monthly MIS"), go: "monthly" },
			flt(inter) && flt(calls_na) / flt(inter) > 0.3 && { level: "warn", text: __("{0}% of interactions are unanswered calls – follow up on WhatsApp or e-mail.", [cint((100 * calls_na) / inter)]) },
		]);
		const groups = { Open: 0, Won: 0, Lost: 0, Dormant: 0 };
		const gmap = Object.fromEntries((v.t.boot.stages || []).map((s) => [s.stage, s.group]));
		Object.values(v.block("Pipeline by Inquiry Stage")).forEach((r) => { if (!r.is_total && gmap[r.measure.trim()]) groups[gmap[r.measure.trim()]] += flt(r.total); });
		const open_stages = new Set((v.t.boot.stages || []).filter((s) => s.group === "Open").map((s) => s.stage));
		v.charts([
			{ title: __("Pipeline health"), sub: __("all inquiries by result"), type: "donut", labels: Object.keys(groups).map((g) => __(g)), datasets: [{ values: Object.values(groups) }], colors: [C.blue, C.green, C.red, C.grey], drill: (i) => inq_drill([{ field: "stage_group", value: Object.keys(groups)[i] }], __("{0} inquiries", [__(Object.keys(groups)[i])])) },
			Object.assign({ title: __("Where open inquiries stand"), sub: __("open stages, Domestic / Export"), type: "bar", wide: 1 }, v.split("Pipeline by Inquiry Stage", (m) => open_stages.has(m))),
			{ title: __("Activity by channel"), sub: __("all interactions"), type: "pie", ...v.totals("Activity by Communication Type", null, 8), colors: PALETTE },
			Object.assign({ title: __("Inquiries by product category"), type: "bar" }, v.split("Inquiries by Product Category")),
		]);
	},

	daily(v) {
		const A = "Activity Summary", R = "Customer Requests & Our Response";
		const calls = v.val(A, "Calls attempted"), conn = v.val(A, "of which connected");
		const calllist = v.rows("Follow-up Call List");
		const overdue = calllist.filter((r) => flt(r.overdue_days) > 0);
		const beyond = v.val(R, "Pending beyond target");
		v.tiles([
			{ label: __("Interactions logged"), value: v.val(A, "Total interactions logged"), prev: v.pval(A, "Total interactions logged"), status: flt(v.val(A, "Total interactions logged")) ? "good" : "warn", drill: measure_drill(v.t, "Total interactions logged") },
			{ label: __("Call connect rate"), value: pct_of(conn, calls), fmt: "Percent", status: !flt(calls) ? "neutral" : pct_of(conn, calls) >= 60 ? "good" : pct_of(conn, calls) >= 40 ? "warn" : "bad", sub: __("{0} of {1} calls", [cint(conn), cint(calls)]), drill: measure_drill(v.t, "Calls attempted") },
			{ label: __("Quotations / PI sent"), value: v.val(A, "Quotations / PI sent"), prev: v.pval(A, "Quotations / PI sent"), status: "neutral", drill: measure_drill(v.t, "Quotations / PI sent") },
			{ label: __("New inquiries"), value: v.val(A, "New inquiries received"), prev: v.pval(A, "New inquiries received"), status: "neutral", drill: measure_drill(v.t, "New inquiries received") },
			{ label: __("Calls due today"), value: calllist.length - overdue.length, status: calllist.length - overdue.length ? "warn" : "good", go: "followups" },
			{ label: __("Overdue follow-ups"), value: overdue.length, status: overdue.length ? "bad" : "good", go: "followups", lower: 1 },
			{ label: __("Requests beyond target"), value: beyond, status: flt(beyond) ? "bad" : "good", drill: measure_drill(v.t, "Pending beyond target"), lower: 1 },
		]);
		const worst = overdue.slice().sort((a, b) => flt(b.overdue_days) - flt(a.overdue_days))[0];
		v.alerts([
			overdue.length && { level: "bad", text: __("<b>{0}</b> follow-ups are overdue – oldest: <b>{1}</b>, {2} days late.", [overdue.length, frappe.utils.escape_html(worst.party_name || ""), cint(worst.overdue_days)]), cta: __("Call list"), go: "followups" },
			flt(beyond) && { level: "bad", text: __("<b>{0}</b> customer requests are past their response target.", [cint(beyond)]), cta: __("Open Requests"), go: "requests", filter: { pending_only: 1 } },
			!flt(v.val(A, "Total interactions logged")) && { level: "warn", text: __("No interaction logged for this date yet.") , cta: __("Log Interaction"), on: () => v.t.dialog_log({}) },
			flt(v.val(A, "of which not answered")) > flt(conn) && { level: "warn", text: __("More calls unanswered than connected – try WhatsApp or e-mail for these customers.") },
		]);
		const buckets = [[__("Due today"), 0, 0], [__("1–3 days late"), 1, 3], [__("4–7 days late"), 4, 7], [__("Over a week late"), 8, 1e9]];
		v.charts([
			Object.assign({ title: __("Activity mix"), sub: __("Domestic / Export"), type: "bar" }, v.split(A, (m) => MIX_MEASURES.includes(m))),
			v.data.prev && Object.assign({ title: __("This day vs previous day"), type: "bar" }, v.compare(A, ACT_MEASURES)),
			{ title: __("Follow-up call list by delay"), type: "donut", labels: buckets.map((b) => b[0]), datasets: [{ values: buckets.map((b) => calllist.filter((r) => flt(r.overdue_days) >= b[1] && flt(r.overdue_days) <= b[2]).length) }], colors: [C.amber, C.exp, C.red, "#b83232"], drill: () => ({ sheet: "followups" }) },
		]);
	},

	weekly(v) {
		const W = "Week at a Glance", R = "Customer Requests & Our Response Time";
		const cust = v.rows("Customer-wise Activity This Week");
		const missed = cust.filter((r) => r.missed);
		const rate = v.val(W, "Call connect rate (%)"), ontime = v.val(R, "On-time response rate (%)");
		const overdue = v.val(W, "Follow-ups overdue at week end");
		const inter = v.val(W, "Total interactions logged"), pinter = v.pval(W, "Total interactions logged");
		v.tiles([
			{ label: __("Interactions"), value: inter, prev: pinter, status: "neutral", drill: measure_drill(v.t, "Total interactions logged") },
			{ label: __("Call connect rate"), value: rate, prev: v.pval(W, "Call connect rate (%)"), fmt: "Percent", status: rate === null ? "neutral" : rate >= 60 ? "good" : rate >= 40 ? "warn" : "bad", drill: measure_drill(v.t, "Calls attempted") },
			{ label: __("Quotations / PI sent"), value: v.val(W, "Quotations / PI sent"), prev: v.pval(W, "Quotations / PI sent"), status: "neutral", drill: measure_drill(v.t, "Quotations / PI sent") },
			{ label: __("Value quoted"), value: v.val(W, "Value quoted in week (INR)"), prev: v.pval(W, "Value quoted in week (INR)"), fmt: "Currency", status: "neutral", drill: measure_drill(v.t, "Value quoted") },
			{ label: __("Orders confirmed"), value: v.val(W, "Orders confirmed in week"), prev: v.pval(W, "Orders confirmed in week"), status: flt(v.val(W, "Orders confirmed in week")) ? "good" : "neutral", drill: measure_drill(v.t, "Orders confirmed in week") },
			{ label: __("On-time responses"), value: ontime, prev: v.pval(R, "On-time response rate (%)"), fmt: "Percent", status: ontime === null ? "neutral" : ontime >= 90 ? "good" : ontime >= 75 ? "warn" : "bad", drill: measure_drill(v.t, "Responses sent") },
			{ label: __("Overdue follow-ups"), value: overdue, status: flt(overdue) ? "bad" : "good", go: "followups", lower: 1 },
			{ label: __("Customers not contacted"), value: missed.length, sub: __("of {0}", [cust.length]), status: missed.length ? "warn" : "good", go: "customer_summary", filter: { needs_attention: 1 }, lower: 1 },
		]);
		v.alerts([
			flt(overdue) && { level: "bad", text: __("<b>{0}</b> follow-ups were still overdue at the end of the week.", [cint(overdue)]), cta: __("Open Follow-ups Due"), go: "followups" },
			ontime !== null && ontime < 80 && { level: "bad", text: __("Only <b>{0}%</b> of customer requests were answered on time (target 90%).", [flt(ontime, 1)]), cta: __("Open Requests"), go: "requests" },
			missed.length && { level: "warn", text: __("<b>{0}</b> customers had no contact this week: {1}.", [missed.length, missed.slice(0, 4).map((r) => frappe.utils.escape_html(r.party_name)).join(", ") + (missed.length > 4 ? " …" : "")]), cta: __("Customer Summary"), go: "customer_summary", filter: { needs_attention: 1 } },
			rate !== null && rate < 50 && { level: "warn", text: __("Call connect rate is <b>{0}%</b> – call at other times or switch to WhatsApp.", [flt(rate, 1)]) },
			pinter && inter < 0.8 * pinter && { level: "warn", text: __("Activity is down <b>{0}%</b> on last week ({1} → {2} interactions).", [cint(100 - (100 * inter) / pinter), cint(pinter), cint(inter)]) },
		]);
		const out = Object.values(v.block("Outcome of the Week's Interactions")).filter((r) => !r.is_total && flt(r.total));
		const answered_on = flt(v.val(R, "Responded on time")), late = flt(v.val(R, "Responded late")), pending = flt(v.val(R, "Requests still pending (all dates)"));
		const top = cust.slice().sort((a, b) => flt(b.interactions) - flt(a.interactions)).filter((r) => flt(r.interactions)).slice(0, 10);
		v.charts([
			Object.assign({ title: __("This week vs last week"), type: "bar", wide: 1 }, v.compare(W, ACT_MEASURES)),
			{ title: __("Outcome of the week's interactions"), type: "donut", labels: out.map((r) => short(r.measure)), datasets: [{ values: out.map((r) => flt(r.total)) }], colors: out.map((r) => ({ green: C.green, red: C.red, orange: C.exp, blue: C.blue, grey: C.grey })[PILLS.outcome(r.measure)]), drill: v.bdrill("Outcome of the Week's Interactions", out.map((r) => r.measure)) },
			{ title: __("Customer requests"), sub: __("on time / late / still pending"), type: "percentage", labels: [__("On time"), __("Late"), __("Pending")], datasets: [{ values: [answered_on, late, pending] }], colors: [C.green, C.red, C.amber], drill: (i) => measure_drill(v.t, ["Responded on time", "Responded late", "Requests still pending (all dates)"][i]) },
			{ title: __("Most active customers this week"), type: "bar", horizontal: 1, labels: top.map((r) => short(r.party_name, 22)), datasets: [{ name: __("Interactions"), values: top.map((r) => flt(r.interactions)) }], colors: [C.blue], drill: (i) => ({ party: top[i].party, party_type: top[i].party_type, sheet: "customer_360" }) },
		]);
	},

	monthly(v) {
		const M = "Month at a Glance", R = "Customer Requests & Our Response Time";
		const conv = v.val(M, "Conversion rate on the month's inquiries (%)"), ontime = v.val(R, "On-time response rate (%)");
		v.tiles([
			{ label: __("Interactions"), value: v.val(M, "Total interactions logged"), prev: v.pval(M, "Total interactions logged"), status: "neutral", drill: measure_drill(v.t, "Total interactions logged") },
			{ label: __("New inquiries"), value: v.val(M, "New inquiries received"), prev: v.pval(M, "New inquiries received"), status: "neutral", drill: measure_drill(v.t, "New inquiries received") },
			{ label: __("Won"), value: v.val(M, "Inquiries won"), prev: v.pval(M, "Inquiries won"), status: flt(v.val(M, "Inquiries won")) ? "good" : "neutral", drill: measure_drill(v.t, "Inquiries won") },
			{ label: __("Lost"), value: v.val(M, "Inquiries lost"), prev: v.pval(M, "Inquiries lost"), status: flt(v.val(M, "Inquiries lost")) ? "warn" : "good", lower: 1, drill: measure_drill(v.t, "Inquiries lost") },
			{ label: __("Conversion rate"), value: conv, prev: v.pval(M, "Conversion rate on the month's inquiries (%)"), fmt: "Percent", status: conv === null ? "neutral" : conv >= 25 ? "good" : conv >= 10 ? "warn" : "bad" },
			{ label: __("Value quoted"), value: v.val(M, "Value quoted in month (INR)"), prev: v.pval(M, "Value quoted in month (INR)"), fmt: "Currency", status: "neutral", drill: measure_drill(v.t, "Value quoted") },
			{ label: __("On-time responses"), value: ontime, prev: v.pval(R, "On-time response rate (%)"), fmt: "Percent", status: ontime === null ? "neutral" : ontime >= 90 ? "good" : ontime >= 75 ? "warn" : "bad", drill: measure_drill(v.t, "Responses sent") },
		]);
		const lost = Object.values(v.block("Lost Reason Analysis")).filter((r) => !r.is_total && flt(r.total)).sort((a, b) => flt(b.total) - flt(a.total));
		const slow = v.rows("Response Performance by Request Type").filter((r) => r.on_time_pct !== null && r.on_time_pct !== undefined && flt(r.responded) && flt(r.on_time_pct) < 75);
		const inter = v.val(M, "Total interactions logged"), pinter = v.pval(M, "Total interactions logged");
		v.alerts([
			lost.length && { level: "warn", text: __("Top lost reason: <b>{0}</b> ({1} of {2} lost inquiries). Review it with the team.", [lost[0].measure.replace("Lost - ", ""), cint(lost[0].total), cint(sum(lost, "total"))]) },
			ontime !== null && ontime < 80 && { level: "bad", text: __("On-time response rate is <b>{0}%</b> (target 90%).", [flt(ontime, 1)]), cta: __("Open Requests"), go: "requests" },
			slow.length && { level: "warn", text: __("Slow request types: {0}.", [slow.map((r) => `<b>${frappe.utils.escape_html(r.issue_type)}</b> (${flt(r.on_time_pct, 0)}% on time)`).join(", ")]) },
			pinter && inter < 0.8 * pinter && { level: "warn", text: __("Activity is down <b>{0}%</b> on last month.", [cint(100 - (100 * inter) / pinter)]) },
			conv !== null && conv >= 25 && { level: "good", text: __("Conversion on this month's inquiries is <b>{0}%</b>.", [flt(conv, 1)]) },
		]);
		const trend = v.rows("Rolling 12-Month Trend");
		const mon = (m) => String(m || "").replace(/^(\w{3})\w* (\d{2})?(\d{2})$/, "$1 $3");
		const funnel = Object.values(v.block("Inquiry Funnel")).filter((r) => flt(r.total) && r.measure.trim() !== "Open inquiries");
		const types = v.rows("Response Performance by Request Type").filter((r) => flt(r.responded));
		v.charts([
			{ title: __("12-month trend"), sub: __("activity and results"), type: "line", wide: 1, labels: trend.map((r) => mon(r.month)), datasets: [
				{ name: __("Interactions"), values: trend.map((r) => flt(r.interactions)) },
				{ name: __("Connected calls"), values: trend.map((r) => flt(r.connected)) },
				{ name: __("Quotations"), values: trend.map((r) => flt(r.quotes)) },
				{ name: __("Won"), values: trend.map((r) => flt(r.won)) }], colors: [C.blue, C.cyan, C.purple, C.green], lineOptions: { regionFill: 0, dotSize: 4 }, axisOptions: { xAxisMode: "tick", xIsSeries: 1 }, drill: (i) => table_drill(v.t, { fieldname: "month" }, trend[i]) },
			{ title: __("New inquiries per month"), sub: __("Domestic / Export"), type: "bar", labels: trend.map((r) => mon(r.month)), datasets: [{ name: __("Domestic"), values: trend.map((r) => flt(r.inq_dom)) }, { name: __("Export"), values: trend.map((r) => flt(r.inq_exp)) }], colors: [C.dom, C.exp], barOptions: { stacked: 1 }, axisOptions: { xAxisMode: "tick", xIsSeries: 1 }, drill: (i) => { const m = moment(trend[i].month, "MMM YYYY"); return inq_drill([{ field: "transaction_date", op: "between", value: [m.clone().startOf("month").format("YYYY-MM-DD"), m.clone().endOf("month").format("YYYY-MM-DD")] }], __("Inquiries of {0}", [trend[i].month])); } },
			{ title: __("Inquiry funnel"), sub: __("live position"), type: "bar", horizontal: 1, labels: funnel.map((r) => short(r.measure.trim(), 30)), datasets: [{ name: __("Inquiries"), values: funnel.map((r) => flt(r.total)) }], colors: [C.purple], drill: v.bdrill("Inquiry Funnel", funnel.map((r) => r.measure)) },
			{ title: __("Why we lose"), type: "pie", labels: lost.map((r) => r.measure.replace("Lost - ", "")), datasets: [{ values: lost.map((r) => flt(r.total)) }], colors: [C.red, C.exp, C.amber, C.grey, C.pink], drill: v.bdrill("Lost Reason Analysis", lost.map((r) => r.measure)) },
			{ title: __("On-time % by request type"), type: "bar", horizontal: 1, labels: types.map((r) => short(r.issue_type, 30)), datasets: [{ name: __("On time %"), values: types.map((r) => flt(r.on_time_pct)) }], colors: [C.green], drill: (i) => req_drill([{ field: "issue_type", value: types[i].issue_type }], types[i].issue_type) },
		]);
	},

	product_summary(v) {
		const rows = v.rows("All products");
		const used = rows.filter((r) => flt(r.total));
		const won = sum(rows, "won"), lost = sum(rows, "lost");
		v.tiles([
			{ label: __("Products enquired"), value: used.length, sub: __("of {0}", [rows.length]), status: "neutral" },
			{ label: __("Inquiries"), value: sum(rows, "total"), sub: __("{0} Domestic · {1} Export", [sum(rows, "dom"), sum(rows, "exp")]), status: "neutral" },
			{ label: __("Open"), value: sum(rows, "open"), status: "neutral", drill: measure_drill(v.t, "Open inquiries") },
			{ label: __("Won"), value: won, status: won ? "good" : "neutral", drill: measure_drill(v.t, "Inquiries won") },
			{ label: __("Lost"), value: lost, status: lost > won ? "bad" : lost ? "warn" : "good", drill: measure_drill(v.t, "Inquiries lost") },
			{ label: __("Value quoted"), value: sum(rows, "value"), fmt: "Currency", status: "neutral", drill: measure_drill(v.t, "Value quoted") },
		]);
		const losing = used.filter((r) => flt(r.lost) && flt(r.lost) >= flt(r.won)).sort((a, b) => flt(b.lost) - flt(a.lost));
		const idle = rows.filter((r) => r.in_scope === "Yes" && !flt(r.total));
		const out = used.filter((r) => r.in_scope === "No");
		v.alerts([
			losing.length && { level: "warn", text: __("Losing more than winning on: {0}.", [losing.slice(0, 4).map((r) => `<b>${frappe.utils.escape_html(r.item_name || r.item_code)}</b> (${cint(r.lost)} lost)`).join(", ")]) },
			idle.length && { level: "info", text: __("<b>{0}</b> in-scope products have no inquiry yet – a chance to promote them.", [idle.length]) },
			out.length && { level: "info", text: __("<b>{0}</b> out-of-scope products are still being asked for.", [out.length]) },
		]);
		const top = used.slice().sort((a, b) => flt(b.total) - flt(a.total)).slice(0, 10);
		const cats = {};
		used.forEach((r) => { cats[r.category || __("Other")] = (cats[r.category || __("Other")] || 0) + flt(r.value); });
		const catq = {};
		used.forEach((r) => { catq[r.category || __("Other")] = (catq[r.category || __("Other")] || 0) + flt(r.total); });
		v.charts([
			{ title: __("Top products by inquiries"), sub: __("open / won / lost"), type: "bar", wide: 1, horizontal: 1, labels: top.map((r) => short(r.item_name || r.item_code, 40)), datasets: [
				{ name: __("Open"), values: top.map((r) => flt(r.open)) }, { name: __("Won"), values: top.map((r) => flt(r.won)) }, { name: __("Lost"), values: top.map((r) => flt(r.lost)) }],
				colors: [C.blue, C.green, C.red], barOptions: { stacked: 1, spaceRatio: 0.4 }, drill: (i, ds) => inq_drill([{ field: "item_code", value: top[i].item_code }].concat(ds !== null && ds !== undefined ? [{ field: "stage_group", value: ["Open", "Won", "Lost"][ds] }] : []), (top[i].item_name || top[i].item_code) + (ds !== null && ds !== undefined ? ` · ${[__("Open"), __("Won"), __("Lost")][ds]}` : "")) },
			{ title: __("Inquiries by category"), type: "donut", labels: Object.keys(catq), datasets: [{ values: Object.values(catq) }], colors: PALETTE, drill: (i) => inq_drill([{ field: "category", value: Object.keys(catq)[i] }], Object.keys(catq)[i]) },
			{ title: __("Value quoted by category"), type: "pie", labels: Object.keys(cats), datasets: [{ values: Object.values(cats) }], colors: PALETTE, drill: (i) => inq_drill([{ field: "category", value: Object.keys(cats)[i] }], Object.keys(cats)[i]) },
		]);
	},

	customer_summary(v) {
		const rows = v.rows("Every customer");
		const att = rows.filter((r) => r.needs_attention);
		const hot = rows.filter((r) => r.temperature === "Hot / Active");
		const idle = rows.filter((r) => r.days_idle !== null && r.days_idle !== undefined);
		v.tiles([
			{ label: __("Customers"), value: rows.length, sub: __("{0} Domestic · {1} Export", [rows.filter((r) => r.market === "Domestic").length, rows.filter((r) => r.market === "Export").length]), status: "neutral", go: "customers" },
			{ label: __("Need attention"), value: att.length, status: att.length ? "bad" : "good", on: () => v.t.set_filters({ needs_attention: 1 }), lower: 1 },
			{ label: __("Hot / Active"), value: hot.length, status: hot.length ? "good" : "neutral", drill: { sheet: "customers", where: [{ field: "temperature", value: "Hot / Active" }], label: __("Hot / Active customers") } },
			{ label: __("Average days idle"), value: idle.length ? sum(idle, "days_idle") / idle.length : null, status: idle.length && sum(idle, "days_idle") / idle.length > 10 ? "warn" : "good", lower: 1 },
			{ label: __("Open inquiries"), value: sum(rows, "open_inquiries"), status: "neutral", go: "inquiries", filter: { stage_group: "Open" } },
			{ label: __("Requests pending"), value: sum(rows, "pending"), status: sum(rows, "pending") ? "warn" : "good", go: "requests", filter: { pending_only: 1 } },
		]);
		const cold_hot = hot.filter((r) => flt(r.days_idle) > 10);
		const never = rows.filter((r) => !r.last_contact);
		v.alerts([
			att.length && { level: "bad", text: __("<b>{0}</b> customers need attention (overdue follow-up, overdue reply or no contact in their cycle).", [att.length]), cta: __("Show only these"), on: () => v.t.set_filters({ needs_attention: 1 }) },
			cold_hot.length && { level: "warn", text: __("Hot customers going quiet: {0}.", [cold_hot.slice(0, 4).map((r) => `<b>${frappe.utils.escape_html(r.party_name)}</b> (${cint(r.days_idle)} days)`).join(", ")]) },
			never.length && { level: "info", text: __("<b>{0}</b> customers have never been contacted.", [never.length]) },
		]);
		const temps = {};
		rows.forEach((r) => { const k = r.temperature || __("Not set"); temps[k] = (temps[k] || 0) + 1; });
		const buckets = [[__("0–7 days"), 0, 7, C.green], [__("8–15 days"), 8, 15, C.amber], [__("16–30 days"), 16, 30, C.exp], [__("Over 30 days"), 31, 1e9, C.red]];
		const top = rows.filter((r) => flt(r.interactions)).sort((a, b) => flt(b.interactions) - flt(a.interactions)).slice(0, 10);
		v.charts([
			{ title: __("Customers by status"), type: "donut", labels: Object.keys(temps), datasets: [{ values: Object.values(temps) }], colors: Object.keys(temps).map((k) => ({ red: C.red, orange: C.exp, blue: C.blue, green: C.green, grey: C.grey })[PILLS.temperature(k)]), drill: (i) => { const k = Object.keys(temps)[i]; return { sheet: "customers", where: [{ field: "temperature", value: k === __("Not set") ? "" : k }], label: k }; } },
			{ title: __("Days since last contact"), sub: __("number of customers"), type: "bar", horizontal: 1, labelWidth: 110, labels: buckets.map((b) => b[0]), datasets: [{ name: __("Customers"), values: buckets.map((b) => idle.filter((r) => flt(r.days_idle) >= b[1] && flt(r.days_idle) <= b[2]).length) }], colors: [C.exp], drill: (i) => ({ sheet: "customer_summary", where: [{ field: "days_idle", op: "range", value: [buckets[i][1], buckets[i][2]] }], label: __("Last contact {0} ago", [buckets[i][0]]) }) },
			{ title: __("Most engaged customers"), sub: __("interactions to date"), type: "bar", wide: 1, horizontal: 1, labels: top.map((r) => short(r.party_name, 28)), datasets: [{ name: __("Calls"), values: top.map((r) => flt(r.calls)) }, { name: __("Messages"), values: top.map((r) => flt(r.messages)) }, { name: __("E-mails"), values: top.map((r) => flt(r.emails)) }, { name: __("Samples / quotes"), values: top.map((r) => flt(r.samples_quotes)) }], colors: [C.blue, C.green, C.purple, C.exp], barOptions: { stacked: 1, spaceRatio: 0.4 }, drill: (i) => ({ party: top[i].party, party_type: top[i].party_type, sheet: "customer_360" }) },
		]);
	},

	customer_360(v) {
		const kv = (title) => Object.fromEntries(((v.find(title, "kv") || {}).rows || []).map((r) => [r.label, r.value]));
		const prof = kv("Customer Profile"), act = kv("Activity to Date");
		const cycle = cint(prof["Follow-up Cycle (Days)"]) || 10;
		const since = act["Days since last contact"];
		const hist = v.rows("Complete Communication History");
		const reqs = v.rows("Request & Response History");
		const party = v.data.party || {};
		v.tiles([
			{ label: __("Days since last contact"), value: since, sub: __("follow-up cycle {0} days", [cycle]), status: since === null || since === undefined ? "warn" : since > cycle ? "bad" : since > cycle * 0.7 ? "warn" : "good", lower: 1 },
			{ label: __("Interactions"), value: act["Total interactions"], status: "neutral", drill: comm_drill(v.t, [{ field: "party", value: party.party }], party.party_name, null) },
			{ label: __("Open inquiries"), value: act["Open inquiries"], status: "neutral", drill: inq_drill([{ field: "party", value: party.party }, { field: "stage_group", value: "Open" }], __("Open inquiries of {0}", [party.party_name])) },
			{ label: __("Requests pending"), value: act["Requests pending"], status: flt(act["Requests pending"]) ? "warn" : "good", lower: 1, drill: req_drill([{ field: "party", value: party.party }], __("Requests of {0}", [party.party_name]), 1) },
			{ label: __("Avg response (days)"), value: act["Avg response (days)"], status: act["Avg response (days)"] === null || act["Avg response (days)"] === undefined ? "neutral" : flt(act["Avg response (days)"]) > 5 ? "bad" : flt(act["Avg response (days)"]) > 2 ? "warn" : "good", lower: 1 },
		]);
		const late = reqs.filter((r) => r.verdict === "Overdue" || r.verdict === "Delayed");
		const neg = hist.slice(0, 3).filter((r) => /^negative|no response/i.test(r.outcome || ""));
		const log = () => v.t.dialog_log({ party_type: party.party_type, party: party.party });
		v.alerts([
			(since === null || since === undefined) && { level: "warn", text: __("This customer has never been contacted."), cta: __("Log Interaction"), on: log },
			since > cycle && { level: "bad", text: __("No contact for <b>{0}</b> days – more than the {1}-day follow-up cycle.", [cint(since), cycle]), cta: __("Log Interaction"), on: log },
			late.length && { level: "warn", text: __("<b>{0}</b> requests from this customer were answered late or are overdue.", [late.length]) },
			neg.length && { level: "warn", text: __("Recent interactions ended with <b>{0}</b> – consider a visit or a call from the manager.", [neg.map((r) => r.outcome).join(", ")]) },
		]);
		const by = (f) => { const o = {}; hist.forEach((r) => { const k = r[f] || __("Not set"); o[k] = (o[k] || 0) + 1; }); return o; };
		const ch = by("channel"), oc = by("outcome");
		const months = [];
		for (let i = 11; i >= 0; i--) months.push(frappe.datetime.add_months(v.today, -i).slice(0, 7));
		v.charts([
			{ title: __("Interactions per month"), sub: __("last 12 months"), type: "bar", wide: 1, labels: months.map((m) => moment(m + "-01").format("MMM YY")), datasets: [{ name: __("Interactions"), values: months.map((m) => hist.filter((r) => (r.date || "").slice(0, 7) === m).length) }], colors: [C.blue], axisOptions: { xAxisMode: "tick", xIsSeries: 1 }, drill: (i) => comm_drill(v.t, [{ field: "party", value: party.party }], `${party.party_name} · ${moment(months[i] + "-01").format("MMM YYYY")}`, [months[i] + "-01", moment(months[i] + "-01").endOf("month").format("YYYY-MM-DD")]) },
			{ title: __("By channel"), type: "pie", labels: Object.keys(ch).map((k) => short(k)), datasets: [{ values: Object.values(ch) }], colors: PALETTE, drill: (i) => comm_drill(v.t, [{ field: "party", value: party.party }, { field: "channel", value: Object.keys(ch)[i] }], `${party.party_name} · ${Object.keys(ch)[i]}`, null) },
			{ title: __("Outcomes"), type: "donut", labels: Object.keys(oc).map((k) => short(k)), datasets: [{ values: Object.values(oc) }], colors: Object.keys(oc).map((k) => ({ green: C.green, red: C.red, orange: C.exp, blue: C.blue, grey: C.grey })[PILLS.outcome(k)]), drill: (i) => comm_drill(v.t, [{ field: "party", value: party.party }, { field: "outcome", value: Object.keys(oc)[i] }], `${party.party_name} · ${Object.keys(oc)[i]}`, null) },
		]);
	},
};
