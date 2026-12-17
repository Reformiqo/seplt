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
		this.$help.html(HELP[key] || "");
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
		return frappe.call({ method: API + "get_sheet", args: { sheet, filters: f } }).then((r) => {
			if (sheet !== this.sheet) return;
			this.data = r.message;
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
		const $r = $(`<div class="ct-report"><h3 class="ct-report-title">${frappe.utils.escape_html(data.title || "")}</h3></div>`);
		this.report_tables = [];
		(data.sections || []).forEach((section) => {
			const $row = $(`<div class="ct-section ct-cols-${section.length}"></div>`).appendTo($r);
			section.forEach((part) => $row.append(this.render_part(part)));
		});
		this.$body.empty().append($r);
		$r.find("[data-act]").on("click", (e) => {
			const el = e.currentTarget;
			const t = this.report_tables[el.dataset.t];
			ACTIONS[el.dataset.act](this, t.rows[el.dataset.ri]);
		});
		$r.find(".ct-block-row[data-link]").on("click", (e) => this.drill(e.currentTarget.dataset.link));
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
		const rows = p.rows.map((r) => {
			const bad = r.highlight === "bad" && flt(r.total) > 0;
			return `<tr class="${r.is_total ? "ct-total" : ""} ${bad ? "ct-red" : ""} ${r.measure.startsWith("   ") ? "ct-sub" : ""}"><td>${frappe.utils.escape_html(r.measure.trim())}</td><td>${f(r.Domestic, r)}</td><td>${f(r.Export, r)}</td><td><b>${f(r.total, r)}</b></td></tr>`;
		}).join("");
		return $(`<div class="ct-card"><div class="ct-card-title">${p.title}</div>
			<table class="ct-block"><thead><tr><th>${p.label}</th><th>${__("Domestic")}</th><th>${__("Export")}</th><th>${__("Total")}</th></tr></thead><tbody>${rows}</tbody></table></div>`);
	}

	render_table(p) {
		const ti = this.report_tables.length;
		let rows = p.rows || [];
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
			if (c.fieldname === "party_name" && r.party) {
				return `<a class="ct-party-link" href="/app/${frappe.router.slug(r.party_type)}/${encodeURIComponent(r.party)}" target="_blank">${frappe.utils.escape_html(v)}</a>`;
			}
			if (ft === "Date") return frappe.datetime.str_to_user(v);
			if (ft === "Currency") return format_currency(v, "INR", 0);
			if (ft === "Percent") return `${flt(v, 1)}%`;
			if (ft === "Float") return flt(v, 2);
			if (c.fieldname === "verdict") return `<span class="ct-verdict ct-v-${String(v).replace(/ /g, "-").toLowerCase()}">${v}</span>`;
			return frappe.utils.escape_html(String(v));
		};
		const acts = p.actions || [];
		const act_html = (r, ri) => acts.map((a) => {
			const m = REPORT_ACTIONS[a];
			if (!m || (m.show && !m.show(r))) return "";
			return `<button class="ct-act" data-t="${ti}" data-ri="${ri}" data-act="${m.act}" title="${m.title}">${m.icon}</button>`;
		}).join("");
		const red = (r) => r.missed || r.needs_attention || (r.overdue_days > 0) || r.verdict === "Overdue";
		const html = `<div class="ct-card ct-wide"><div class="ct-card-title">${p.title} <span class="text-muted">(${rows.length})</span></div>
			<div class="ct-scroll ct-scroll-sm"><table class="ct-grid ct-report-grid"><thead><tr>${acts.length ? `<th>${__("Actions")}</th>` : ""}${p.columns.map((c) => `<th>${c.label}</th>`).join("")}</tr></thead>
			<tbody>${rows.map((r, ri) => `<tr class="${red(r) ? "ct-row-red" : ""}">${acts.length ? `<td class="ct-actions">${act_html(r, ri)}</td>` : ""}${p.columns.map((c) => `<td class="${c.fieldname === "summary" ? "ct-wrap" : ""}">${fmt(c, r)}</td>`).join("")}</tr>`).join("") || `<tr><td colspan="${p.columns.length + (acts.length ? 1 : 0)}" class="ct-empty">${__("Nothing to show")}</td></tr>`}</tbody></table></div>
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

	drill() {}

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
