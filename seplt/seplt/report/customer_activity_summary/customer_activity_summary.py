# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""Customer Activity Summary (BRD 5.2 C) - replaces the Customer Summary sheet.

One row per Lead / Prospect / Customer: first and last contact, days idle,
interactions by channel, inquiries, requests pending, average response time,
current stage and next follow-up. A converted Lead is shown once, as its
Customer, with the history from both records.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_months, cint, date_diff, flt, getdate, nowdate, strip_html

from seplt.crm.utils import (
	CHANNEL_GROUPS,
	PartyResolver,
	channel_group,
	get_interactions,
	get_issues,
	get_opportunities,
	get_quotations,
	get_todos,
	validate_market,
)

CHANNEL_FIELDS = {
	"Calls": "calls",
	"Messages": "messages",
	"Meetings & Visits": "meetings",
	"Samples": "samples",
	"Email & Documents": "emails",
	"Other": "other_channels",
}

CLOSED_LEAD_STATUSES = ("Do Not Contact",)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	today = getdate(nowdate())
	from_date = getdate(filters.get("from_date") or add_months(today, -3))
	to_date = getdate(filters.get("to_date") or today)
	market = validate_market(filters.get("market"))

	resolver = PartyResolver()
	parties = get_parties(resolver, filters, market)
	if not parties:
		return get_columns(), []

	stats = defaultdict(lambda: frappe._dict(window=defaultdict(int)))

	# interactions (all time, for first / last contact)
	for row in sorted(get_interactions(resolver), key=lambda r: r.datetime):
		if not row.completed or row.party not in parties:
			continue
		s = stats[row.party]
		s.first_contact = s.first_contact or row.date
		s.last_contact = row.date
		s.last_channel = row.channel
		if row.outcome:
			s.last_outcome = row.outcome
		s.total_interactions = (s.total_interactions or 0) + 1
		if from_date <= row.date <= to_date:
			s.window["interactions"] += 1
			s.window[CHANNEL_FIELDS[channel_group(row.channel)]] += 1

	# inquiries
	for opp in sorted(get_opportunities(resolver), key=lambda o: (o.date, o.name)):
		if opp.party not in parties:
			continue
		s = stats[opp.party]
		s.inquiries = (s.inquiries or 0) + 1
		if opp.status in ("Open", "Replied", "Quotation"):
			s.open_inquiries = (s.open_inquiries or 0) + 1
			s.open_value = flt(s.open_value) + flt(opp.base_opportunity_amount)
			s.current_stage = opp.sales_stage
			s.current_inquiry = opp.name
		if from_date <= opp.date <= to_date:
			s.window["inquiries_in_period"] += 1

	for quotation in get_quotations(resolver):
		if quotation.party in parties:
			stats[quotation.party].quotations = (stats[quotation.party].quotations or 0) + 1

	# requests
	for issue in get_issues(resolver, date_field=None):
		if issue.party not in parties:
			continue
		s = stats[issue.party]
		s.requests = (s.requests or 0) + 1
		if not issue.first_responded_on and issue.status not in ("Resolved", "Closed"):
			s.requests_pending = (s.requests_pending or 0) + 1
		if issue.first_response_time:
			s.response_seconds = flt(s.response_seconds) + flt(issue.first_response_time)
			s.response_count = (s.response_count or 0) + 1

	# next follow-up
	for todo in get_todos(resolver, status="Open"):
		if todo.party not in parties:
			continue
		s = stats[todo.party]
		if not s.next_follow_up or todo.date < s.next_follow_up:
			s.next_follow_up = todo.date
			s.next_action = strip_html(todo.description or "")[:140]
			s.next_follow_up_owner = todo.allocated_to
		s.open_follow_ups = (s.open_follow_ups or 0) + 1

	rows = []
	for party, info in parties.items():
		s = stats[party]
		cycle = cint(info.follow_up_cycle)
		since = s.last_contact or getdate(info.creation)
		days_idle = date_diff(today, since) if since else None
		if s.next_follow_up:
			if s.next_follow_up < today:
				follow_up_status = _("Overdue")
			elif s.next_follow_up == today:
				follow_up_status = _("Due Today")
			else:
				follow_up_status = _("Scheduled")
		else:
			follow_up_status = _("Not Scheduled")
		idle_beyond_cycle = bool(cycle and days_idle is not None and days_idle > cycle)

		if filters.get("only_needing_attention") and not (
			idle_beyond_cycle or follow_up_status in (_("Overdue"), _("Not Scheduled")) or s.requests_pending
		):
			continue
		if filters.get("only_with_activity") and not s.total_interactions:
			continue

		row = {
			"party_type": party[0],
			"party": party[1],
			"party_name": info.party_name,
			"market": info.market,
			"territory": info.territory,
			"owner": info.owner,
			"status": info.status,
			"temperature": info.temperature,
			"follow_up_cycle": cycle or None,
			"first_contact": s.first_contact,
			"last_contact": s.last_contact,
			"days_idle": days_idle,
			"idle_beyond_cycle": 1 if idle_beyond_cycle else 0,
			"last_channel": s.last_channel,
			"last_outcome": s.last_outcome,
			"interactions": s.window["interactions"],
			"total_interactions": s.total_interactions or 0,
			"inquiries": s.inquiries or 0,
			"open_inquiries": s.open_inquiries or 0,
			"open_value": s.open_value or 0,
			"current_stage": s.current_stage,
			"current_inquiry": s.current_inquiry,
			"quotations": s.quotations or 0,
			"requests": s.requests or 0,
			"requests_pending": s.requests_pending or 0,
			"avg_response_hours": flt(s.response_seconds) / s.response_count / 3600.0 if s.response_count else None,
			"next_follow_up": s.next_follow_up,
			"follow_up_status": follow_up_status,
			"next_action": s.next_action,
			"open_follow_ups": s.open_follow_ups or 0,
		}
		for field in CHANNEL_FIELDS.values():
			row[field] = s.window[field]
		rows.append(row)

	# parties needing attention first, then the longest idle
	rows.sort(
		key=lambda r: (
			0 if r["idle_beyond_cycle"] or r["follow_up_status"] == _("Overdue") else 1,
			-(r["days_idle"] or 0),
		)
	)

	summary = [
		{"label": _("Parties"), "value": len(rows), "datatype": "Int"},
		{
			"label": _("Idle Beyond Follow-up Cycle"),
			"value": sum(r["idle_beyond_cycle"] for r in rows),
			"datatype": "Int",
			"indicator": "Red",
		},
		{
			"label": _("Follow-up Overdue"),
			"value": sum(1 for r in rows if r["follow_up_status"] == _("Overdue")),
			"datatype": "Int",
			"indicator": "Orange",
		},
		{"label": _("Requests Pending"), "value": sum(r["requests_pending"] for r in rows), "datatype": "Int"},
		{"label": _("Interactions in Period"), "value": sum(r["interactions"] for r in rows), "datatype": "Int"},
	]
	return get_columns(), rows, None, None, summary


