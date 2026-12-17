# Copyright (c) 2026, Erpera and contributors
# For license information, please see license.txt

"""Import the team's Excel "CRM Tracker" workbook into standard documents.

	Product Master      -> Item (CRM product fields filled only where empty)
	Customer Master     -> Lead (matched to an existing Lead / Customer first)
	Inquiry Tracker     -> Opportunity (+ item row), stage applied
	Communication Log   -> Event (Completed) - follow-up ToDos are created by the
	                       Event automation
	Request & Response  -> Issue (response recorded when a Response Date exists)

Re-running the import is safe: rows already imported are matched and skipped.
"""

import re

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate

from seplt.crm.tracker import ALL_STAGES, OPEN_STAGES, DORMANT_STAGES, check_access, set_stage, mark_responded

SHEETS = ("Product Master", "Customer Master", "Inquiry Tracker", "Communication Log", "Request & Response")

STAGE_ALIASES = {
	"requirement awaited from customer": "Requirement Awaited",
}
REQUEST_TYPE_ALIASES = {
	"revised quotation / price revision": "Revised Quotation",
	"technical data sheet (tds)": "TDS",
	"product images / reference": "Product Images",
	"product catalogue / company profile": "Catalogue / Company Profile",
	"delivery schedule / dispatch status": "Dispatch Status",
}
CATEGORY_GROUPS = {"Tubes", "Bottles", "Canisters", "Components", "Closures & Accessories", "General"}


def _s(v):
	if v is None:
		return ""
	if isinstance(v, float) and v.is_integer():
		v = int(v)
	return re.sub(r"\s+", " ", str(v).replace("\xa0", " ")).strip()


def _key(v):
	"""Customer / inquiry IDs are typed inconsistently (CUST - 1028, CUMT -1008)."""
	digits = re.sub(r"\D", "", _s(v))
	return digits or _s(v).lower()


def _first(v, sep=r"[\n/,;]| {2,}"):
	parts = [p.strip() for p in re.split(sep, str(v or "")) if p.strip()]
	return parts[0] if parts else ""


