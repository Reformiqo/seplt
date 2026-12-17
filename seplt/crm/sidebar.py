"""Put the CRM Tracker sheets in the CRM module's left sidebar.

The sheets of the CRM Tracker page (Inquiry Tracker, Communication Log, ... Customer 360) are
reached from two sections added to ERPNext's standard "CRM" sidebar, right under Customer, so the
team moves between them the way they move between Lead, Opportunity and Customer.

The sections live in the site layer of the sidebar (a `Custom Sidebar`), not in ERPNext's file,
so an ERPNext update never drops them. Run on every migrate; it only writes when an item is
missing, and it never touches what someone has arranged by hand.
"""

import frappe

PAGE = "crm-tracker-sheet"
SIDEBAR = "CRM"

SECTIONS = [
	(
		"CRM Tracker",
		"sheet",
		[
			("Inquiry Tracker", "inquiries"),
			("Communication Log", "communications"),
			("Request & Response", "requests"),
			("Follow-ups Due", "followups"),
			("Customer Master", "customers"),
			("Product Master", "products"),
		],
	),
	(
		"CRM Tracker Reports",
		"chart-line",
		[
			("Dashboard", "dashboard"),
			("Daily Report", "daily"),
			("Weekly Report", "weekly"),
			("Monthly MIS", "monthly"),
			("Product Summary", "product_summary"),
			("Customer Summary", "customer_summary"),
			("Customer 360", "customer_360"),
		],
	),
]

# the sections go right after this item of the standard sidebar
ANCHOR_KEY = "Link|DocType|Customer||"


def section_row(label, icon):
	return {
		"added": 1,
		"type": "Section Break",
		"label": label,
		"icon": icon,
		"child": 0,
		"indent": 1,
		"collapsible": 1,
		"keep_closed": 0,
		"hidden": 0,
	}


def link_row(label, route):
	return {
		"added": 1,
		"type": "Link",
		"label": label,
		"link_type": "Page",
		"link_to": PAGE,
		"route": route,
		"child": 1,
		"indent": 0,
		"collapsible": 1,
		"keep_closed": 0,
		"hidden": 0,
	}


def wanted_rows():
	rows = []
	for label, icon, links in SECTIONS:
		rows.append(section_row(label, icon))
		rows.extend(link_row(*link) for link in links)
	return rows


def install():
	if not frappe.db.exists("Sidebar", SIDEBAR) or not frappe.db.exists("Page", PAGE):
		return

	from frappe.desk.doctype.custom_sidebar.address import SidebarAddress
	from frappe.desk.doctype.custom_sidebar.custom_sidebar import layer_state, write_layer

	address = SidebarAddress.of(SIDEBAR)
	items = layer_state(address, None)["items"]

	present_routes = {i.get("route") for i in items if i.get("link_to") == PAGE}
	present_sections = {i.get("label") for i in items if i.get("type") == "Section Break"}
	if all(route in present_routes for _s, _i, links in SECTIONS for _l, route in links) and all(
		label in present_sections for label, _i, _l in SECTIONS
	):
		return

	# drop any partial copy of ours, then insert the full set after Customer
	ours = {label for label, _i, _l in SECTIONS}
	items = [
		i
		for i in items
		if i.get("link_to") != PAGE and not (i.get("type") == "Section Break" and i.get("label") in ours)
	]
	at = next((n + 1 for n, i in enumerate(items) if i.get("key") == ANCHOR_KEY), None)
	if at is None:
		# no Customer item: after the last top-level link, before the first section
		at = next((n for n, i in enumerate(items) if i.get("type") == "Section Break"), len(items))
	items[at:at] = wanted_rows()

	write_layer(address, None, items)
	frappe.clear_cache()
