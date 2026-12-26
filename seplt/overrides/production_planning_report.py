"""SEPL additions to ERPNext's Production Planning Report.

  * an "Actual Qty" column (SO1-I148),
  * From Date / To Date / Customer filters (SO1-I148),
  * the order's details on every raw-material row, and a Total row (SO1-I169).

The report is ERPNext's own (erpnext/manufacturing/report/production_planning_report),
so it cannot be edited in place, and Frappe has no hook for overriding a report's
code. Instead this module wraps two methods of ``ProductionPlanReport``:
``execute_report`` (adds the column to what it returns) and ``get_open_orders``
(drops the orders the new filters exclude). The filters themselves are added to
the report's form by get_script() below.

What the column shows: the physical stock -- ``Bin.actual_qty`` -- of the row's
*raw material* (Raw Material Code) in the row's raw-material Warehouse, i.e. the
item and warehouse printed on the same row.

Why it is read from Bin again instead of reusing what the report already loaded:

  * The report hands out its Bin balances as it allots them --
    ``bin_data["actual_qty"] -= allotted_qty`` in prepare_data() and
    pick_materials_from_warehouses() -- so the ``actual_qty`` it copies onto a
    row is a running remainder, not the stock in the warehouse. Two orders using
    the same raw material would show different "stock" for the same item.
  * It only loads Bin rows for the order and filter warehouses, not for an
    item's Item Default warehouse, which is often the one shown on the row.

When the Raw Material Warehouse filter is a group warehouse, the report can put
that group on a row (for the quantity no child warehouse could cover); Bins only
exist for leaf warehouses, so such a row shows the total of its children.

The filters:

  * From Date / To Date apply to the date the report already shows and sorts by
    for each Based On: Delivery Date (Sales Order), Required Date (Material
    Request), Planned Start Date (Work Order). Either may be left empty.
  * Customer applies to Sales Orders only -- Material Requests and Work Orders
    have no customer -- and is hidden for the other two.

They are applied to the orders the report has already loaded, before it works
out raw materials, so allotment and every later step only see the orders kept.

Order details on every row (SO1-I169): ERPNext writes the order's columns (ID,
Item Code, Item Name, Warehouse, Order Qty, Available, the date) only on the
first raw-material row of each order -- pick_materials_from_warehouses() does
``row.update(order_data)`` only while ``self.index`` is 0 -- and its formatter
then blanks Item Code wherever ID is empty. Filtering the grid on a raw material
that is not an order's first therefore showed rows with no order at all.
fill_order_details() copies them down onto the order's other rows.

Total row (SO1-I169): Order Qty, Available, Actual Qty, Required Qty and Allotted
Qty are totalled, over the rows on screen, so it follows both the report filters
and the grid's own filter row. Order Qty and Available are now on every row of
their order line, Required Qty on every row of its raw material, and Actual Qty
(a warehouse's stock) on every row of that raw material and warehouse, so the
total counts each once; Allotted Qty is summed row by row (see TOTALS). The row itself is switched on by enable_total_row().
Excel / CSV export does not use the grid's total: Frappe re-runs the report on
the server and adds its own Total row there, summing every number column on
every row. _add_total_row() makes that row count the same way as the grid.

Installed from hooks.py on every request and background job; see apply().
Nothing changes for any other site on the bench -- see _is_enabled().
"""

from importlib import import_module

import frappe
from frappe import _
from frappe.utils import flt, getdate

REPORT_MODULE = "erpnext.manufacturing.report.production_planning_report.production_planning_report"
REPORT_NAME = "Production Planning Report"
REPORT_CLASS = "ProductionPlanReport"
TARGET_METHODS = ("execute_report", "get_open_orders")

# The order date each Based On is filtered by -- the field the report already
# loads, shows in its date column and offers as Order By.
DATE_FIELDS = {
	"Sales Order": "delivery_date",
	"Material Request": "schedule_date",
	"Work Order": "planned_start_date",
}

