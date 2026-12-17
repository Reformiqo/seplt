# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""Backend of the single-page CRM Tracker (seplt/seplt/page/crm_tracker_sheet).

The page mirrors the team's Excel "CRM Tracker 2026" workbook sheet by sheet,
but every row is a standard ERPNext document:

	Excel sheet            ERPNext document
	Customer Master        Lead (prospect) / Customer
	Product Master         Item
	Inquiry Tracker        Opportunity (+ Opportunity Item)
	Communication Log      Event (status Completed) + email Communication
	Request & Response     Issue
	Follow-up dates        ToDo (created automatically from the interaction)

The report tabs (Daily, Weekly, Monthly MIS, Dashboard, Product / Customer
Summary, Customer 360) are computed here with the same Domestic / Export /
Total layout as the workbook.
"""

import json
from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import (
	add_days,
	add_months,
	cint,
	date_diff,
	flt,
	get_datetime,
	get_first_day,
	get_last_day,
	getdate,
	now_datetime,
	nowdate,
)

from seplt.crm.utils import DOMESTIC, EXPORT, PartyResolver, has_field

TRACKER_ROLES = ("Sales User", "Sales Manager", "Support Team", "System Manager")

# --- Lists sheet ------------------------------------------------------------
OPEN_STAGES = [
	"New Inquiry", "Contact Attempted - No Response", "Contacted - Discussion Done",
	"Requirement Awaited", "TDS / Specification Requested", "TDS / Specification Shared",
	"Sample Requested", "Sample Dispatched", "Sample Under Evaluation",
	"Sample Under Evaluation at Sona QC", "Sample Approved", "Quotation Requested",
	"Quotation Under Preparation", "Quotation Submitted", "Proforma Invoice Sent",
	"Negotiation / Price Discussion",
]
DORMANT_STAGES = ["On Hold - Customer Side", "No Requirement at Present"]
WON_STAGES = ["Order Confirmed - PO Received", "Converted - Regular Customer"]
# tracker stage -> Opportunity Lost Reason
LOST_STAGES = {
	"Out of Product Scope": "Out of Product Scope",
	"Lost - Price": "Price",
	"Lost - Vendor Already Fixed": "Vendor Already Fixed",
	"Lost - Quality / Sample Rejected": "Quality / Sample Rejected",
	"Lost - No Response / Dormant": "No Response / Dormant",
	"Lost - Export Cost / Freight": "Export Cost / Freight",
}
REASON_TO_STAGE = {v: k for k, v in LOST_STAGES.items()}
ALL_STAGES = OPEN_STAGES + DORMANT_STAGES + WON_STAGES + list(LOST_STAGES)

FUNNEL = [
	("Awaiting customer response", ["New Inquiry", "Contact Attempted - No Response", "Contacted - Discussion Done", "Requirement Awaited"]),
	("Specification / TDS stage", ["TDS / Specification Requested", "TDS / Specification Shared"]),
	("Sample stage", ["Sample Requested", "Sample Dispatched", "Sample Under Evaluation", "Sample Under Evaluation at Sona QC", "Sample Approved"]),
	("Quotation stage", ["Quotation Requested", "Quotation Under Preparation", "Quotation Submitted", "Proforma Invoice Sent", "Negotiation / Price Discussion"]),
	("Order confirmed", WON_STAGES),
	("On hold / no requirement", DORMANT_STAGES),
	("Out of product scope", ["Out of Product Scope"]),
	("Lost", [s for s in LOST_STAGES if s != "Out of Product Scope"]),
]

CATEGORIES = ["Tubes", "Bottles", "Canisters", "Components", "Closures & Accessories", "General", "Out of Scope"]
NOT_MAPPED = "Product not yet mapped"
CUSTOMER_STATUSES = ["Hot / Active", "Warm", "Cold", "Dormant", "Converted", "Lost", "Not Applicable"]
FOLLOW_UP_CYCLES = [3, 7, 10, 15, 30, 45, 60, 90]
IDLE_DAYS_ALERT = 10


def check_access():
	if frappe.session.user == "Administrator":
		return
	if not set(TRACKER_ROLES) & set(frappe.get_roles()):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def stage_group(stage):
	if stage in WON_STAGES:
		return "Won"
	if stage in LOST_STAGES:
		return "Lost"
	if stage in DORMANT_STAGES:
		return "Dormant"
	return "Open"


def _options(doctype, fieldname):
	df = frappe.get_meta(doctype).get_field(fieldname)
	return [o for o in (df.options or "").split("\n") if o] if df else []


def _date(value):
	return getdate(value) if value else None


def _parse(filters):
	if isinstance(filters, str):
		filters = json.loads(filters or "{}")
	return frappe._dict(filters or {})


def _market_ok(market, wanted):
	return not wanted or market == wanted


def _dtotal():
	return {DOMESTIC: 0, EXPORT: 0}


class Block:
	"""Measure | Domestic | Export | Total table."""

	def __init__(self, title, label="Measure", kind=None):
		self.title, self.label, self.kind = title, label, kind
		self.rows = []
		self._index = {}

	def row(self, measure, fmt=None, highlight=None):
		if measure not in self._index:
			self._index[measure] = len(self.rows)
			self.rows.append({"measure": measure, DOMESTIC: 0, EXPORT: 0, "fmt": fmt, "highlight": highlight})
		return self.rows[self._index[measure]]

	def add(self, measure, market, value=1, fmt=None, highlight=None):
		r = self.row(measure, fmt, highlight)
		r[market] = flt(r[market]) + flt(value)

	def set(self, measure, dom, exp, total=None, fmt=None, highlight=None):
		r = self.row(measure, fmt, highlight)
		r[DOMESTIC], r[EXPORT] = dom, exp
		if total is not None:
			r["total"] = total

	def as_dict(self, total_row=False):
		rows = []
		for r in self.rows:
			r = dict(r)
			if "total" not in r:
				# a percentage cannot be added up across markets
				r["total"] = None if r.get("fmt") == "Percent" else (
					(flt(r[DOMESTIC]) + flt(r[EXPORT])) if r[DOMESTIC] is not None else None
				)
			rows.append(r)
		if total_row:
			rows.append({"measure": "Total", DOMESTIC: sum(flt(r[DOMESTIC]) for r in rows), EXPORT: sum(flt(r[EXPORT]) for r in rows),
						 "total": sum(flt(r["total"]) for r in rows), "is_total": 1})
		return {"type": "block", "title": self.title, "label": self.label, "rows": rows}


def table(title, columns, rows, note=None):
	"""columns: [(fieldname, label, fieldtype)]"""
	return {
		"type": "table",
		"title": title,
		"columns": [{"fieldname": c[0], "label": c[1], "fieldtype": c[2] if len(c) > 2 else "Data"} for c in columns],
		"rows": rows,
		"note": note,
	}


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------


class TrackerData:
	"""Loads the CRM records once and links them together."""

	def __init__(self, owner=None):
		self.r = PartyResolver()
		self.owner = owner
		self.today = getdate(nowdate())
		self._items = None
		self._load_opportunities()

	# --- products ----------------------------------------------------------
	@property
	def items(self):
		if self._items is None:
			extra = [f for f in ("custom_in_scope", "custom_standard_sizes", "custom_specification",
				"custom_typical_application", "custom_export_pack_details", "customs_tariff_number") if has_field("Item", f)]
			self._items = {
				d.name: d
				for d in frappe.get_all("Item", fields=["name", "item_name", "item_group", "description", "disabled", "stock_uom", *extra])
			}
		return self._items

	def category(self, item_code):
		if not item_code:
			return NOT_MAPPED
		item = self.items.get(item_code)
		if not item:
			return NOT_MAPPED
		if item.get("custom_in_scope") == 0 and "custom_in_scope" in item:
			return "Out of Scope"
		return item.item_group if item.item_group in CATEGORIES else (item.item_group or NOT_MAPPED)

	# --- inquiries -----------------------------------------------------------
	def _load_opportunities(self):
		extra = [f for f in ("custom_priority", "custom_next_follow_up_date", "custom_next_action", "custom_status_remarks",
			"custom_last_contact_date", "incoterm", "named_place", "payment_terms_template") if has_field("Opportunity", f)]
		opps = frappe.get_all(
			"Opportunity",
			fields=["name", "transaction_date", "opportunity_from", "party_name", "customer_name", "title", "status",
				"sales_stage", "opportunity_owner", "currency", "conversion_rate", "opportunity_amount",
				"base_opportunity_amount", "territory", "country", "expected_closing", "lost_on", "creation",
				"modified", "company", *extra],
			order_by="transaction_date desc, creation desc",
		)
		items = defaultdict(list)
		spec = "custom_size_specification" if has_field("Opportunity Item", "custom_size_specification") else "NULL as custom_size_specification"
		for row in frappe.db.sql(
			f"select parent, name, item_code, item_name, qty, uom, rate, amount, {spec} from `tabOpportunity Item` "
			"where parenttype='Opportunity' order by parent, idx", as_dict=True):
			items[row.parent].append(row)
		reasons = defaultdict(list)
		for row in frappe.get_all("Opportunity Lost Reason Detail", fields=["parent", "lost_reason"], filters={"parenttype": "Opportunity"}, order_by="idx"):
			reasons[row.parent].append(row.lost_reason)
		orders_by_customer = Counter(
			c for (c,) in frappe.db.sql("select customer from `tabSales Order` where docstatus=1")
		)
		self.quotations = defaultdict(list)
		for q in frappe.db.sql(
			"""select q.name, q.docstatus, q.status, q.transaction_date, q.base_net_total, q.opportunity,
				q.quotation_to, q.party_name from `tabQuotation` q where q.docstatus < 2 order by q.transaction_date""", as_dict=True):
			if q.opportunity:
				self.quotations[q.opportunity].append(q)

		self.opps = {}
		for o in opps:
			o.party = self.r.normalize(o.opportunity_from, o.party_name)
			if not o.party or not self.r.is_allowed(o.party):
				continue
			if self.owner and o.opportunity_owner != self.owner and self.r.party_owner(o.party) != self.owner:
				continue
			o.market = self.r.market_of(o.territory, o.country) if (o.territory or o.country) else self.r.party_market(o.party)
			o.lines = items.get(o.name, [])
			o.lost_reasons = reasons.get(o.name, [])
			if o.status == "Lost":
				o.stage = next((REASON_TO_STAGE[r] for r in o.lost_reasons if r in REASON_TO_STAGE), "Lost - Price" if not o.lost_reasons else f"Lost - {o.lost_reasons[0]}")
			elif o.status == "Converted":
				cust = o.party[1] if o.party[0] == "Customer" else None
				o.stage = "Converted - Regular Customer" if cust and orders_by_customer.get(cust, 0) > 1 else "Order Confirmed - PO Received"
			elif o.status == "Closed":
				o.stage = "No Requirement at Present"
			else:
				o.stage = o.sales_stage or "New Inquiry"
			o.group = stage_group(o.stage)
			first = o.lines[0] if o.lines else frappe._dict()
			o.item_code = first.get("item_code")
			o.category = self.category(o.item_code)
			o.inr = flt(o.base_opportunity_amount) or flt(o.opportunity_amount) * flt(o.conversion_rate or 1)
			self.opps[o.name] = o

	def party_label(self, party):
		return self.r.party_name(party) if party else ""

	def party_country(self, party):
		if not party:
			return None
		doctype, name = party
		if doctype == "Lead" and name in self.r.leads:
			return self.r.leads[name].get("country")
		return None

	# --- interactions ----------------------------------------------------------
	def interactions(self, from_date=None, to_date=None, include_planned=False):
		values = {"doctypes": ("Lead", "Customer", "Prospect", "Opportunity", "Contact")}
		cond = ["e.status != 'Cancelled'"]
		if not include_planned:
			cond.append("e.status in ('Completed', 'Closed')")
		if from_date:
			values["fd"] = get_datetime(getdate(from_date))
			cond.append("e.starts_on >= %(fd)s")
		if to_date:
			values["td"] = get_datetime(add_days(getdate(to_date), 1))
			cond.append("e.starts_on < %(td)s")
		if self.owner:
			values["owner"] = self.owner
			cond.append("e.owner = %(owner)s")
		extra = ", ".join(
			f"e.{f}" if has_field("Event", f) else f"NULL as {f}"
			for f in ("custom_channel", "custom_direction", "custom_outcome", "custom_contact_person", "custom_next_action", "custom_next_follow_up_date")
		)
		rows = frappe.db.sql(
			f"""select e.name, e.starts_on, e.status, e.subject, e.description, e.event_category, e.owner,
				e.reference_doctype as eref_dt, e.reference_docname as eref_dn,
				ep.reference_doctype, ep.reference_docname, {extra}
			from `tabEvent` e
			left join `tabEvent Participants` ep on ep.parent = e.name and ep.parenttype = 'Event'
				and ep.reference_doctype in %(doctypes)s
			where {" and ".join(cond)} and (ep.name is not null or e.reference_doctype in %(doctypes)s)
			order by e.starts_on desc, e.name""",
			values,
			as_dict=True,
		)
		events = {}
		for row in rows:
			ev = events.get(row.name)
			if not ev:
				ev = events[row.name] = frappe._dict(
					name=row.name, doctype="Event", datetime=get_datetime(row.starts_on), date=getdate(row.starts_on),
					status=row.status, completed=row.status in ("Completed", "Closed"),
					channel=row.custom_channel or row.event_category or "Other", direction=row.custom_direction,
					outcome=row.custom_outcome, contact_person=row.custom_contact_person,
					summary=frappe.utils.strip_html(row.description or "").strip() or row.subject,
					subject=row.subject, next_action=row.custom_next_action,
					next_follow_up=_date(row.custom_next_follow_up_date), owner=row.owner,
					party=None, opportunity=None, _refs=[],
				)
				if row.eref_dt:
					ev._refs.append((row.eref_dt, row.eref_dn))
			if row.reference_doctype:
				ev._refs.append((row.reference_doctype, row.reference_docname))
		out = []
		for ev in events.values():
			for dt, dn in ev._refs:
				if dt == "Opportunity" and not ev.opportunity:
					ev.opportunity = dn
				if not ev.party:
					ev.party = self.r.normalize(dt, dn)
			del ev["_refs"]
			if not ev.party or not self.r.is_allowed(ev.party):
				continue
			ev.market = self.r.party_market(ev.party)
			out.append(ev)
		# emails sent / received from ERPNext count as interactions too
		values = {"doctypes": ("Lead", "Customer", "Prospect", "Opportunity", "Quotation", "Issue")}
		cond = ["c.communication_type = 'Communication'", "c.communication_medium = 'Email'", "c.reference_doctype in %(doctypes)s"]
		if from_date:
			values["fd"] = get_datetime(getdate(from_date))
			cond.append("c.communication_date >= %(fd)s")
		if to_date:
			values["td"] = get_datetime(add_days(getdate(to_date), 1))
			cond.append("c.communication_date < %(td)s")
		if self.owner:
			values["owner"] = self.owner
			cond.append("(c.owner = %(owner)s or c.user = %(owner)s)")
		for c in frappe.db.sql(
			f"""select c.name, c.communication_date, c.sent_or_received, c.subject, c.reference_doctype,
				c.reference_name, c.owner, c.sender from `tabCommunication` c where {" and ".join(cond)}""",
			values, as_dict=True):
			party = self.r.normalize(c.reference_doctype, c.reference_name)
			if not party or not self.r.is_allowed(party):
				continue
			sent = c.sent_or_received == "Sent"
			out.append(frappe._dict(
				name=c.name, doctype="Communication", datetime=get_datetime(c.communication_date),
				date=getdate(c.communication_date), status="Completed", completed=True, channel="Email",
				direction="Outgoing" if sent else "Incoming", outcome=None, contact_person=None if sent else c.sender,
				summary=c.subject, subject=c.subject, next_action=None, next_follow_up=None, owner=c.owner,
				party=party, market=self.r.party_market(party),
				opportunity=c.reference_name if c.reference_doctype == "Opportunity" else None,
			))
		out.sort(key=lambda e: e.datetime, reverse=True)
		return out

	# --- requests ---------------------------------------------------------------
	def requests(self, from_date=None, to_date=None):
		targets = {}
		if has_field("Issue Type", "custom_target_response_days"):
			targets = dict(frappe.get_all("Issue Type", fields=["name", "custom_target_response_days"], as_list=True))
		extra = ", ".join(
			f"i.{f}" if has_field("Issue", f) else f"NULL as {f}"
			for f in ("custom_opportunity", "custom_received_via", "custom_committed_date", "custom_responded_via",
				"custom_responded_by", "custom_reply_summary")
		)
		values, cond = {}, []
		if from_date:
			values["fd"] = getdate(from_date)
			cond.append("i.opening_date >= %(fd)s")
		if to_date:
			values["td"] = getdate(to_date)
			cond.append("i.opening_date <= %(td)s")
		if self.owner:
			values["owner"] = self.owner
			values["owner_like"] = f'%"{self.owner}"%'
			cond.append("(i.owner = %(owner)s or i._assign like %(owner_like)s)")
		rows = frappe.db.sql(
			f"""select i.name, i.subject, i.description, i.issue_type, i.status, i.priority, i.opening_date,
				i.first_responded_on, i.agreement_status, i.response_by, i.customer, i.lead, i.owner, {extra}
			from `tabIssue` i {"where " + " and ".join(cond) if cond else ""}
			order by i.opening_date desc, i.creation desc""",
			values, as_dict=True,
		)
		out = []
		for i in rows:
			i.party = self.r.issue_party(i)
			if not i.party or not self.r.is_allowed(i.party):
				continue
			i.market = self.r.party_market(i.party)
			i.request_date = _date(i.opening_date)
			i.response_date = _date(i.first_responded_on)
			i.closed_without_reply = not i.response_date and i.status in ("Resolved", "Closed")
			i.pending = not i.response_date and not i.closed_without_reply
			i.target = cint(targets.get(i.issue_type)) if targets.get(i.issue_type) is not None else None
			end = i.response_date or self.today
			i.days = date_diff(end, i.request_date) if i.request_date else None
			i.working_days = working_days(i.request_date, end) if i.request_date else None
			if i.request_date is None or i.closed_without_reply:
				i.verdict = "Closed" if i.closed_without_reply else ""
			elif i.pending:
				i.verdict = "Overdue" if (i.target is not None and i.days > i.target) else "Within Target"
			else:
				i.verdict = "On Time" if (i.target is None or i.days <= i.target) else "Delayed"
			out.append(i)
		return out

	# --- follow-ups ---------------------------------------------------------------
	def followups(self, upto=None):
		"""Open follow-ups: inquiries with a Next Follow-up Date plus open ToDos."""
		rows = []
		for o in self.opps.values():
			if o.group in ("Won", "Lost") or not o.get("custom_next_follow_up_date"):
				continue
			due = getdate(o.custom_next_follow_up_date)
			if upto and due > getdate(upto):
				continue
			rows.append(frappe._dict(kind="Inquiry", due=due, opportunity=o.name, party=o.party, market=o.market,
				stage=o.stage, next_action=o.get("custom_next_action"), owner=o.opportunity_owner, todo=None))
		covered = {r.opportunity for r in rows}
		values = {"doctypes": ("Lead", "Customer", "Prospect", "Opportunity")}
		cond = ["t.status = 'Open'", "t.reference_type in %(doctypes)s", "t.date is not null"]
		if upto:
			values["upto"] = getdate(upto)
			cond.append("t.date <= %(upto)s")
		if self.owner:
			values["owner"] = self.owner
			cond.append("t.allocated_to = %(owner)s")
		for t in frappe.db.sql(
			f"""select t.name, t.date, t.description, t.allocated_to, t.reference_type, t.reference_name
			from `tabToDo` t where {" and ".join(cond)} order by t.date""", values, as_dict=True):
			if t.reference_type == "Opportunity" and t.reference_name in covered:
				continue
			party = self.r.normalize(t.reference_type, t.reference_name)
			if not party or not self.r.is_allowed(party):
				continue
			opp = self.opps.get(t.reference_name) if t.reference_type == "Opportunity" else None
			rows.append(frappe._dict(kind="ToDo", due=getdate(t.date), opportunity=opp.name if opp else None, party=party,
				market=self.r.party_market(party), stage=opp.stage if opp else "",
				next_action=frappe.utils.strip_html(t.description or ""), owner=t.allocated_to, todo=t.name))
		rows.sort(key=lambda r: r.due)
		return rows

	# --- parties -------------------------------------------------------------------
	def parties(self):
		"""CRM parties: open Leads plus Customers that came from a lead or have CRM activity."""
		active_customers = {o.party[1] for o in self.opps.values() if o.party[0] == "Customer"}
		active_customers |= set(self.r.lead_to_customer.values())
		for (c,) in frappe.db.sql("select distinct customer from `tabIssue` where ifnull(customer,'')!=''"):
			active_customers.add(c)
		out = []
		for lead in self.r.leads.values():
			if lead.name in self.r.lead_to_customer or lead.disabled:
				continue
			out.append(("Lead", lead.name))
		for name in active_customers:
			if name in self.r.customers and not self.r.customers[name].disabled:
				out.append(("Customer", name))
		out = [p for p in out if self.r.is_allowed(p)]
		if self.owner:
			owned = {o.party for o in self.opps.values()}
			out = [p for p in out if self.r.party_owner(p) == self.owner or p in owned]
		return out


def working_days(start, end):
	"""Excel NETWORKDAYS(start, end) - 1 (Mon-Fri, no holidays)."""
	start, end = getdate(start), getdate(end)
	if end <= start:
		return 0
	days, d = 0, start
	while d < end:
		d = add_days(d, 1)
		if d.weekday() < 5:
			days += 1
	return days


# ---------------------------------------------------------------------------
# Boot: dropdown lists (Lists sheet)
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_boot():
	check_access()
	users = frappe.db.sql(
		"""select distinct u.name, u.full_name from `tabUser` u join `tabHas Role` r on r.parent = u.name
		where u.enabled = 1 and u.user_type = 'System User' and r.role in ('Sales User', 'Sales Manager')
		order by u.full_name""", as_dict=True)
	targets = {}
	if has_field("Issue Type", "custom_target_response_days"):
		targets = dict(frappe.get_all("Issue Type", fields=["name", "custom_target_response_days"], as_list=True))
	return {
		"today": nowdate(),
		"stages": [{"stage": s, "group": stage_group(s)} for s in ALL_STAGES],
		"funnel": [{"label": label, "stages": stages} for label, stages in FUNNEL],
		"channels": _options("Event", "custom_channel"),
		"directions": _options("Event", "custom_direction"),
		"outcomes": _options("Event", "custom_outcome"),
		"request_types": [{"name": k, "target": v} for k, v in targets.items()] or [{"name": n, "target": None} for n in frappe.get_all("Issue Type", pluck="name")],
		"priorities": ["High", "Medium", "Low"],
		"statuses": _options("Lead", "custom_lead_temperature") or CUSTOMER_STATUSES,
		"cycles": FOLLOW_UP_CYCLES,
		"currencies": frappe.get_all("Currency", filters={"enabled": 1}, pluck="name", order_by="name"),
		"incoterms": frappe.get_all("Incoterm", pluck="name", order_by="name"),
		"payment_terms": frappe.get_all("Payment Terms Template", pluck="name", order_by="name"),
		"uoms": [u for u in ("Nos", "1000 Pcs", "Kg", "Sets") if frappe.db.exists("UOM", u)],
		"sources": frappe.get_all("UTM Source", pluck="name", order_by="name"),
		"segments": frappe.get_all("Market Segment", pluck="name", order_by="name"),
		"countries": frappe.get_all("Country", pluck="name", order_by="name"),
		"categories": CATEGORIES,
		"products": frappe.get_all("Item", filters={"disabled": 0, "item_group": ("in", CATEGORIES)}, fields=["name", "item_name"], order_by="name"),
		"owners": users,
		"user": frappe.session.user,
		"can_manage": "Sales Manager" in frappe.get_roles() or "System Manager" in frappe.get_roles() or frappe.session.user == "Administrator",
	}


# ---------------------------------------------------------------------------
# Data sheets
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_sheet(sheet, filters=None):
	check_access()
	f = _parse(filters)
	data = TrackerData(owner=f.owner or None)
	fn = {
		"inquiries": sheet_inquiries,
		"communications": sheet_communications,
		"requests": sheet_requests,
		"customers": sheet_customers,
		"products": sheet_products,
		"followups": sheet_followups,
		"daily": report_daily,
		"weekly": report_weekly,
		"monthly": report_monthly,
		"dashboard": report_dashboard,
		"product_summary": report_product_summary,
		"customer_summary": report_customer_summary,
		"customer_360": report_customer_360,
	}.get(sheet)
	if not fn:
		frappe.throw(_("Unknown sheet {0}").format(sheet))
	return fn(data, f)


def _last_contact(data):
	"""party -> last completed interaction date; opportunity -> last date."""
	by_party, by_opp = {}, {}
	for ev in data.interactions():
		if ev.party and (ev.party not in by_party or ev.date > by_party[ev.party]):
			by_party[ev.party] = ev.date
		if ev.opportunity and (ev.opportunity not in by_opp or ev.date > by_opp[ev.opportunity]):
			by_opp[ev.opportunity] = ev.date
	return by_party, by_opp


def inquiry_row(data, o, last_party=None, last_opp=None):
	first = o.lines[0] if o.lines else frappe._dict()
	last = (last_opp or {}).get(o.name) or (last_party or {}).get(o.party) or _date(o.get("custom_last_contact_date"))
	quotes = data.quotations.get(o.name, [])
	submitted = [q for q in quotes if q.docstatus == 1]
	return {
		"name": o.name,
		"transaction_date": o.transaction_date,
		"party_type": o.party[0],
		"party": o.party[1],
		"party_name": data.party_label(o.party),
		"market": o.market,
		"country": data.party_country(o.party) or o.country,
		"item_code": first.get("item_code"),
		"item_name": first.get("item_name"),
		"more_items": max(len(o.lines) - 1, 0),
		"category": o.category,
		"custom_size_specification": first.get("custom_size_specification"),
		"qty": first.get("qty"),
		"uom": first.get("uom"),
		"stage": o.stage,
		"stage_group": o.group,
		"custom_priority": o.get("custom_priority"),
		"opportunity_owner": o.opportunity_owner,
		"currency": o.currency,
		"conversion_rate": o.conversion_rate,
		"opportunity_amount": o.opportunity_amount,
		"inr": o.inr,
		"incoterm": o.get("incoterm"),
		"payment_terms_template": o.get("payment_terms_template"),
		"named_place": o.get("named_place"),
		"last_contact": last,
		"days_since": date_diff(data.today, last) if last else None,
		"custom_next_follow_up_date": o.get("custom_next_follow_up_date"),
		"custom_next_action": o.get("custom_next_action"),
		"custom_status_remarks": o.get("custom_status_remarks"),
		"status": o.status,
		"quotation": (submitted[-1] if submitted else (quotes[-1] if quotes else frappe._dict())).get("name"),
		"quotation_submitted": 1 if submitted else 0,
	}


def sheet_inquiries(data, f):
	last_party, last_opp = _last_contact(data)
	rows = []
	for o in data.opps.values():
		if not _market_ok(o.market, f.market):
			continue
		if f.stage_group and o.group != f.stage_group:
			continue
		if f.party and o.party[1] != f.party:
			continue
		rows.append(inquiry_row(data, o, last_party, last_opp))
	return {"rows": rows}


def comm_row(data, ev):
	return {
		"name": ev.name,
		"doctype": ev.doctype,
		"date": ev.date,
		"party_type": ev.party[0],
		"party": ev.party[1],
		"party_name": data.party_label(ev.party),
		"market": ev.market,
		"opportunity": ev.opportunity,
		"channel": ev.channel,
		"direction": ev.direction,
		"contact_person": ev.contact_person,
		"summary": ev.summary,
		"outcome": ev.outcome,
		"next_action": ev.next_action,
		"next_follow_up": ev.next_follow_up,
		"owner": ev.owner,
		"status": ev.status,
	}


def sheet_communications(data, f):
	fd = f.from_date or str(add_months(data.today, -12))
	rows = [comm_row(data, ev) for ev in data.interactions(fd, f.to_date, include_planned=bool(f.include_planned))
			if _market_ok(ev.market, f.market) and (not f.party or ev.party[1] == f.party)]
	return {"rows": rows, "from_date": fd}


def request_row(data, i):
	return {
		"name": i.name,
		"party_type": i.party[0],
		"party": i.party[1],
		"party_name": data.party_label(i.party),
		"market": i.market,
		"custom_opportunity": i.custom_opportunity,
		"subject": i.subject,
		"issue_type": i.issue_type,
		"request_date": i.request_date,
		"custom_received_via": i.custom_received_via,
		"custom_committed_date": i.custom_committed_date,
		"response_date": i.response_date,
		"custom_responded_via": i.custom_responded_via,
		"custom_reply_summary": i.custom_reply_summary,
		"custom_responded_by": i.custom_responded_by,
		"status_label": "Pending" if i.pending else ("Closed" if i.closed_without_reply else "Responded"),
		"status": i.status,
		"days": i.days,
		"working_days": i.working_days,
		"target": i.target,
		"verdict": i.verdict,
		"agreement_status": i.agreement_status,
		"priority": i.priority,
	}


def sheet_requests(data, f):
	rows = []
	for i in data.requests():
		if not _market_ok(i.market, f.market) or (f.party and i.party[1] != f.party):
			continue
		if f.pending_only and not i.pending:
			continue
		rows.append(request_row(data, i))
	return {"rows": rows}


def party_profile(data, party):
	doctype, name = party
	if doctype == "Lead":
		fields = ["name", "lead_name", "company_name", "territory", "country", "city", "state", "market_segment", "job_title",
			"mobile_no", "phone", "email_id", "utm_source", "lead_owner", "status", "creation", "first_name", "last_name"]
		fields += [f for f in ("custom_lead_temperature", "custom_priority", "custom_follow_up_cycle_days", "custom_product_remarks",
			"custom_default_currency", "custom_default_incoterm", "custom_default_payment_terms") if has_field("Lead", f)]
		d = frappe.db.get_value("Lead", name, fields, as_dict=True) or frappe._dict()
		return {
			"party_type": "Lead", "party": name, "party_name": d.company_name or d.lead_name, "market": data.r.party_market(party),
			"country": d.country, "city": ", ".join(x for x in (d.city, d.state) if x), "segment": d.market_segment,
			"contact_person": d.lead_name if d.company_name else " ".join(x for x in (d.first_name, d.last_name) if x),
			"designation": d.job_title, "phone": d.mobile_no or d.phone, "email": d.email_id,
			"currency": d.get("custom_default_currency"), "incoterm": d.get("custom_default_incoterm"),
			"payment_terms": d.get("custom_default_payment_terms"), "source": d.utm_source, "owner": d.lead_owner,
			"temperature": d.get("custom_lead_temperature"), "priority": d.get("custom_priority"),
			"cycle": d.get("custom_follow_up_cycle_days"), "remarks": d.get("custom_product_remarks"),
			"territory": d.territory, "lead_status": d.status, "creation": d.creation,
		}
	fields = ["name", "customer_name", "territory", "market_segment", "account_manager", "default_currency", "payment_terms",
		"customer_primary_contact", "mobile_no", "email_id", "lead_name", "creation", "primary_address"]
	fields += [f for f in ("custom_lead_temperature", "custom_priority", "custom_follow_up_cycle_days", "custom_product_remarks",
		"custom_default_incoterm") if has_field("Customer", f)]
	d = frappe.db.get_value("Customer", name, fields, as_dict=True) or frappe._dict()
	lead = frappe.db.get_value("Lead", d.lead_name, ["utm_source", "country", "city", "state", "lead_name", "job_title"], as_dict=True) if d.lead_name else frappe._dict()
	lead = lead or frappe._dict()
	contact_name = frappe.db.get_value("Contact", d.customer_primary_contact, ["first_name", "last_name", "designation"], as_dict=True) if d.customer_primary_contact else None
	return {
		"party_type": "Customer", "party": name, "party_name": d.customer_name, "market": data.r.party_market(party),
		"country": lead.country, "city": ", ".join(x for x in (lead.city, lead.state) if x), "segment": d.market_segment,
		"contact_person": " ".join(x for x in ((contact_name or {}).get("first_name"), (contact_name or {}).get("last_name")) if x) or lead.lead_name,
		"designation": (contact_name or {}).get("designation") or lead.job_title, "phone": d.mobile_no, "email": d.email_id,
		"currency": d.default_currency, "incoterm": d.get("custom_default_incoterm"), "payment_terms": d.payment_terms,
		"source": lead.utm_source, "owner": d.account_manager, "temperature": d.get("custom_lead_temperature") or "Converted",
		"priority": d.get("custom_priority"), "cycle": d.get("custom_follow_up_cycle_days"), "remarks": d.get("custom_product_remarks"),
		"territory": d.territory, "lead_status": "Customer", "creation": d.creation,
	}


def sheet_customers(data, f):
	first_contact = {}
	for ev in data.interactions():
		if ev.party not in first_contact or ev.date < first_contact[ev.party]:
			first_contact[ev.party] = ev.date
	rows = []
	for p in data.parties():
		prof = party_profile(data, p)
		if not _market_ok(prof["market"], f.market):
			continue
		prof["first_contact"] = first_contact.get(p) or _date(prof.pop("creation", None))
		prof.pop("creation", None)
		rows.append(prof)
	rows.sort(key=lambda r: (r["party_name"] or "").lower())
	return {"rows": rows}


def sheet_products(data, f):
	groups = set(CATEGORIES)
	used = {i.item_code for o in data.opps.values() for i in o.lines}
	rows = []
	for it in data.items.values():
		if it.disabled or not (it.item_group in groups or it.name in used):
			continue
		rows.append({
			"name": it.name, "item_name": it.item_name, "item_group": it.item_group, "category": data.category(it.name),
			"custom_standard_sizes": it.get("custom_standard_sizes"), "custom_specification": it.get("custom_specification"),
			"custom_typical_application": it.get("custom_typical_application"), "customs_tariff_number": it.get("customs_tariff_number"),
			"custom_export_pack_details": it.get("custom_export_pack_details"), "custom_in_scope": it.get("custom_in_scope", 1),
			"description": frappe.utils.strip_html(it.description or ""),
		})
	rows.sort(key=lambda r: (CATEGORIES.index(r["category"]) if r["category"] in CATEGORIES else 99, r["name"]))
	return {"rows": rows}


def followup_row(data, r, today):
	return {
		"due": r.due, "kind": r.kind, "opportunity": r.opportunity, "todo": r.todo, "party_type": r.party[0], "party": r.party[1],
		"party_name": data.party_label(r.party), "market": r.market, "stage": r.stage, "next_action": r.next_action,
		"owner": r.owner, "overdue_days": max(date_diff(today, r.due), 0),
	}


def sheet_followups(data, f):
	upto = getdate(f.date or data.today)
	return {"rows": [followup_row(data, r, upto) for r in data.followups(upto) if _market_ok(r.market, f.market)]}


# ---------------------------------------------------------------------------
# Reports (Excel layout)
# ---------------------------------------------------------------------------

CALL_CONNECTED = "Call - Connected"
CALL_NOT_ANSWERED = ("Call - Not Answered", "Call - Busy / Call Back")


def _is_call(ch):
	return (ch or "").lower().startswith("call")


def _is_msg(ch):
	ch = (ch or "").lower()
	return ch.startswith("whatsapp") or ch.startswith("sms")


def _is_email(ch):
	return (ch or "").lower().startswith("email")


def _is_quote(ch):
	return ch in ("Quotation Sent", "Proforma Invoice Sent")


def _is_visit(ch):
	return ch in ("Personal Visit / Meeting", "Virtual Meeting", "Personal Visit", "Exhibition / Trade Show")


def activity_block(title, events, new_inquiries, extra=None):
	b = Block(title)
	measures = [
		("Total interactions logged", lambda e: True),
		("Calls attempted", lambda e: _is_call(e.channel)),
		("   of which connected", lambda e: e.channel == CALL_CONNECTED),
		("   of which not answered", lambda e: e.channel in CALL_NOT_ANSWERED),
		("WhatsApp / SMS messages", lambda e: _is_msg(e.channel)),
		("Emails sent", lambda e: _is_email(e.channel) and e.direction != "Incoming"),
		("Samples dispatched", lambda e: e.channel == "Sample Dispatched"),
		("Quotations / PI sent", lambda e: _is_quote(e.channel)),
		("Visits / meetings", lambda e: _is_visit(e.channel)),
	]
	for label, _f in measures:
		b.row(label)
	b.row("New inquiries received")
	b.row("Positive outcomes")
	b.row("No response")
	for e in events:
		for label, test in measures:
			if test(e):
				b.add(label, e.market)
		if e.outcome == "Positive - Moving Ahead":
			b.add("Positive outcomes", e.market)
		if e.outcome == "No Response" or e.channel in CALL_NOT_ANSWERED:
			b.add("No response", e.market)
	for o in new_inquiries:
		b.add("New inquiries received", o.market)
	for label, dom, exp, fmt in extra or []:
		b.set(label, dom, exp, fmt=fmt)
	return b


def request_block(title, data, reqs, fd, td, today):
	b = Block(title)
	received = [i for i in reqs if i.request_date and fd <= i.request_date <= td]
	answered = [i for i in reqs if i.response_date and fd <= i.response_date <= td]
	pending = [i for i in reqs if i.pending]
	for i in received:
		b.add("Requests received", i.market)
	b.row("Requests received")
	for i in answered:
		b.add("Responses sent", i.market)
	b.row("Responses sent")
	_avg = lambda lst, m: round(sum(x.days for x in lst if x.market == m) / max(len([x for x in lst if x.market == m]), 1), 1) if [x for x in lst if x.market == m] else None
	tot = round(sum(x.days for x in answered) / len(answered), 1) if answered else None
	b.set("Average response time (calendar days)", _avg(answered, DOMESTIC), _avg(answered, EXPORT), tot, fmt="Float")
	if fd != td:
		_mx = lambda lst: max((x.days for x in lst), default=None)
		_mn = lambda lst: min((x.days for x in lst), default=None)
		b.set("Fastest response (days)", _mn([x for x in answered if x.market == DOMESTIC]), _mn([x for x in answered if x.market == EXPORT]), _mn(answered))
		b.set("Slowest response (days)", _mx([x for x in answered if x.market == DOMESTIC]), _mx([x for x in answered if x.market == EXPORT]), _mx(answered))
		on = [x for x in answered if x.verdict == "On Time"]
		late = [x for x in answered if x.verdict == "Delayed"]
		for x in on:
			b.add("Responded on time", x.market)
		b.row("Responded on time")
		for x in late:
			b.add("Responded late", x.market, highlight="bad")
		b.row("Responded late")
		_rate = lambda m: round(100.0 * len([x for x in on if x.market == m]) / len([x for x in answered if x.market == m]), 1) if [x for x in answered if x.market == m] else None
		b.set("On-time response rate (%)", _rate(DOMESTIC), _rate(EXPORT), round(100.0 * len(on) / len(answered), 1) if answered else None, fmt="Percent")
	for i in pending:
		b.add("Requests still pending (all dates)", i.market)
	b.row("Requests still pending (all dates)")
	for i in pending:
		if i.verdict == "Overdue":
			b.add("Pending beyond target", i.market)
	b.row("Pending beyond target", highlight="bad")
	return b


def _interaction_list(data, events):
	return table(
		"Interactions Logged",
		[("date", "Date", "Date"), ("party_name", "Customer"), ("market", "Market"), ("opportunity", "Inquiry ID", "Link:Opportunity"),
		 ("channel", "Communication Type"), ("direction", "Direction"), ("summary", "Discussion / Message Summary"),
		 ("outcome", "Outcome"), ("next_action", "Next Action"), ("next_follow_up", "Next Follow-up", "Date")],
		[comm_row(data, e) for e in events],
	)


def _open_requests_table(data, reqs, title="Open Customer Requests Awaiting Our Reply"):
	rows = [request_row(data, i) for i in sorted([i for i in reqs if i.pending], key=lambda x: x.request_date or data.today)]
	return table(
		title,
		[("party_name", "Customer"), ("market", "Market"), ("request_date", "Request Date", "Date"), ("issue_type", "Request Type"),
		 ("days", "Days Pending", "Int"), ("target", "Target Days", "Int"), ("subject", "What the Customer Asked For"),
		 ("custom_committed_date", "Committed Date", "Date"), ("verdict", "Status"), ("name", "Request", "Link:Issue")],
		rows,
	)


def _filtered(rows, market):
	return [r for r in rows if _market_ok(r.market, market)]


def report_daily(data, f):
	day = getdate(f.date or data.today)
	events = _filtered(data.interactions(day, day), f.market)
	new_inq = [o for o in data.opps.values() if getdate(o.transaction_date) == day and _market_ok(o.market, f.market)]
	reqs = _filtered(data.requests(), f.market)
	follow = [followup_row(data, r, day) for r in data.followups(day) if _market_ok(r.market, f.market)]
	return {
		"title": f"Daily Follow-up Report - {frappe.format(day, 'Date')}",
		"sections": [
			[activity_block("Activity Summary", events, new_inq).as_dict(),
			 request_block("Customer Requests & Our Response", data, reqs, day, day, data.today).as_dict()],
			[_interaction_list(data, events) | {"title": "Interactions Logged on This Date"}],
			[table("Follow-up Call List Due on This Date (incl. overdue)",
				[("due", "Due", "Date"), ("overdue_days", "Days Overdue", "Int"), ("opportunity", "Inquiry ID", "Link:Opportunity"),
				 ("party_name", "Customer"), ("market", "Market"), ("stage", "Current Stage"), ("next_action", "Next Action Planned"),
				 ("owner", "Sales Owner")], follow) | {"actions": ["log", "done"]}],
			[_open_requests_table(data, reqs) | {"actions": ["respond"]}],
		],
	}


def _party_activity_table(data, title, period_events, fd, td, market, missed_only=False, with_status=False):
	parties = data.parties()
	by_party = defaultdict(list)
	for e in period_events:
		by_party[e.party].append(e)
	open_opp = {}
	for o in sorted(data.opps.values(), key=lambda x: str(x.transaction_date)):
		open_opp[o.party] = o
	follow = {}
	for r in data.followups():
		follow.setdefault(r.party, r.due)
	rows = []
	for p in set(parties) | set(by_party):
		mk = data.r.party_market(p)
		if not _market_ok(mk, market):
			continue
		ev = by_party.get(p, [])
		if missed_only and ev:
			continue
		o = open_opp.get(p)
		prof_temp = None
		if with_status:
			src = data.r.leads.get(p[1]) if p[0] == "Lead" else data.r.customers.get(p[1])
			prof_temp = (src or {}).get("custom_lead_temperature") or ("Converted" if p[0] == "Customer" else None)
		rows.append({
			"party_type": p[0], "party": p[1], "party_name": data.party_label(p), "market": mk, "country": data.party_country(p) or ("India" if mk == DOMESTIC else ""),
			"interactions": len(ev), "calls": len([e for e in ev if _is_call(e.channel)]),
			"messages": len([e for e in ev if _is_msg(e.channel) or _is_email(e.channel)]),
			"last_contact": max((e.date for e in ev), default=None), "stage": o.stage if o else "",
			"next_follow_up": follow.get(p), "status": prof_temp, "missed": 0 if ev else 1,
		})
	rows.sort(key=lambda r: (-r["interactions"], (r["party_name"] or "").lower()))
	cols = [("party_name", "Customer"), ("market", "Market"), ("country", "Country"), ("interactions", "Interactions", "Int"),
		("calls", "Calls", "Int"), ("messages", "Messages / Emails", "Int"), ("last_contact", "Last Contact", "Date"),
		("stage", "Current Stage"), ("next_follow_up", "Next Follow-up", "Date")]
	if with_status:
		cols.append(("status", "Customer Status"))
	return table(title, cols, rows, note="Red rows: no contact in the period.") | {"actions": ["log"]}


def _type_block(title, events):
	b = Block(title, "Communication Type")
	for ch in _options("Event", "custom_channel") + ["Email"]:
		b.row(ch)
	for e in events:
		b.add(e.channel, e.market)
	return b


def _outcome_block(title, events):
	b = Block(title, "Outcome")
	for oc in _options("Event", "custom_outcome"):
		b.row(oc)
	for e in events:
		if e.outcome:
			b.add(e.outcome, e.market)
	return b


def _quotations_in(data, fd, td, market):
	rows = []
	for opp_name, quotes in data.quotations.items():
		o = data.opps.get(opp_name)
		for q in quotes:
			if q.docstatus == 1 and fd <= getdate(q.transaction_date) <= td:
				mk = o.market if o else DOMESTIC
				if _market_ok(mk, market):
					rows.append((mk, flt(q.base_net_total)))
	return rows


def _orders_in(fd, td, data, market):
	rows = frappe.db.sql(
		"""select distinct so.name, so.transaction_date, so.customer, so.base_net_total
		from `tabSales Order` so join `tabSales Order Item` soi on soi.parent = so.name
		where so.docstatus = 1 and soi.prevdoc_docname is not null and so.transaction_date between %s and %s""",
		(fd, td), as_dict=True)
	out = []
	for r in rows:
		p = ("Customer", r.customer)
		if not data.r.is_allowed(p):
			continue
		mk = data.r.party_market(p)
		if _market_ok(mk, market):
			out.append((mk, flt(r.base_net_total)))
	return out


def _split(pairs):
	d, e = 0, 0
	for mk, v in pairs:
		if mk == DOMESTIC:
			d += v
		else:
			e += v
	return d, e


def report_weekly(data, f):
	day = getdate(f.date or data.today)
	fd = add_days(day, -day.weekday())
	td = add_days(fd, 6)
	events = _filtered(data.interactions(fd, td), f.market)
	new_inq = [o for o in data.opps.values() if fd <= getdate(o.transaction_date) <= td and _market_ok(o.market, f.market)]
	orders = _orders_in(fd, td, data, f.market)
	quoted = _quotations_in(data, fd, td, f.market)
	overdue = [r for r in data.followups(td) if r.due < td and _market_ok(r.market, f.market)]
	calls = [e for e in events if _is_call(e.channel)]
	conn = [e for e in calls if e.channel == CALL_CONNECTED]
	rate = lambda m: round(100.0 * len([e for e in conn if e.market == m]) / len([e for e in calls if e.market == m]), 1) if [e for e in calls if e.market == m] else None
	extra = [
		("Call connect rate (%)", rate(DOMESTIC), rate(EXPORT), "Percent"),
		("Orders confirmed in week", *[len([x for x in orders if x[0] == m]) for m in (DOMESTIC, EXPORT)], None),
		("Value quoted in week (INR)", *_split(quoted), "Currency"),
		("Follow-ups overdue at week end", *[len([r for r in overdue if r.market == m]) for m in (DOMESTIC, EXPORT)], None),
	]
	act = activity_block("Week at a Glance", events, new_inq, extra)
	for r in act.rows:
		if r["measure"] == "Call connect rate (%)":
			r["total"] = round(100.0 * len(conn) / len(calls), 1) if calls else None
	reqs = _filtered(data.requests(), f.market)
	missed = len([1 for p in data.parties() if _market_ok(data.r.party_market(p), f.market)]) - len({e.party for e in events})
	return {
		"title": f"Weekly Follow-up Report - {frappe.format(fd, 'Date')} to {frappe.format(td, 'Date')}",
		"period": {"from": fd, "to": td},
		"sections": [
			[act.as_dict(), _outcome_block("Outcome of the Week's Interactions", events).as_dict(total_row=True)],
			[request_block("Customer Requests & Our Response Time", data, reqs, fd, td, data.today).as_dict(),
			 _type_block("Activity by Communication Type", events).as_dict(total_row=True)],
			[_party_activity_table(data, f"Customer-wise Activity This Week ({max(missed, 0)} not contacted)", events, fd, td, f.market)],
		],
	}


def _lost_block(data, market):
	b = Block("Lost Reason Analysis (live position)", "Lost Reason")
	for s in LOST_STAGES:
		if s != "Out of Product Scope":
			b.row(s)
	for o in data.opps.values():
		if o.group == "Lost" and o.stage != "Out of Product Scope" and _market_ok(o.market, market):
			b.add(o.stage, o.market)
	return b


def _funnel_block(data, market):
	b = Block("Inquiry Funnel (live position)", "Funnel Stage")
	b.row("Open inquiries")
	for label, _s in FUNNEL:
		b.row(label)
	for o in data.opps.values():
		if not _market_ok(o.market, market):
			continue
		if o.group == "Open":
			b.add("Open inquiries", o.market)
		for label, stages in FUNNEL:
			if o.stage in stages:
				b.add(label, o.market)
	return b


def _category_block(data, market, opps=None):
	b = Block("Inquiries by Product Category (live position)", "Product Category")
	for c in CATEGORIES + [NOT_MAPPED]:
		b.row(c)
	for o in opps if opps is not None else data.opps.values():
		if _market_ok(o.market, market):
			b.add(o.category, o.market)
	return b


def _request_type_table(reqs, fd, td):
	stats = defaultdict(lambda: {"received": 0, "responded": 0, "days": [], "on_time": 0})
	for i in reqs:
		s = stats[i.issue_type or "Other"]
		if i.request_date and fd <= i.request_date <= td:
			s["received"] += 1
		if i.response_date and fd <= i.response_date <= td:
			s["responded"] += 1
			s["days"].append(i.days)
			if i.verdict == "On Time":
				s["on_time"] += 1
	rows = []
	for t in frappe.get_all("Issue Type", pluck="name", order_by="creation"):
		s = stats.get(t, {"received": 0, "responded": 0, "days": [], "on_time": 0})
		rows.append({"issue_type": t, "received": s["received"], "responded": s["responded"],
			"avg_days": round(sum(s["days"]) / len(s["days"]), 1) if s["days"] else None,
			"on_time": s["on_time"], "on_time_pct": round(100.0 * s["on_time"] / s["responded"], 1) if s["responded"] else None})
	return table("Response Performance by Request Type", [("issue_type", "Request Type"), ("received", "Received", "Int"),
		("responded", "Responded", "Int"), ("avg_days", "Avg Days", "Float"), ("on_time", "On Time", "Int"), ("on_time_pct", "On Time %", "Percent")], rows)


def _trend_table(data, month_end, market):
	start = get_first_day(add_months(month_end, -11))
	events = _filtered(data.interactions(start, month_end), market)
	rows = []
	for k in range(12):
		ms = get_first_day(add_months(start, k))
		me = get_last_day(ms)
		ev = [e for e in events if ms <= e.date <= me]
		inq = [o for o in data.opps.values() if ms <= getdate(o.transaction_date) <= me and _market_ok(o.market, market)]
		won = [o for o in inq if o.group == "Won"]
		rows.append({"month": ms.strftime("%b %Y"), "interactions": len(ev), "connected": len([e for e in ev if e.channel == CALL_CONNECTED]),
			"quotes": len([e for e in ev if _is_quote(e.channel)]), "inq_dom": len([o for o in inq if o.market == DOMESTIC]),
			"inq_exp": len([o for o in inq if o.market == EXPORT]), "won": len(won)})
	return table("Rolling 12-Month Trend", [("month", "Month"), ("interactions", "Interactions", "Int"), ("connected", "Calls Connected", "Int"),
		("quotes", "Quotes / PI Sent", "Int"), ("inq_dom", "New Inq - Domestic", "Int"), ("inq_exp", "New Inq - Export", "Int"), ("won", "Won", "Int")], rows)


def report_monthly(data, f):
	day = getdate(f.date or data.today)
	fd, td = get_first_day(day), get_last_day(day)
	events = _filtered(data.interactions(fd, td), f.market)
	month_inq = [o for o in data.opps.values() if fd <= getdate(o.transaction_date) <= td and _market_ok(o.market, f.market)]
	won = [o for o in month_inq if o.group == "Won"]
	lost = [o for o in data.opps.values() if o.group == "Lost" and o.lost_on and fd <= getdate(o.lost_on) <= td and _market_ok(o.market, f.market)]
	conv = lambda m: round(100.0 * len([o for o in won if o.market == m]) / len([o for o in month_inq if o.market == m]), 1) if [o for o in month_inq if o.market == m] else None
	extra = [
		("Inquiries won", *[len([o for o in won if o.market == m]) for m in (DOMESTIC, EXPORT)], None),
		("Inquiries lost", *[len([o for o in lost if o.market == m]) for m in (DOMESTIC, EXPORT)], None),
		("Conversion rate on the month's inquiries (%)", conv(DOMESTIC), conv(EXPORT), "Percent"),
		("Value quoted in month (INR)", *_split(_quotations_in(data, fd, td, f.market)), "Currency"),
	]
	act = activity_block("Month at a Glance", events, month_inq, extra)
	# total conversion
	for r in act.rows:
		if r["measure"].startswith("Conversion rate"):
			r["total"] = round(100.0 * len(won) / len(month_inq), 1) if month_inq else None
	reqs = _filtered(data.requests(), f.market)
	return {
		"title": f"Monthly MIS - {fd.strftime('%B %Y')}",
		"sections": [
			[act.as_dict(), _funnel_block(data, f.market).as_dict()],
			[request_block("Customer Requests & Our Response Time", data, reqs, fd, td, data.today).as_dict(), _lost_block(data, f.market).as_dict(total_row=True)],
			[_category_block(data, f.market).as_dict(total_row=True), _request_type_table(reqs, fd, td)],
			[_trend_table(data, td, f.market)],
			[_party_activity_table(data, "Customer-wise Summary for the Month", events, fd, td, f.market, with_status=True)],
		],
	}


def report_dashboard(data, f):
	market = f.market
	opps = [o for o in data.opps.values() if _market_ok(o.market, market)]
	pipe = Block("Pipeline by Inquiry Stage", "Inquiry Stage")
	for s in ALL_STAGES:
		pipe.row(s)
	for o in opps:
		pipe.add(o.stage, o.market)
	events = _filtered(data.interactions(), market)
	reqs = _filtered(data.requests(), market)
	key = Block("Key Numbers")
	parties = [p for p in data.parties() if _market_ok(data.r.party_market(p), market)]
	cnt = lambda lst: (len([x for x in lst if x == DOMESTIC]), len([x for x in lst if x == EXPORT]))
	key.set("Customers in master", *cnt([data.r.party_market(p) for p in parties]))
	key.set("Inquiries logged", *cnt([o.market for o in opps]))
	key.set("Open inquiries", *cnt([o.market for o in opps if o.group == "Open"]))
	key.set("Won / converted", *cnt([o.market for o in opps if o.group == "Won"]))
	key.set("Lost", *cnt([o.market for o in opps if o.group == "Lost"]))
	key.set("Dormant", *cnt([o.market for o in opps if o.group == "Dormant"]))
	key.set("Quotations submitted", *cnt([o.market for o in opps if any(q.docstatus == 1 for q in data.quotations.get(o.name, []))]))
	key.set("Interactions logged", *cnt([e.market for e in events]))
	key.set("Calls not answered", *cnt([e.market for e in events if e.channel in CALL_NOT_ANSWERED]))
	key.set("Follow-ups due or overdue today", *cnt([r.market for r in data.followups(data.today)]), highlight="bad")
	key.set("Requests pending", *cnt([i.market for i in reqs if i.pending]))
	key.set("Value quoted (INR)", *_split([(o.market, o.inr) for o in opps]), fmt="Currency")
	conv = lambda m: round(100.0 * len([o for o in opps if o.market == m and o.group == "Won"]) / len([o for o in opps if o.market == m]), 1) if [o for o in opps if o.market == m] else None
	key.set("Conversion rate (Won / Inquiries) %", conv(DOMESTIC), conv(EXPORT),
		round(100.0 * len([o for o in opps if o.group == "Won"]) / len(opps), 1) if opps else None, fmt="Percent")
	return {
		"title": "CRM Dashboard - Live Position",
		"sections": [
			[pipe.as_dict(total_row=True), _type_block("Activity by Communication Type", events).as_dict(total_row=True)],
			[_category_block(data, market, opps).as_dict(total_row=True), key.as_dict()],
		],
	}


def report_product_summary(data, f):
	stats = {}
	for o in data.opps.values():
		if not _market_ok(o.market, f.market):
			continue
		for idx, it in enumerate(o.lines or [frappe._dict(item_code=None, qty=0)]):
			code = it.item_code or ""
			s = stats.setdefault(code, Counter())
			s[o.market] += 1
			s[o.group] += 1
			if any(q.docstatus == 1 for q in data.quotations.get(o.name, [])):
				s["quoted"] += 1
			s["qty"] += flt(it.qty)
			s["value"] += flt(it.get("amount")) * flt(o.conversion_rate or 1) if it.get("amount") else (o.inr if idx == 0 else 0)
	rows = []
	products = sheet_products(data, f)["rows"]
	seen = set()
	for p in products + [{"name": c, "item_name": data.items.get(c, {}).get("item_name") if c else NOT_MAPPED, "category": data.category(c)} for c in stats if c not in {x["name"] for x in products}]:
		if p["name"] in seen:
			continue
		seen.add(p["name"])
		s = stats.get(p["name"] or "", Counter())
		rows.append({"item_code": p["name"], "item_name": p.get("item_name"), "category": p.get("category"),
			"in_scope": "No" if p.get("category") == "Out of Scope" else "Yes", "dom": s[DOMESTIC], "exp": s[EXPORT],
			"total": s[DOMESTIC] + s[EXPORT], "open": s["Open"] + s["Dormant"], "won": s["Won"], "lost": s["Lost"],
			"quoted": s["quoted"], "qty": s["qty"], "value": s["value"]})
	rows.sort(key=lambda r: (-r["total"], r["item_code"] or ""))
	return {"title": "Product Summary - Inquiries by Product", "sections": [[table("All products", [
		("item_code", "Product Code", "Link:Item"), ("item_name", "Product Name"), ("category", "Category"), ("in_scope", "In Scope"),
		("dom", "Inquiries - Domestic", "Int"), ("exp", "Inquiries - Export", "Int"), ("total", "Inquiries - Total", "Int"),
		("open", "Open", "Int"), ("won", "Won", "Int"), ("lost", "Lost", "Int"), ("quoted", "Quotations Submitted", "Int"),
		("qty", "Qty Enquired", "Float"), ("value", "Value Quoted (INR)", "Currency")], rows)]]}


def report_customer_summary(data, f):
	events = data.interactions()
	reqs = data.requests()
	by_p = defaultdict(list)
	for e in events:
		by_p[e.party].append(e)
	req_p = defaultdict(list)
	for i in reqs:
		req_p[i.party].append(i)
	opp_p = defaultdict(list)
	for o in sorted(data.opps.values(), key=lambda x: str(x.transaction_date)):
		opp_p[o.party].append(o)
	follow = {}
	for r in data.followups():
		follow.setdefault(r.party, r.due)
	rows = []
	for p in set(data.parties()) | set(by_p):
		prof = party_profile(data, p)
		if not _market_ok(prof["market"], f.market):
			continue
		ev = by_p.get(p, [])
		rq = req_p.get(p, [])
		ops = opp_p.get(p, [])
		answered = [i for i in rq if i.response_date]
		last = max((e.date for e in ev), default=None)
		rows.append({
			"party_type": p[0], "party": p[1], "party_name": prof["party_name"], "market": prof["market"], "country": prof["country"],
			"segment": prof["segment"], "owner": prof["owner"], "temperature": prof["temperature"],
			"first_contact": min((e.date for e in ev), default=None), "last_contact": last,
			"days_idle": date_diff(data.today, last) if last else None, "cycle": prof["cycle"],
			"interactions": len(ev), "calls": len([e for e in ev if _is_call(e.channel)]),
			"messages": len([e for e in ev if _is_msg(e.channel)]), "emails": len([e for e in ev if _is_email(e.channel)]),
			"samples_quotes": len([e for e in ev if e.channel == "Sample Dispatched" or _is_quote(e.channel)]),
			"inquiries": len(ops), "open_inquiries": len([o for o in ops if o.group == "Open"]),
			"requests": len(rq), "pending": len([i for i in rq if i.pending]),
			"avg_response": round(sum(i.days for i in answered) / len(answered), 1) if answered else None,
			"stage": ops[-1].stage if ops else "", "next_follow_up": follow.get(p),
			"needs_attention": 1 if (last is None or (prof["cycle"] and date_diff(data.today, last) > cint(prof["cycle"]))) else 0,
		})
	if f.needs_attention:
		rows = [r for r in rows if r["needs_attention"]]
	rows.sort(key=lambda r: (-(r["days_idle"] or 9999) if r["needs_attention"] else 0, (r["party_name"] or "").lower()))
	return {"title": "Customer Summary - All Communication to Date", "sections": [[table("Every customer", [
		("party_name", "Customer"), ("market", "Market"), ("country", "Country"), ("segment", "Segment"), ("owner", "Sales Owner"),
		("temperature", "Customer Status"), ("first_contact", "First Contact", "Date"), ("last_contact", "Last Contact", "Date"),
		("days_idle", "Days Since Last Contact", "Int"), ("interactions", "Total Interactions", "Int"), ("calls", "Calls", "Int"),
		("messages", "WhatsApp / SMS", "Int"), ("emails", "Emails", "Int"), ("samples_quotes", "Samples / Quotes Sent", "Int"),
		("inquiries", "Inquiries", "Int"), ("open_inquiries", "Open Inquiries", "Int"), ("requests", "Requests Received", "Int"),
		("pending", "Requests Pending", "Int"), ("avg_response", "Avg Response (Days)", "Float"), ("stage", "Current Stage"),
		("next_follow_up", "Next Follow-up", "Date")], rows, note="Red rows: no contact within the customer's follow-up cycle.") | {"actions": ["log", "open360"]}]]}


def report_customer_360(data, f):
	if not f.party:
		return {"title": "Customer 360 - Full History", "sections": [], "empty": 1}
	party_type = f.party_type or ("Lead" if frappe.db.exists("Lead", f.party) else "Customer")
	p = data.r.normalize(party_type, f.party)
	if not data.r.is_allowed(p):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	prof = party_profile(data, p)
	ev = [e for e in data.interactions(include_planned=True) if e.party == p]
	done = [e for e in ev if e.completed]
	rq = [i for i in data.requests() if i.party == p]
	ops = [o for o in data.opps.values() if o.party == p]
	answered = [i for i in rq if i.response_date]
	last = max((e.date for e in done), default=None)
	activity = [
		("First contact", min((e.date for e in done), default=None), "Date"), ("Last contact", last, "Date"),
		("Days since last contact", date_diff(data.today, last) if last else None, "Int"), ("Total interactions", len(done), "Int"),
		("Calls attempted", len([e for e in done if _is_call(e.channel)]), "Int"), ("WhatsApp / SMS", len([e for e in done if _is_msg(e.channel)]), "Int"),
		("Emails", len([e for e in done if _is_email(e.channel)]), "Int"), ("Inquiries logged", len(ops), "Int"),
		("Open inquiries", len([o for o in ops if o.group == "Open"]), "Int"), ("Requests received", len(rq), "Int"),
		("Requests pending", len([i for i in rq if i.pending]), "Int"),
		("Avg response (days)", round(sum(i.days for i in answered) / len(answered), 1) if answered else None, "Float"),
	]
	profile = [("Customer Name", prof["party_name"]), ("Type", f"{p[0]} {p[1]}"), ("Market", prof["market"]), ("Country", prof["country"]),
		("City / State", prof["city"]), ("Segment", prof["segment"]), ("Contact Person", prof["contact_person"]), ("Designation", prof["designation"]),
		("Phone / Mobile", prof["phone"]), ("Email", prof["email"]), ("Currency", prof["currency"]),
		("Incoterm / Payment", " / ".join(x for x in (prof["incoterm"], prof["payment_terms"]) if x)), ("Lead Source", prof["source"]),
		("Sales Owner", prof["owner"]), ("Customer Status", prof["temperature"]), ("Priority", prof["priority"]),
		("Follow-up Cycle (Days)", prof["cycle"]), ("Remarks", prof["remarks"])]
	last_party, last_opp = _last_contact(data)
	return {
		"title": f"Customer 360 - {prof['party_name']}",
		"party": prof,
		"sections": [
			[{"type": "kv", "title": "Customer Profile", "rows": [{"label": a, "value": b} for a, b in profile]},
			 {"type": "kv", "title": "Activity to Date", "rows": [{"label": a, "value": b, "fieldtype": c} for a, b, c in activity]}],
			[table("Inquiries", [("name", "Inquiry ID", "Link:Opportunity"), ("transaction_date", "Date", "Date"), ("item_code", "Product"),
				("custom_size_specification", "Size / Spec"), ("qty", "Qty", "Float"), ("stage", "Stage"), ("inr", "Value (INR)", "Currency"),
				("custom_next_follow_up_date", "Next Follow-up", "Date"), ("custom_next_action", "Next Action"), ("quotation", "Quotation", "Link:Quotation")],
				[inquiry_row(data, o, last_party, last_opp) for o in sorted(ops, key=lambda x: str(x.transaction_date), reverse=True)])],
			[table("Complete Communication History", [("date", "Date", "Date"), ("channel", "Communication Type"), ("direction", "Direction"),
				("opportunity", "Inquiry ID", "Link:Opportunity"), ("contact_person", "Contact Person"), ("summary", "Discussion / Message Summary"),
				("outcome", "Outcome"), ("next_action", "Next Action"), ("next_follow_up", "Next Follow-up", "Date"), ("status", "Status")],
				[comm_row(data, e) for e in ev])],
			[table("Request & Response History - What They Asked For", [("request_date", "Request Date", "Date"), ("issue_type", "Request Type"),
				("days", "Days Taken", "Int"), ("verdict", "On Time?"), ("response_date", "Response Date", "Date"), ("subject", "What the Customer Asked For"),
				("custom_committed_date", "Committed Date", "Date"), ("custom_reply_summary", "What We Sent / Replied"), ("name", "Request", "Link:Issue")],
				[request_row(data, i) for i in rq]) | {"actions": ["respond"]}],
		],
	}


# ---------------------------------------------------------------------------
# Actions (write through standard documents)
# ---------------------------------------------------------------------------

EDITABLE = {
	"Opportunity": {"custom_priority", "opportunity_owner", "currency", "conversion_rate", "opportunity_amount", "incoterm",
		"named_place", "payment_terms_template", "custom_next_follow_up_date", "custom_next_action", "custom_status_remarks",
		"expected_closing", "transaction_date", "probability"},
	"Opportunity Item": {"item_code", "custom_size_specification", "qty", "uom", "rate"},
	"Lead": {"custom_lead_temperature", "custom_priority", "custom_follow_up_cycle_days", "lead_owner", "market_segment", "utm_source",
		"territory", "country", "city", "state", "mobile_no", "email_id", "job_title", "custom_product_remarks", "custom_default_currency",
		"custom_default_incoterm", "custom_default_payment_terms", "company_name", "first_name", "last_name"},
	"Customer": {"custom_lead_temperature", "custom_priority", "custom_follow_up_cycle_days", "account_manager", "market_segment",
		"territory", "default_currency", "payment_terms", "custom_default_incoterm", "custom_product_remarks"},
	"Event": {"custom_channel", "custom_direction", "custom_outcome", "custom_contact_person", "description", "custom_next_action",
		"custom_next_follow_up_date", "starts_on", "status"},
	"Issue": {"subject", "issue_type", "custom_received_via", "custom_committed_date", "custom_responded_via", "custom_reply_summary",
		"custom_responded_by", "priority", "description", "opening_date", "custom_opportunity"},
	"Item": {"item_name", "item_group", "custom_standard_sizes", "custom_specification", "custom_typical_application",
		"custom_export_pack_details", "custom_in_scope", "customs_tariff_number", "description"},
	"ToDo": {"date", "description", "status", "allocated_to"},
}

PROFILE_TO_FIELD = {
	"Lead": {"temperature": "custom_lead_temperature", "priority": "custom_priority", "cycle": "custom_follow_up_cycle_days",
		"owner": "lead_owner", "segment": "market_segment", "source": "utm_source", "country": "country", "phone": "mobile_no",
		"email": "email_id", "designation": "job_title", "remarks": "custom_product_remarks", "currency": "custom_default_currency",
		"incoterm": "custom_default_incoterm", "payment_terms": "custom_default_payment_terms", "party_name": "company_name",
		"territory": "territory"},
	"Customer": {"temperature": "custom_lead_temperature", "priority": "custom_priority", "cycle": "custom_follow_up_cycle_days",
		"owner": "account_manager", "segment": "market_segment", "currency": "default_currency", "payment_terms": "payment_terms",
		"incoterm": "custom_default_incoterm", "remarks": "custom_product_remarks", "territory": "territory"},
}


@frappe.whitelist()
def update_cell(doctype, name, fieldname, value=None):
	"""Inline edit from the tracker grid. Saves the standard document."""
	check_access()
	if doctype in PROFILE_TO_FIELD and fieldname in PROFILE_TO_FIELD[doctype]:
		fieldname = PROFILE_TO_FIELD[doctype][fieldname]
	if fieldname == "stage" and doctype == "Opportunity":
		return set_stage(name, value)
	if doctype == "Opportunity" and fieldname in EDITABLE["Opportunity Item"]:
		return _update_first_item(name, fieldname, value)
	if doctype == "Issue" and fieldname == "response_date":
		return mark_responded(name, response_date=value)
	if fieldname not in EDITABLE.get(doctype, set()) or not frappe.get_meta(doctype).has_field(fieldname):
		frappe.throw(_("{0} cannot be edited here").format(fieldname))
	if doctype == "Item" and fieldname == "customs_tariff_number" and value and not frappe.db.exists("Customs Tariff Number", value):
		frappe.get_doc({"doctype": "Customs Tariff Number", "tariff_number": value, "description": value}).insert()
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("write")
	if fieldname in ("territory",) and doctype in ("Lead", "Customer") and value and not frappe.db.exists("Territory", value):
		frappe.throw(_("Territory {0} not found").format(value))
	doc.set(fieldname, value if value != "" else None)
	doc.save()
	return {"ok": 1, "value": doc.get(fieldname)}


def _update_first_item(opportunity, fieldname, value):
	doc = frappe.get_doc("Opportunity", opportunity)
	doc.check_permission("write")
	if not doc.items:
		if fieldname != "item_code":
			frappe.throw(_("Select the Product first"))
		doc.append("items", {"item_code": value, "qty": 1})
		row = doc.items[0]
	else:
		row = doc.items[0]
		row.set(fieldname, value)
	if fieldname == "item_code":
		item = frappe.db.get_value("Item", value, ["item_name", "stock_uom", "description", "item_group"], as_dict=True)
		if not item:
			frappe.throw(_("Item {0} not found").format(value))
		row.item_name, row.description, row.item_group = item.item_name, item.description or item.item_name, item.item_group
		row.uom = row.uom or item.stock_uom
	row.amount = flt(row.qty) * flt(row.rate)
	doc.save()
	return {"ok": 1}


@frappe.whitelist()
def set_stage(opportunity, stage, remarks=None):
	"""Move an inquiry to any tracker stage and update the standard documents.

	* open / dormant stage -> Opportunity Sales Stage (re-opens a Lost one)
	* Lost - ... / Out of Product Scope -> Opportunity declared Lost with the reason
	* Order Confirmed / Converted -> Opportunity Converted; returns the Quotation
	  so the user can create the Sales Order from it
	"""
	check_access()
	if stage not in ALL_STAGES:
		frappe.throw(_("Unknown stage {0}").format(stage))
	doc = frappe.get_doc("Opportunity", opportunity)
	doc.check_permission("write")
	result = {"ok": 1}
	if remarks and doc.meta.has_field("custom_status_remarks"):
		doc.custom_status_remarks = remarks
	if stage in LOST_STAGES:
		reason = LOST_STAGES[stage]
		if not frappe.db.exists("Opportunity Lost Reason", reason):
			frappe.get_doc({"doctype": "Opportunity Lost Reason", "lost_reason": reason}).insert(ignore_permissions=True)
		doc.set("lost_reasons", [])
		doc.append("lost_reasons", {"lost_reason": reason})
		doc.status = "Lost"
		doc.order_lost_reason = remarks or doc.order_lost_reason or stage
		doc.lost_on = doc.lost_on or nowdate()
		doc.flags.ignore_mandatory = True
		doc.save()
	elif stage in WON_STAGES:
		quote = frappe.db.get_value("Quotation", {"opportunity": opportunity, "docstatus": 1}, "name", order_by="transaction_date desc")
		has_so = quote and frappe.db.exists("Sales Order Item", {"prevdoc_docname": quote, "docstatus": 1})
		if quote and not has_so:
			result["make_sales_order"] = quote
		doc.status = "Converted"
		doc.save()
		if doc.status != "Converted":  # set_status recalculated it
			doc.db_set("status", "Converted")
	else:
		if doc.status in ("Lost", "Closed", "Converted"):
			doc.status = "Open"
			doc.set("lost_reasons", [])
			doc.lost_on = None
		doc.sales_stage = stage if frappe.db.exists("Sales Stage", stage) else doc.sales_stage
		doc.save()
	return result


def _participants(party_type, party, opportunity=None):
	rows = [{"reference_doctype": party_type, "reference_docname": party}]
	if opportunity:
		rows.append({"reference_doctype": "Opportunity", "reference_docname": opportunity})
	return rows


def _resolve_party(values):
	"""Party from party_type/party, or the opportunity's party."""
	if values.get("opportunity") and not values.get("party"):
		o = frappe.db.get_value("Opportunity", values["opportunity"], ["opportunity_from", "party_name"], as_dict=True)
		return o.opportunity_from, o.party_name
	return values.get("party_type") or ("Lead" if frappe.db.exists("Lead", values.get("party")) else "Customer"), values.get("party")


