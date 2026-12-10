// Copyright (c) 2026, Erpera and contributors
// For license information, please see license.txt

const SONA_MONTHS = [
	"January", "February", "March", "April", "May", "June",
	"July", "August", "September", "October", "November", "December",
];

frappe.query_reports["Monthly CRM MIS"] = {
	filters: [
		{
			fieldname: "month",
			label: __("Month"),
			fieldtype: "Select",
			options: SONA_MONTHS.join("\n"),
			default: SONA_MONTHS[frappe.datetime.str_to_obj(frappe.datetime.get_today()).getMonth()],
			reqd: 1,
		},
		{
			fieldname: "year",
			label: __("Year"),
			fieldtype: "Int",
			default: frappe.datetime.str_to_obj(frappe.datetime.get_today()).getFullYear(),
			reqd: 1,
		},
		{
			fieldname: "view",
			label: __("View"),
			fieldtype: "Select",
			options: "Monthly Summary\n12-Month Trend",
			default: "Monthly Summary",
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