def get_parties(resolver, filters, market):
	party_type = filters.get("party_type")
	owner = filters.get("owner")
	temperature = filters.get("temperature")
	territories = None
	if filters.get("territory"):
		bounds = frappe.db.get_value("Territory", filters.territory, ["lft", "rgt"], as_dict=True)
		if bounds:
			territories = set(
				frappe.get_all(
					"Territory", filters={"lft": (">=", bounds.lft), "rgt": ("<=", bounds.rgt)}, pluck="name"
				)
			)

	parties = {}

	def consider(key, **info):
		info = frappe._dict(info)
		if party_type and key[0] != party_type:
			return
		if market and info.market != market:
			return
		if owner and info.owner != owner:
			return
		if temperature and info.temperature != temperature:
			return
		if territories is not None and info.territory not in territories:
			return
		if not resolver.is_allowed(territory=info.territory):
			return
		parties[key] = info

	for lead in resolver.leads.values():
		if lead.name in resolver.lead_to_customer or lead.status == "Converted":
			continue
		if cint(lead.disabled) or (lead.status in CLOSED_LEAD_STATUSES and not filters.get("include_inactive")):
			continue
		consider(
			("Lead", lead.name),
			party_name=lead.company_name or lead.lead_name,
			market=resolver.market_of(lead.territory, lead.country),
			territory=lead.territory,
			owner=lead.lead_owner,
			status=lead.status,
			temperature=lead.get("custom_lead_temperature"),
			follow_up_cycle=lead.get("custom_follow_up_cycle_days"),
			creation=lead.creation,
		)
	for cust in resolver.customers.values():
		if cint(cust.disabled) and not filters.get("include_inactive"):
			continue
		lead = resolver.leads.get(cust.lead_name) if cust.lead_name else None
		consider(
			("Customer", cust.name),
			party_name=cust.customer_name,
			market=resolver.market_of(cust.territory),
			territory=cust.territory,
			owner=cust.account_manager or (lead.lead_owner if lead else None),
			status=_("Customer"),
			temperature=cust.get("custom_lead_temperature") or (lead.get("custom_lead_temperature") if lead else None),
			follow_up_cycle=cust.get("custom_follow_up_cycle_days") or (lead.get("custom_follow_up_cycle_days") if lead else None),
			creation=cust.creation,
		)
	for prospect in resolver.prospects.values():
		consider(
			("Prospect", prospect.name),
			party_name=prospect.company_name,
			market=resolver.market_of(prospect.territory),
			territory=prospect.territory,
			owner=prospect.prospect_owner,
			status=_("Prospect"),
			temperature=None,
			follow_up_cycle=None,
			creation=prospect.creation,
		)
	return parties


