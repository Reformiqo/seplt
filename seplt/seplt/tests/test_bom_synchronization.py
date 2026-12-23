"""Tests for the Multi-Level BOM Change Preview & Synchronization."""

import json

import frappe
from frappe.tests import IntegrationTestCase

from seplt.overrides.bom import preview, synchronize


class TestBOMSynchronization(IntegrationTestCase):
	def setUp(self):
		self.company = frappe.db.get_value("Company", {}, "name")
		self.prefix = "SYNC-" + frappe.generate_hash(length=6)
		self.raw = self.make_item("RAW")
		self.items = [self.make_item(f"L{level}") for level in range(1, 5)]

		# BOM-1 <- BOM-2 <- BOM-3 <- BOM-4
		self.bom1 = self.make_bom(self.items[0], [(self.raw, None)])
		self.bom2 = self.make_bom(self.items[1], [(self.items[0], self.bom1.name)])
		self.bom3 = self.make_bom(self.items[2], [(self.items[1], self.bom2.name)])
		self.bom4 = self.make_bom(self.items[3], [(self.items[2], self.bom3.name)])
		self.bom1_v2 = self.make_bom(self.items[0], [(self.raw, None)])
		self.changes = {self.bom1.name: self.bom1_v2.name}

	def make_item(self, suffix):
		item = frappe.new_doc("Item")
		item.item_code = f"{self.prefix}-{suffix}"
		item.item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
		item.stock_uom = "Nos"
		item.gst_hsn_code = frappe.db.get_value("GST HSN Code", {"name": ("like", "________")}, "name")
		item.flags.ignore_mandatory = True
		item.insert()
		return item.name

	def make_bom(self, item, materials, submit=True):
		bom = frappe.new_doc("BOM")
		bom.item = item
		bom.company = self.company
		bom.currency = frappe.db.get_value("Company", self.company, "default_currency")
		bom.quantity = 1
		for item_code, bom_no in materials:
			bom.append("items", {"item_code": item_code, "bom_no": bom_no, "qty": 2, "rate": 10})
		bom.insert()
		if submit:
			bom.submit()
		return bom

	def sync(self, changes=None):
		changes = changes or self.changes
		# Same JSON round trip as the browser.
		preview_rows = preview(json.dumps(changes))["rows"]
		rows = json.loads(frappe.as_json(preview_rows))
		selected_boms = sorted({row["parent_bom"] for row in rows if row["status"] == "Ready"})
		result = synchronize(json.dumps(changes), json.dumps(rows), json.dumps(selected_boms))
		return result, {row["old_bom"]: row["new_bom"] for row in result["updated"]}

	def test_preview_shows_full_hierarchy_without_writing(self):
		count = frappe.db.count("BOM")
		result = preview(self.changes)

		self.assertEqual(result["errors"], [])
		self.assertEqual(
			[(row.level, row.parent_bom, row.old_bom, row.new_bom, row.status) for row in result["rows"]],
			[
				(1, self.bom2.name, self.bom1.name, self.bom1_v2.name, "Ready"),
				(2, self.bom3.name, self.bom2.name, f"Revised {self.bom2.name}", "Ready"),
				(3, self.bom4.name, self.bom3.name, f"Revised {self.bom3.name}", "Ready"),
			],
		)
		self.assertEqual(frappe.db.count("BOM"), count)

	def test_sync_revises_bottom_up(self):
		result, new = self.sync()

		old_names = [self.bom1.name, self.bom2.name, self.bom3.name, self.bom4.name]
		new_names = [self.bom1_v2.name] + [new[name] for name in old_names[1:]]
		for level in range(1, 4):
			bom = frappe.get_doc("BOM", new_names[level])
			self.assertEqual(bom.docstatus, 1)
			self.assertEqual(bom.items[0].bom_no, new_names[level - 1])
			self.assertEqual(bom.is_default, 1)
			self.assertEqual(frappe.db.get_value("Item", bom.item, "default_bom"), bom.name)
			self.assertEqual(bom.custom_change_source, "Automatic")
			self.assertEqual(bom.custom_synchronization_reference, result["reference"])
			self.assertEqual(bom.custom_source_bom, old_names[level])

			old = frappe.get_doc("BOM", old_names[level])
			self.assertEqual((old.docstatus, old.is_active), (1, 1))
			self.assertEqual(old.items[0].bom_no, old_names[level - 1])
			self.assertEqual(old.custom_change_source, "Manual")

	def test_sync_updates_only_selected_parent_boms(self):
		rows = preview(self.changes)["rows"]
		result = synchronize(
			json.dumps(self.changes),
			json.dumps(json.loads(frappe.as_json(rows))),
			json.dumps([self.bom2.name]),
		)

		self.assertEqual([row["old_bom"] for row in result["updated"]], [self.bom2.name])
		updated_bom2 = frappe.get_doc("BOM", result["updated"][0]["new_bom"])
		self.assertEqual(updated_bom2.items[0].bom_no, self.bom1_v2.name)
		self.assertEqual(frappe.get_doc("BOM", self.bom3.name).items[0].bom_no, self.bom2.name)
		self.assertEqual(frappe.get_doc("BOM", self.bom4.name).items[0].bom_no, self.bom3.name)

	def test_bom_reached_at_two_levels_is_revised_once_and_last(self):
		top = self.make_bom(
			self.make_item("TOP"),
			[(self.items[0], self.bom1.name), (self.items[0], self.bom1.name), (self.items[3], self.bom4.name)],
		)
		result, new = self.sync()

		self.assertEqual(result["updated"][-1]["old_bom"], top.name)
		self.assertEqual(len(result["updated"]), 4)
		self.assertEqual(
			[row.bom_no for row in frappe.get_doc("BOM", new[top.name]).items],
			[self.bom1_v2.name, self.bom1_v2.name, new[self.bom4.name]],
		)

	def test_draft_is_updated_in_place(self):
		draft = self.make_bom(self.make_item("DRAFT"), [(self.items[0], self.bom1.name)], submit=False)
		_result, new = self.sync()

		self.assertEqual(new[draft.name], draft.name)
		draft.reload()
		self.assertEqual(draft.docstatus, 0)
		self.assertEqual(draft.items[0].bom_no, self.bom1_v2.name)
		self.assertEqual(draft.custom_change_source, "Automatic")
		draft.submit()
		self.assertEqual(frappe.db.get_value("BOM", draft.name, "custom_change_source"), "Automatic")

	def test_disabled_and_cancelled_boms_are_blocked(self):
		disabled = self.make_bom(self.make_item("DIS"), [(self.items[0], self.bom1.name)])
		disabled.is_active = 0
		disabled.save()
		cancelled = self.make_bom(self.make_item("CAN"), [(self.items[0], self.bom1.name)])
		cancelled.cancel()

		status = {row.parent_bom: (row.bom_status, row.status) for row in preview(self.changes)["rows"]}
		self.assertEqual(status[disabled.name], ("Disabled", "Blocked"))
		self.assertEqual(status[cancelled.name], ("Cancelled", "Blocked"))

		_result, new = self.sync()
		self.assertNotIn(disabled.name, new)
		self.assertNotIn(cancelled.name, new)

	def test_already_revised_boms_are_not_revised_again(self):
		self.sync()
		rows = preview(self.changes)["rows"]
		self.assertEqual([(row.parent_bom, row.status) for row in rows], [(self.bom2.name, "Blocked")])

	def test_invalid_changes_are_reported(self):
		draft = self.make_bom(self.items[0], [(self.raw, None)], submit=False)
		for new_bom in (self.bom2.name, draft.name, self.bom1.name, "BOM-does-not-exist"):
			result = preview({self.bom1.name: new_bom})
			self.assertEqual(len(result["errors"]), 1, new_bom)
			self.assertRaises(frappe.ValidationError, synchronize, {self.bom1.name: new_bom}, [], [])

	def test_circular_reference_is_reported(self):
		# The new BOM of item 1 contains item 2, and BOM-2 is above item 1.
		other_bom2 = self.make_bom(self.items[1], [(self.raw, None)])
		circular = self.make_bom(self.items[0], [(self.items[1], other_bom2.name)])
		result = preview({self.bom1.name: circular.name})
		self.assertEqual(len(result["errors"]), 1)
		self.assertIn("Circular", result["errors"][0])

	def test_confirm_fails_if_hierarchy_changed_after_preview(self):
		rows = preview(self.changes)["rows"]
		self.make_bom(self.make_item("LATE"), [(self.items[0], self.bom1.name)])
		self.assertRaises(frappe.ValidationError, synchronize, self.changes, rows, [self.bom2.name])

	def test_empty_bom_no_is_warned_about(self):
		self.make_bom(self.make_item("X"), [(self.items[0], self.bom1.name)])
		frappe.db.set_value("BOM Item", self.bom4.items[0].name, "bom_no", "")
		self.assertFalse(preview(self.changes)["warnings"])

		mixed = self.make_bom(self.make_item("MIX"), [(self.items[0], self.bom1.name), (self.raw, None)])
		self.make_bom(self.raw, [(self.make_item("ORE"), None)])
		warnings = preview(self.changes)["warnings"]
		self.assertEqual(len(warnings), 1)
		self.assertIn(mixed.name, warnings[0])

	def test_manual_boms_stay_manual(self):
		_result, new = self.sync()
		auto = frappe.get_doc("BOM", new[self.bom2.name])

		# "New Version" of an automatic BOM is a manual BOM.
		copy = frappe.copy_doc(auto)
		copy.docstatus = 0
		copy.insert()
		self.assertEqual(copy.custom_change_source, "Manual")
		self.assertFalse(copy.custom_synchronization_reference)
		self.assertFalse(copy.custom_source_bom)

		# The fields cannot be set by hand.
		copy.custom_change_source = "Automatic"
		copy.custom_synchronization_reference = "BOM-SYNC-FAKE"
		copy.save()
		copy.reload()
		self.assertEqual(copy.custom_change_source, "Manual")
		self.assertFalse(copy.custom_synchronization_reference)
