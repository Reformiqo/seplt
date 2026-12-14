// Copyright (c) 2024, Erpera and contributors
// For license information, please see license.txt

frappe.query_reports["Daily Production Report"] = {
	filters: [
		{
			// SO1-I132: the report had no filters at all and walked every Stock
			// Entry on the site. It is a *daily* report, so it opens on today.
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "item",
			label: __("Item"),
			fieldtype: "Link",
			options: "Item",
		},
		{
			fieldname: "operation",
			label: __("Operation"),
			fieldtype: "Link",
			options: "Operation",
		},
		{
			fieldname: "workstation",
			label: __("Machine No."),
			fieldtype: "Link",
			options: "Workstation",
		},
		{
			fieldname: "employee",
			label: __("Employee"),
			fieldtype: "Link",
			options: "Employee",
		},
		{
			fieldname: "work_order",
			label: __("Work Order"),
			fieldtype: "Link",
			options: "Work Order",
		},
	],
	// The datatable's default columnTotal hook averages Percent-column values
	// row by row (frappe.utils.report_column_total), weighing a 2-piece job the
	// same as a 45,000-piece one. Rej % is totalled from the quantities instead:
	// total Qty. Rejected / total Qty. To Manufacture x 100 (SO1-I167), the same
	// formula as each row's Rej % in daily_production_report.py.
	//
	// It reads the rows on screen when the total is drawn. Frappe builds the
	// datatable once and later only refreshes its data, so these hooks outlive
	// the first run: reading datatable_options.data here (as before) kept
	// totalling the first run's rows after any filter change. visibleRows also
	// follows the datatable's own filter row. Custom Reports built on this one
	// (e.g. Daily Production Report V2) get the same total.
	get_datatable_options(datatable_options) {
		const default_total =
			(datatable_options.hooks && datatable_options.hooks.columnTotal) ||
			frappe.utils.report_column_total;

		datatable_options.hooks = datatable_options.hooks || {};
		// a function, not an arrow: the datatable calls it with itself as `this`
		datatable_options.hooks.columnTotal = function (values, column, type) {
			if (column.column.fieldname !== "rej_") {
				return default_total.call(this, values, column, type);
			}
			let total_rejected = 0;
			let total_to_manufacture = 0;
			(this.bodyRenderer.visibleRows || []).forEach((row) => {
				const data = this.datamanager.getData(row.meta.rowIndex) || {};
				total_rejected += flt(data.qty_rejected);
				total_to_manufacture += flt(data.qty_to_manufacture);
			});
			return total_to_manufacture ? (total_rejected / total_to_manufacture) * 100 : 0;
		};

		return datatable_options;
	},
};
