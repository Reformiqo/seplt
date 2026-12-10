import frappe
from frappe.utils import flt


def set_amount_from_items(doc, method=None):
	"""Inquiry value (BRD reports) = Opportunity Amount; default it from the item total.

	ERPNext keeps the header amount manual. When the user fills only the items table
	the amount stays 0 and the inquiry value would be lost in reports and number cards.
	"""
	if flt(doc.opportunity_amount) or not flt(doc.total):
		return
	doc.opportunity_amount = flt(doc.total)
	doc.base_opportunity_amount = flt(doc.total) * flt(doc.conversion_rate or 1)


def backfill_opportunity_amounts():
	"""Fill an empty Opportunity Amount from the item total (existing records)."""
	return frappe.db.sql(
		"""update `tabOpportunity`
		set opportunity_amount = total,
			base_opportunity_amount = total * ifnull(nullif(conversion_rate, 0), 1)
		where ifnull(opportunity_amount, 0) = 0 and ifnull(total, 0) > 0"""
	)
