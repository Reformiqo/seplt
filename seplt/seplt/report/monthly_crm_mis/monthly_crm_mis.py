# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""Monthly CRM MIS (BRD 5.2 C) - replaces the Monthly MIS sheet.

Two views:
* Monthly Summary - activity, funnel, value quoted, conversion rate, response
  time by request type, lost reasons and product-wise inquiries for one month,
  split Domestic / Export.
* 12-Month Trend  - the key figures for the 12 months ending with that month.
"""

import frappe
from frappe import _
from frappe.utils import add_months, get_first_day, get_last_day, getdate, nowdate

from seplt.crm.utils import (
	DOMESTIC,
	EXPORT,
	MARKETS,
	PartyResolver,
	Tally,
	all_channels,
	avg_response_hours,
	collect_standard_metrics,
	on_time_rate,
	ratio,
	validate_market,
)

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
	"September", "October", "November", "December"]
TOP_PRODUCTS = 25


def get_period(filters):
	today = getdate(nowdate())
	month = filters.get("month") or MONTHS[today.month - 1]
	year = int(filters.get("year") or today.year)
	start = getdate(f"{year}-{MONTHS.index(month) + 1:02d}-01")
	return start, get_last_day(start)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	start, end = get_period(filters)
	market = validate_market(filters.get("market"))
	owner = filters.get("owner")
	company = filters.get("company")
	resolver = PartyResolver()

	if filters.get("view") == "12-Month Trend":
		return trend_view(resolver, start, market, owner, company)
	return summary_view(resolver, start, end, market, owner, company)


# ---------------------------------------------------------------------------


def summary_view(resolver, start, end, market, owner, company):
	tally = Tally([("month", start, end)], market)
	collect_standard_metrics(
		tally, resolver, start, end, owner, company,
		include=("activity", "pipeline", "requests", "followups", "products"),
	)
	rows = []

	def add(section, label, unit, getter):
		rows.append(
			{
				"section": section,
				"metric": label,
				"unit": unit,
				"domestic": getter(DOMESTIC),
				"export": getter(EXPORT),
				"total": getter(None),
			}
		)

	def count(metric):
		return lambda m: tally.get(metric, "month", m)

	# Activity
	add(_("Activity"), _("Interactions logged"), "Count", count("interactions"))
	for channel in all_channels(tally):
		if tally.get(f"channel::{channel}"):
			add(_("Activity"), _("Channel: {0}").format(channel), "Count", count(f"channel::{channel}"))
	add(_("Activity"), _("Leads / customers contacted"), "Count", count("contacted"))
	add(_("Activity"), _("Follow-ups due"), "Count", count("followups_due"))
	add(_("Activity"), _("Follow-ups missed"), "Count", count("followups_missed"))

	# Funnel
	add(_("Funnel"), _("New leads"), "Count", count("leads"))
	add(_("Funnel"), _("New inquiries"), "Count", count("inquiries"))
	add(_("Funnel"), _("Quotations submitted"), "Count", count("quotations"))
	add(_("Funnel"), _("Orders received"), "Count", count("orders"))
	add(_("Funnel"), _("Inquiries lost"), "Count", count("inquiries_lost"))

	# Value
	add(_("Value"), _("Inquiry value (INR)"), "Currency", count("inquiry_value"))
	add(_("Value"), _("Quoted value (INR)"), "Currency", count("quoted_value"))
	add(_("Value"), _("Order value (INR)"), "Currency", count("order_value"))

	# Conversion
	add(
		_("Conversion"),
		_("Inquiry to quotation (%)"),
		"Percent",
		lambda m: ratio(tally.get("quotations", "month", m), tally.get("inquiries", "month", m)),
	)
	add(
		_("Conversion"),
		_("Quotation to order (%)"),
		"Percent",
		lambda m: ratio(tally.get("orders", "month", m), tally.get("quotations", "month", m)),
	)
	add(
		_("Conversion"),
		_("Inquiries of the month converted (%)"),
		"Percent",
		lambda m: ratio(tally.get("inquiries_converted", "month", m), tally.get("inquiries", "month", m)),
	)
	add(
		_("Conversion"),
		_("Win rate - orders vs lost (%)"),
		"Percent",
		lambda m: ratio(
			tally.get("orders", "month", m),
			tally.get("orders", "month", m) + tally.get("inquiries_lost", "month", m),
		),
	)

	# Response time
	add(_("Response Time"), _("Requests received"), "Count", count("requests_received"))
	add(_("Response Time"), _("Requests answered"), "Count", count("requests_answered"))
	add(_("Response Time"), _("On-time rate (%)"), "Percent", lambda m: on_time_rate(tally, "month", m))
	add(_("Response Time"), _("Average response time (hours)"), "Hours", lambda m: avg_response_hours(tally, "month", m))
	request_types = sorted({name.split("::")[1] for name in tally.metric_names("request_type::")})
	for issue_type in request_types:
		prefix = f"request_type::{issue_type}::"
		add(_("Response Time"), _("{0}: received").format(issue_type), "Count", count(prefix + "received"))
		add(_("Response Time"), _("{0}: answered").format(issue_type), "Count", count(prefix + "answered"))
		add(
			_("Response Time"),
			_("{0}: on-time rate (%)").format(issue_type),
			"Percent",
			lambda m, p=prefix: on_time_rate(tally, "month", m, p),
		)
		add(
			_("Response Time"),
			_("{0}: average response (hours)").format(issue_type),
			"Hours",
			lambda m, p=prefix: avg_response_hours(tally, "month", m, p),
		)

	# Lost reasons
	for name in tally.metric_names("lost_reason::"):
		add(_("Lost Reasons"), name.split("::", 1)[1], "Count", count(name))

	# Product-wise inquiries (top by value)
	products = {name.split("::")[1] for name in tally.metric_names("product::")}
	products = sorted(products, key=lambda p: -tally.get(f"product::{p}::value"))[:TOP_PRODUCTS]
	for product in products:
		add(_("Products"), _("{0}: inquiries").format(product), "Count", count(f"product::{product}::inquiries"))
		add(_("Products"), _("{0}: quantity").format(product), "Qty", count(f"product::{product}::qty"))
		add(_("Products"), _("{0}: value (INR)").format(product), "Currency", count(f"product::{product}::value"))

	columns = [
		{"fieldname": "section", "label": _("Section"), "fieldtype": "Data", "width": 120},
		{"fieldname": "metric", "label": _("Metric"), "fieldtype": "Data", "width": 330},
		{"fieldname": "unit", "label": _("Unit"), "fieldtype": "Data", "hidden": 1},
		{"fieldname": "domestic", "label": _("Domestic"), "fieldtype": "Float", "width": 140},
		{"fieldname": "export", "label": _("Export"), "fieldtype": "Float", "width": 140},
		{"fieldname": "total", "label": _("Total"), "fieldtype": "Float", "width": 140},
	]

	funnel = ["leads", "inquiries", "quotations", "orders"]
	chart = {
		"data": {
			"labels": [_("Leads"), _("Inquiries"), _("Quotations"), _("Orders")],
			"datasets": [{"name": _(m), "values": [tally.get(k, "month", m) for k in funnel]} for m in MARKETS],
		},
		"type": "bar",
		"colors": ["#2490ef", "#f39c12"],
	}
	summary = [
		{"label": _("Inquiries"), "value": tally.get("inquiries"), "datatype": "Int"},
		{"label": _("Quoted Value"), "value": tally.get("quoted_value"), "datatype": "Currency"},
		{"label": _("Orders"), "value": tally.get("orders"), "datatype": "Int"},
		{
			"label": _("Quotation to Order %"),
			"value": ratio(tally.get("orders"), tally.get("quotations")),
			"datatype": "Percent",
		},
		{"label": _("On-time Response %"), "value": on_time_rate(tally), "datatype": "Percent"},
	]
	return columns, rows, None, chart, summary


# ---------------------------------------------------------------------------


def trend_view(resolver, month_start, market, owner, company):
	buckets = []
	for i in range(11, -1, -1):
		start = get_first_day(add_months(month_start, -i))
		buckets.append((f"b_{11 - i}", start, get_last_day(start)))
	tally = Tally(buckets, market)
	collect_standard_metrics(tally, resolver, buckets[0][1], buckets[-1][2], owner, company)

	rows = []

	def add(section, label, unit, getter):
		row = {"section": section, "metric": label, "unit": unit}
		for key, _s, _e in buckets:
			row[key] = getter(key)
		row["total"] = getter(None)
		rows.append(row)

	def count(metric):
		return lambda b: tally.get(metric, b)

	add(_("Funnel"), _("New leads"), "Count", count("leads"))
	add(_("Funnel"), _("New inquiries"), "Count", count("inquiries"))
	add(_("Funnel"), _("Quotations submitted"), "Count", count("quotations"))
	add(_("Funnel"), _("Orders received"), "Count", count("orders"))
	add(_("Funnel"), _("Inquiries lost"), "Count", count("inquiries_lost"))
	add(_("Value"), _("Inquiry value (INR)"), "Currency", count("inquiry_value"))
	add(_("Value"), _("Quoted value (INR)"), "Currency", count("quoted_value"))
	add(_("Value"), _("Order value (INR)"), "Currency", count("order_value"))
	add(
		_("Conversion"),
		_("Quotation to order (%)"),
		"Percent",
		lambda b: ratio(tally.get("orders", b), tally.get("quotations", b)),
	)
	add(_("Activity"), _("Interactions logged"), "Count", count("interactions"))
	add(_("Activity"), _("Leads / customers contacted"), "Count", count("contacted"))
	add(_("Response Time"), _("Requests received"), "Count", count("requests_received"))
	add(_("Response Time"), _("On-time rate (%)"), "Percent", lambda b: on_time_rate(tally, b))
	add(_("Response Time"), _("Average response time (hours)"), "Hours", lambda b: avg_response_hours(tally, b))

	columns = [
		{"fieldname": "section", "label": _("Section"), "fieldtype": "Data", "width": 110},
		{"fieldname": "metric", "label": _("Metric"), "fieldtype": "Data", "width": 260},
		{"fieldname": "unit", "label": _("Unit"), "fieldtype": "Data", "hidden": 1},
	]
	for key, start, _e in buckets:
		columns.append({"fieldname": key, "label": start.strftime("%b %Y"), "fieldtype": "Float", "width": 100})
	columns.append({"fieldname": "total", "label": _("12-Month Total"), "fieldtype": "Float", "width": 120})

	chart = {
		"data": {
			"labels": [b[1].strftime("%b %y") for b in buckets],
			"datasets": [
				{"name": _("Inquiries"), "values": [tally.get("inquiries", b[0]) for b in buckets]},
				{"name": _("Quotations"), "values": [tally.get("quotations", b[0]) for b in buckets]},
				{"name": _("Orders"), "values": [tally.get("orders", b[0]) for b in buckets]},
			],
		},
		"type": "line",
	}
	return columns, rows, None, chart