# Not "actual_qty": the report already copies the running Bin remainder onto
# rows under that name (see the module docstring).
FIELDNAME = "rm_actual_qty"
# The column goes after the raw material's Warehouse, before Required Qty.
INSERT_AFTER = "warehouse"

# The order's columns, which ERPNext fills on the first raw-material row of each
# order only. Which date column shows depends on Based On / Order By.
ORDER_FIELDS = (
	"name",
	"production_item",
	"production_item_name",
	"for_warehouse",
	"qty_to_manufacture",
	"available_qty",
	"delivery_date",
	"base_grand_total",
	"schedule_date",
	"planned_start_date",
)
# Row keys, not columns, that the Total row counts by: one per order line (one
# Sales Order item, Material Request item or Work Order), and one per raw
# material of that line, which can span several rows (one per warehouse).
ORDER_LINE = "order_line"
RM_LINE = "rm_line"
# ...and one per raw material and warehouse, whose stock Actual Qty shows.
STOCK_LINE = "stock_line"
# The columns the Total row totals, each by the key that counts a repeated value
# once; None sums every row. TOTALS_JS holds the same mapping for the grid.
TOTALS = {
	"qty_to_manufacture": ORDER_LINE,
	"available_qty": ORDER_LINE,
	FIELDNAME: STOCK_LINE,
	"required_qty": RM_LINE,
	"allotted_qty": None,
}
NUMERIC_FIELDTYPES = ("Currency", "Int", "Float", "Percent", "Duration")

# Frappe builds the server-side Total row (used by Excel / CSV export) here.
QUERY_REPORT_MODULE = "frappe.desk.query_report"

_PATCHED = False
_WARNED = False
_ORIGINALS = {}


def _is_enabled():
	"""Whether the column applies to the site serving the current request.

	The patch rebinds a method on ERPNext's class, and Python caches modules per
	*process*, not per site: one worker serves every site on the bench. Deciding
	per call keeps the column to sites that installed seplt.
	"""
	return "seplt" in frappe.get_installed_apps()


def _execute_report(self):
	"""Replaces ``ProductionPlanReport.execute_report``: the original, plus the column."""
	columns, data = _ORIGINALS["execute_report"](self)

	if _is_enabled():
		fill_order_details(data)
		add_actual_qty(columns, data)

	return columns, data


def _get_open_orders(self):
	"""Replaces ``ProductionPlanReport.get_open_orders``: the original, minus filtered-out orders."""
	_ORIGINALS["get_open_orders"](self)

	if _is_enabled():
		self.orders = filter_orders(self.orders, self.filters)


def filter_orders(orders, filters):
	"""The rows of ``orders`` that pass the From Date / To Date / Customer filters."""
	based_on = filters.get("based_on")
	from_date = getdate(filters.get("from_date")) if filters.get("from_date") else None
	to_date = getdate(filters.get("to_date")) if filters.get("to_date") else None
	date_field = DATE_FIELDS.get(based_on)

	if date_field and (from_date or to_date):
		kept = []
		for order in orders:
			# An order with no date cannot be placed in the range, so a range drops it.
			if not order.get(date_field):
				continue
			date = getdate(order.get(date_field))
			if (from_date and date < from_date) or (to_date and date > to_date):
				continue
			kept.append(order)
		orders = kept

	customer = filters.get("customer")
	if customer and based_on == "Sales Order" and orders:
		names = set(
			frappe.get_all(
				"Sales Order",
				filters={"name": ("in", list({o.name for o in orders})), "customer": customer},
				pluck="name",
			)
		)
		orders = [o for o in orders if o.name in names]

	return orders


def fill_order_details(data):
	"""Copy each order's columns onto all its raw-material rows, in place.

	ERPNext appends an order's rows one after the other and puts the order on the
	first of them only (the only rows with an ID), so every row without an ID
	belongs to the last row that had one. Also tags each row with ORDER_LINE and
	RM_LINE for the Total row.
	"""
	order = None
	order_line = rm_line = 0
	last_item = None

	for row in data:
		if row.get("name"):
			order = {field: row.get(field) for field in ORDER_FIELDS if field in row}
			order_line += 1
			last_item = None
		elif order:
			row.update(order)

		# a raw material spans consecutive rows when it is picked from several warehouses
		if last_item is None or row.get("item_code") != last_item:
			rm_line += 1
			last_item = row.get("item_code")

		row[ORDER_LINE] = order_line
		row[RM_LINE] = rm_line


