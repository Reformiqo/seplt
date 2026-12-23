frappe.pages["bom-change-preview"].on_page_load = function (wrapper) {
	wrapper.page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("BOM Change Preview"),
		single_column: true,
	});
	wrapper.page.main.on("click", ".bom-toggle", (e) => toggle_branch($(e.currentTarget).closest("tr")));
	wrapper.page.main.on("click", ".expand-all", () => set_all_branches(wrapper.page.main, true));
	wrapper.page.main.on("click", ".collapse-all", () => set_all_branches(wrapper.page.main, false));
	wrapper.page.main.on("change", ".bom-select", () => update_selection_summary(wrapper.page.main));
};

frappe.pages["bom-change-preview"].on_page_show = function (wrapper) {
	const page = wrapper.page;
	const options = frappe.route_options;
	frappe.route_options = null;

	page.clear_actions();
	if (!options || !options.changes) {
		page.main.html(
			`<p class="text-muted p-4">${__("Open a BOM and click Preview Changes to start.")}</p>`
		);
		return;
	}
	// The desk router carries the options in the URL, so changes arrives as JSON text.
	load_preview(page, JSON.parse(options.changes), options.unsaved_bom);
};

async function load_preview(page, changes, unsaved_bom) {
	page.main.empty();
	const { message: preview } = await frappe.call({
		method: "seplt.overrides.bom.preview",
		args: { changes },
		freeze: true,
	});

	const ready = preview.rows.filter((row) => row.status === "Ready");
	if (unsaved_bom) {
		preview.warnings.push(
			__("{0} has unsaved edits. On confirmation only its BOM No changes are kept.", [unsaved_bom])
		);
	}
	page.main.html(get_preview_html(preview, ready, changes));
	// A long list starts closed, showing only the direct parents of the changed BOM.
	set_all_branches(page.main, preview.rows.length <= 20);

	page.set_secondary_action(__("Cancel"), () => window.history.back());
	if (ready.length && !preview.errors.length) {
		page.set_primary_action(__("Confirm & Update"), () => {
			const selected = get_selected_boms(page.main);
			if (!selected.length) {
				frappe.msgprint(__("Select at least one BOM to update."));
				return;
			}
			frappe.confirm(__("Update {0} selected BOMs? Submitted BOMs will get a new version.", [selected.length]), () =>
				confirm_update(page, changes, preview.rows, selected)
			);
		});
	}
}

async function confirm_update(page, changes, rows, selected_boms) {
	const { message: result } = await frappe.call({
		method: "seplt.overrides.bom.synchronize",
		args: { changes, previewed_rows: rows, selected_boms },
		freeze: true,
		freeze_message: __("Updating BOMs..."),
	});

	// Forms opened earlier would still show the BOMs as they were before.
	result.updated.forEach((d) => frappe.model.remove_from_locals("BOM", d.old_bom));

	page.clear_actions();
	page.main.html(get_result_html(result));
	frappe.show_alert({ message: __("BOMs updated"), indicator: "green" });
}

function get_preview_html(preview, ready, changes) {
	const blocked = preview.rows.filter((row) => row.status === "Blocked");
	const ready_boms = new Set(ready.map((row) => row.parent_bom));
	const shown = new Set();
	const body = Object.entries(changes)
		.map(
			([old_bom, new_bom]) => `<tr class="table-active">
				<td colspan="8">${__("Changed BOM")}: ${bom_link(old_bom)} → <b>${bom_link(new_bom)}</b></td>
			</tr>
			${get_tree_rows(preview.rows, old_bom, 1, shown, ready_boms).join("")}`
		)
		.join("");

	return `<div class="p-4">
		${get_messages_html(preview.errors, "danger")}
		${get_messages_html(preview.warnings, "warning")}
		<p>
			${__("Affected BOMs")}: <b>${count_boms(ready)}</b> &nbsp;
			<span class="selection-summary">${__("Selected to update")}: <b>${ready_boms.size}</b></span> &nbsp;
			${__("References to update")}: <b>${ready.length}</b> &nbsp;
			${__("Blocked BOMs")}: <b>${count_boms(blocked)}</b>
		</p>
		<p>
			${__("Each BOM is listed under the BOM it uses. Updates run from top to bottom.")}
			<button class="btn btn-xs btn-default expand-all">${__("Expand All")}</button>
			<button class="btn btn-xs btn-default collapse-all">${__("Collapse All")}</button>
		</p>
		<div class="table-responsive">
			<table class="table table-bordered">
				<thead><tr>
					<th>${__("Update")}</th>
					<th>${__("Used in (Parent BOM)")}</th>
					<th>${__("Level")}</th>
					<th>${__("BOM Status")}</th>
					<th>${__("Row")}</th>
					<th>${__("Child Item")}</th>
					<th>${__("Old BOM No")}</th>
					<th>${__("New BOM No")}</th>
					<th>${__("Status")}</th>
				</tr></thead>
				<tbody>${body}</tbody>
			</table>
		</div>
	</div>`;
}

