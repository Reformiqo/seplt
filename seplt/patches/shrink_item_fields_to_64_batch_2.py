"""Set length 64 on Item custom fields that are still at 140.

These fields were added after shrink_item_custom_field_length ran, so that
patch never touched them. A field is changed only when its longest stored
value fits in 64 characters, so no value is cut.

Everything it did is written to one Error Log entry.
"""

import frappe

NEW_LENGTH = 64

FIELDS = [
	"custom_cap_direction",
	"custom_container_box_type",
	"custom_container_cap_direction",
	"custom_container_extra_middle_sheet",
	"custom_container_lacquer_type",
	"custom_container_outer_packaging_requirement",
	"custom_container_packaging_requirement",
	"custom_container_ply__size",
	"custom_container_shrink_wrap_size",
	"custom_cylinder_size",
	"custom_extra_middle_sheet",
	"custom_hdpe",
	"custom_inner_height",
	"custom_laminate_type",
	"custom_laminate_web_thickness",
	"custom_lamitube_box_type",
	"custom_lamitube_cap_size",
	"custom_lamitube_foil",
	"custom_lamitube_outer_packaging_requirement",
	"custom_lamitube_packaging_requirement",
	"custom_lamitube_shrink_wrap_size",
	"custom_master_batch",
	"custom_master_batch_grade",
	"custom_outer_diameter",
	"custom_outer_packaging_requirement",
	"custom_packaging_requirement",
	"custom_pe_liner_packing",
	"custom_ply__size",
	"custom_shrink_wrap_size",
	"custom_top_seal_thickness",
	"custom_top_seal_width",
]


def execute():
	row_size_before = frappe.db.get_row_size("Item")

	shrunk = []
	skipped = []
	for fieldname in FIELDS:
		custom_field = frappe.db.get_value(
			"Custom Field", {"dt": "Item", "fieldname": fieldname}, ["name", "length"], as_dict=True
		)
		if not custom_field:
			skipped.append(f"{fieldname} (no Custom Field)")
			continue
		if custom_field.length and custom_field.length <= NEW_LENGTH:
			skipped.append(f"{fieldname} (already length {custom_field.length})")
			continue
		if not frappe.db.has_column("Item", fieldname):
			skipped.append(f"{fieldname} (no DB column)")
			continue

		longest = frappe.db.sql(f"select max(char_length(`{fieldname}`)) from `tabItem`")[0][0] or 0
		if longest > NEW_LENGTH:
			skipped.append(f"{fieldname} (longest value: {longest} characters)")
			continue

		frappe.db.set_value("Custom Field", custom_field.name, "length", NEW_LENGTH, update_modified=False)
		shrunk.append(f"{fieldname} (longest value: {longest} characters)")

	if shrunk:
		frappe.clear_cache(doctype="Item")
		frappe.db.updatedb("Item")
		frappe.clear_cache(doctype="Item")

	row_size_after = frappe.db.get_row_size("Item")

	lines = [
		f"Row size: {row_size_before} -> {row_size_after} bytes (limit {frappe.db.MAX_ROW_SIZE_LIMIT})",
		"",
		f"Fields set to length {NEW_LENGTH} ({len(shrunk)}):",
		*shrunk,
		"",
		f"Skipped ({len(skipped)}):",
		*skipped,
	]
	frappe.log_error(title="Item field length patch report (batch 2)", message="\n".join(lines))