def _add_total_row(result, columns, *args, **kwargs):
	"""Replaces ``frappe.desk.query_report.add_total_row``: the original, then this
	report's totals counted like the grid's. Every other report is untouched."""
	result = _ORIGINALS["add_total_row"](result, columns, *args, **kwargs)

	rows = result[:-1]
	if _is_enabled() and is_this_report(rows):
		set_totals(result[-1], rows, columns)

	return result


def is_this_report(rows):
	"""Whether ``rows`` are this report's, as tagged by fill_order_details()."""
	first = rows[0] if rows else None
	return isinstance(first, dict) and ORDER_LINE in first and RM_LINE in first and FIELDNAME in first


def set_totals(total_row, rows, columns):
	"""Fill ``total_row`` (a list in column order) like the grid's Total row, in place."""
	for index, column in enumerate(columns):
		if not isinstance(column, dict) or index >= len(total_row):
			continue

		fieldname = column.get("fieldname")
		if fieldname in TOTALS:
			key = TOTALS[fieldname]
			counted = {}
			for row_index, row in enumerate(rows):
				line = row.get(key, ("row", row_index)) if key else ("row", row_index)
				counted[line] = max(counted.get(line, 0.0), flt(row.get(fieldname)))
			total_row[index] = sum(counted.values())
		elif column.get("fieldtype") in NUMERIC_FIELDTYPES:
			total_row[index] = ""


def add_actual_qty(columns, data):
	"""Insert the Actual Qty column and fill it on every row of ``data``, in place."""
	column = {
		"label": _("Actual Qty"),
		"fieldname": FIELDNAME,
		"fieldtype": "Float",
		"width": 100,
	}
	fieldnames = [c.get("fieldname") for c in columns]
	if FIELDNAME not in fieldnames:
		position = fieldnames.index(INSERT_AFTER) + 1 if INSERT_AFTER in fieldnames else len(columns)
		columns.insert(position, column)

	stock = get_actual_qty({(row.get("item_code"), row.get("warehouse")) for row in data})
	for row in data:
		row[FIELDNAME] = stock.get((row.get("item_code"), row.get("warehouse")), 0.0)
		row[STOCK_LINE] = f"{row.get('item_code')}::{row.get('warehouse')}"


def get_actual_qty(pairs):
	"""``{(item_code, warehouse): Bin.actual_qty}`` for each pair; a group warehouse sums its children.

	Pairs with no Bin are left out -- the caller shows 0 for them.
	"""
	from erpnext.stock.doctype.warehouse.warehouse import get_child_warehouses

	pairs = {(item, warehouse) for item, warehouse in pairs if item and warehouse}
	if not pairs:
		return {}

	# Bins only exist for leaf warehouses; map each requested warehouse to the
	# leaves whose stock it stands for (a leaf maps to itself).
	group_warehouses = set(
		frappe.get_all(
			"Warehouse",
			filters={"name": ("in", list({w for _i, w in pairs})), "is_group": 1},
			pluck="name",
		)
	)
	leaves = {
		warehouse: (get_child_warehouses(warehouse) if warehouse in group_warehouses else [warehouse])
		for _item, warehouse in pairs
	}

	bins = frappe.get_all(
		"Bin",
		fields=["item_code", "warehouse", "actual_qty"],
		filters={
			"item_code": ("in", list({i for i, _w in pairs})),
			"warehouse": ("in", list({leaf for ws in leaves.values() for leaf in ws})),
		},
	)
	by_leaf = {(b.item_code, b.warehouse): flt(b.actual_qty) for b in bins}

	result = {}
	for item, warehouse in pairs:
		found = [(item, leaf) for leaf in leaves[warehouse] if (item, leaf) in by_leaf]
		if found:
			result[(item, warehouse)] = sum(by_leaf[key] for key in found)
	return result


