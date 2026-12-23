frappe.ui.form.on("BOM", {
	refresh(frm) {
		if (frm.is_new()) return;

		if (frm.doc.custom_change_source === "Automatic") {
			frm.dashboard.set_headline(
				__("Auto Changed – Multi-Level BOM Synchronization") +
					` (${frappe.utils.escape_html(frm.doc.custom_synchronization_reference)})`,
				"blue",
				true
			);
		}

		if (frm.doc.docstatus < 2 && frappe.model.can_submit("BOM")) {
			frm.add_custom_button(__("Preview Changes"), () => preview_bom_changes(frm));
		}
	},
});

async function preview_bom_changes(frm) {
	const changes = await get_edited_bom_nos(frm);
	if (Object.keys(changes).length) {
		open_bom_change_preview(frm, changes);
	} else {
		// Nothing edited, or a submitted BOM whose items table is locked.
		ask_for_bom_change(frm);
	}
}

// BOM Nos edited on the form but not saved yet, as {old BOM: new BOM}.
async function get_edited_bom_nos(frm) {
	const changes = {};
	if (!frm.is_dirty()) return changes;

	const saved = await frappe.db.get_doc("BOM", frm.doc.name);
	for (const old_row of saved.items) {
		const row = frm.doc.items.find((d) => d.name === old_row.name);
		if (!row || !row.bom_no || !old_row.bom_no || row.bom_no === old_row.bom_no) continue;

		if (changes[old_row.bom_no] && changes[old_row.bom_no] !== row.bom_no) {
			frappe.throw(__("{0} is replaced by two different BOMs.", [old_row.bom_no]));
		}
		changes[old_row.bom_no] = row.bom_no;
	}
	return changes;
}

async function ask_for_bom_change(frm) {
	// BOMs that can be replaced from here, as {BOM: item}.
	const items = {};

	// This BOM and its other versions, newest first.
	let versions = [];
	if (frm.doc.docstatus === 1) {
		versions = await frappe.db.get_list("BOM", {
			filters: { item: frm.doc.item, docstatus: 1, is_active: 1 },
			order_by: "creation desc",
			pluck: "name",
			limit: 0,
		});
		if (versions.length > 1) versions.forEach((name) => (items[name] = frm.doc.item));
	}

	// Its sub-assembly BOMs.
	frm.doc.items.filter((d) => d.bom_no).forEach((d) => (items[d.bom_no] = d.item_code));

	if (!Object.keys(items).length) {
		frappe.msgprint(__("This BOM has no sub-assembly BOMs and no other versions."));
		return;
	}

	const dialog = new frappe.ui.Dialog({
		title: __("Change BOM No"),
		fields: [
			{
				fieldname: "old_bom",
				label: __("Old BOM No"),
				fieldtype: "Select",
				options: Object.keys(items),
				reqd: 1,
				description: __("All BOMs that use this BOM will be updated."),
				onchange: () => {
					// Keep the new BOM only if it still fits the selected old BOM.
					const old_bom = dialog.get_value("old_bom");
					const new_bom = dialog.get_value("new_bom");
					if (new_bom === old_bom || items[new_bom] !== items[old_bom]) {
						dialog.set_value("new_bom", "");
					}
				},
			},
			{
				fieldname: "new_bom",
				label: __("New BOM No"),
				fieldtype: "Link",
				options: "BOM",
				reqd: 1,
				get_query: () => ({
					filters: {
						item: items[dialog.get_value("old_bom")] || "",
						name: ["!=", dialog.get_value("old_bom")],
						docstatus: 1,
						is_active: 1,
					},
				}),
			},
		],
		primary_action_label: __("Preview Changes"),
		primary_action(values) {
			dialog.hide();
			open_bom_change_preview(frm, { [values.old_bom]: values.new_bom });
		},
	});
	dialog.show();

	// Suggest replacing this BOM with the newest version. Opened from the newest
	// version, suggest replacing the one before it.
	if (versions.length > 1) {
		const is_newest = versions[0] === frm.doc.name;
		await dialog.set_value("old_bom", is_newest ? versions[1] : frm.doc.name);
		await dialog.set_value("new_bom", versions[0]);
	}
}

function open_bom_change_preview(frm, changes) {
	frappe.route_options = { changes: JSON.stringify(changes) };
	if (frm.is_dirty()) frappe.route_options.unsaved_bom = frm.doc.name;
	frappe.set_route("bom-change-preview");
}
