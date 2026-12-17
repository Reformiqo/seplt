# CRM Module – Implementation Notes (BRD v1.1)

This app implements the **CRM Module BRD v1.1 for Sona Extrusion Pvt. Ltd.** on
ERPNext v16 using standard DocTypes only (no custom DocType, no Server / Client
Script, no custom print format).

## Deployment

```bash
update the seplt app to this branch
bench --site sepl.erpera.io migrate
```

`migrate` does all of the following:

1. Syncs the **11 custom fields** (fixtures, module *Sona*).
2. Runs the patch `seplt.patches.v16.setup_crm_module` once. It calls
   `seplt.crm.setup.setup_crm`, which configures the masters and settings below.
   The function is idempotent and can be run again at any time:
   `bench --site sepl.erpera.io execute seplt.crm.setup.setup_crm`
3. Syncs the 4 script reports, 3 saved Report Builder reports, 8 Number Cards,
   8 Dashboard Charts, the *Sona CRM* Dashboard and the *Sona CRM* Workspace.

Each setup step is committed separately. A failed step is written to the
Error Log ("Sona CRM setup: …") and does not stop the others.

## Traceability – BRD → implementation

| BRD | Requirement | Implementation | Type |
|---|---|---|---|
| 5.1.1 | UTM Source values | `setup_utm_sources` (13 values) | Standard |
| 5.1.1 | Market Segment values | `setup_market_segments` (12 values) | Standard |
| 5.1.1 | Territory tree India / Export > countries | `setup_territories`: *India* made a group; *Export* group created with UAE, Saudi Arabia, Kenya; existing *Vietnam* and *Rest Of The World* moved under *Export* | Standard |
| 5.1.1 | Sales Stages = 17 inquiry stages | `setup_sales_stages`; ERPNext default stages deleted **only if no Opportunity uses them** (the live site's one Opportunity on "Prospecting" keeps that stage) | Standard |
| 5.1.1 | Opportunity / Quotation Lost Reasons | `setup_lost_reasons` (6 values each) | Standard |
| 5.1.1 | Currencies USD, EUR, GBP, AED, SAR, AUD, CAD, JPY | `setup_currencies` enables them (SAR, CAD were disabled) | Standard |
| 5.1.1 | Incoterms | already on site; ensured | Standard |
| 5.1.1 | Payment Terms Templates | `setup_payment_terms` (14 templates, existing ones untouched) | Standard |
| 5.1.1 | UOM Nos, 1000 Pcs, Kg, Sets | `setup_uoms` (existing *Kgs* reused, *Kg* not duplicated) | Standard |
| 5.1.1 | Item Groups Tubes, Bottles, Canisters, Components, Closures & Accessories, General | `setup_item_groups` | Standard |
| 5.1.1 | Issue Types (14) and Issue Priority | `setup_issue_masters` | Standard |
| 5.1.1 / 5.1.9 | 4 Service Level Agreements (1/2/3/5 working days) | `setup_service_level_agreements`: Apply On Issue, condition on Issue Type, fulfilled on Replied / Resolved / Closed, paused on On Hold, *Sona CRM Holiday List*; Support Settings › Track SLA switched on | Standard |
| 5.1.1 | Holiday List | *Sona CRM Holiday List*, weekly offs Saturday + Sunday, current and next financial year | Standard |
| 5.1.1 | Print Heading "Proforma Invoice" | `setup_print_heading` | Standard |
| 5.1.1 | CRM Settings | no Lead email duplicates; auto-create Contact; close Replied Opportunity after 15 days; quotation validity 30 days; carry forward communication & comments; Frappe CRM sync off | Standard |
| 5.1.1 / 5.3 C | Property Setter: Opportunity default Sales Stage = New Inquiry | `setup_property_setters` | Configuration |
| 5.1.3 / 5.3 C | Property Setter: Lead Mobile No unique | `make_lead_mobile_unique`, set **only once duplicates are cleaned** (see Open Points) | Configuration |
| 5.1.2 | General item GEN-01 "Not Yet Specified" | `setup_general_item` (non-stock, sales item, group General) | Standard |
| 5.1.3 | Lead: Lead Temperature, Priority, Follow-up Cycle (Days) | Custom fields | Custom |
| 5.1.5 | Customer: Lead Temperature, Follow-up Cycle (Days) | Custom fields with the same names, so Lead → Customer carries them over | Custom |
| 5.1.6 | Opportunity: Priority | Custom field (also carried from Lead) | Custom |
| 5.1.7 | Event: Channel, Direction, Outcome | Custom fields (section "Interaction Details") | Custom |
| 5.1.9 | Issue: Opportunity | Custom field | Custom |
| 5.1.10 | Stock Entry: Opportunity; Stock Entry Type "Sample Issue" | Custom field + `setup_stock_entry_type` (Purpose Material Issue) | Custom / Standard |
| 5.1.6 | Trace requests and samples from the inquiry | Opportunity › Connections shows Issue and Stock Entry (`seplt.crm.dashboard`) | Configuration |
| 5.1.12 | Follow-up reminder / overdue | Notifications *CRM Follow-up Due Today*, *CRM Follow-up Overdue* (ToDo, to Allocated To) | Standard |
| 5.1.12 | Overdue request alert | Notifications *CRM Request Response Overdue* (day after Response By, not answered) and *CRM Request Response Failed* (agreement status → Failed) to owner + Sales Manager | Standard |
| 5.2 A | Standard reports | All 15 exist on v16; linked on the *Sona CRM* workspace | Standard |
| 5.2 B | CRM Dashboard | *Sona CRM* Workspace + Dashboard, 8 Number Cards, 8 Dashboard Charts | Configuration |
| 5.2 B | Follow-up Due and Overdue | Report Builder on ToDo (open, CRM references, due in the last 90 days up to today) | Configuration |
| 5.2 B | Product-wise Inquiry Summary | Report Builder on Opportunity, grouped by item (sum of INR value) | Configuration |
| 5.2 B | Activity Log | Report Builder on Event with channel / direction / outcome / party | Configuration |
| 5.2 B | Customer Drill-Down | standard Lead / Customer form (Activities, Notes, Connections) | Standard |
| 5.2 C | Daily Follow-up Report | Script Report | Custom Report |
| 5.2 C | Weekly Follow-up Report | Script Report (+ "missed customers" list) | Custom Report |
| 5.2 C | Monthly CRM MIS | Script Report (Monthly Summary / 12-Month Trend) | Custom Report |
| 5.2 C | Customer Activity Summary | Script Report | Custom Report |

## Script reports – definitions

All four reports read standard DocTypes only and split every figure
**Domestic / Export**:

* *Export* = territory *Export* or any territory below it; when a record has
  no territory, a country other than India.
* *Domestic* = everything else.
* A converted Lead is reported as its Customer (history of both is combined).
* **Interaction** = an Event with status Completed / Closed linked to a Lead,
  Prospect, Customer, Opportunity or Contact, or an email (Communication)
  linked to a Lead, Prospect, Customer, Opportunity, Quotation or Issue. Open
  Events are shown as *planned*.
* **Request answered / on time** = Issue First Responded On, and the SLA
  agreement status Fulfilled / Failed.
* **Orders** = submitted Sales Orders created from a Quotation.
* **Lost** = Opportunities declared Lost in the period (Lost On date).
* Territory **User Permissions are applied**: a user restricted to *Export*
  (Export Desk) or *India* (Domestic team) sees only those rows.

| Report | Filters | Content |
|---|---|---|
| Daily Follow-up Report | Date, Market, Sales Owner, Company | Interactions by channel, direction, outcomes; new leads / inquiries / quotations / orders with INR values; requests received, answered, on-time, average response hours, open and overdue at end of day; follow-ups due, done, still open, overdue from earlier days |
| Weekly Follow-up Report | Any date in week, Market, Sales Owner, Company, *List Missed* | Same metrics for Monday – Sunday by day with week total; customers contacted, due for follow-up, due but not contacted. Tick *List Leads / Customers Missed* for the list of parties due but not contacted |
| Monthly CRM MIS | Month, Year, View, Market, Sales Owner, Company | Activity, funnel, value quoted, conversion rates, response time overall and by request type, lost reasons, product-wise inquiries (top 25 by value); *12-Month Trend* view for the 12 months ending in the month |
| Customer Activity Summary | Activity period, Party Type, Market, Territory, Sales Owner, Temperature, *Only Needing Attention* | Per Lead / Prospect / Customer: first / last contact, days idle (flagged when beyond the Follow-up Cycle), last channel / outcome, interactions by channel group, inquiries, open value, current stage, quotations, requests and pending requests, average response time, next follow-up and status |

## Assumptions to confirm (BRD 5.5)

* **SLA working hours**: Monday – Friday 09:30 – 18:30 (9 hours = 1 working
  day). Change `WORKING_DAYS`, `WORK_START`, `WORK_END` in `seplt/crm/setup.py`
  before deployment, or edit the four Service Level Agreements afterwards.
  Public holidays are added to *Sona CRM Holiday List*.
* **Response targets** per request type are from the tracker (BRD 5.5 #6).
* **CRM Settings**: Close Replied Opportunity after 15 days and quotation
  validity 30 days, both "as agreed" in the BRD.
* **Inquiry value**: reports and number cards use *Opportunity Amount*. When it
  is left blank it is filled from the item total on save
  (`seplt.crm.opportunity.set_amount_from_items`); setup also backfills existing
  opportunities whose amount is empty.
* **"50% Advance, Balance Before Dispatch"**: ERPNext does not allow two
  payment-schedule rows with the same due date, so the balance row is due
  30 days after the document date. Edit the *Balance Before Dispatch*
  Payment Term (or the schedule on the order) to match the real lead time.

## Open points – need client data or user names

| Item | Why not automated | How to finish |
|---|---|---|
| Lead Mobile No unique | The live site has duplicate Lead mobile numbers (e.g. 9218563699, +919318720271, "91", 8976935734). Setting Unique now would fail | Clean the duplicates, then run `bench --site sepl.erpera.io execute seplt.crm.setup.make_lead_mobile_unique` (it lists remaining duplicates in the Error Log) |
| Assignment Rules (Domestic team / Export Desk) | Need the user names of each team | Assignment Rule on Lead / Opportunity, round-robin, condition on territory |
| User Permissions on Territory | Need the user list | User Permission *Territory = India* (Domestic) / *Export* (Export Desk) |
| Roles | Per user | Sales User + Support Team for executives; Sales Manager for heads; Stock User for dispatch |
| Auto Email Report (weekly / monthly MIS) | Need recipient emails | Auto Email Report on *Weekly Follow-up Report* and *Monthly CRM MIS* |
| Email Account → Lead / Issue | Mailbox credentials | Email Account with *Create Lead* / append to Issue |
| Product master mapping (LT-01, PBL-01, …) and HS codes | Tracker Product Master needed | Data Import on Item (BRD 5.4 step 2) |
| Terms and Conditions template (MOQ, lead time, artwork) | Wording from the client | Terms and Conditions master |
| Sample GST treatment / expense account | Accounts team (BRD 5.5 #7) | Stock Entry Type *Sample Issue* defaults |
| Data migration from CRM Tracker 2026 | Workbook not provided | BRD 5.4 import order |

## CRM Tracker – Excel parity (single-page tracker)

The team's `CRM_Tracker_2026.xlsx` workbook is reproduced inside ERPNext, using only
standard documents, so nothing is stored twice.

| Excel sheet | ERPNext source | Where to work |
|---|---|---|
| Customer Master | Lead / Customer (+ Contact) | *Customer Master* |
| Product Master | Item (custom CRM product fields, *In Scope*) | *Product Master* |
| Inquiry Tracker | Opportunity + Opportunity Item | *Inquiry Tracker* (inline edit) |
| Communication Log | Event (Communication Type, Contact, Next Action, Next Follow-up) + emails | *Communication Log* / **Log Interaction** |
| Request & Response | Issue (Received/Responded via, Committed Date, Reply Summary, target days per Issue Type) | *Request & Response* / **Mark Responded** |
| Follow-ups | Opportunity next follow-up + open ToDos | *Follow-ups Due* |
| Dashboard, Daily, Weekly, Monthly MIS, Product Summary, Customer Summary, Customer Drill-Down | calculated live | *CRM Tracker Reports*, Domestic / Export / Total layout |

* Navigation: the sheets are two sections of the **CRM** module's left sidebar, right under Customer:
  *CRM Tracker* (the six data-entry sheets) and *CRM Tracker Reports* (the seven reports). Each opens
  `/desk/crm/crm-tracker-sheet/<sheet>`, e.g. `.../inquiries`, `.../weekly`. The sections are added to
  the site layer of ERPNext's CRM sidebar by `seplt.crm.sidebar.install` (after_migrate, idempotent),
  so an ERPNext update does not remove them; a System Manager can still rearrange or hide them with
  the sidebar's *Edit* for everyone.
* Report view: every report opens with KPI tiles (coloured green / amber / red against target, with
  ▲▼ change against the previous day / week / month), a *What needs a decision* list with a button
  per action, and charts (pipeline health, stage / channel / product / customer split, 12-month trend,
  lost reasons, response on-time rate). Measure tables carry condition colours and a *vs last period*
  column; category tables a heat tint; report tables pills for stage / status / outcome / market,
  red-amber-green for days idle, overdue and response time, and data bars on volumes.
* Drill-down: every tile, table number (Domestic / Export cell included), chart bar, slice and legend
  entry, and customer / product / request-type name opens the records behind it – the matching sheet
  filtered to those rows (shown as *Showing only: …* with *Show all* and *Back*), Customer 360, or the
  ERPNext list (submitted Quotations). Period reports pass their date window to the Communication Log.
* ⋯ → *Print / Save report as PDF* prints the report without the sidebar and filters.
* Page: `crm-tracker-sheet` (Sales User, Sales Manager, Support Team, System Manager).
  Yellow cells are editable (click, change, Enter); blue cells are calculated; red rows need attention.
* Workspace: **CRM Tracker** (`/app/crm-tracker`) replaces the earlier *Sona CRM* workspace,
  with shortcuts that open a given sheet or go straight into a dialog.
* Automation (`seplt/crm/automation.py`): logging an interaction creates/moves the follow-up ToDo and
  updates the inquiry's last contact, next follow-up and next action; submitting a Quotation logs
  *Quotation Sent* / *Proforma Invoice Sent*; submitting a Sample Issue stock entry linked to an inquiry
  logs *Sample Dispatched*; both move the inquiry stage. New inquiries take currency, incoterm,
  payment terms and priority from the Lead/Customer.
* Import: menu **Import CRM Tracker Excel** on the page (dry run first), or
  `bench --site <site> execute seplt.crm.tracker_import.import_file --kwargs '{"path": "...", "dry_run": 1}'`.
  Re-running matches existing records instead of duplicating them.

### Where the tracker stores what you enter

The tracker has no tables of its own. Every save goes into a standard ERPNext
document, which you can open from the row's ID link. The same data also shows
in the standard form, list views and reports.

| Tracker action | Standard document | Fields |
|---|---|---|
| New Customer / Lead | **Lead** (+ Contact, created by ERPNext) | Company → company_name, Contact → first_name, Designation → job_title, Phone → mobile_no, Email → email_id, Country / City / State, Market → territory, Segment → market_segment, Source → utm_source, Owner → lead_owner, Status → custom_lead_temperature, Priority → custom_priority, Cycle → custom_follow_up_cycle_days, Currency → custom_default_currency, Incoterm → custom_default_incoterm, Payment Terms → custom_default_payment_terms, Remarks → custom_product_remarks |
| Lead converted to Customer | **Customer** | Same-named fields are copied by ERPNext. The `customer_from_lead` hook also copies Currency → default_currency, Payment Terms → payment_terms and Owner → account_manager, filling only empty fields |
| New Inquiry | **Opportunity** + **Opportunity Item** | Date → transaction_date, Stage → sales_stage / status / lost_reasons, Priority, Owner → opportunity_owner, Currency, Incoterm, Payment Terms → payment_terms_template, Destination → named_place, Value → opportunity_amount, Next Follow-up / Next Action / Remarks → custom_*. Product row: item_code, custom_size_specification, qty, uom, rate |
| Log Interaction | **Event** (Completed) + **ToDo** | Channel / Direction / Outcome / Contact Person / Next Action / Next Follow-up → Event custom_*, Summary → description, Date → starts_on, Customer and Inquiry → event_participants. The follow-up ToDo and the Opportunity's last contact date are set automatically |
| New Request / Responded | **Issue** (SLA applies) | Type → issue_type, Subject, Priority, Date → opening_date, Customer / Lead, Inquiry → custom_opportunity, Received Via, Committed Date, then Response Date → first_responded_on + status, Responded Via / By, Reply Summary → custom_* |
| Inline edit, stage change, ✔ done | the same documents | Saved with `doc.save()`, so the standard validations, permissions, version history and hooks all run |
