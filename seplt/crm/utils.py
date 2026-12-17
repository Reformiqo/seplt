# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""Shared data access for the Sona CRM script reports (BRD 5.2 C).

The reports read only standard DocTypes (Lead, Prospect, Customer, Opportunity,
Event, Communication, ToDo, Issue, Quotation, Sales Order) plus the CRM custom
fields added by this app. Every record is classified into a market:

* Export   - territory is "Export" or any territory below it, or (when no
             territory is set) a country other than India.
* Domestic - everything else.
"""

from collections import defaultdict

import frappe
from frappe.utils import add_days, flt, get_datetime, getdate, nowdate

EXPORT_TERRITORY = "Export"
DOMESTIC = "Domestic"
EXPORT = "Export"
MARKETS = (DOMESTIC, EXPORT)

PARTY_DOCTYPES = ("Lead", "Customer", "Prospect")
ACTIVITY_REFERENCE_DOCTYPES = ("Lead", "Customer", "Prospect", "Opportunity", "Contact")
EMAIL_REFERENCE_DOCTYPES = ("Lead", "Customer", "Prospect", "Opportunity", "Quotation", "Issue")
TODO_REFERENCE_DOCTYPES = ("Lead", "Customer", "Prospect", "Opportunity", "Quotation", "Issue")

COMPLETED_EVENT_STATUSES = ("Completed", "Closed")

# Channel groups used by the Customer Activity Summary.
CHANNEL_GROUPS = ("Calls", "Messages", "Meetings & Visits", "Samples", "Email & Documents", "Other")


def channel_group(channel):
	channel = (channel or "").lower()
	if channel.startswith("call"):
		return "Calls"
	if channel.startswith("whatsapp") or channel.startswith("sms"):
		return "Messages"
	if channel.startswith("personal visit") or channel in ("virtual meeting", "meeting") or channel.startswith("exhibition"):
		return "Meetings & Visits"
	if channel.startswith("sample"):
		return "Samples"
	if (
		channel.startswith("email")
		or channel.startswith("document")
		or channel == "sent/received email"
		or channel.endswith("shared")
		or channel.endswith("sent")
	):
		return "Email & Documents"
	return "Other"


def get_select_options(doctype, fieldname):
	df = frappe.get_meta(doctype).get_field(fieldname)
	if not df or not df.options:
		return []
	return [o for o in df.options.split("\n") if o]


def has_field(doctype, fieldname):
	return bool(frappe.get_meta(doctype).has_field(fieldname))


def get_export_territories():
	bounds = frappe.db.get_value("Territory", EXPORT_TERRITORY, ["lft", "rgt"], as_dict=True)
	if not bounds:
		return set()
	return set(
		frappe.get_all(
			"Territory",
			filters={"lft": (">=", bounds.lft), "rgt": ("<=", bounds.rgt)},
			pluck="name",
		)
	)


def get_allowed_territories(user=None):
	"""Territories the user may see, or None when not restricted."""
	from frappe.permissions import get_user_permissions

	user = user or frappe.session.user
	if user == "Administrator" or "System Manager" in frappe.get_roles(user):
		return None
	permitted = get_user_permissions(user).get("Territory")
	if not permitted:
		return None
	allowed = set()
	for perm in permitted:
		allowed.add(perm.get("doc"))
		if not perm.get("hide_descendants"):
			bounds = frappe.db.get_value("Territory", perm.get("doc"), ["lft", "rgt"], as_dict=True)
			if bounds:
				allowed.update(
					frappe.get_all(
						"Territory",
						filters={"lft": (">", bounds.lft), "rgt": ("<", bounds.rgt)},
						pluck="name",
					)
				)
	return allowed


class PartyResolver:
	"""Maps any CRM record to its party (Lead / Customer / Prospect) and market.

	A Lead that has been converted is folded into its Customer, so activity
	logged before and after conversion is reported against one party.
	"""

	def __init__(self):
		self.export_territories = get_export_territories()
		lead_extra = [f for f in ("custom_lead_temperature", "custom_follow_up_cycle_days") if has_field("Lead", f)]
		cust_extra = [f for f in ("custom_lead_temperature", "custom_follow_up_cycle_days") if has_field("Customer", f)]

		self.leads = {
			d.name: d
			for d in frappe.get_all(
				"Lead",
				fields=[
					"name", "lead_name", "company_name", "territory", "country", "lead_owner",
					"status", "customer", "creation", "disabled", *lead_extra,
				],
			)
		}
		self.customers = {
			d.name: d
			for d in frappe.get_all(
				"Customer",
				fields=[
					"name", "customer_name", "territory", "lead_name", "account_manager",
					"disabled", "creation", *cust_extra,
				],
			)
		}
		self.prospects = {
			d.name: d
			for d in frappe.get_all(
				"Prospect", fields=["name", "company_name", "territory", "prospect_owner", "creation"]
			)
		}
		self.opportunities = {
			d.name: d
			for d in frappe.get_all(
				"Opportunity",
				fields=["name", "opportunity_from", "party_name", "territory", "country"],
			)
		}

		self.lead_to_customer = {}
		for lead in self.leads.values():
			if lead.customer and lead.customer in self.customers:
				self.lead_to_customer[lead.name] = lead.customer
		for cust in self.customers.values():
			if cust.lead_name and cust.lead_name in self.leads:
				self.lead_to_customer.setdefault(cust.lead_name, cust.name)

		self._contact_cache = {}
		self._doc_cache = {}
		self.allowed_territories = get_allowed_territories()

	# --- territory user permissions ---------------------------------------
	def is_allowed(self, party=None, territory=None):
		"""Apply the user's Territory User Permissions (BRD 5.1.12 Roles).

		A sales executive restricted to Domestic / Export only sees rows of
		parties in the territories they are permitted.
		"""
		if self.allowed_territories is None:
			return True
		if not territory and party:
			territory = self.party_territory(party)
		return bool(territory) and territory in self.allowed_territories

	# --- market -----------------------------------------------------------
	def market_of(self, territory=None, country=None):
		if territory and territory in self.export_territories:
			return EXPORT
		if not territory and country and country != "India":
			return EXPORT
		return DOMESTIC

	def party_market(self, party):
		if not party:
			return DOMESTIC
		doctype, name = party
		if doctype == "Customer" and name in self.customers:
			return self.market_of(self.customers[name].territory)
		if doctype == "Lead" and name in self.leads:
			lead = self.leads[name]
			return self.market_of(lead.territory, lead.country)
		if doctype == "Prospect" and name in self.prospects:
			return self.market_of(self.prospects[name].territory)
		return DOMESTIC

	# --- party resolution --------------------------------------------------
	def normalize(self, doctype, name):
		"""Return (party_doctype, party_name) for a CRM record or None."""
		if not doctype or not name:
			return None
		if doctype == "Lead":
			if name in self.lead_to_customer:
				return ("Customer", self.lead_to_customer[name])
			return ("Lead", name)
		if doctype in ("Customer", "Prospect"):
			return (doctype, name)
		if doctype == "Opportunity":
			opp = self.opportunities.get(name)
			if not opp:
				return None
			return self.normalize(opp.opportunity_from, opp.party_name)
		if doctype == "Contact":
			return self._contact_party(name)
		if doctype == "Quotation":
			row = self._get_doc_values("Quotation", name, ["quotation_to", "party_name"])
			return row and self.normalize(row.quotation_to, row.party_name)
		if doctype == "Issue":
			fields = ["customer", "lead"] + (["custom_opportunity"] if has_field("Issue", "custom_opportunity") else [])
			row = self._get_doc_values("Issue", name, fields)
			return row and self.issue_party(row)
		return None

	def issue_party(self, issue):
		if issue.get("customer"):
			return ("Customer", issue.customer)
		if issue.get("custom_opportunity"):
			party = self.normalize("Opportunity", issue.custom_opportunity)
			if party:
				return party
		if issue.get("lead"):
			return self.normalize("Lead", issue.lead)
		return None

	def _contact_party(self, contact):
		if contact not in self._contact_cache:
			links = frappe.get_all(
				"Dynamic Link",
				filters={
					"parenttype": "Contact",
					"parent": contact,
					"link_doctype": ("in", PARTY_DOCTYPES),
				},
				fields=["link_doctype", "link_name"],
				order_by="idx asc",
			)
			party = None
			for link in links:
				party = self.normalize(link.link_doctype, link.link_name)
				if party:
					break
			self._contact_cache[contact] = party
		return self._contact_cache[contact]

	def _get_doc_values(self, doctype, name, fields):
		key = (doctype, name)
		if key not in self._doc_cache:
			self._doc_cache[key] = frappe.db.get_value(doctype, name, fields, as_dict=True)
		return self._doc_cache[key]

	# --- party details -----------------------------------------------------
	def party_name(self, party):
		doctype, name = party
		if doctype == "Customer" and name in self.customers:
			return self.customers[name].customer_name
		if doctype == "Lead" and name in self.leads:
			lead = self.leads[name]
			return lead.company_name or lead.lead_name
		if doctype == "Prospect" and name in self.prospects:
			return self.prospects[name].company_name
		return name

	def party_owner(self, party):
		doctype, name = party
		if doctype == "Customer" and name in self.customers:
			return self.customers[name].account_manager
		if doctype == "Lead" and name in self.leads:
			return self.leads[name].lead_owner
		if doctype == "Prospect" and name in self.prospects:
			return self.prospects[name].prospect_owner
		return None

	def party_territory(self, party):
		doctype, name = party
		source = {"Customer": self.customers, "Lead": self.leads, "Prospect": self.prospects}.get(doctype, {})
		return source[name].territory if name in source else None


# ---------------------------------------------------------------------------
# Loaders. Each returns plain dicts with a "date" (datetime.date) and "market".
# from_date / to_date are inclusive dates; None means unbounded.
# ---------------------------------------------------------------------------


def _date_conditions(column, from_date, to_date, values, is_datetime=False):
	conditions = []
	if from_date:
		values["from_date"] = get_datetime(getdate(from_date)) if is_datetime else getdate(from_date)
		conditions.append(f"{column} >= %(from_date)s")
	if to_date:
		if is_datetime:
			values["to_date"] = get_datetime(add_days(getdate(to_date), 1))
			conditions.append(f"{column} < %(to_date)s")
		else:
			values["to_date"] = getdate(to_date)
			conditions.append(f"{column} <= %(to_date)s")
	return conditions


def get_events(resolver, from_date=None, to_date=None, owner=None):
	"""Events linked to a CRM party (one row per event, cancelled excluded)."""
	values = {"doctypes": ACTIVITY_REFERENCE_DOCTYPES}
	conditions = ["e.status != 'Cancelled'"]
	conditions += _date_conditions("e.starts_on", from_date, to_date, values, is_datetime=True)
	if owner:
		values["owner"] = owner
		conditions.append("e.owner = %(owner)s")

	extra = []
	for field in ("custom_channel", "custom_direction", "custom_outcome"):
		extra.append(f"e.{field}" if has_field("Event", field) else f"NULL as {field}")

	rows = frappe.db.sql(
		f"""
		select e.name, e.starts_on, e.status, e.event_category, e.owner, e.subject,
			e.reference_doctype as event_ref_doctype, e.reference_docname as event_ref_name,
			ep.reference_doctype, ep.reference_docname, {", ".join(extra)}
		from `tabEvent` e
		left join `tabEvent Participants` ep
			on ep.parent = e.name and ep.parenttype = 'Event' and ep.reference_doctype in %(doctypes)s
		where {" and ".join(conditions)}
			and (ep.name is not null or e.reference_doctype in %(doctypes)s)
		order by e.starts_on, e.name
		""",
		values,
		as_dict=True,
	)

	events = {}
	for row in rows:
		event = events.get(row.name)
		if not event:
			event = events[row.name] = frappe._dict(
				name=row.name,
				datetime=get_datetime(row.starts_on),
				date=getdate(row.starts_on),
				status=row.status,
				completed=row.status in COMPLETED_EVENT_STATUSES,
				channel=row.custom_channel or row.event_category or "Other",
				direction=row.custom_direction,
				outcome=row.custom_outcome,
				owner=row.owner,
				subject=row.subject,
				party=None,
				opportunity=None,
				_refs=[],
			)
			if row.event_ref_doctype:
				event._refs.append((row.event_ref_doctype, row.event_ref_name))
		if row.reference_doctype:
			event._refs.append((row.reference_doctype, row.reference_docname))

	result = []
	for event in events.values():
		for doctype, name in event._refs:
			if doctype == "Opportunity" and not event.opportunity:
				event.opportunity = name
			if not event.party:
				event.party = resolver.normalize(doctype, name)
		del event["_refs"]
		if not event.party or not resolver.is_allowed(event.party):
			continue
		event.market = resolver.party_market(event.party)
		result.append(event)
	return result


def get_emails(resolver, from_date=None, to_date=None, owner=None):
	"""Emails (standard Communication) linked to a CRM record."""
	values = {"doctypes": EMAIL_REFERENCE_DOCTYPES}
	conditions = [
		"c.communication_type = 'Communication'",
		"c.communication_medium = 'Email'",
		"c.reference_doctype in %(doctypes)s",
	]
	conditions += _date_conditions("c.communication_date", from_date, to_date, values, is_datetime=True)
	if owner:
		values["owner"] = owner
		conditions.append("(c.owner = %(owner)s or c.user = %(owner)s)")

	rows = frappe.db.sql(
		f"""
		select c.name, c.communication_date, c.sent_or_received, c.reference_doctype,
			c.reference_name, c.owner
		from `tabCommunication` c
		where {" and ".join(conditions)}
		""",
		values,
		as_dict=True,
	)
	result = []
	for row in rows:
		party = resolver.normalize(row.reference_doctype, row.reference_name)
		if not party or not resolver.is_allowed(party):
			continue
		sent = row.sent_or_received == "Sent"
		result.append(
			frappe._dict(
				name=row.name,
				datetime=get_datetime(row.communication_date),
				date=getdate(row.communication_date),
				completed=True,
				channel="Email - Sent" if sent else "Email - Received",
				direction="Outgoing" if sent else "Incoming",
				outcome=None,
				owner=row.owner,
				party=party,
				market=resolver.party_market(party),
				opportunity=row.reference_name if row.reference_doctype == "Opportunity" else None,
			)
		)
	return result


def get_interactions(resolver, from_date=None, to_date=None, owner=None):
	return get_events(resolver, from_date, to_date, owner) + get_emails(resolver, from_date, to_date, owner)


def get_issues(resolver, from_date=None, to_date=None, owner=None, company=None, date_field="opening_date", extra_conditions=None):
	values = {}
	conditions = list(extra_conditions or [])
	if date_field:
		is_dt = date_field in ("first_responded_on", "response_by", "creation")
		conditions += _date_conditions(f"i.{date_field}", from_date, to_date, values, is_datetime=is_dt)
	if company:
		values["company"] = company
		conditions.append("i.company = %(company)s")
	if owner:
		values["owner"] = owner
		values["owner_like"] = f'%"{owner}"%'
		conditions.append("(i.owner = %(owner)s or i._assign like %(owner_like)s)")

	opp_col = "i.custom_opportunity" if has_field("Issue", "custom_opportunity") else "NULL as custom_opportunity"
	rows = frappe.db.sql(
		f"""
		select i.name, i.subject, i.opening_date, i.opening_time, i.issue_type, i.status,
			i.agreement_status, i.response_by, i.first_responded_on, i.first_response_time,
			i.customer, i.lead, i.company, i.owner, {opp_col}
		from `tabIssue` i
		{"where " + " and ".join(conditions) if conditions else ""}
		""",
		values,
		as_dict=True,
	)
	result = []
	for row in rows:
		row.party = resolver.issue_party(row)
		if not resolver.is_allowed(row.party):
			continue
		row.market = resolver.party_market(row.party)
		row.date = getdate(row.opening_date) if row.opening_date else None
		row.responded_date = getdate(row.first_responded_on) if row.first_responded_on else None
		row.issue_type = row.issue_type or "Not Set"
		result.append(row)
	return result


def get_pending_issues(resolver, as_of=None, owner=None, company=None):
	"""Issues opened on/before as_of that had no first response by the end of that day.

	Returns (issues, end_of_day) so callers can check response_by for overdue.
	"""
	as_of = getdate(as_of or nowdate())
	end = get_datetime(add_days(as_of, 1))
	pending = []
	for issue in get_issues(resolver, None, as_of, owner, company, date_field="opening_date"):
		if issue.first_responded_on and get_datetime(issue.first_responded_on) < end:
			continue
		if not issue.first_responded_on and issue.status in ("Resolved", "Closed"):
			# closed without a reply being recorded - nothing pending
			continue
		pending.append(issue)
	return pending, end


def get_todos(resolver, from_date=None, to_date=None, owner=None, status=None):
	values = {"doctypes": TODO_REFERENCE_DOCTYPES}
	conditions = ["t.reference_type in %(doctypes)s", "t.status != 'Cancelled'", "t.date is not null"]
	conditions += _date_conditions("t.date", from_date, to_date, values)
	if owner:
		values["owner"] = owner
		conditions.append("t.allocated_to = %(owner)s")
	if status:
		values["status"] = status
		conditions.append("t.status = %(status)s")
	rows = frappe.db.sql(
		f"""
		select t.name, t.date, t.status, t.allocated_to, t.reference_type, t.reference_name,
			t.description, t.priority, t.modified
		from `tabToDo` t
		where {" and ".join(conditions)}
		order by t.date
		""",
		values,
		as_dict=True,
	)
	result = []
	for row in rows:
		row.party = resolver.normalize(row.reference_type, row.reference_name)
		if not resolver.is_allowed(row.party):
			continue
		row.market = resolver.party_market(row.party)
		row.date = getdate(row.date)
		result.append(row)
	return result


def get_leads(resolver, from_date=None, to_date=None, owner=None, company=None):
	result = []
	for lead in resolver.leads.values():
		created = getdate(lead.creation)
		if from_date and created < getdate(from_date):
			continue
		if to_date and created > getdate(to_date):
			continue
		if owner and lead.lead_owner != owner:
			continue
		if not resolver.is_allowed(territory=lead.territory):
			continue
		result.append(
			frappe._dict(
				name=lead.name,
				date=created,
				market=resolver.market_of(lead.territory, lead.country),
				owner=lead.lead_owner,
			)
		)
	if company:
		lead_company = dict(frappe.get_all("Lead", fields=["name", "company"], as_list=True))
		result = [r for r in result if lead_company.get(r.name) in (company, None, "")]
	return result


def get_opportunities(resolver, from_date=None, to_date=None, owner=None, company=None, date_field="transaction_date"):
	values = {}
	conditions = []
	conditions += _date_conditions(f"o.{date_field}", from_date, to_date, values, is_datetime=date_field in ("creation", "modified"))
	if company:
		values["company"] = company
		conditions.append("o.company = %(company)s")
	if owner:
		values["owner"] = owner
		conditions.append("o.opportunity_owner = %(owner)s")
	lost_on = "o.lost_on" if has_field("Opportunity", "lost_on") else "NULL as lost_on"
	rows = frappe.db.sql(
		f"""
		select o.name, o.transaction_date, o.status, o.sales_stage, o.base_opportunity_amount,
			o.opportunity_owner, o.opportunity_from, o.party_name, o.territory, o.country,
			o.company, o.modified, {lost_on}
		from `tabOpportunity` o
		{"where " + " and ".join(conditions) if conditions else ""}
		""",
		values,
		as_dict=True,
	)
	result = []
	for row in rows:
		row.party = resolver.normalize(row.opportunity_from, row.party_name)
		if not resolver.is_allowed(row.party, row.territory):
			continue
		row.market = resolver.market_of(row.territory, row.country) if (row.territory or row.country) else resolver.party_market(row.party)
		row.date = getdate(row.transaction_date)
		row.lost_date = getdate(row.lost_on or row.modified) if row.status == "Lost" else None
		result.append(row)
	return result


def get_lost_opportunities(resolver, from_date, to_date, owner=None, company=None):
	"""Opportunities declared Lost within the period, with their lost reasons."""
	opps = [
		o for o in get_opportunities(resolver, owner=owner, company=company)
		if o.status == "Lost" and o.lost_date and getdate(from_date) <= o.lost_date <= getdate(to_date)
	]
	if not opps:
		return []
	reasons = defaultdict(list)
	for row in frappe.get_all(
		"Opportunity Lost Reason Detail",
		filters={"parenttype": "Opportunity", "parent": ("in", [o.name for o in opps])},
		fields=["parent", "lost_reason"],
	):
		reasons[row.parent].append(row.lost_reason)
	for opp in opps:
		opp.lost_reasons = reasons.get(opp.name) or ["Not Specified"]
		opp.date = opp.lost_date
	return opps


def get_opportunity_items(resolver, from_date=None, to_date=None, owner=None, company=None):
	opps = {o.name: o for o in get_opportunities(resolver, from_date, to_date, owner, company)}
	if not opps:
		return []
	items = frappe.get_all(
		"Opportunity Item",
		filters={"parenttype": "Opportunity", "parent": ("in", list(opps))},
		fields=["parent", "item_code", "item_name", "item_group", "qty", "uom", "base_amount"],
	)
	for item in items:
		opp = opps[item.parent]
		item.date = opp.date
		item.market = opp.market
		item.status = opp.status
	return items


def get_quotations(resolver, from_date=None, to_date=None, owner=None, company=None):
	values = {}
	conditions = ["q.docstatus = 1"]
	conditions += _date_conditions("q.transaction_date", from_date, to_date, values)
	if company:
		values["company"] = company
		conditions.append("q.company = %(company)s")
	if owner:
		values["owner"] = owner
		conditions.append("q.owner = %(owner)s")
	rows = frappe.db.sql(
		f"""
		select q.name, q.transaction_date, q.base_net_total, q.opportunity, q.quotation_to,
			q.party_name, q.territory, q.status, q.owner
		from `tabQuotation` q
		where {" and ".join(conditions)}
		""",
		values,
		as_dict=True,
	)
	result = []
	for row in rows:
		row.party = resolver.normalize(row.quotation_to, row.party_name)
		if not resolver.is_allowed(row.party, row.territory):
			continue
		row.market = resolver.market_of(row.territory) if row.territory else resolver.party_market(row.party)
		row.date = getdate(row.transaction_date)
		result.append(row)
	return result


def get_orders(resolver, from_date=None, to_date=None, owner=None, company=None):
	"""Submitted Sales Orders made from a Quotation (i.e. CRM conversions)."""
	values = {}
	conditions = ["so.docstatus = 1"]
	conditions += _date_conditions("so.transaction_date", from_date, to_date, values)
	if company:
		values["company"] = company
		conditions.append("so.company = %(company)s")
	if owner:
		values["owner"] = owner
		conditions.append("so.owner = %(owner)s")
	rows = frappe.db.sql(
		f"""
		select so.name, so.transaction_date, so.base_net_total, so.customer, so.territory, so.owner
		from `tabSales Order` so
		where {" and ".join(conditions)}
			and exists (
				select 1 from `tabSales Order Item` soi
				where soi.parent = so.name and soi.prevdoc_docname is not null and soi.prevdoc_docname != ''
			)
		""",
		values,
		as_dict=True,
	)
	result = []
	for row in rows:
		row.party = ("Customer", row.customer)
		if not resolver.is_allowed(row.party, row.territory):
			continue
		row.market = resolver.market_of(row.territory) if row.territory else resolver.party_market(row.party)
		row.date = getdate(row.transaction_date)
		result.append(row)
	return result


# ---------------------------------------------------------------------------
# Tally: metric values per (bucket, market)
# ---------------------------------------------------------------------------


class Tally:
	"""Accumulates metric values into date buckets, split by market.

	buckets: list of (key, from_date, to_date) with inclusive dates.
	"""

	def __init__(self, buckets, market=None):
		self.buckets = [(key, getdate(start), getdate(end)) for key, start, end in buckets]
		self.market_filter = market or None
		self.numbers = defaultdict(float)
		self.sets = defaultdict(set)
		self.set_metrics = set()

	def bucket_for(self, date):
		if not date:
			return None
		date = getdate(date)
		for key, start, end in self.buckets:
			if start <= date <= end:
				return key
		return None

	def _key(self, metric, date, market):
		if self.market_filter and market != self.market_filter:
			return None
		bucket = self.bucket_for(date)
		if bucket is None:
			return None
		return (metric, bucket, market or DOMESTIC)

	def add(self, metric, date, market, value=1):
		key = self._key(metric, date, market)
		if key:
			self.numbers[key] += flt(value)

	def add_member(self, metric, date, market, member):
		self.set_metrics.add(metric)
		key = self._key(metric, date, market)
		if key and member:
			self.sets[key].add(member)

	def members(self, metric, bucket=None, market=None):
		result = set()
		for b in [bucket] if bucket else [b[0] for b in self.buckets]:
			for m in [market] if market else MARKETS:
				result |= self.sets.get((metric, b, m), set())
		return result

	def get(self, metric, bucket=None, market=None):
		if metric in self.set_metrics:
			return len(self.members(metric, bucket, market))
		total = 0.0
		for b in [bucket] if bucket else [b[0] for b in self.buckets]:
			for m in [market] if market else MARKETS:
				total += self.numbers.get((metric, b, m), 0.0)
		return total

	def metric_names(self, prefix):
		names = {key[0] for key in self.numbers if key[0].startswith(prefix)}
		names |= {key[0] for key in self.sets if key[0].startswith(prefix)}
		return sorted(names)


def ratio(numerator, denominator, scale=100.0):
	return flt(numerator) * scale / flt(denominator) if flt(denominator) else 0.0


def collect_standard_metrics(tally, resolver, from_date, to_date, owner=None, company=None, include=None):
	"""Populate the metrics shared by the Daily, Weekly and Monthly reports.

	Metric keys:
	  interactions, planned, channel::<x>, outcome::<x>, direction::<x>, contacted (set)
	  leads, inquiries, inquiry_value, quotations, quoted_value, orders, order_value,
	  inquiries_converted, inquiries_lost, lost_reason::<x>
	  requests_received, requests_answered, sla_fulfilled, sla_failed, response_seconds,
	  response_count, request_type::<type>::<received|answered|fulfilled|failed|seconds>
	  followups_due, followups_done, followups_missed, due_parties (set)
	  product::<item>::<inquiries|qty|value>
	"""
	include = set(include or ("activity", "pipeline", "requests", "followups"))
	today = getdate(nowdate())

	if "activity" in include:
		for row in get_interactions(resolver, from_date, to_date, owner):
			if not row.completed:
				tally.add("planned", row.date, row.market)
				continue
			tally.add("interactions", row.date, row.market)
			tally.add(f"channel::{row.channel}", row.date, row.market)
			if row.outcome:
				tally.add(f"outcome::{row.outcome}", row.date, row.market)
			if row.direction:
				tally.add(f"direction::{row.direction}", row.date, row.market)
			tally.add_member("contacted", row.date, row.market, row.party)

	if "pipeline" in include:
		for row in get_leads(resolver, from_date, to_date, owner, company):
			tally.add("leads", row.date, row.market)
		for row in get_opportunities(resolver, from_date, to_date, owner, company):
			tally.add("inquiries", row.date, row.market)
			tally.add("inquiry_value", row.date, row.market, row.base_opportunity_amount)
			if row.status == "Converted":
				tally.add("inquiries_converted", row.date, row.market)
		for row in get_quotations(resolver, from_date, to_date, owner, company):
			tally.add("quotations", row.date, row.market)
			tally.add("quoted_value", row.date, row.market, row.base_net_total)
		for row in get_orders(resolver, from_date, to_date, owner, company):
			tally.add("orders", row.date, row.market)
			tally.add("order_value", row.date, row.market, row.base_net_total)
		for row in get_lost_opportunities(resolver, from_date, to_date, owner, company):
			tally.add("inquiries_lost", row.date, row.market)
			for reason in row.lost_reasons:
				tally.add(f"lost_reason::{reason}", row.date, row.market)
		if "products" in include:
			for row in get_opportunity_items(resolver, from_date, to_date, owner, company):
				label = row.item_code if row.item_name in (None, "", row.item_code) else f"{row.item_code}: {row.item_name}"
				tally.add(f"product::{label}::inquiries", row.date, row.market)
				tally.add(f"product::{label}::qty", row.date, row.market, row.qty)
				tally.add(f"product::{label}::value", row.date, row.market, row.base_amount)

	if "requests" in include:
		for row in get_issues(resolver, from_date, to_date, owner, company, date_field="opening_date"):
			tally.add("requests_received", row.date, row.market)
			tally.add(f"request_type::{row.issue_type}::received", row.date, row.market)
		for row in get_issues(resolver, from_date, to_date, owner, company, date_field="first_responded_on"):
			day = row.responded_date
			tally.add("requests_answered", day, row.market)
			tally.add(f"request_type::{row.issue_type}::answered", day, row.market)
			if row.agreement_status == "Fulfilled":
				tally.add("sla_fulfilled", day, row.market)
				tally.add(f"request_type::{row.issue_type}::fulfilled", day, row.market)
			elif row.agreement_status == "Failed":
				tally.add("sla_failed", day, row.market)
				tally.add(f"request_type::{row.issue_type}::failed", day, row.market)
			if row.first_response_time:
				tally.add("response_seconds", day, row.market, row.first_response_time)
				tally.add("response_count", day, row.market)
				tally.add(f"request_type::{row.issue_type}::seconds", day, row.market, row.first_response_time)
				tally.add(f"request_type::{row.issue_type}::timed", day, row.market)

	if "followups" in include:
		for row in get_todos(resolver, from_date, to_date, owner):
			tally.add("followups_due", row.date, row.market)
			if row.status == "Closed":
				tally.add("followups_done", row.date, row.market)
			elif row.date < today:
				tally.add("followups_missed", row.date, row.market)
			tally.add_member("due_parties", row.date, row.market, row.party)

	return tally


def avg_response_hours(tally, bucket=None, market=None, prefix=""):
	seconds_key = f"{prefix}seconds" if prefix else "response_seconds"
	count_key = f"{prefix}timed" if prefix else "response_count"
	count = tally.get(count_key, bucket, market)
	return flt(tally.get(seconds_key, bucket, market)) / count / 3600.0 if count else 0.0


def on_time_rate(tally, bucket=None, market=None, prefix=""):
	fulfilled = tally.get(f"{prefix}fulfilled" if prefix else "sla_fulfilled", bucket, market)
	failed = tally.get(f"{prefix}failed" if prefix else "sla_failed", bucket, market)
	return ratio(fulfilled, fulfilled + failed)


def all_channels(tally=None):
	"""Configured Event channels, the email channels, then any other channel seen."""
	channels = get_select_options("Event", "custom_channel") if has_field("Event", "custom_channel") else []
	channels += ["Email - Sent", "Email - Received"]
	if tally:
		for name in tally.metric_names("channel::"):
			channel = name.split("::", 1)[1]
			if channel not in channels:
				channels.append(channel)
	return channels


def all_outcomes(tally=None):
	outcomes = get_select_options("Event", "custom_outcome") if has_field("Event", "custom_outcome") else []
	if tally:
		for name in tally.metric_names("outcome::"):
			outcome = name.split("::", 1)[1]
			if outcome not in outcomes:
				outcomes.append(outcome)
	return outcomes


def validate_market(market):
	if market and market not in MARKETS:
		frappe.throw(frappe._("Market must be Domestic or Export"))
	return market or None
