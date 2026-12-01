"""SO1-I151: the Sales Invoice form script that allocates Sales Order advances.

Its behaviour is client-side (seplt/public/js/sales_invoice.js); these check that
it is wired in and keeps the guard that stops it touching submitted invoices
and returns -- the cause of "Cannot Update After Submit" and the failing
Credit Note.
"""

import os

import frappe
from frappe.tests import IntegrationTestCase

SCRIPT = "public/js/sales_invoice.js"


class TestSalesInvoiceFormScript(IntegrationTestCase):
	def test_hook_loads_the_script_on_sales_invoice(self):
		self.assertIn(SCRIPT, frappe.get_hooks("doctype_js", {}).get("Sales Invoice", []))

	def test_script_only_acts_on_drafts_that_are_not_returns_or_pos(self):
		with open(os.path.join(frappe.get_app_path("seplt"), SCRIPT)) as f:
			script = f.read()
		self.assertIn("frm.doc.docstatus !== 0 || frm.doc.is_return || frm.doc.is_pos", script)
