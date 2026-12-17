# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""Automations that keep the CRM Tracker up to date from standard documents.

* Event (interaction) saved as Completed
	- default Next Follow-up Date = date + the party's Follow-up Cycle (Excel: =B2+7)
	- closes the party's / inquiry's open follow-up ToDos that were due
	- creates (or moves) the follow-up ToDo for the next follow-up date
	- updates the inquiry: Last Contact Date, Next Follow-up Date, Next Action
* Quotation submitted -> "Quotation Sent" / "Proforma Invoice Sent" interaction
  is logged and the inquiry moves to that stage
* Sample Issue stock entry submitted -> "Sample Dispatched" interaction is
  logged and the inquiry moves to "Sample Dispatched"
* Opportunity: currency, incoterm, payment terms and priority default from the
  Lead / Customer (Customer Master defaults flow into every inquiry)
"""

import frappe
from frappe.utils import add_days, cint, getdate, now_datetime

PARTY_TYPES = ("Lead", "Customer", "Prospect")


def _event_refs(doc):
	refs = [(p.reference_doctype, p.reference_docname) for p in doc.get("event_participants") or [] if p.reference_docname]
	if doc.get("reference_doctype") and doc.get("reference_docname"):
		refs.append((doc.reference_doctype, doc.reference_docname))
	party = next(((dt, dn) for dt, dn in refs if dt in PARTY_TYPES), None)
	opportunity = next((dn for dt, dn in refs if dt == "Opportunity"), None)
	if not party and opportunity:
		o = frappe.db.get_value("Opportunity", opportunity, ["opportunity_from", "party_name"], as_dict=True)
		if o:
			party = (o.opportunity_from, o.party_name)
	return party, opportunity


def _cycle(party):
	if not party or party[0] not in ("Lead", "Customer"):
		return 0
	if not frappe.get_meta(party[0]).has_field("custom_follow_up_cycle_days"):
		return 0
	return cint(frappe.db.get_value(party[0], party[1], "custom_follow_up_cycle_days"))


def event_validate(doc, method=None):
	if doc.status not in ("Completed", "Closed") or not doc.meta.has_field("custom_next_follow_up_date"):
		return
	if doc.custom_next_follow_up_date or not doc.is_new():
		return
	party, _opp = _event_refs(doc)
	cycle = _cycle(party)
	if cycle:
		doc.custom_next_follow_up_date = add_days(getdate(doc.starts_on), cycle)


def event_on_update(doc, method=None):
	if not doc.meta.has_field("custom_next_follow_up_date"):
		return
	party, opportunity = _event_refs(doc)
	if not party:
		return
	completed = doc.status in ("Completed", "Closed")
	event_date = getdate(doc.starts_on)
	ref_type, ref_name = ("Opportunity", opportunity) if opportunity else party
	user = doc.owner if frappe.db.exists("User", doc.owner) else frappe.session.user

	if completed:
		# the interaction is the follow-up that was due
		for t in frappe.get_all(
			"ToDo",
			filters={"status": "Open", "reference_type": ("in", [ref_type, party[0]]),
				"reference_name": ("in", [ref_name, party[1]]), "date": ("<=", event_date)},
			pluck="name",
		):
			frappe.db.set_value("ToDo", t, "status", "Closed")

	next_date = doc.get("custom_next_follow_up_date")
	if next_date:
		description = doc.get("custom_next_action") or f"Follow up: {doc.subject}"
		existing = frappe.get_all(
			"ToDo",
			filters={"status": "Open", "reference_type": ref_type, "reference_name": ref_name, "allocated_to": user,
				"date": (">", event_date)},
			pluck="name", order_by="date asc", limit=1,
		)
		if existing:
			frappe.db.set_value("ToDo", existing[0], {"date": next_date, "description": description})
		else:
			frappe.get_doc({
				"doctype": "ToDo", "allocated_to": user, "date": next_date, "priority": "Medium",
				"description": description, "reference_type": ref_type, "reference_name": ref_name,
				"assigned_by": frappe.session.user,
			}).insert(ignore_permissions=True)

	if opportunity and completed and frappe.db.exists("Opportunity", opportunity):
		meta = frappe.get_meta("Opportunity")
		values = {}
		if meta.has_field("custom_last_contact_date"):
			last = frappe.db.get_value("Opportunity", opportunity, "custom_last_contact_date")
			if not last or getdate(last) <= event_date:
				values["custom_last_contact_date"] = event_date
				if next_date and meta.has_field("custom_next_follow_up_date"):
					values["custom_next_follow_up_date"] = next_date
				if doc.get("custom_next_action") and meta.has_field("custom_next_action"):
					values["custom_next_action"] = doc.custom_next_action
		if values:
			frappe.db.set_value("Opportunity", opportunity, values, update_modified=False)


def _log_auto_interaction(channel, party, opportunity, summary, reference=None):
	if not party:
		return
	meta = frappe.get_meta("Event")
	if not meta.has_field("custom_channel"):
		return
	participants = [{"reference_doctype": party[0], "reference_docname": party[1]}]
	if opportunity:
		participants.append({"reference_doctype": "Opportunity", "reference_docname": opportunity})
	ev = frappe.get_doc({
		"doctype": "Event",
		"subject": f"{channel} - {reference}" if reference else channel,
		"event_category": "Other",
		"event_type": "Public",
		"starts_on": now_datetime(),
		"status": "Completed",
		"description": summary,
		"custom_channel": channel,
		"custom_direction": "Outgoing",
		"custom_outcome": "Neutral - Awaiting Reply",
		"event_participants": participants,
	})
	ev.flags.ignore_permissions = True
	ev.insert()


def _move_stage(opportunity, stage):
	if not opportunity or not frappe.db.exists("Sales Stage", stage):
		return
	status = frappe.db.get_value("Opportunity", opportunity, "status")
	if status in ("Lost", "Closed", "Converted"):
		return
	frappe.db.set_value("Opportunity", opportunity, "sales_stage", stage)


def quotation_on_submit(doc, method=None):
	opportunity = doc.get("opportunity")
	party = (doc.quotation_to, doc.party_name) if doc.quotation_to in PARTY_TYPES else None
	proforma = (doc.get("select_print_heading") or "").lower().startswith("proforma")
	channel = "Proforma Invoice Sent" if proforma else "Quotation Sent"
	items = ", ".join(f"{d.item_code} x {frappe.format(d.qty)}" for d in doc.items[:5])
	_log_auto_interaction(channel, party, opportunity,
		f"{doc.name}: {items} - {doc.currency} {frappe.format(doc.grand_total)}", reference=doc.name)
	_move_stage(opportunity, channel if proforma else "Quotation Submitted")


def stock_entry_on_submit(doc, method=None):
	opportunity = doc.get("custom_opportunity")
	if not opportunity or doc.stock_entry_type != "Sample Issue":
		return
	o = frappe.db.get_value("Opportunity", opportunity, ["opportunity_from", "party_name"], as_dict=True)
	if not o:
		return
	items = ", ".join(f"{d.item_code} x {frappe.format(d.qty)}" for d in doc.items[:5])
	_log_auto_interaction("Sample Dispatched", (o.opportunity_from, o.party_name), opportunity,
		f"{doc.name}: {items}. {doc.remarks or ''}".strip(), reference=doc.name)
	_move_stage(opportunity, "Sample Dispatched")


def opportunity_defaults(doc, method=None):
	"""Customer Master defaults flow into the inquiry (only empty fields)."""
	if doc.opportunity_from not in ("Lead", "Customer") or not doc.party_name:
		return
	if doc.opportunity_from == "Lead":
		mapping = {"custom_default_incoterm": "incoterm", "custom_default_payment_terms": "payment_terms_template",
			"custom_priority": "custom_priority"}
	else:
		mapping = {"custom_default_incoterm": "incoterm", "payment_terms": "payment_terms_template", "custom_priority": "custom_priority"}
	src_meta = frappe.get_meta(doc.opportunity_from)
	mapping = {s: t for s, t in mapping.items() if src_meta.has_field(s) and doc.meta.has_field(t)}
	# a new Opportunity gets the system default country (India); use the customer's
	if doc.is_new() and src_meta.has_field("country") and doc.meta.has_field("country"):
		party_country = frappe.db.get_value(doc.opportunity_from, doc.party_name, "country")
		if party_country and doc.country != party_country and (
			not doc.country or doc.country == frappe.db.get_default("country")
		):
			doc.country = party_country
	if not mapping:
		return
	currency_field = "custom_default_currency" if doc.opportunity_from == "Lead" else "default_currency"
	fields = list(mapping) + ([currency_field] if src_meta.has_field(currency_field) else [])
	values = frappe.db.get_value(doc.opportunity_from, doc.party_name, fields, as_dict=True) or {}
	for source, target in mapping.items():
		if not doc.get(target) and values.get(source):
			doc.set(target, values[source])
	# export customer: quote in their currency (exchange rate is fetched by ERPNext)
	if doc.is_new() and values.get(currency_field) and not doc.flags.currency_from_user:
		company_currency = frappe.get_cached_value("Company", doc.company, "default_currency") if doc.company else None
		if (not doc.currency or doc.currency == company_currency) and values[currency_field] != doc.currency:
			doc.currency = values[currency_field]
			doc.conversion_rate = 0


LEAD_TO_CUSTOMER = {
	# Customer field: Lead field (same-named custom fields are copied by ERPNext)
	"default_currency": "custom_default_currency",
	"payment_terms": "custom_default_payment_terms",
	"account_manager": "lead_owner",
	"custom_lead_temperature": "custom_lead_temperature",
	"custom_priority": "custom_priority",
	"custom_follow_up_cycle_days": "custom_follow_up_cycle_days",
	"custom_default_incoterm": "custom_default_incoterm",
	"custom_product_remarks": "custom_product_remarks",
	"market_segment": "market_segment",
	"territory": "territory",
}


def customer_from_lead(doc, method=None):
	"""Customer created from a Lead: carry over the CRM details entered on the
	Lead that the standard mapping leaves out. Only empty fields are filled."""
	if not doc.get("lead_name") or not frappe.db.exists("Lead", doc.lead_name):
		return
	lead = frappe.db.get_value("Lead", doc.lead_name, list(set(LEAD_TO_CUSTOMER.values())), as_dict=True)
	meta = frappe.get_meta("Customer")
	for target, source in LEAD_TO_CUSTOMER.items():
		value = lead.get(source)
		if value and meta.has_field(target) and not doc.get(target):
			if target == "account_manager" and not frappe.db.get_value("User", value, "enabled"):
				continue
			doc.set(target, value)
