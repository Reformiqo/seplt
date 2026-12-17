# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""CRM Tracker (Excel-style single page) – masters and workspace."""

import frappe


def execute():
	from seplt.crm.setup import setup_issue_masters, setup_sales_stages

	# new stage "Sample Under Evaluation at Sona QC" and Issue Type target days
	setup_sales_stages()
	setup_issue_masters()

	# the "CRM Tracker" workspace replaces the earlier "Sona CRM" workspace
	if frappe.db.exists("Workspace", "Sona CRM") and frappe.db.exists("Workspace", "CRM Tracker"):
		frappe.delete_doc("Workspace", "Sona CRM", ignore_permissions=True, force=True)

	# the single page was briefly installed as "crm-tracker", which clashes
	# with the /app/crm-tracker route of the workspace
	if frappe.db.exists("Page", "crm-tracker"):
		frappe.delete_doc("Page", "crm-tracker", ignore_permissions=True, force=True)