@frappe.whitelist()
def log_interaction(values):
	"""Communication Log row -> Event (Completed). The Event hook creates the
	follow-up ToDo and updates the inquiry's last contact / next follow-up."""
	check_access()
	v = _parse(values)
	party_type, party = _resolve_party(v)
	if not party:
		frappe.throw(_("Select the customer"))
	when = get_datetime(v.date or now_datetime())
	if when.time() == get_datetime(getdate(when)).time():
		when = get_datetime(f"{getdate(when)} {now_datetime().strftime('%H:%M:%S')}")
	summary = (v.summary or "").strip()
	ev = frappe.get_doc({
		"doctype": "Event",
		"subject": (f"{v.channel or 'Interaction'} - {summary}")[:140] if summary else (v.channel or "Interaction"),
		"event_category": "Call" if (v.channel or "").startswith("Call") else ("Meeting" if v.channel in ("Personal Visit / Meeting", "Virtual Meeting") else "Other"),
		"event_type": "Public",
		"starts_on": when,
		"status": "Completed",
		"description": summary,
		"custom_channel": v.channel,
		"custom_direction": v.direction,
		"custom_outcome": v.outcome,
		"custom_contact_person": v.contact_person,
		"custom_next_action": v.next_action,
		"custom_next_follow_up_date": v.next_follow_up or None,
		"event_participants": _participants(party_type, party, v.opportunity),
	})
	ev.insert()
	if v.opportunity and v.stage:
		set_stage(v.opportunity, v.stage)
	if v.todo:
		close_followup(v.todo)
	return {"name": ev.name}


