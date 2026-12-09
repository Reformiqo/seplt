import frappe

MAX_LENGTH = 64
DRY_RUN = False           # True = only log, change nothing
ONLY = set()              # optional: put fieldnames here to restrict the patch to just those fields


def get_default_clause(default):
	"""Mirror Frappe: no DB default for shortcuts like __user, Today, :Something."""
	if not default:
		return " default null"
	d = str(default)
	if d.startswith(("_", ":")) or d.lower() in ("today", "now"):
		return " default null"
	return f" default {frappe.db.escape(d, percent=False)}"


def execute():
	row_size_before = frappe.db.get_row_size("Item")

	fields = frappe.get_all(
		"Custom Field",
		filters={
			"dt": "Item",
			"fieldtype": ["in", ["Data", "Select", "Link"]],
			"is_system_generated": 0,
		},
		fields=["fieldname", "length", "default"],
	)

	changes, skipped = [], []
	for f in fields:
		if ONLY and f.fieldname not in ONLY:
			continue
		target = f.length or 140
		if target > MAX_LENGTH:
			continue
		if not frappe.db.has_column("Item", f.fieldname):
			continue

		col = frappe.db.sql(
			"""select character_maximum_length from information_schema.columns
			   where table_schema = database() and table_name = 'tabItem' and column_name = %s""",
			f.fieldname,
		)
		current = col[0][0] if col else None
		if not current or current <= target:
			continue

		longest = frappe.db.sql(f"select max(char_length(`{f.fieldname}`)) from `tabItem`")[0][0] or 0
		if longest > target:
			skipped.append(f"{f.fieldname} (db {current} -> {target}, longest value {longest})")
			continue

		clause = get_default_clause(f.default)
		changes.append(
			(f.fieldname, current, target, longest, f"modify `{f.fieldname}` varchar({target}){clause}")
		)

	lines = [
		f"[{'DRY RUN' if DRY_RUN else 'APPLYING'}] Row size before: {row_size_before} bytes",
		"",
		f"DB columns to sync ({len(changes)}):",
		*[f"{n} (db {c} -> {t}, longest value {m})" for n, c, t, m, _ in changes],
		"",
		f"Skipped ({len(skipped)}):",
		*skipped,
	]
	frappe.log_error(title="Item field DB length sync report", message="\n".join(lines))  # logged before the ALTER

	if DRY_RUN or not changes:
		return

	frappe.db.sql_ddl("alter table `tabItem` " + ", ".join(c[4] for c in changes))
	frappe.clear_cache(doctype="Item")

	row_size_after = frappe.db.get_row_size("Item")
	frappe.log_error(
		title="Item field DB length sync result",
		message=f"Row size: {row_size_before} -> {row_size_after} bytes (limit {frappe.db.MAX_ROW_SIZE_LIMIT})",
	)