# Appended to ERPNext's report script by get_script(). Inserted after the
# report's own "Document Name" filter; skipped if already there, so loading the
# script twice does not duplicate them.
FILTERS_JS = """
(function () {
	const report = frappe.query_reports[%(report)s];
	if (!report || !report.filters) return;

	const fieldnames = report.filters.map((f) => f.fieldname);
	const added = [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			description: __("On Delivery Date / Required Date / Planned Start Date, per Based On"),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
		},
		{
			fieldname: "customer",
			label: __("Customer"),
			fieldtype: "Link",
			options: "Customer",
			depends_on: "eval: doc.based_on == 'Sales Order'",
		},
	].filter((f) => !fieldnames.includes(f.fieldname));

	const position = fieldnames.indexOf("docnames") + 1 || report.filters.length;
	report.filters.splice(position, 0, ...added);
})();
"""


# Appended after FILTERS_JS (SO1-I169). Loading it twice changes nothing.
TOTALS_JS = """
(function () {
	const report = frappe.query_reports[%(report)s];
	if (!report || report.seplt_totals) return;
	report.seplt_totals = true;

	// The only columns totalled, each by the key that counts a repeated value once:
	// Order Qty and Available repeat on every row of their order line, Actual Qty on
	// every row of its raw material and warehouse, Required Qty on every row of its
	// raw material (one per warehouse it is picked from). null sums every row.
	const totals = {
		qty_to_manufacture: "order_line",
		available_qty: "order_line",
		rm_actual_qty: "stock_line",
		required_qty: "rm_line",
		allotted_qty: null,
	};

	// The total row is formatted with no data: ERPNext's formatter reads data.name,
	// and a number column left untotalled ("" below) would print as 0.
	const formatter = report.formatter;
	report.formatter = function (value, row, column, data, default_formatter, filter) {
		if (!data) return value === "" ? "" : default_formatter(value, row, column, data);
		if (formatter) return formatter.call(this, value, row, column, data, default_formatter, filter);
		return default_formatter(value, row, column, data);
	};

	const get_datatable_options = report.get_datatable_options;
	report.get_datatable_options = function (options) {
		options = get_datatable_options ? get_datatable_options.call(this, options) : options;
		options.hooks = options.hooks || {};
		// A function, not an arrow: the datatable calls it with itself as `this`. It
		// reads the rows on screen when the total is drawn, because the datatable is
		// built once and only refreshed on later runs.
		options.hooks.columnTotal = function (values, column) {
			const fieldname = column.column.fieldname;
			// null lets the datatable fall back to its own sum, which on text columns
			// stays empty (and the first one then reads "Total")
			if (!(fieldname in totals)) {
				return frappe.model.is_numeric_field(column.column.fieldtype) ? "" : null;
			}
			const key = totals[fieldname];

			const counted = new Map();
			(this.bodyRenderer.visibleRows || []).forEach((row) => {
				const data = this.datamanager.getData(row.meta.rowIndex) || {};
				const id = key && data[key] != null ? "k" + data[key] : "r" + row.meta.rowIndex;
				counted.set(id, Math.max(counted.get(id) || 0, flt(data[fieldname])));
			});

			let total = 0;
			counted.forEach((value) => (total += value));
			return total;
		};
		return options;
	};
})();
"""


def enable_total_row():
	"""Switch on the report's Total row on this site (after_migrate; SO1-I169).

	The grid only draws one when the Report record has add_total_row, which
	ERPNext ships off. Set without touching ``modified``, so a later ERPNext
	version of the report still syncs over it, and this sets it again after.
	"""
	if not frappe.db.exists("Report", REPORT_NAME):
		return
	if not frappe.db.get_value("Report", REPORT_NAME, "add_total_row"):
		frappe.db.set_value("Report", REPORT_NAME, "add_total_row", 1, update_modified=False)


