"""Multi-Level BOM Change Preview & Synchronization.

When a sub-assembly BOM is replaced (BOM-1 -> BOM-1-V2), every BOM above it has
to be revised too: BOM-2 to use BOM-1-V2, BOM-3 to use the revised BOM-2, and so
on. preview() works out that impact without writing anything, synchronize()
applies it after the user has confirmed.

Submitted BOMs are never edited or cancelled. Each one gets a new submitted
version, so existing Work Orders and stock entries keep the BOM they were made
with. Draft BOMs are updated in place.
"""

import frappe
from frappe import _
from frappe.model.naming import make_autoname


@frappe.whitelist()
def preview(changes: str | dict) -> dict:
	"""changes is {old BOM: new BOM}. Reads only."""
	frappe.has_permission("BOM", "read", throw=True)
	changes = frappe.parse_json(changes)

	errors = validate_changes(changes)
	if errors:
		return {"rows": [], "errors": errors, "warnings": []}

	affected = get_affected_boms(changes)
	errors = get_circular_errors(changes, affected)
	rows = get_rows(changes, affected)
	return {"rows": rows, "errors": errors, "warnings": get_warnings(changes, affected)}


@frappe.whitelist(methods=["POST"])
def synchronize(changes: str | dict, previewed_rows: str | list, selected_boms: str | list) -> dict:
	"""Apply the change bottom-up. Any error rolls back the whole request."""
	frappe.has_permission("BOM", "submit", throw=True)
	changes = frappe.parse_json(changes)
	selected_boms = set(frappe.parse_json(selected_boms))

	current = preview(changes)
	if current["errors"]:
		frappe.throw("<br>".join(current["errors"]))
	if current["rows"] != frappe.parse_json(previewed_rows):
		frappe.throw(_("The BOMs have changed since this preview. Please preview the changes again."))

	# Rows are sorted by level, so a BOM is always revised after its sub-assemblies.
	parents = []
	ready_boms = {row.parent_bom for row in current["rows"] if row.status == "Ready"}
	if not selected_boms or not selected_boms.issubset(ready_boms):
		frappe.throw(_("Select one or more BOMs that are ready to update."))
	for row in current["rows"]:
		if row.status == "Ready" and row.parent_bom in selected_boms and row.parent_bom not in parents:
			parents.append(row.parent_bom)
	if not parents:
		frappe.throw(_("There are no BOMs to update."))

	reference = make_autoname("BOM-SYNC-.YYYY.-.#####")
	new_boms = dict(changes)
	updated = []
	for parent in parents:
		try:
			bom = revise_bom(parent, new_boms, reference)
		except frappe.ValidationError:
			# ERPNext's own message does not say which BOM it is about.
			frappe.msgprint(_("{0} could not be updated, so no BOM was changed.").format(parent))
			raise
		if bom.name != parent:
			new_boms[parent] = bom.name
		updated.append({"old_bom": parent, "new_bom": bom.name})

	return {"reference": reference, "updated": updated}


def revise_bom(name, new_boms, reference):
	old = frappe.get_doc("BOM", name)
	bom = old
	if old.docstatus == 1:
		bom = frappe.copy_doc(old)
		bom.docstatus = 0
		bom.is_default = old.is_default
		bom.bom_creator = None
		bom.bom_creator_item = None
		bom.custom_source_bom = old.name

	for row in bom.items:
		row.bom_no = new_boms.get(row.bom_no, row.bom_no)

	bom.custom_change_source = "Automatic"
	bom.custom_synchronization_reference = reference
	bom.flags.bom_synchronization = True
	bom.save()
	if old.docstatus == 1:
		bom.submit()
	return bom


def validate_changes(changes):
	errors = []
	if not changes:
		errors.append(_("Please select the BOM to replace and the new BOM."))

	for old_name, new_name in changes.items():
		fields = ["item", "company", "currency", "docstatus", "is_active"]
		old = frappe.db.get_value("BOM", old_name, fields, as_dict=True)
		new = frappe.db.get_value("BOM", new_name, fields, as_dict=True)

		if not old:
			errors.append(_("BOM {0} does not exist.").format(old_name))
		elif not new:
			errors.append(_("BOM {0} does not exist.").format(new_name))
		elif old_name == new_name:
			errors.append(_("Old BOM and New BOM are the same: {0}.").format(old_name))
		elif old.item != new.item:
			errors.append(_("{0} and {1} are not for the same item.").format(old_name, new_name))
		elif new.docstatus != 1 or not new.is_active:
			errors.append(_("New BOM {0} must be submitted and active.").format(new_name))
		elif old.company != new.company or old.currency != new.currency:
			errors.append(
				_("{0} and {1} must have the same company and currency.").format(old_name, new_name)
			)
	return errors


