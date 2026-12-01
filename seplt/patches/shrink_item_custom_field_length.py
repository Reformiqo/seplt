"""Free row space on tabItem so more fields can be added.

MariaDB allows at most 65,535 bytes per row. Every Data/Select field reserves
varchar(140) = ~562 bytes, while the values stored in our Item custom fields are
much shorter. This patch:

1. Sets length 64 on Item custom Data/Select fields, but only when the longest
   value already stored fits in 64 characters (so no value is cut).
2. Drops columns left in tabItem that no longer have a field and hold no data.

Everything it did is written to one Error Log entry.
"""

import frappe

NEW_LENGTH = 64


def execute():
	row_size_before = frappe.db.get_row_size("Item")

	shrunk, skipped = shrink_custom_field_lengths()
	dropped, kept = drop_empty_orphan_columns()
	frappe.clear_cache(doctype="Item")

	row_size_after = frappe.db.get_row_size("Item")

	lines = [
		f"Row size: {row_size_before} -> {row_size_after} bytes (limit {frappe.db.MAX_ROW_SIZE_LIMIT})",
		"",
		f"Fields set to length {NEW_LENGTH} ({len(shrunk)}):",
		*shrunk,
		"",
		f"Fields skipped, longest value is over {NEW_LENGTH} characters ({len(skipped)}):",
		*skipped,
		"",
		f"Empty orphan columns dropped ({len(dropped)}):",
		*dropped,
		"",
		f"Orphan columns kept because they have data ({len(kept)}):",
		*kept,
	]
	frappe.log_error(title="Item field length patch report", message="\n".join(lines))


def shrink_custom_field_lengths():
	custom_fields = frappe.get_all(
		"Custom Field",
		filters={"dt": "Item", "fieldtype": ["in", ["Data", "Select"]], "is_system_generated": 0},
		fields=["name", "fieldname", "length"],
	)

	shrunk = []
	skipped = []
	for field in custom_fields:
		if field.length and field.length <= NEW_LENGTH:
			continue
		if not frappe.db.has_column("Item", field.fieldname):
			continue

		longest = frappe.db.sql(f"select max(char_length(`{field.fieldname}`)) from `tabItem`")[0][0] or 0
		if longest > NEW_LENGTH:
			skipped.append(f"{field.fieldname} (longest value: {longest} characters)")
			continue

		frappe.db.set_value("Custom Field", field.name, "length", NEW_LENGTH, update_modified=False)
		shrunk.append(f"{field.fieldname} (longest value: {longest} characters)")

	if shrunk:
		frappe.clear_cache(doctype="Item")
		frappe.db.updatedb("Item")

	return shrunk, skipped


def drop_empty_orphan_columns():
	meta = frappe.get_meta("Item")
	standard_columns = set(frappe.model.default_fields) | set(frappe.model.optional_fields)

	columns = frappe.db.sql(
		"""select column_name, data_type from information_schema.columns
		where table_schema = database() and table_name = 'tabItem'""",
		as_dict=True,
	)

	dropped = []
	kept = []
	for column in columns:
		name = column.column_name
		# columns starting with "_" (_comments, _assign, _seen, ...) belong to Frappe
		if name.startswith("_") or name in standard_columns or meta.has_field(name):
			continue

		if column.data_type in ("int", "tinyint", "bigint", "decimal"):
			condition = f"ifnull(`{name}`, 0) != 0"
		else:
			condition = f"ifnull(`{name}`, '') != ''"

		filled_rows = frappe.db.sql(f"select count(*) from `tabItem` where {condition}")[0][0]
		if filled_rows:
			kept.append(f"{name} ({filled_rows} rows have data)")
			continue

		frappe.db.sql_ddl(f"alter table `tabItem` drop column `{name}`")
		dropped.append(name)

	return dropped, kept
