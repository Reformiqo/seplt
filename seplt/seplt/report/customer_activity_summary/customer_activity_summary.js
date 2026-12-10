// Copyright (c) 2026, Erpera and contributors
// For license information, please see license.txt

frappe.query_reports["Customer Activity Summary"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("Activity From"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -3),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("Activity To"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "party_type",
			label: __("Party Type"),
			fieldtype: "Select",
			options: "\nLead\nProspect\nCustomer",
		},
		{
			fieldname: "market",
			label: __("Market"),
			fieldtype: "Select",
			options: "\nDomestic\nExport",
		},
		{
			fieldname: "territory",
			label: __("Territory"),
			fieldtype: "Link",
			options: "Territory",
		},
		{
			fieldname: "owner",
			label: __("Sales Owner"),
			fieldtype: "Link",
			options: "User",
		},
		{
			fieldname: "temperature",
			label: __("Lead Temperature"),
			fieldtype: "Select",
			options: "\nHot / Active\nWarm\nCold\nDormant",
		},
		{
			fieldname: "only_needing_attention",
			label: __("Only Needing Attention"),
			fieldtype: "Check",
			description: __("Idle beyond follow-up cycle, follow-up overdue or not scheduled, or request pending"),
		},
		{
			fieldname: "only_with_activity",
			label: __("Only With Interactions"),
			fieldtype: "Check",
		},
		{
			fieldname: "include_inactive",
			label: __("Include Disabled / Do Not Contact"),
			fieldtype: "Check",
		},
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (!data) return value;
		if (column.fieldname === "follow_up_status") {
			const colour = { Overdue: "red", "Due Today": "orange", Scheduled: "green" }[data.follow_up_status] || "gray";
			return `<span class="indicator-pill ${colour}">${value}</span>`;
		}
		if (column.fieldname === "days_idle" && data.idle_beyond_cycle) {
			return `<span style="color: var(--red-600); font-weight: 600">${value}</span>`;
		}
		return value;
	},
};