def get_affected_boms(changes):
	"""All BOMs above the replaced ones, as {name: details}.

	A BOM reached through several paths keeps its highest level, so it comes
	after all of its sub-assemblies.
	"""
	affected = {}
	children = list(changes)
	level = 0
	while children:
		level += 1
		parents = frappe.get_all(
			"BOM Item", filters={"bom_no": ("in", children), "parenttype": "BOM"}, pluck="parent"
		)
		boms = frappe.get_all(
			"BOM",
			filters={"name": ("in", set(parents))},
			fields=["name", "item", "docstatus", "is_active"],
		)
		children = []
		for bom in boms:
			bom.level = level
			bom.blocked_reason = get_blocked_reason(bom, changes)
			affected[bom.name] = bom
			# Only a submitted BOM gets a new name, so only its parents change too.
			if bom.docstatus == 1 and not bom.blocked_reason:
				children.append(bom.name)

		# Without a loop, a BOM at level N has N different BOMs on its path.
		if children and level > len(affected):
			frappe.throw(_("Circular BOM reference found in: {0}").format(", ".join(children)))
	return affected


def get_blocked_reason(bom, changes):
	if bom.docstatus == 2:
		return _("Cancelled")
	if bom.docstatus == 1 and not bom.is_active:
		return _("Disabled")
	if bom.name in changes:
		return _("Being replaced by {0}").format(changes[bom.name])

	newer = frappe.db.get_value(
		"BOM", {"custom_source_bom": bom.name, "docstatus": 1, "is_active": 1}, "name"
	)
	if newer:
		return _("Already revised as {0}").format(newer)
	return ""


def get_circular_errors(changes, affected):
	"""A BOM cannot use a new BOM that already contains the BOM's own item."""
	errors = []
	for new_bom in changes.values():
		tree = frappe.get_doc("BOM", new_bom).traverse_tree()
		items = frappe.get_all("BOM", filters={"name": ("in", tree)}, pluck="item")
		for bom in affected.values():
			if not bom.blocked_reason and bom.item in items:
				errors.append(
					_("Circular reference: {0} already contains item {1}, which {2} produces.").format(
						new_bom, bom.item, bom.name
					)
				)
	return errors


def get_replaced_boms(changes, affected):
	"""BOMs whose references change: the replaced ones and the submitted ones above them."""
	revised = [bom.name for bom in affected.values() if bom.docstatus == 1 and not bom.blocked_reason]
	return list(changes) + revised


def get_rows(changes, affected):
	items = frappe.get_all(
		"BOM Item",
		filters={
			"parent": ("in", list(affected)),
			"parenttype": "BOM",
			"bom_no": ("in", get_replaced_boms(changes, affected)),
		},
		fields=["parent", "idx", "item_code", "bom_no"],
	)

	rows = []
	for item in items:
		bom = affected[item.parent]
		new_bom = changes.get(item.bom_no) or _("Revised {0}").format(item.bom_no)
		rows.append(
			frappe._dict(
				level=bom.level,
				parent_bom=bom.name,
				bom_status=get_bom_status(bom),
				row_no=item.idx,
				child_item=item.item_code,
				old_bom=item.bom_no,
				new_bom="" if bom.blocked_reason else new_bom,
				status="Blocked" if bom.blocked_reason else "Ready",
				reason=bom.blocked_reason,
			)
		)
	return sorted(rows, key=lambda row: (row.level, row.parent_bom, row.row_no))


def get_bom_status(bom):
	if bom.docstatus == 0:
		return "Draft"
	if bom.docstatus == 2:
		return "Cancelled"
	return "Submitted" if bom.is_active else "Disabled"


def get_warnings(changes, affected):
	warnings = []
	if any(bom.blocked_reason for bom in affected.values()):
		warnings.append(_("Blocked BOMs, and the BOMs above them, will be left unchanged."))

	# Semi-finished goods BOMs copy their materials from the operation's BOM, so
	# ERPNext does not allow replacing that BOM either.
	operation_parents = frappe.get_all(
		"BOM Operation",
		filters={
			"bom_no": ("in", get_replaced_boms(changes, affected)),
			"parenttype": "BOM",
			"docstatus": ("<", 2),
		},
		pluck="parent",
	)
	for name in sorted(set(operation_parents)):
		warnings.append(
			_("{0} uses a replaced BOM in its Operations table. Please revise that manually.").format(name)
		)

	# ERPNext fills an empty BOM No with the item's default BOM on every save.
	ready = [bom.name for bom in affected.values() if not bom.blocked_reason]
	empty_rows = frappe.get_all(
		"BOM Item",
		filters={
			"parent": ("in", ready),
			"parenttype": "BOM",
			"bom_no": ("is", "not set"),
			"do_not_explode": 0,
		},
		fields=["parent", "idx", "item_code"],
		order_by="parent, idx",
	)
	for row in empty_rows:
		if frappe.db.get_value("Item", row.item_code, "default_bom"):
			warnings.append(
				_("{0} row {1}: BOM No is empty, ERPNext will fill in the default BOM of item {2}.").format(
					row.parent, row.idx, row.item_code
				)
			)
	return warnings


def set_change_source(doc, method=None):
	"""before_validate: only synchronize() may mark a BOM as Automatic."""
	if doc.flags.bom_synchronization:
		return

	if doc.is_new():
		doc.custom_change_source = "Manual"
		doc.custom_synchronization_reference = None
		doc.custom_source_bom = None
	else:
		saved = doc.get_doc_before_save()
		doc.custom_change_source = saved.custom_change_source
		doc.custom_synchronization_reference = saved.custom_synchronization_reference
		doc.custom_source_bom = saved.custom_source_bom
