frappe.ui.form.on("Sales Invoice", {
	// Invoices made from a Sales Order allocate that order's advances by
	// default (SO1-I151; formerly the site Client Script "Auto Allocate Pament
	// in Sales Invoice Based on Sales Order").
	refresh(frm) {
		// Only a draft can take these defaults. After submit they are locked
		// (setting them marks the form "Not Saved" and blocks Update), and a
		// return (Credit Note) must not pull in the original order's advances.
		// ERPNext also forces allocation off on POS invoices.
		if (frm.doc.docstatus !== 0 || frm.doc.is_return || frm.doc.is_pos) return;

		const from_sales_order = (frm.doc.items || []).some((row) => row.sales_order);
		if (!from_sales_order) return;

		// Set only when not already set: each change re-runs ERPNext's advance fetch.
		if (!frm.doc.allocate_advances_automatically) {
			frm.set_value("allocate_advances_automatically", 1);
		}
		if (!frm.doc.only_include_allocated_payments) {
			frm.set_value("only_include_allocated_payments", 1);
		}
	},
});
