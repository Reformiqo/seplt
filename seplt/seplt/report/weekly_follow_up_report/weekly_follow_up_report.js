// Copyright (c) 2026, Erpera and contributors
// For license information, please see license.txt

frappe.query_reports["Weekly Follow-up Report"] = {
	filters: [
		{
			fieldname: "week_date",
			label: __("Any Date in Week (Mon-Sun)"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "market",
			label: __("Market"),
			fieldtype: "Select",
			options: "\nDomestic\nExport",
		},
		{
			fieldname: "owner",
			label: __("Sales Owner"),
			fieldtype: "Link",
			options: "User",
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
		},
		{
			fieldname: "show_missed_parties",
			label: __("List Leads / Customers Missed"),
			fieldtype: "Check",
			default: 0,
		},
	],
	formatter(value, row, column, data, default_formatter) {
		// counts as integers, percentages and hours with a unit
		if (data && ["domestic", "export", "total"].includes(column.fieldname) || (column.fieldname || "").startsWith("b_")) {
			if (data && data.unit === "Count") {
				return default_formatter(value, row, Object.assign({}, column, { fieldtype: "Int" }), data);
			}
			if (data && data.unit === "Currency") {
				return default_formatter(value, row, Object.assign({}, column, { fieldtype: "Currency", options: "" }), data);
			}
			if (data && data.unit === "Percent") {
				return default_formatter(value, row, column, data) + " %";
			}
			if (data && data.unit === "Hours") {
				return default_formatter(value, row, column, data) + " hrs";
			}
		}
		if (column.fieldname === "section" && data && data.section) {
			return `<b>${default_formatter(value, row, column, data)}</b>`;
		}
		return default_formatter(value, row, column, data);
	},
};
