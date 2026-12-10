# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""Weekly Follow-up Report (BRD 5.2 C) - replaces the Weekly Report sheet.

Monday-Sunday activity, outcomes, response time and on-time rate, and the
customers contacted and missed in the week.
"""

import frappe
from frappe import _
from frappe.utils import add_days, formatdate, getdate, nowdate

from seplt.crm.utils import (
	PartyResolver,
	Tally,
	all_channels,
	all_outcomes,
	avg_response_hours,
	collect_standard_metrics,
	get_interactions,
	get_todos,
	on_time_rate,
	validate_market,
)


def get_week(date):
	date = getdate(date or nowdate())
	monday = add_days(date, -date.weekday())
	return [add_days(monday, i) for i in range(7)]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	days = get_week(filters.get("week_date"))
	week_start, week_end = days[0], days[-1]
	market = validate_market(filters.get("market"))
	owner = filters.get("owner")
	company = filters.get("company")

	resolver = PartyResolver()

	if filters.get("show_missed_parties"):
		return get_missed_parties(resolver, week_start, week_end, market, owner)

	buckets = [(f"b_{i}", day, day) for i, day in enumerate(days)]
	tally = Tally(buckets, market)
	collect_standard_metrics(tally, resolver, week_start, week_end, owner, company)

	rows = []

	def add(section, label, unit, getter):
		row = {"section": section, "metric": label, "unit": unit}
		for key, _start, _end in buckets:
			row[key] = getter(key)
		row["total"] = getter(None)
		rows.append(row)

	def count(metric):
		return lambda b: tally.get(metric, b)

	add(_("Activity"), _("Interactions logged"), "Count", count("interactions"))
	for channel in all_channels(tally):
		add(_("Activity"), _("Channel: {0}").format(channel), "Count", count(f"channel::{channel}"))
	add(_("Activity"), _("Outgoing"), "Count", count("direction::Outgoing"))
	add(_("Activity"), _("Incoming"), "Count", count("direction::Incoming"))

	for outcome in all_outcomes(tally):
		add(_("Outcomes"), outcome, "Count", count(f"outcome::{outcome}"))

	add(_("Requests"), _("Requests received"), "Count", count("requests_received"))
	add(_("Requests"), _("Requests answered"), "Count", count("requests_answered"))
	add(_("Requests"), _("Answered on time"), "Count", count("sla_fulfilled"))
	add(_("Requests"), _("Answered late"), "Count", count("sla_failed"))
	add(_("Requests"), _("On-time rate (%)"), "Percent", lambda b: on_time_rate(tally, b))
	add(_("Requests"), _("Average response time (hours)"), "Hours", lambda b: avg_response_hours(tally, b))

	add(_("Follow-ups"), _("Follow-ups due"), "Count", count("followups_due"))
	add(_("Follow-ups"), _("Follow-ups done"), "Count", count("followups_done"))
	add(_("Follow-ups"), _("Follow-ups missed (past due, still open)"), "Count", count("followups_missed"))

	add(_("Coverage"), _("Leads / customers contacted"), "Count", count("contacted"))
	add(_("Coverage"), _("Leads / customers due for follow-up"), "Count", count("due_parties"))
	add(
		_("Coverage"),
		_("Due but not contacted (missed)"),
		"Count",
		lambda b: len(tally.members("due_parties", b) - tally.members("contacted", b)),
	)

	add(_("Pipeline"), _("New leads"), "Count", count("leads"))
	add(_("Pipeline"), _("New inquiries"), "Count", count("inquiries"))
	add(_("Pipeline"), _("Quotations submitted"), "Count", count("quotations"))
	add(_("Pipeline"), _("Quoted value (INR)"), "Currency", count("quoted_value"))
	add(_("Pipeline"), _("Orders received"), "Count", count("orders"))
	add(_("Pipeline"), _("Inquiries lost"), "Count", count("inquiries_lost"))

	columns = [
		{"fieldname": "section", "label": _("Section"), "fieldtype": "Data", "width": 110},
		{"fieldname": "metric", "label": _("Metric"), "fieldtype": "Data", "width": 280},
		{"fieldname": "unit", "label": _("Unit"), "fieldtype": "Data", "hidden": 1},
	]
	for (key, day, _end) in buckets:
		columns.append(
			{
				"fieldname": key,
				"label": f"{_(day.strftime('%a'))} {formatdate(day, 'dd-MM')}",
				"fieldtype": "Float",
				"width": 95,
			}
		)
	columns.append({"fieldname": "total", "label": _("Week Total"), "fieldtype": "Float", "width": 110})

	chart = {
		"data": {
			"labels": [c["label"] for c in columns[3:10]],
			"datasets": [
				{"name": _("Interactions"), "values": [tally.get("interactions", b[0]) for b in buckets]},
				{"name": _("Requests answered"), "values": [tally.get("requests_answered", b[0]) for b in buckets]},
				{"name": _("Follow-ups due"), "values": [tally.get("followups_due", b[0]) for b in buckets]},
			],
		},
		"type": "bar",
	}

	missed = len(tally.members("due_parties") - tally.members("contacted"))
	summary = [
		{"label": _("Interactions"), "value": tally.get("interactions"), "datatype": "Int"},
		{"label": _("Contacted"), "value": tally.get("contacted"), "datatype": "Int"},
		{
			"label": _("Due but Not Contacted"),
			"value": missed,
			"datatype": "Int",
			"indicator": "Red" if missed else "Green",
		},
		{"label": _("On-time Rate %"), "value": on_time_rate(tally), "datatype": "Percent"},
		{"label": _("Avg Response (hrs)"), "value": avg_response_hours(tally), "datatype": "Float"},
	]
	return columns, rows, None, chart, summary


def get_missed_parties(resolver, week_start, week_end, market, owner):
	"""List of leads / customers with a follow-up due in the week but no interaction."""
	contacted = {i.party for i in get_interactions(resolver, week_start, week_end, owner) if i.completed}
	rows = {}
	for todo in get_todos(resolver, week_start, week_end, owner):
		if not todo.party or todo.party in contacted:
			continue
		if market and todo.market != market:
			continue
		row = rows.get(todo.party)
		if not row or todo.date < row["due_date"]:
			rows[todo.party] = {
				"party_type": todo.party[0],
				"party": todo.party[1],
				"party_name": resolver.party_name(todo.party),
				"market": todo.market,
				"due_date": todo.date,
				"todo": todo.name,
				"todo_status": todo.status,
				"allocated_to": todo.allocated_to,
				"next_action": frappe.utils.strip_html(todo.description or "")[:140],
			}
	columns = [
		{"fieldname": "party_type", "label": _("Party Type"), "fieldtype": "Link", "options": "DocType", "width": 100},
		{"fieldname": "party", "label": _("Party"), "fieldtype": "Dynamic Link", "options": "party_type", "width": 170},
		{"fieldname": "party_name", "label": _("Name"), "fieldtype": "Data", "width": 220},
		{"fieldname": "market", "label": _("Market"), "fieldtype": "Data", "width": 90},
		{"fieldname": "due_date", "label": _("Due Date"), "fieldtype": "Date", "width": 100},
		{"fieldname": "todo", "label": _("ToDo"), "fieldtype": "Link", "options": "ToDo", "width": 110},
		{"fieldname": "todo_status", "label": _("ToDo Status"), "fieldtype": "Data", "width": 90},
		{"fieldname": "allocated_to", "label": _("Allocated To"), "fieldtype": "Link", "options": "User", "width": 170},
		{"fieldname": "next_action", "label": _("Next Action"), "fieldtype": "Data", "width": 300},
	]
	return columns, sorted(rows.values(), key=lambda r: (r["due_date"], r["party_name"] or ""))