@frappe.whitelist()
def get_script(report_name: str):
	"""Replaces ``frappe.desk.query_report.get_script`` (override_whitelisted_methods).

	Returns Frappe's own result, with the SEPL filters appended to the script of
	this one report. Every other report is passed through untouched. Whitelisted
	because Frappe's API handler checks the override, not the method it replaces.
	"""
	from frappe.desk.query_report import get_script as frappe_get_script

	result = frappe_get_script(report_name)
	if report_name == REPORT_NAME and result.get("script"):
		report = {"report": frappe.as_json(REPORT_NAME)}
		result["script"] += FILTERS_JS % report + TOTALS_JS % report
	return result


def _load_target():
	"""ERPNext's report class, or None when it is not where we expect it."""
	try:
		module = import_module(REPORT_MODULE)
	except ImportError:
		return None

	klass = getattr(module, REPORT_CLASS, None)
	if klass is None or not all(callable(getattr(klass, name, None)) for name in TARGET_METHODS):
		return None
	return klass


def _load_total_row_target():
	"""Frappe's query_report module, or None when add_total_row is not where we expect it."""
	try:
		module = import_module(QUERY_REPORT_MODULE)
	except ImportError:
		return None
	return module if callable(getattr(module, "add_total_row", None)) else None


def _install_total_row(module):
	"""Rebind ``add_total_row`` on Frappe's query_report module. Idempotent, as _install()."""
	original = module.add_total_row
	if original.__module__ != __name__:
		_ORIGINALS["add_total_row"] = original
	module.add_total_row = _add_total_row


def _install(klass):
	"""Rebind ``execute_report`` and ``get_open_orders`` on ``klass``. Idempotent.

	Each original is captured only from a method that is not already ours, so a
	second import or reload cannot capture the patch and recurse.
	"""
	replacements = {"execute_report": _execute_report, "get_open_orders": _get_open_orders}

	for name, replacement in replacements.items():
		original = getattr(klass, name)
		if original.__module__ != __name__:
			_ORIGINALS[name] = original

		setattr(klass, name, replacement)


def apply(*args, **kwargs):
	"""Install the patch. Idempotent; runs before every request and background job.

	Arguments are ignored -- before_request and before_job hooks are called with
	different ones. ``execute`` builds a fresh ProductionPlanReport per run and
	looks both methods up on the class, so rebinding them is enough.

	A missing target does not raise here, since this runs on every request; the
	report just shows without the column. assert_patch_targets() is what
	refuses, on migrate.
	"""
	global _PATCHED, _WARNED

	if _PATCHED:
		return

	klass = _load_target()
	total_row_module = _load_total_row_target()
	if klass is None or total_row_module is None:
		if not _WARNED:
			_WARNED = True
			frappe.log_error(
				title="seplt: Production Planning Report additions NOT applied",
				message=(
					f"{REPORT_MODULE}.{REPORT_CLASS} or one of {', '.join(TARGET_METHODS)}, "
					f"or {QUERY_REPORT_MODULE}.add_total_row, was not found. "
					"Review seplt/overrides/production_planning_report.py."
				),
			)
		return  # not marked patched, so a later call re-checks

	_install(klass)
	_install_total_row(total_row_module)
	_PATCHED = True


def assert_patch_targets():
	"""Fail the migrate if ERPNext moved what we patch.

	Without this, an ERPNext upgrade that renames the class would make the
	column and filters stop working without anyone being told. Called from hooks.after_migrate.
	"""
	if _load_target() is not None and _load_total_row_target() is not None:
		return

	frappe.throw(
		_(
			"seplt adds the Actual Qty column and the From Date / To Date / Customer filters to the"
			" Production Planning Report by patching {0}.{1} ({2}) and {3}.add_total_row, one of which"
			" no longer exists. Review seplt/overrides/production_planning_report.py against the"
			" installed ERPNext and Frappe versions."
		).format(REPORT_MODULE, REPORT_CLASS, ", ".join(TARGET_METHODS), QUERY_REPORT_MODULE)
	)