@frappe.whitelist()
def close_followup(todo=None, opportunity=None):
	check_access()
	if todo:
		t = frappe.get_doc("ToDo", todo)
		t.status = "Closed"
		t.save()
	if opportunity:
		doc = frappe.get_doc("Opportunity", opportunity)
		doc.check_permission("write")
		if doc.meta.has_field("custom_next_follow_up_date"):
			doc.custom_next_follow_up_date = None
			doc.save()
		for t in frappe.get_all("ToDo", {"reference_type": "Opportunity", "reference_name": opportunity, "status": "Open",
				"date": ("<=", nowdate())}, pluck="name"):
			frappe.db.set_value("ToDo", t, "status", "Closed")
	return {"ok": 1}


@frappe.whitelist()
def new_party(values):
	"""Customer Master row -> Lead."""
	check_access()
	v = _parse(values)
	if not (v.company_name or v.first_name):
		frappe.throw(_("Enter the Customer Name"))
	market = v.market or ("Export" if v.country and v.country != "India" else "Domestic")
	territory = v.territory
	if not territory:
		if market == "Domestic":
			territory = "India" if frappe.db.exists("Territory", "India") else None
		else:
			territory = v.country if v.country and frappe.db.exists("Territory", v.country) else ("Export" if frappe.db.exists("Territory", "Export") else None)
	lead = frappe.get_doc({
		"doctype": "Lead",
		"company_name": v.company_name,
		"first_name": v.first_name or v.company_name,
		"last_name": v.last_name,
		"job_title": v.designation,
		"mobile_no": v.phone,
		"email_id": v.email,
		"country": v.country or ("India" if market == "Domestic" else None),
		"city": v.city,
		"state": v.state,
		"territory": territory,
		"market_segment": v.segment,
		"utm_source": v.source,
		"lead_owner": v.owner or frappe.session.user,
		"custom_lead_temperature": v.temperature,
		"custom_priority": v.priority,
		"custom_follow_up_cycle_days": cint(v.cycle) or None,
		"custom_default_currency": v.currency or ("INR" if market == "Domestic" else None),
		"custom_default_incoterm": v.incoterm,
		"custom_default_payment_terms": v.payment_terms,
		"custom_product_remarks": v.remarks,
	})
	lead.insert()
	return {"name": lead.name, "party_type": "Lead"}


