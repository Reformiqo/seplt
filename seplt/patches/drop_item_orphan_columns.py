"""Drop known orphan columns from tabItem to free row size.

These columns have no DocField/Custom Field. Data-bearing columns were
confirmed by user before dropping.
"""

import frappe

COLUMNS = [
	"customer",
	"custom_coating__type",
	"custom_container_inner_dia",
	"custom_cylindrical_diameter_outer",
	"custom_cylindrical_wall_thickness_above_base",
	"custom_cylindrical_wall_thickness_upper",
	"custom_wed_thicknes",
]


def execute():
	row_size_before = frappe.db.get_row_size("Item")
	meta = frappe.get_meta("Item")
	dropped = []
	skipped = []

	for name in COLUMNS:
		if not frappe.db.has_column("Item", name):
			skipped.append(f"{name} (column missing)")
			continue
		if meta.has_field(name):
			skipped.append(f"{name} (field exists in meta)")
			continue

		col = frappe.db.sql(
			"""
			select data_type from information_schema.columns
			where table_schema = database() and table_name = 'tabItem' and column_name = %s
			""",
			name,
			as_dict=True,
		)
		data_type = (col[0].data_type if col else "").lower()
		if data_type in ("int", "tinyint", "bigint", "decimal"):
			condition = f"ifnull(`{name}`, 0) != 0"
		else:
			condition = f"ifnull(`{name}`, '') != ''"
		filled_rows = frappe.db.sql(f"select count(*) from `tabItem` where {condition}")[0][0]

		frappe.db.sql_ddl(f"alter table `tabItem` drop column `{name}`")
		dropped.append(f"{name} ({filled_rows} rows had data)")

	frappe.clear_cache(doctype="Item")
	row_size_after = frappe.db.get_row_size("Item")

	lines = [
		f"Row size: {row_size_before} -> {row_size_after} bytes (limit {frappe.db.MAX_ROW_SIZE_LIMIT})",
		"",
		f"Dropped ({len(dropped)}):",
		*dropped,
		"",
		f"Skipped ({len(skipped)}):",
		*skipped,
	]
	frappe.log_error(title="Item orphan column drop report", message="\n".join(lines))