// Table rows of all BOMs that use old_bom, each followed by the BOMs above it.
// A BOM used in several places gets its own branch only the first time.
function get_tree_rows(rows, old_bom, depth, shown, ready_boms) {
	const html = [];
	for (const row of rows.filter((d) => d.old_bom === old_bom)) {
		const branch = shown.has(row.parent_bom)
			? []
			: get_tree_rows(rows, row.parent_bom, depth + 1, shown.add(row.parent_bom), ready_boms);
		const show_select = ready_boms.has(row.parent_bom) && !shown.has(`selected:${row.parent_bom}`);
		html.push(get_row_html(row, depth, branch.length, show_select), ...branch);
		if (show_select) shown.add(`selected:${row.parent_bom}`);
	}
	return html;
}

function get_row_html(row, depth, branch_size, show_select) {
	const toggle = branch_size ? `<a class="bom-toggle" role="button"></a>` : "";
	return `<tr data-depth="${depth}">
		<td>${show_select ? `<input type="checkbox" class="bom-select" data-bom="${frappe.utils.escape_html(row.parent_bom)}" checked>` : ""}</td>
		<td style="min-width: 320px">
			<div class="d-flex" style="padding-left: ${(depth - 1) * 24}px">
				<div style="flex: 0 0 20px">${toggle}</div>
				<div>
					${bom_link(row.parent_bom)}
					${branch_size ? `<span class="text-muted small">(+${branch_size})</span>` : ""}
				</div>
			</div>
		</td>
		<td>${row.level}</td>
		<td>${__(row.bom_status)}</td>
		<td>${row.row_no}</td>
		<td>${frappe.utils.escape_html(row.child_item)}</td>
		<td>${bom_link(row.old_bom)}</td>
		<td>${frappe.utils.escape_html(row.new_bom)}</td>
		<td>
			<span class="indicator-pill ${row.status === "Ready" ? "green" : "red"}">${__(row.status)}</span>
			<div class="text-muted small">${frappe.utils.escape_html(row.reason)}</div>
		</td>
	</tr>`;
}

function get_selected_boms($main) {
	return $main.find(".bom-select:checked").map((_, input) => input.dataset.bom).get();
}

function update_selection_summary($main) {
	$main.find(".selection-summary b").text(get_selected_boms($main).length);
}

function toggle_branch($row) {
	const depth = $row.data("depth");
	const open = !$row.hasClass("open");
	// Everything down to the next row of the same depth belongs to this branch.
	const $branch = $row.nextUntil((i, tr) => !($(tr).data("depth") > depth));

	set_open($row, open);
	set_open($branch, false);
	$branch.hide();
	if (open) $branch.filter(`[data-depth=${depth + 1}]`).show();
}

function set_all_branches($main, open) {
	const $rows = $main.find("tr[data-depth]");
	set_open($rows, open);
	$rows.not("[data-depth=1]").toggle(open);
}

function set_open($rows, open) {
	$rows.toggleClass("open", open).find(".bom-toggle").text(open ? "▼" : "▶");
}

function get_result_html(result) {
	const rows = result.updated
		.map((d) => {
			const action = d.old_bom === d.new_bom ? __("Draft updated") : __("New version submitted");
			return `<tr><td>${bom_link(d.old_bom)}</td><td>${bom_link(d.new_bom)}</td><td>${action}</td></tr>`;
		})
		.join("");

	return `<div class="p-4">
		<p>${__("Synchronization Reference")}: <b>${result.reference}</b></p>
		<table class="table table-bordered">
			<thead><tr>
				<th>${__("Old BOM")}</th><th>${__("Updated BOM")}</th><th>${__("Action")}</th>
			</tr></thead>
			<tbody>${rows}</tbody>
		</table>
	</div>`;
}

function get_messages_html(messages, type) {
	return messages
		.map((text) => `<div class="alert alert-${type}">${frappe.utils.escape_html(text)}</div>`)
		.join("");
}

function count_boms(rows) {
	return new Set(rows.map((row) => row.parent_bom)).size;
}

function bom_link(name) {
	return `<a href="${frappe.utils.get_form_link("BOM", name)}">${frappe.utils.escape_html(name)}</a>`;
}