@frappe.whitelist()
def new_inquiry(values):
	"""Inquiry Tracker row -> Opportunity (+ first item)."""
	check_access()
	v = _parse(values)
	party_type, party = _resolve_party(v)
	if not party:
		frappe.throw(_("Select the customer"))
	opp = frappe.new_doc("Opportunity")
	opp.update({
		"opportunity_from": party_type,
		"party_name": party,
		"transaction_date": v.date or nowdate(),
		"sales_stage": v.stage if v.stage in OPEN_STAGES + DORMANT_STAGES else "New Inquiry",
		"custom_priority": v.priority,
		"opportunity_owner": v.owner or frappe.session.user,
		"currency": v.currency or None,
		"incoterm": v.incoterm or None,
		"payment_terms_template": v.payment_terms or None,
		"named_place": v.destination,
		"custom_next_follow_up_date": v.next_follow_up or None,
		"custom_next_action": v.next_action,
		"custom_status_remarks": v.remarks,
	})
	if v.conversion_rate:
		opp.conversion_rate = flt(v.conversion_rate)
	if v.item_code:
		rate = flt(v.rate)
		opp.append("items", {"item_code": v.item_code, "qty": flt(v.qty) or 1, "uom": v.uom or None, "rate": rate,
			"custom_size_specification": v.spec})
	if v.value:
		opp.opportunity_amount = flt(v.value)
	opp.insert()
	if v.stage and v.stage not in OPEN_STAGES + DORMANT_STAGES:
		set_stage(opp.name, v.stage)
	return {"name": opp.name}


