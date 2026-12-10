# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

from frappe import _


def opportunity_dashboard(data):
	"""Show customer requests (Issue) and sample dispatches (Stock Entry) on the Opportunity."""
	data = data or {}
	data.setdefault("non_standard_fieldnames", {})
	data["non_standard_fieldnames"].update({"Issue": "custom_opportunity", "Stock Entry": "custom_opportunity"})
	data.setdefault("transactions", []).append({"label": _("Requests & Samples"), "items": ["Issue", "Stock Entry"]})
	return data
