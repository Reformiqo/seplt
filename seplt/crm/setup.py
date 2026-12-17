# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""CRM Module configuration for Sona Extrusion (BRD v1.1, section 5.1).

Everything here configures standard ERPNext DocTypes; no custom DocType is
created. The setup is idempotent: records that already exist are left as they
are, so the function can be run again safely:

	bench --site <site> execute seplt.crm.setup.setup_crm

It runs automatically once through the patch seplt.patches.v16.setup_crm_module.
"""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.utils import add_days, add_years, getdate, nowdate

from seplt.crm.opportunity import backfill_opportunity_amounts

# ---------------------------------------------------------------------------
# Master values (BRD 5.1.1 Technical Details)
# ---------------------------------------------------------------------------

UTM_SOURCES = [
	"Cold Call", "IndiaMART", "Website Inquiry", "Referral", "Exhibition", "Existing Customer",
	"Email Campaign", "Social Media / LinkedIn", "Walk-in / Visit", "Export Buyer Portal",
	"Embassy / EPC Lead", "Overseas Agent", "Google Search",
]

MARKET_SEGMENTS = [
	"Pharmaceutical", "Cosmetics / Personal Care", "Ayurvedic / Herbal", "Home Care / Chemicals",
	"Food", "Trader / Exporter", "Contract Manufacturer", "Overseas Distributor",
	"Research and Product Development", "Coating Solution", "Lifestyle and Health", "Other",
]

# Inquiry stages of the CRM Tracker (the "Lost - ..." stages become Lost Reasons).
SALES_STAGES = [
	"New Inquiry", "Contact Attempted - No Response", "Contacted - Discussion Done",
	"Requirement Awaited", "TDS / Specification Requested", "TDS / Specification Shared",
	"Sample Requested", "Sample Dispatched", "Sample Under Evaluation", "Sample Approved",
	"Quotation Requested", "Quotation Under Preparation", "Quotation Submitted",
	"Proforma Invoice Sent", "Negotiation / Price Discussion", "On Hold - Customer Side",
	"No Requirement at Present", "Sample Under Evaluation at Sona QC",
]
DEFAULT_SALES_STAGE = "New Inquiry"

# ERPNext's out-of-the-box stages, removed when no Opportunity uses them.
ERPNEXT_DEFAULT_SALES_STAGES = [
	"Prospecting", "Qualification", "Needs Analysis", "Value Proposition",
	"Identifying Decision Makers", "Perception Analysis", "Proposal/Price Quote", "Negotiation/Review",
]

LOST_REASONS = [
	"Price", "Vendor Already Fixed", "Quality / Sample Rejected", "No Response / Dormant",
	"Export Cost / Freight", "Out of Product Scope",
]

CURRENCIES = ["INR", "USD", "EUR", "GBP", "AED", "SAR", "AUD", "CAD", "JPY"]

INCOTERMS = ["EXW", "FCA", "FOB", "CFR", "CIF", "CIP", "DAP", "DDP"]

# template -> [(payment term description, invoice portion %, credit days)]
PAYMENT_TERMS_TEMPLATES = {
	"100% Advance": [("Advance", 100, 0)],
	# ERPNext rejects two schedule rows with the same due date, so the balance is
	# scheduled 30 days out (typical production lead time); adjust per order if needed.
	"50% Advance, Balance Before Dispatch": [("Advance", 50, 0), ("Balance Before Dispatch", 50, 30)],
	"LC at Sight": [("LC at Sight", 100, 0)],
	"LC 30 Days": [("LC 30 Days", 100, 30)],
	"LC 60 Days": [("LC 60 Days", 100, 60)],
	"LC 90 Days": [("LC 90 Days", 100, 90)],
	"TT 30 Days": [("TT 30 Days", 100, 30)],
	"TT 45 Days": [("TT 45 Days", 100, 45)],
	"TT 60 Days": [("TT 60 Days", 100, 60)],
	"Against Delivery": [("Against Delivery", 100, 0)],
	"PDC": [("PDC", 100, 0)],
	"Credit 30 Days": [("Credit 30 Days", 100, 30)],
	"Credit 45 Days": [("Credit 45 Days", 100, 45)],
	"Credit 60 Days": [("Credit 60 Days", 100, 60)],
}

UOMS = ["Nos", "1000 Pcs", "Kg", "Sets"]

ITEM_GROUPS = ["Tubes", "Bottles", "Canisters", "Components", "Closures & Accessories", "General"]

CUSTOMER_GROUPS = ["Domestic Customer", "Export Customer", "Trader"]

GENERAL_ITEM = {
	"item_code": "GEN-01",
	"item_name": "Not Yet Specified",
	"item_group": "General",
	"description": "General item for inquiries where the product is not yet confirmed, "
	"or for products outside Sona's range (closed as Lost - Out of Product Scope).",
}

DOMESTIC_TERRITORY = "India"
EXPORT_TERRITORY = "Export"
EXPORT_COUNTRIES = ["United Arab Emirates", "Saudi Arabia", "Kenya"]
# existing territories on the site that are export markets
EXISTING_EXPORT_TERRITORIES = ["Vietnam", "Rest Of The World"]

ISSUE_PRIORITIES = ["High", "Medium", "Low"]

# Issue Type -> target in working days (BRD 5.1.9)
SLA_TARGETS = {
	1: [
		"Revised Quotation", "Proforma Invoice", "Product Images", "Catalogue / Company Profile",
		"Dispatch Status", "Order Confirmation", "Complaint / Quality Issue",
	],
	2: ["Quotation / Price", "TDS", "Technical Clarification", "Export Documentation"],
	3: ["Artwork / Design Proof", "Other"],
	5: ["Sample"],
}
ISSUE_TYPES = [
	"Quotation / Price", "Revised Quotation", "Proforma Invoice", "TDS", "Sample",
	"Artwork / Design Proof", "Product Images", "Catalogue / Company Profile",
	"Technical Clarification", "Dispatch Status", "Order Confirmation",
	"Complaint / Quality Issue", "Export Documentation", "Other",
]

# Company working hours used by the Service Level Agreements.
# To be confirmed by the Sales Manager (BRD 5.5 point 6).
WORKING_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
WORK_START = "09:30:00"
WORK_END = "18:30:00"
WORKING_HOURS_PER_DAY = 9
CRM_HOLIDAY_LIST = "Sona CRM Holiday List"
WEEKLY_OFFS = ["Saturday", "Sunday"]

PROFORMA_PRINT_HEADING = "Proforma Invoice"
SAMPLE_STOCK_ENTRY_TYPE = "Sample Issue"

CRM_SETTINGS = {
	"allow_lead_duplication_based_on_emails": 0,
	"auto_creation_of_contact": 1,
	"close_opportunity_after_days": 15,
	"default_valid_till": "30",
	"carry_forward_communication_and_comments": 1,
	"enable_frappe_crm_data_synchronization": 0,
}

CRM_REFERENCE_DOCTYPES = ("Lead", "Opportunity", "Customer", "Prospect", "Issue", "Quotation")


def execute():
	"""Patch entry point."""
	setup_crm()


@frappe.whitelist()
def setup_crm():
	if frappe.session.user != "Administrator":
		frappe.only_for("System Manager")

	steps = [
		setup_utm_sources,
		setup_market_segments,
		setup_territories,
		setup_customer_groups,
		setup_sales_stages,
		setup_lost_reasons,
		setup_currencies,
		setup_incoterms,
		setup_payment_terms,
		setup_uoms,
		setup_item_groups,
		setup_general_item,
		setup_issue_masters,
		setup_holiday_list,
		setup_service_level_agreements,
		setup_print_heading,
		setup_stock_entry_type,
		setup_crm_settings,
		setup_property_setters,
		setup_notifications,
		backfill_opportunity_amounts,
	]
	results = {}
	for step in steps:
		try:
			results[step.__name__] = step() or "ok"
		except Exception:
			frappe.db.rollback()
			results[step.__name__] = "failed - see Error Log"
			frappe.log_error(title=f"Sona CRM setup: {step.__name__}")
		else:
			frappe.db.commit()
	return results


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def ensure(doctype, name, **values):
	"""Insert a record if it does not exist. Returns True when created."""
	if frappe.db.exists(doctype, name):
		return False
	doc = frappe.new_doc(doctype)
	doc.update(values)
	autoname = (frappe.get_meta(doctype).autoname or "").strip()
	if autoname.startswith("field:"):
		doc.set(autoname[len("field:"):], name)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = values.pop("_ignore_mandatory", False)
	doc.insert(set_name=name)
	return True


# ---------------------------------------------------------------------------
# masters
# ---------------------------------------------------------------------------


def setup_utm_sources():
	return sum(ensure("UTM Source", name) for name in UTM_SOURCES)


def setup_market_segments():
	return sum(ensure("Market Segment", name, market_segment=name) for name in MARKET_SEGMENTS)


def setup_territories():
	"""All Territories > India (Domestic) and Export > countries."""
	root = frappe.db.get_value("Territory", {"is_group": 1, "parent_territory": ("in", ("", None))}, "name") or "All Territories"

	if not frappe.db.exists("Territory", DOMESTIC_TERRITORY):
		ensure("Territory", DOMESTIC_TERRITORY, territory_name=DOMESTIC_TERRITORY, parent_territory=root, is_group=1)
	elif not frappe.db.get_value("Territory", DOMESTIC_TERRITORY, "is_group"):
		# India becomes a group so states / regions can be added below it
		frappe.db.set_value("Territory", DOMESTIC_TERRITORY, "is_group", 1)

	ensure("Territory", EXPORT_TERRITORY, territory_name=EXPORT_TERRITORY, parent_territory=root, is_group=1)
	if not frappe.db.get_value("Territory", EXPORT_TERRITORY, "is_group"):
		frappe.db.set_value("Territory", EXPORT_TERRITORY, "is_group", 1)

	for country in EXPORT_COUNTRIES:
		ensure("Territory", country, territory_name=country, parent_territory=EXPORT_TERRITORY, is_group=0)

	for name in EXISTING_EXPORT_TERRITORIES:
		if frappe.db.exists("Territory", name) and frappe.db.get_value("Territory", name, "parent_territory") == root:
			doc = frappe.get_doc("Territory", name)
			doc.parent_territory = EXPORT_TERRITORY
			doc.flags.ignore_permissions = True
			doc.save()


def setup_customer_groups():
	root = frappe.db.get_value("Customer Group", {"is_group": 1, "parent_customer_group": ("in", ("", None))}, "name") or "All Customer Groups"
	return sum(
		ensure("Customer Group", name, customer_group_name=name, parent_customer_group=root, is_group=0)
		for name in CUSTOMER_GROUPS
	)


def setup_sales_stages():
	created = sum(ensure("Sales Stage", name, stage_name=name) for name in SALES_STAGES)
	removed = []
	for name in ERPNEXT_DEFAULT_SALES_STAGES:
		if not frappe.db.exists("Sales Stage", name):
			continue
		if frappe.db.exists("Opportunity", {"sales_stage": name}):
			continue  # still in use - keep it
		try:
			frappe.delete_doc("Sales Stage", name, ignore_permissions=True)
			removed.append(name)
		except frappe.LinkExistsError:
			pass
	return {"created": created, "removed": removed}


def setup_lost_reasons():
	created = sum(ensure("Opportunity Lost Reason", name, lost_reason=name) for name in LOST_REASONS)
	created += sum(ensure("Quotation Lost Reason", name, order_lost_reason=name) for name in LOST_REASONS)
	return created


def setup_currencies():
	for currency in CURRENCIES:
		if frappe.db.exists("Currency", currency) and not frappe.db.get_value("Currency", currency, "enabled"):
			frappe.db.set_value("Currency", currency, "enabled", 1)
	# date-wise rates are fetched automatically by the standard Currency Exchange Settings
	settings = frappe.get_single("Accounts Settings")
	if settings.meta.has_field("allow_stale") and settings.allow_stale is None:
		settings.db_set("allow_stale", 1)


def setup_incoterms():
	return sum(ensure("Incoterm", code, code=code, title=code) for code in INCOTERMS)


def setup_payment_terms():
	created = 0
	for template, terms in PAYMENT_TERMS_TEMPLATES.items():
		if frappe.db.exists("Payment Terms Template", template):
			repair_duplicate_due_dates(template, terms)
			continue
		rows = []
		for description, portion, credit_days in terms:
			ensure(
				"Payment Term",
				description,
				payment_term_name=description,
				invoice_portion=portion,
				due_date_based_on="Day(s) after invoice date",
				credit_days=credit_days,
				description=description,
			)
			rows.append(
				{
					"payment_term": description,
					"description": description,
					"invoice_portion": portion,
					"due_date_based_on": "Day(s) after invoice date",
					"credit_days": credit_days,
				}
			)
		doc = frappe.get_doc(
			{"doctype": "Payment Terms Template", "template_name": template, "terms": rows}
		)
		doc.insert(ignore_permissions=True)
		created += 1
	return created


def repair_duplicate_due_dates(template, terms):
	"""Fix templates created by an earlier setup run whose rows share a due date."""
	doc = frappe.get_doc("Payment Terms Template", template)
	keys = [(t.due_date_based_on, t.credit_days, t.credit_months) for t in doc.terms]
	if len(keys) == len(set(keys)) or len(doc.terms) != len(terms):
		return
	for row, (description, _portion, credit_days) in zip(doc.terms, terms):
		row.credit_days = credit_days
		frappe.db.set_value("Payment Term", description, "credit_days", credit_days)
	doc.save(ignore_permissions=True)


def setup_uoms():
	existing = {u.lower(): u for u in frappe.get_all("UOM", pluck="name")}
	created = 0
	for uom in UOMS:
		if uom.lower() in existing or (uom == "Kg" and "kgs" in existing):
			continue
		created += ensure("UOM", uom, uom_name=uom, must_be_whole_number=0 if uom == "Kg" else 1)
	return created


def setup_item_groups():
	root = frappe.db.get_value("Item Group", {"is_group": 1, "parent_item_group": ("in", ("", None))}, "name") or "All Item Groups"
	return sum(
		ensure("Item Group", name, item_group_name=name, parent_item_group=root, is_group=0)
		for name in ITEM_GROUPS
	)


def setup_general_item():
	if frappe.db.exists("Item", GENERAL_ITEM["item_code"]):
		return False
	item = frappe.new_doc("Item")
	item.update(GENERAL_ITEM)
	item.stock_uom = "Nos"
	item.is_stock_item = 0
	item.is_sales_item = 1
	item.is_purchase_item = 0
	item.include_item_in_manufacturing = 0
	item.flags.ignore_permissions = True
	item.flags.ignore_mandatory = True
	item.insert()
	return True


def setup_issue_masters():
	created = sum(ensure("Issue Priority", name) for name in ISSUE_PRIORITIES)
	created += sum(ensure("Issue Type", name) for name in ISSUE_TYPES)
	# calendar-day targets for the CRM Tracker verdict (Lists sheet, columns R/S);
	# only filled where empty so a changed target is kept
	if frappe.get_meta("Issue Type").has_field("custom_target_response_days"):
		for days, issue_types in SLA_TARGETS.items():
			for issue_type in issue_types:
				if frappe.db.exists("Issue Type", issue_type) and not frappe.db.get_value(
					"Issue Type", issue_type, "custom_target_response_days"
				):
					frappe.db.set_value("Issue Type", issue_type, "custom_target_response_days", days)
	return created


def setup_holiday_list():
	"""Holiday list for working-day response times (weekly offs Saturday / Sunday).

	Covers the current Indian financial year (April - March) and the next one.
	Public holidays are added by the client in the standard Holiday List form.
	"""
	if frappe.db.exists("Holiday List", CRM_HOLIDAY_LIST):
		return False
	today = getdate(nowdate())
	start_year = today.year if today.month >= 4 else today.year - 1
	from_date = getdate(f"{start_year}-04-01")
	to_date = add_days(add_years(from_date, 2), -1)

	doc = frappe.new_doc("Holiday List")
	doc.holiday_list_name = CRM_HOLIDAY_LIST
	doc.from_date = from_date
	doc.to_date = to_date
	for day in WEEKLY_OFFS:
		doc.weekly_off = day
		doc.get_weekly_off_dates()
	doc.flags.ignore_permissions = True
	doc.insert()
	return True


def setup_service_level_agreements():
	"""Four Issue agreements by target (1 / 2 / 3 / 5 working days)."""
	support = frappe.get_single("Support Settings")
	if not support.track_service_level_agreement:
		support.track_service_level_agreement = 1
		support.flags.ignore_permissions = True
		support.save()

	created = []
	for days, issue_types in SLA_TARGETS.items():
		name = f"Response - {days} working day{'s' if days > 1 else ''}"
		if frappe.db.exists("Service Level Agreement", name):
			continue
		response_seconds = days * WORKING_HOURS_PER_DAY * 3600
		condition = "doc.issue_type in [" + ", ".join(frappe.as_json(t) for t in issue_types) + "]"
		doc = frappe.get_doc(
			{
				"doctype": "Service Level Agreement",
				"service_level": name,
				"document_type": "Issue",
				"enabled": 1,
				"default_service_level_agreement": 0,
				"condition": condition,
				"default_priority": "Medium",
				"apply_sla_for_resolution": 0,
				"holiday_list": CRM_HOLIDAY_LIST,
				"priorities": [
					{
						"priority": priority,
						"default_priority": 1 if priority == "Medium" else 0,
						"response_time": response_seconds,
					}
					for priority in ISSUE_PRIORITIES
				],
				"sla_fulfilled_on": [{"status": s} for s in ("Replied", "Resolved", "Closed")],
				"pause_sla_on": [{"status": "On Hold"}],
				"support_and_resolution": [
					{"workday": day, "start_time": WORK_START, "end_time": WORK_END} for day in WORKING_DAYS
				],
			}
		)
		doc.insert(ignore_permissions=True, set_name=name)
		created.append(name)
	return created


def setup_print_heading():
	return ensure(
		"Print Heading",
		PROFORMA_PRINT_HEADING,
		print_heading=PROFORMA_PRINT_HEADING,
		description="Prints a Quotation or Sales Order as a Proforma Invoice",
	)


def setup_stock_entry_type():
	return ensure("Stock Entry Type", SAMPLE_STOCK_ENTRY_TYPE, purpose="Material Issue")


def setup_crm_settings():
	settings = frappe.get_single("CRM Settings")
	for field, value in CRM_SETTINGS.items():
		if settings.meta.has_field(field):
			settings.set(field, value)
	settings.flags.ignore_permissions = True
	settings.save()


def setup_property_setters():
	"""BRD 5.3 C: Opportunity default Sales Stage; Lead Mobile No unique."""
	make_property_setter(
		"Opportunity", "sales_stage", "default", DEFAULT_SALES_STAGE, "Text", validate_fields_for_doctype=False
	)
	return {"lead_mobile_unique": make_lead_mobile_unique()}


@frappe.whitelist()
def make_lead_mobile_unique():
	"""Set Unique on Lead Mobile No, only once existing duplicates are cleaned.

	Returns the duplicate mobile numbers that still block the change.
	"""
	if frappe.session.user != "Administrator":
		frappe.only_for("System Manager")
	duplicates = frappe.db.sql(
		"""select mobile_no, count(*) as cnt from `tabLead`
		where ifnull(mobile_no, '') != '' group by mobile_no having cnt > 1""",
		as_dict=True,
	)
	if duplicates:
		frappe.log_error(
			title="Sona CRM: Lead Mobile No not set Unique",
			message="Clean these duplicate mobile numbers first, then run "
			"seplt.crm.setup.make_lead_mobile_unique:\n"
			+ "\n".join(f"{d.mobile_no}: {d.cnt} leads" for d in duplicates),
		)
		return [d.mobile_no for d in duplicates]
	make_property_setter("Lead", "mobile_no", "unique", "1", "Check", validate_fields_for_doctype=False)
	frappe.clear_cache(doctype="Lead")
	frappe.db.updatedb("Lead")
	return []


# ---------------------------------------------------------------------------
# notifications (BRD 5.1.12)
# ---------------------------------------------------------------------------

NOTIFICATIONS = [
	{
		"name": "CRM Follow-up Due Today",
		"document_type": "ToDo",
		"event": "Days After",
		"date_changed": "date",
		"days_in_advance": 0,
		"condition": "doc.status == 'Open' and doc.reference_type in "
		+ str(CRM_REFERENCE_DOCTYPES),
		"subject": "Follow-up due today: {{ doc.reference_type }} {{ doc.reference_name }}",
		"message": "<p>A follow-up assigned to you is due today ({{ frappe.utils.formatdate(doc.date) }}).</p>"
		"<p><b>{{ doc.reference_type }}:</b> {{ doc.reference_name }}<br>"
		"<b>Next action:</b> {{ doc.description }}</p>"
		"<p>Log the interaction as an Event and close the ToDo once done.</p>",
		"recipients": [{"receiver_by_document_field": "allocated_to"}],
	},
	{
		"name": "CRM Follow-up Overdue",
		"document_type": "ToDo",
		"event": "Days After",
		"date_changed": "date",
		"days_in_advance": 1,
		"condition": "doc.status == 'Open' and doc.reference_type in "
		+ str(CRM_REFERENCE_DOCTYPES),
		"subject": "Overdue follow-up: {{ doc.reference_type }} {{ doc.reference_name }}",
		"message": "<p>The follow-up below was due on {{ frappe.utils.formatdate(doc.date) }} and is still open.</p>"
		"<p><b>{{ doc.reference_type }}:</b> {{ doc.reference_name }}<br>"
		"<b>Next action:</b> {{ doc.description }}</p>",
		"recipients": [{"receiver_by_document_field": "allocated_to"}],
	},
	{
		"name": "CRM Request Response Overdue",
		"document_type": "Issue",
		"event": "Days After",
		"date_changed": "response_by",
		"days_in_advance": 1,
		"condition": "not doc.first_responded_on and doc.status == 'Open'",
		"subject": "Customer request overdue: {{ doc.name }} ({{ doc.issue_type }})",
		"message": "<p>The customer request below was due for a response by "
		"{{ frappe.utils.format_datetime(doc.response_by) }} and has not been answered.</p>"
		"<p><b>Request:</b> {{ doc.subject }}<br><b>Type:</b> {{ doc.issue_type }}<br>"
		"<b>Customer / Lead:</b> {{ doc.customer or doc.lead or '' }}</p>",
		"recipients": [{"receiver_by_document_field": "owner"}, {"receiver_by_role": "Sales Manager"}],
	},
	{
		"name": "CRM Request Response Failed",
		"document_type": "Issue",
		"event": "Value Change",
		"value_changed": "agreement_status",
		"condition": "doc.agreement_status == 'Failed'",
		"subject": "Response target missed: {{ doc.name }} ({{ doc.issue_type }})",
		"message": "<p>The response-time target for this customer request was missed.</p>"
		"<p><b>Request:</b> {{ doc.subject }}<br><b>Type:</b> {{ doc.issue_type }}<br>"
		"<b>Response by:</b> {{ frappe.utils.format_datetime(doc.response_by) }}<br>"
		"<b>First responded on:</b> {{ frappe.utils.format_datetime(doc.first_responded_on) if doc.first_responded_on else 'Not yet' }}</p>",
		"recipients": [{"receiver_by_document_field": "owner"}, {"receiver_by_role": "Sales Manager"}],
	},
]


def setup_notifications():
	created = []
	for spec in NOTIFICATIONS:
		spec = dict(spec)
		name = spec.pop("name")
		if frappe.db.exists("Notification", name):
			continue
		doc = frappe.new_doc("Notification")
		doc.update(
			{
				"enabled": 1,
				"channel": "Email",
				"send_system_notification": 1,
				"is_standard": 0,
				"module": "Seplt",
				**spec,
			}
		)
		doc.insert(ignore_permissions=True, set_name=name)
		created.append(name)
	return created
