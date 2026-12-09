"""Set length 64 on more Item fields whose values can never be longer.

Standard fields hold fixed options, naming patterns or country names, so
they are changed with a Property Setter (kept across ERPNext upgrades).
custom_product_spec links to a doctype named by naming series, so its
values stay short. Only Item is changed.

A field is changed only when its longest stored value fits in 64 characters.
Everything it did is written to one Error Log entry.
"""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

NEW_LENGTH = 64

STANDARD_FIELDS = [
	"valuation_method",
	"variant_based_on",
	"default_material_request_type",
	"naming_series",
	"asset_naming_series",
	"batch_number_series",
	"serial_no_series",
	"warranty_period",
	"country_of_origin",
]

CUSTOM_FIELDS = [
	"custom_product_spec",
]


def execute():
	row_size_before = frappe.db.get_row_size("Item")

	shrunk = []
	skipped = []

	for fieldname in STANDARD_FIELDS + CUSTOM_FIELDS:
		if not frappe.db.has_column("Item", fieldname):
			skipped.append(f"{fieldname} (no DB column)")
			continue

		longest = frappe.db.sql(f"select max(char_length(`{fieldname}`)) from `tabItem`")[0][0] or 0
		if longest > NEW_LENGTH:
			skipped.append(f"{fieldname} (longest value: {longest} characters)")
			continue

		if fieldname in STANDARD_FIELDS:
			make_property_setter("Item", fieldname, "length", NEW_LENGTH, "Int", is_system_generated=False)
		else:
			custom_field = frappe.db.get_value("Custom Field", {"dt": "Item", "fieldname": fieldname})
			if not custom_field:
				skipped.append(f"{fieldname} (no Custom Field)")
				continue
			frappe.db.set_value("Custom Field", custom_field, "length", NEW_LENGTH, update_modified=False)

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
	frappe.log_error(title="Item field length patch report (batch 3)", message="\n".join(lines))