def _email(v):
	m = re.search(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", str(v or ""))
	return m.group(0).lower() if m else ""


def _phone(v):
	first = _first(str(v or "").replace("\t", " "), sep=r"[\n/,;]")
	digits = re.sub(r"[^\d+]", "", first)
	return digits if len(re.sub(r"\D", "", digits)) >= 8 else ""


def _qty(v):
	s = _s(v).lower().replace(",", "").replace(" ", "")
	m = re.match(r"^([\d.]+)(k|lac|lakh|l)?", s)
	if not m:
		return 0
	n = flt(m.group(1))
	return n * {"k": 1000, "lac": 100000, "lakh": 100000, "l": 100000}.get(m.group(2) or "", 1)


def _date(v):
	if not v:
		return None
	try:
		return getdate(v)
	except Exception:
		return None


def _match(name, options):
	"""Case / space-insensitive match against existing master names."""
	n = _s(name).lower()
	if not n:
		return None
	for o in options:
		if o.lower() == n:
			return o
	for o in options:
		if o.lower().startswith(n) or n.startswith(o.lower()):
			return o
	return None


class Importer:
	def __init__(self, path, dry_run=True):
		import openpyxl

		self.wb = openpyxl.load_workbook(path, data_only=True)
		self.dry_run = cint(dry_run)
		self.counts = {s: {"created": 0, "matched": 0, "skipped": 0} for s in SHEETS}
		self.errors = []
		self.customers = {}  # excel id key -> (party_type, party)
		self.inquiries = {}  # excel id key -> [opportunity, ...]
		self.channels = [o for o in (frappe.get_meta("Event").get_field("custom_channel").options or "").split("\n") if o]
		self.segments = frappe.get_all("Market Segment", pluck="name")
		self.sources = frappe.get_all("UTM Source", pluck="name")
		self.payment_terms = frappe.get_all("Payment Terms Template", pluck="name")
		self.incoterms = frappe.get_all("Incoterm", pluck="name")
		self.issue_types = frappe.get_all("Issue Type", pluck="name")

	def rows(self, sheet):
		if sheet not in self.wb.sheetnames:
			self.errors.append(_("Sheet {0} not found").format(sheet))
			return []
		ws = self.wb[sheet]
		it = ws.iter_rows(values_only=True)
		header = [(_s(h) or f"col{i}") for i, h in enumerate(next(it))]
		out = []
		for idx, row in enumerate(it, start=2):
			d = dict(zip(header, row))
			if not any(_s(v) and not _s(v).startswith("=") for v in list(d.values())[:3]):
				continue
			d["_row"] = idx
			out.append(d)
		return out

	def run(self):
		steps = [self.products, self.customer_master, self.inquiry_tracker, self.communication_log, self.requests]
		for step in steps:
			try:
				step()
			except Exception as e:
				self.errors.append(f"{step.__name__}: {e}")
				frappe.log_error(title="CRM Tracker import")
				break
		if self.dry_run:
			frappe.db.rollback()
		else:
			frappe.db.commit()
		return {"dry_run": self.dry_run, "counts": self.counts, "errors": self.errors[:200]}

	def warn(self, sheet, row, msg):
		self.errors.append(f"{sheet} row {row}: {msg}")

	# ------------------------------------------------------------------ products
	def products(self):
		c = self.counts["Product Master"]
		for r in self.rows("Product Master"):
			code = _s(r.get("Product Code"))
			if not code:
				continue
			category = _s(r.get("Category"))
			in_scope = 0 if (category == "Out of Scope" or _s(r.get("In Scope (Yes/No)")).lower() == "no") else 1
			group = category if category in CATEGORY_GROUPS else "General"
			values = {
				"custom_standard_sizes": _s(r.get("Standard Sizes / Fill Capacity")).strip("-") or None,
				"custom_specification": _s(r.get("Diameter / Specification")).strip("-") or None,
				"custom_typical_application": _s(r.get("Typical Application")).strip("-") or None,
				"custom_export_pack_details": _s(r.get("Export Pack Details")).strip("-") or None,
			}
			hs = re.sub(r"\D", "", _s(r.get("HS Code")))
			if hs:
				if not frappe.db.exists("Customs Tariff Number", hs):
					frappe.get_doc({"doctype": "Customs Tariff Number", "tariff_number": hs, "description": hs}).insert(ignore_permissions=True)
				values["customs_tariff_number"] = hs
			if frappe.db.exists("Item", code):
				item = frappe.get_doc("Item", code)
				changed = False
				for k, v in values.items():
					if v and item.meta.has_field(k) and not item.get(k):
						item.set(k, v)
						changed = True
				if changed:
					item.save(ignore_permissions=True)
				c["matched"] += 1
				continue
			if not frappe.db.exists("Item Group", group):
				self.warn("Product Master", r["_row"], _("Item Group {0} missing - run CRM setup").format(group))
				continue
			item = frappe.get_doc({
				"doctype": "Item", "item_code": code, "item_name": _s(r.get("Product Name")) or code, "item_group": group,
				"stock_uom": "Nos", "is_stock_item": 0 if (not in_scope or code.startswith("GEN")) else 1,
				"is_sales_item": 1, "description": _s(r.get("Remarks")) or _s(r.get("Product Name")) or code,
				"custom_in_scope": in_scope, **{k: v for k, v in values.items() if v},
			})
			item.insert(ignore_permissions=True)
			c["created"] += 1

	# ------------------------------------------------------------------ customers
	def find_party(self, name, email, phone):
		if name:
			cust = frappe.db.get_value("Customer", {"customer_name": name}, "name")
			if cust:
				return ("Customer", cust)
			lead = frappe.db.get_value("Lead", {"company_name": name}, ["name", "customer"], as_dict=True)
			if lead:
				return ("Customer", lead.customer) if lead.customer else ("Lead", lead.name)
		if email:
			lead = frappe.db.get_value("Lead", {"email_id": email}, ["name", "customer"], as_dict=True)
			if lead:
				return ("Customer", lead.customer) if lead.customer else ("Lead", lead.name)
		if phone and len(re.sub(r"\D", "", phone)) >= 10:
			tail = re.sub(r"\D", "", phone)[-10:]
			lead = frappe.db.sql("select name, customer from `tabLead` where replace(replace(replace(ifnull(mobile_no,''),' ',''),'-',''),'+','') like %s limit 1", (f"%{tail}",), as_dict=True)
			if lead:
				return ("Customer", lead[0].customer) if lead[0].customer else ("Lead", lead[0].name)
		return None

	def customer_master(self):
		c = self.counts["Customer Master"]
		for r in self.rows("Customer Master"):
			cid = _key(r.get("Customer ID"))
			name = _s(r.get("Customer Name"))
			if not name:
				continue
			email, phone = _email(r.get("Email")), _phone(r.get("Phone / Mobile"))
			found = self.find_party(name, email, phone)
			if found:
				self.customers[cid] = found
				c["matched"] += 1
				continue
			market = _s(r.get("Market")) or "Domestic"
			country = _s(r.get("Country")) or ("India" if market == "Domestic" else "")
			if country == "UAE":
				country = "United Arab Emirates"
			if country and not frappe.db.exists("Country", country):
				country = ""
			city_state = [p.strip() for p in _s(r.get("City / State")).split("/") if p.strip()]
			territory = "India" if market == "Domestic" else (country if frappe.db.exists("Territory", country or "-") else "Export")
			if not frappe.db.exists("Territory", territory):
				territory = None
			segment = _match(r.get("Segment"), self.segments)
			if _s(r.get("Segment")) and not segment:
				segment = frappe.get_doc({"doctype": "Market Segment", "market_segment": _s(r.get("Segment")).title()}).insert(ignore_permissions=True).name
				self.segments.append(segment)
			source = _match(r.get("Lead Source"), self.sources)
			if _s(r.get("Lead Source")) and not source:
				source = frappe.get_doc({"doctype": "UTM Source", "name": _s(r.get("Lead Source")).title()}).insert(ignore_permissions=True).name
				self.sources.append(source)
			contact = _first(r.get("Contact Person"), sep=r"[\n/,;]") or name
			names = contact.split(" ", 1)
			temp = _s(r.get("Customer Status"))
			owner = _s(r.get("Sales Owner"))
			lead = frappe.get_doc({
				"doctype": "Lead",
				"company_name": name,
				"first_name": names[0][:140],
				"last_name": names[1][:140] if len(names) > 1 else None,
				"job_title": _first(r.get("Designation"), sep=r"[\n]") or None,
				"email_id": email or None,
				"mobile_no": phone or None,
				"country": country or None,
				"city": city_state[0] if city_state else None,
				"state": city_state[1] if len(city_state) > 1 else None,
				"territory": territory,
				"market_segment": segment,
				"utm_source": source,
				"lead_owner": owner if owner and frappe.db.exists("User", owner) else frappe.session.user,
				"custom_lead_temperature": temp if temp in ("Hot / Active", "Warm", "Cold", "Dormant", "Lost", "Not Applicable") else None,
				"custom_priority": _s(r.get("Priority")) if _s(r.get("Priority")) in ("High", "Medium", "Low") else None,
				"custom_follow_up_cycle_days": cint(_s(r.get("Follow-up Cycle (Days)"))) or None,
				"custom_default_currency": _s(r.get("Currency")) if frappe.db.exists("Currency", _s(r.get("Currency")) or "-") else None,
				"custom_default_incoterm": _match(r.get("Default Incoterm"), self.incoterms),
				"custom_default_payment_terms": _match(r.get("Default Payment Terms"), self.payment_terms),
				"custom_product_remarks": _s(r.get("Remarks")) or None,
			})
			lead.flags.ignore_mandatory = True
			try:
				lead.insert(ignore_permissions=True)
			except frappe.DuplicateEntryError as e:
				self.warn("Customer Master", r["_row"], str(e))
				c["skipped"] += 1
				continue
			self.customers[cid] = ("Lead", lead.name)
			c["created"] += 1

	def party_of(self, sheet, r, column="Customer ID"):
		p = self.customers.get(_key(r.get(column)))
		if not p:
			self.warn(sheet, r["_row"], _("Customer {0} not in the Customer Master").format(_s(r.get(column))))
		return p

	# ------------------------------------------------------------------ inquiries
	def inquiry_tracker(self):
		c = self.counts["Inquiry Tracker"]
		for r in self.rows("Inquiry Tracker"):
			party = self.party_of("Inquiry Tracker", r)
			if not party:
				c["skipped"] += 1
				continue
			date = _date(r.get("Inquiry Date")) or getdate()
			code = _s(r.get("Product Code"))
			if code and not frappe.db.exists("Item", code):
				self.warn("Inquiry Tracker", r["_row"], _("Product {0} not in the Product Master - GEN-01 used").format(code))
				code = "GEN-01" if frappe.db.exists("Item", "GEN-01") else None
			spec = _s(r.get("Size / Specification"))
			existing = frappe.db.sql(
				"""select o.name from `tabOpportunity` o left join `tabOpportunity Item` i on i.parent = o.name and i.idx = 1
				where o.party_name = %s and o.transaction_date = %s and ifnull(i.item_code, '') = %s limit 1""",
				(party[1], date, code or ""))
			iid = _key(r.get("Inquiry ID"))
			if existing:
				self.inquiries.setdefault(iid, []).append(existing[0][0])
				c["matched"] += 1
				continue
			stage_raw = _s(r.get("Inquiry Stage (Current Status)"))
			stage = STAGE_ALIASES.get(stage_raw.lower()) or _match(stage_raw, ALL_STAGES) or "New Inquiry"
			currency = _s(r.get("Currency")) or "INR"
			rate = 1 if currency == "INR" else flt(r.get("Exchange Rate to INR"))
			opp = frappe.new_doc("Opportunity")
			opp.update({
				"opportunity_from": party[0], "party_name": party[1], "transaction_date": date,
				"sales_stage": stage if stage in OPEN_STAGES + DORMANT_STAGES and frappe.db.exists("Sales Stage", stage) else "New Inquiry",
				"custom_priority": _s(r.get("Priority")) or None,
				"currency": currency if frappe.db.exists("Currency", currency) else None,
				"incoterm": _match(r.get("Incoterm"), self.incoterms),
				"payment_terms_template": _match(r.get("Payment Terms"), self.payment_terms),
				"named_place": _s(r.get("Destination Port / City")) or None,
				"custom_next_follow_up_date": _date(r.get("Next Follow-up Date")),
				"custom_next_action": _s(r.get("Next Action Planned")) or None,
				"custom_status_remarks": _s(r.get("Current Status Remarks")) or None,
			})
			owner = _s(r.get("Sales Owner"))
			if owner and frappe.db.exists("User", owner):
				opp.opportunity_owner = owner
			if rate and currency != "INR":
				opp.conversion_rate = rate
			if code:
				uom = _s(r.get("UOM"))
				opp.append("items", {"item_code": code, "qty": _qty(r.get("Qty Required")) or 1,
					"uom": uom if frappe.db.exists("UOM", uom or "-") else None, "custom_size_specification": spec or None})
			value = flt(r.get("Quoted Value (Currency)"))
			if value:
				opp.opportunity_amount = value
			opp.flags.ignore_mandatory = True
			opp.insert(ignore_permissions=True)
			if stage not in OPEN_STAGES + DORMANT_STAGES and stage in ALL_STAGES:
				set_stage(opp.name, stage)
			self.inquiries.setdefault(iid, []).append(opp.name)
			c["created"] += 1

	def opportunity_for(self, inquiry_id, party, date=None):
		opps = self.inquiries.get(_key(inquiry_id)) or []
		if not opps and party:
			opps = frappe.get_all("Opportunity", {"party_name": party[1]}, pluck="name", order_by="transaction_date desc")
		if len(opps) > 1 and date:
			# the inquiry open on that date
			dated = frappe.get_all("Opportunity", {"name": ("in", opps), "transaction_date": ("<=", date)}, pluck="name", order_by="transaction_date desc", limit=1)
			if dated:
				return dated[0]
		return opps[0] if opps else None

	# ------------------------------------------------------------------ communication log
	def channel(self, v):
		v = _s(v)
		if not v:
			return None
		m = _match(v, self.channels)
		if m:
			return m
		low = v.lower()
		if low.startswith("call"):
			return "Call - Connected"
		if "whatsapp" in low:
			return "WhatsApp Message"
		if "mail" in low:
			return "Email"
		if "visit" in low or "meeting" in low:
			return "Personal Visit / Meeting"
		return None

	def communication_log(self):
		c = self.counts["Communication Log"]
		rows = sorted(self.rows("Communication Log"), key=lambda r: (_date(r.get("Date")) or getdate(), r["_row"]))
		for r in rows:
			party = self.party_of("Communication Log", r)
			date = _date(r.get("Date"))
			if not party or not date:
				c["skipped"] += 1
				continue
			summary = _s(r.get("Discussion / Message Summary"))
			raw_type = _s(r.get("Communication Type"))
			channel = self.channel(raw_type)
			if raw_type and not channel:
				self.warn("Communication Log", r["_row"], _("Communication Type '{0}' not in the list - left blank").format(raw_type))
			exists = frappe.db.sql(
				"""select e.name from `tabEvent` e join `tabEvent Participants` p on p.parent = e.name
				where p.reference_docname = %s and date(e.starts_on) = %s and ifnull(e.description, '') = %s limit 1""",
				(party[1], date, summary))
			if exists:
				c["matched"] += 1
				continue
			opp = self.opportunity_for(r.get("Inquiry ID"), party, date)
			parts = [{"reference_doctype": party[0], "reference_docname": party[1]}]
			if opp:
				parts.append({"reference_doctype": "Opportunity", "reference_docname": opp})
			direction = _s(r.get("Direction"))
			outcome = _s(r.get("Outcome"))
			ev = frappe.get_doc({
				"doctype": "Event",
				"subject": (f"{channel or 'Interaction'} - {summary}")[:140],
				"event_category": "Call" if (channel or "").startswith("Call") else "Other",
				"event_type": "Public",
				"starts_on": get_datetime(f"{date} 10:00:00"),
				"status": "Completed",
				"description": summary,
				"custom_channel": channel,
				"custom_direction": direction if direction in ("Outgoing", "Incoming") else None,
				"custom_outcome": outcome if outcome in [o for o in (frappe.get_meta("Event").get_field("custom_outcome").options or "").split("\n") if o] else None,
				"custom_contact_person": _s(r.get("Contact Person Spoken To")) or None,
				"custom_next_action": _s(r.get("Next Action")) or None,
				"custom_next_follow_up_date": _date(r.get("Next Follow-up Date")),
				"event_participants": parts,
			})
			ev.insert(ignore_permissions=True)
			c["created"] += 1

	# ------------------------------------------------------------------ requests
	def requests(self):
		c = self.counts["Request & Response"]
		for r in self.rows("Request & Response"):
			party = self.party_of("Request & Response", r)
			date = _date(r.get("Request Date"))
			if not party or not date:
				c["skipped"] += 1
				continue
			raw = _s(r.get("Request Type"))
			itype = REQUEST_TYPE_ALIASES.get(raw.lower()) or _match(raw, self.issue_types) or ("Other" if "Other" in self.issue_types else None)
			subject = _s(r.get("What the Customer Asked For")) or raw or _("Customer request")
			if frappe.db.exists("Issue", {"subject": subject, "opening_date": date, ("customer" if party[0] == "Customer" else "lead"): party[1]}):
				c["matched"] += 1
				continue
			opp = self.opportunity_for(r.get("Inquiry ID"), party, date)
			issue = frappe.get_doc({
				"doctype": "Issue",
				"subject": subject[:140],
				"issue_type": itype,
				"opening_date": date,
				"customer": party[1] if party[0] == "Customer" else None,
				"lead": party[1] if party[0] == "Lead" else None,
				"custom_opportunity": opp,
				"custom_received_via": self.channel(r.get("Received Via")),
				"custom_committed_date": _date(r.get("Committed / Promised Date")),
				"description": _s(r.get("Remarks")) or subject,
			})
			issue.insert(ignore_permissions=True)
			response = _date(r.get("Response Date"))
			if response:
				mark_responded(issue.name, response_date=str(response), responded_via=self.channel(r.get("Responded Via")),
					reply_summary=_s(r.get("What We Sent / Replied")) or None)
			else:
				vals = {}
				if self.channel(r.get("Responded Via")):
					vals["custom_responded_via"] = self.channel(r.get("Responded Via"))
				if _s(r.get("What We Sent / Replied")):
					vals["custom_reply_summary"] = _s(r.get("What We Sent / Replied"))
				if vals:
					frappe.db.set_value("Issue", issue.name, vals)
			c["created"] += 1


@frappe.whitelist()
def import_tracker(file_url, dry_run=1):
	check_access()
	if frappe.session.user != "Administrator" and not ({"Sales Manager", "System Manager"} & set(frappe.get_roles())):
		frappe.throw(_("Only a Sales Manager can import the tracker"), frappe.PermissionError)
	file = frappe.get_doc("File", {"file_url": file_url})
	return Importer(file.get_full_path(), dry_run).run()


def import_file(path, dry_run=1):
	"""bench --site <site> execute seplt.crm.tracker_import.import_file --kwargs "{'path': '/path/x.xlsx', 'dry_run': 0}" """
	return Importer(path, dry_run).run()
