# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""Daily Follow-up Report (BRD 5.2 C) - replaces the Daily Report sheet.

Activity by channel for a date, requests received and answered, interactions
logged, follow-ups due and open requests, split Domestic / Export.
"""

import frappe
from frappe import _
from frappe.utils import get_datetime, getdate, nowdate

from seplt.crm.utils import (
	DOMESTIC,
	EXPORT,
	MARKETS,
	PartyResolver,
	Tally,
	all_channels,
	all_outcomes,
	avg_response_hours,
	collect_standard_metrics,
	get_pending_issues,
	get_todos,
	on_time_rate,
	validate_market,
)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	report_date = getdate(filters.get("date") or nowdate())
	market = validate_market(filters.get("market"))
	owner = filters.get("owner")
	company = filters.get("company")

	resolver = PartyResolver()
	tally = Tally([("day", report_date, report_date)], market)
	collect_standard_metrics(tally, resolver, report_date, report_date, owner, company)

	rows = []

	def add(section, label, unit, getter):
		values = {m: getter(m) for m in MARKETS}
		total = getter(None)
		rows.append(
			{
				"section": section,
				"metric": label,
				"unit": unit,
				"domestic": values[DOMESTIC],
				"export": values[EXPORT],
				"total": total,
			}
		)

	def count(metric):
		return lambda m: tally.get(metric, "day", m)

	# Activity
	add(_("Activity"), _("Interactions logged"), "Count", count("interactions"))
	add(_("Activity"), _("Planned calls / visits (open Events)"), "Count", count("planned"))
	for channel in all_channels(tally):
		add(_("Activity"), _("Channel: {0}").format(channel), "Count", count(f"channel::{channel}"))
	add(_("Activity"), _("Outgoing"), "Count", count("direction::Outgoing"))
	add(_("Activity"), _("Incoming"), "Count", count("direction::Incoming"))
	add(_("Activity"), _("Leads / customers contacted"), "Count", count("contacted"))

	for outcome in all_outcomes(tally):
		add(_("Outcomes"), outcome, "Count", count(f"outcome::{outcome}"))

	# Pipeline
	add(_("Pipeline"), _("New leads"), "Count", count("leads"))
	add(_("Pipeline"), _("New inquiries"), "Count", count("inquiries"))
	add(_("Pipeline"), _("Inquiry value (INR)"), "Currency", count("inquiry_value"))
	add(_("Pipeline"), _("Quotations submitted"), "Count", count("quotations"))
	add(_("Pipeline"), _("Quoted value (INR)"), "Currency", count("quoted_value"))
	add(_("Pipeline"), _("Orders received"), "Count", count("orders"))
	add(_("Pipeline"), _("Order value (INR)"), "Currency", count("order_value"))
	add(_("Pipeline"), _("Inquiries lost"), "Count", count("inquiries_lost"))

	# Requests
	pending, end_of_day = get_pending_issues(resolver, report_date, owner, company)
	if market:
		pending = [i for i in pending if i.market == market]

	def pending_count(m, overdue=False):
		return sum(
			1
			for i in pending
			if (m is None or i.market == m)
			and (not overdue or (i.response_by and get_datetime(i.response_by) < end_of_day))
		)

	add(_("Requests"), _("Requests received"), "Count", count("requests_received"))
	add(_("Requests"), _("Requests answered"), "Count", count("requests_answered"))
	add(_("Requests"), _("Answered on time"), "Count", count("sla_fulfilled"))
	add(_("Requests"), _("Answered late"), "Count", count("sla_failed"))
	add(_("Requests"), _("On-time rate (%)"), "Percent", lambda m: on_time_rate(tally, "day", m))
	add(_("Requests"), _("Average response time (hours)"), "Hours", lambda m: avg_response_hours(tally, "day", m))
	add(_("Requests"), _("Open requests at end of day"), "Count", lambda m: pending_count(m))
	add(_("Requests"), _("Overdue requests at end of day"), "Count", lambda m: pending_count(m, overdue=True))

	# Follow-ups
	overdue_todos = [
		t for t in get_todos(resolver, None, frappe.utils.add_days(report_date, -1), owner, status="Open")
		if not market or t.market == market
	]
	add(_("Follow-ups"), _("Follow-ups due"), "Count", count("followups_due"))
	add(_("Follow-ups"), _("Follow-ups done"), "Count", count("followups_done"))
	add(
		_("Follow-ups"),
		_("Follow-ups due, still open"),
		"Count",
		lambda m: tally.get("followups_due", "day", m) - tally.get("followups_done", "day", m),
	)
	add(
		_("Follow-ups"),
		_("Overdue from earlier days (still open)"),
		"Count",
		lambda m: sum(1 for t in overdue_todos if m is None or t.market == m),
	)

	return get_columns(), rows, None, get_chart(tally), get_summary(tally, pending_count)


def get_columns():
	return [
		{"fieldname": "section", "label": _("Section"), "fieldtype": "Data", "width": 120},
		{"fieldname": "metric", "label": _("Metric"), "fieldtype": "Data", "width": 300},
		{"fieldname": "unit", "label": _("Unit"), "fieldtype": "Data", "width": 80, "hidden": 1},
		{"fieldname": "domestic", "label": _("Domestic"), "fieldtype": "Float", "width": 130},
		{"fieldname": "export", "label": _("Export"), "fieldtype": "Float", "width": 130},
		{"fieldname": "total", "label": _("Total"), "fieldtype": "Float", "width": 130},
	]


def get_chart(tally):
	channels = [c for c in all_channels(tally) if tally.get(f"channel::{c}", "day")]
	if not channels:
		return None
	return {
		"data": {
			"labels": channels,
			"datasets": [
				{"name": _(m), "values": [tally.get(f"channel::{c}", "day", m) for c in channels]}
				for m in MARKETS
			],
		},
		"type": "bar",
		"barOptions": {"stacked": 1},
		"colors": ["#2490ef", "#f39c12"],
	}


def get_summary(tally, pending_count):
	return [
		{"label": _("Interactions"), "value": tally.get("interactions", "day"), "datatype": "Int"},
		{"label": _("Requests Received"), "value": tally.get("requests_received", "day"), "datatype": "Int"},
		{"label": _("Requests Answered"), "value": tally.get("requests_answered", "day"), "datatype": "Int"},
		{"label": _("Follow-ups Due"), "value": tally.get("followups_due", "day"), "datatype": "Int"},
		{
			"label": _("Overdue Requests"),
			"value": pending_count(None, overdue=True),
			"datatype": "Int",
			"indicator": "Red" if pending_count(None, overdue=True) else "Green",
		},
	]