def get_columns():
	columns = [
		{"fieldname": "party_type", "label": _("Type"), "fieldtype": "Link", "options": "DocType", "width": 90},
		{"fieldname": "party", "label": _("Party"), "fieldtype": "Dynamic Link", "options": "party_type", "width": 160},
		{"fieldname": "party_name", "label": _("Name"), "fieldtype": "Data", "width": 220},
		{"fieldname": "market", "label": _("Market"), "fieldtype": "Data", "width": 85},
		{"fieldname": "territory", "label": _("Territory"), "fieldtype": "Link", "options": "Territory", "width": 110},
		{"fieldname": "owner", "label": _("Sales Owner"), "fieldtype": "Link", "options": "User", "width": 150},
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 100},
		{"fieldname": "temperature", "label": _("Temperature"), "fieldtype": "Data", "width": 100},
		{"fieldname": "follow_up_cycle", "label": _("Cycle (Days)"), "fieldtype": "Int", "width": 90},
		{"fieldname": "first_contact", "label": _("First Contact"), "fieldtype": "Date", "width": 105},
		{"fieldname": "last_contact", "label": _("Last Contact"), "fieldtype": "Date", "width": 105},
		{"fieldname": "days_idle", "label": _("Days Idle"), "fieldtype": "Int", "width": 85},
		{"fieldname": "idle_beyond_cycle", "label": _("Idle > Cycle"), "fieldtype": "Check", "width": 85},
		{"fieldname": "last_channel", "label": _("Last Channel"), "fieldtype": "Data", "width": 140},
		{"fieldname": "last_outcome", "label": _("Last Outcome"), "fieldtype": "Data", "width": 160},
		{"fieldname": "interactions", "label": _("Interactions (Period)"), "fieldtype": "Int", "width": 105},
	]
	for group in CHANNEL_GROUPS:
		columns.append(
			{"fieldname": CHANNEL_FIELDS[group], "label": _(group), "fieldtype": "Int", "width": 90}
		)
	columns += [
		{"fieldname": "total_interactions", "label": _("Interactions (All Time)"), "fieldtype": "Int", "width": 110},
		{"fieldname": "inquiries", "label": _("Inquiries"), "fieldtype": "Int", "width": 85},
		{"fieldname": "open_inquiries", "label": _("Open Inquiries"), "fieldtype": "Int", "width": 95},
		{"fieldname": "open_value", "label": _("Open Value (INR)"), "fieldtype": "Currency", "width": 130},
		{"fieldname": "current_stage", "label": _("Current Stage"), "fieldtype": "Link", "options": "Sales Stage", "width": 180},
		{"fieldname": "current_inquiry", "label": _("Latest Open Inquiry"), "fieldtype": "Link", "options": "Opportunity", "width": 150},
		{"fieldname": "quotations", "label": _("Quotations"), "fieldtype": "Int", "width": 90},
		{"fieldname": "requests", "label": _("Requests"), "fieldtype": "Int", "width": 85},
		{"fieldname": "requests_pending", "label": _("Requests Pending"), "fieldtype": "Int", "width": 100},
		{"fieldname": "avg_response_hours", "label": _("Avg Response (hrs)"), "fieldtype": "Float", "precision": 1, "width": 110},
		{"fieldname": "next_follow_up", "label": _("Next Follow-up"), "fieldtype": "Date", "width": 110},
		{"fieldname": "follow_up_status", "label": _("Follow-up Status"), "fieldtype": "Data", "width": 110},
		{"fieldname": "next_action", "label": _("Next Action"), "fieldtype": "Data", "width": 250},
		{"fieldname": "open_follow_ups", "label": _("Open Follow-ups"), "fieldtype": "Int", "width": 100},
	]
	return columns