@frappe.whitelist()
def new_request(values):
	"""Request & Response row -> Issue (SLA applies automatically)."""
	check_access()
	v = _parse(values)
	party_type, party = _resolve_party(v)
	issue = frappe.get_doc({
		"doctype": "Issue",
		"subject": v.subject or v.issue_type,
		"issue_type": v.issue_type,
		"priority": v.priority or None,
		"opening_date": v.date or nowdate(),
		"customer": party if party_type == "Customer" else None,
		"lead": party if party_type == "Lead" else None,
		"custom_opportunity": v.opportunity or None,
		"custom_received_via": v.received_via,
		"custom_committed_date": v.committed_date or None,
		"description": v.description or v.subject,
	})
	issue.insert()
	return {"name": issue.name}


@frappe.whitelist()
def mark_responded(issue, response_date=None, responded_via=None, reply_summary=None, responded_by=None, resolve=0):
	"""Fill the response on the Issue: status Replied, First Responded On."""
	check_access()
	doc = frappe.get_doc("Issue", issue)
	doc.check_permission("write")
	when = get_datetime(response_date) if response_date else now_datetime()
	if response_date and len(str(response_date)) <= 10:
		when = get_datetime(f"{response_date} {now_datetime().strftime('%H:%M:%S')}")
	if responded_via:
		doc.custom_responded_via = responded_via
	if reply_summary:
		doc.custom_reply_summary = reply_summary
	doc.custom_responded_by = responded_by or doc.get("custom_responded_by") or frappe.session.user
	doc.status = "Resolved" if cint(resolve) else "Replied"
	doc.first_responded_on = when
	doc.save()
	# keep the recorded response date (ERPNext stamps "now" when status changes)
	if getdate(doc.first_responded_on) != getdate(when):
		doc.db_set("first_responded_on", when)
	return {"ok": 1}
