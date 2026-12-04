// Copyright (c) 2026, satyam kumar and contributors
// For license information, please see license.txt

// Buttons only. Every rule lives on the server; this file just calls it.

const OPEN = ["Booked", "Out", "Partly Returned"];

frappe.ui.form.on("Rental Order", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		const { status } = frm.doc;
		const owes_deposit = !frm.doc.account_customer && frm.doc.deposit_held < frm.doc.deposit_amount;

		if (owes_deposit && OPEN.includes(status)) {
			frm.add_custom_button(__("Receive Deposit"), () => receive_deposit(frm), __("Money"));
		}
		if (OPEN.includes(status)) {
			frm.add_custom_button(__("Issue Stock"), () =>
				open_draft("rao_rental.rao_rental.doctype.rental_order.rental_order.make_issue", frm),
			);
			frm.add_custom_button(__("Extend"), () =>
				frappe.new_doc("Rental Extension", { rental_order: frm.doc.name }),
			);
		}
		if (["Out", "Partly Returned"].includes(status)) {
			frm.add_custom_button(__("Receive Back"), () =>
				open_draft("rao_rental.rao_rental.doctype.rental_return.rental_return.make_return", frm),
			);
		}
		if (["Out", "Partly Returned", "Returned"].includes(status)) {
			frm.add_custom_button(__("Bill"), () => make_invoice(frm), __("Money"));
		}
		if (frm.doc.deposit_held > 0 && ["Booked", "Returned"].includes(status)) {
			frm.add_custom_button(__("Settle Deposit"), () => settle_deposit(frm), __("Money"));
		}
		frm.add_custom_button(__("Reconciliation"), () =>
			frappe.set_route("query-report", "Rental Reconciliation"),
		);

		if (OPEN.includes(status) && frm.doc.current_end_date < frappe.datetime.get_today()) {
			frm.dashboard.set_headline_alert(__("Overdue since {0}", [frm.doc.current_end_date]), "red");
		}
	},
});

function open_draft(method, frm) {
	// The server returns an unsaved document; mark it (and its rows) new so the form opens it.
	frappe.call({ method, args: { rental_order: frm.doc.name }, freeze: true }).then(({ message: doc }) => {
		doc.__islocal = 1;
		Object.values(doc).forEach((value) => {
			if (Array.isArray(value)) value.forEach((row) => (row.__islocal = 1));
		});
		frappe.model.sync(doc);
		frappe.set_route("Form", doc.doctype, doc.name);
	});
}

function receive_deposit(frm) {
	frappe.prompt(
		[
			{
				fieldname: "amount",
				fieldtype: "Currency",
				label: __("Amount"),
				default: frm.doc.deposit_amount - frm.doc.deposit_held,
				reqd: 1,
			},
			{
				fieldname: "mode_of_payment",
				fieldtype: "Link",
				options: "Mode of Payment",
				default: "Cash",
				reqd: 1,
			},
		],
		(values) =>
			frappe
				.call({
					method: "rao_rental.rental.deposit.receive_deposit",
					args: { rental_order: frm.doc.name, ...values },
					freeze: true,
				})
				.then(() => frm.reload_doc()),
		__("Receive Deposit"),
	);
}

function make_invoice(frm) {
	frappe.prompt(
		{
			fieldname: "upto",
			fieldtype: "Date",
			label: __("Bill up to"),
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		({ upto }) =>
			frappe
				.call({
					method: "rao_rental.rental.billing.make_invoice",
					args: { rental_order: frm.doc.name, upto },
					freeze: true,
				})
				.then(({ message: names }) => frappe.set_route("Form", "Sales Invoice", names[0])),
		__("Bill"),
	);
}

function settle_deposit(frm) {
	frappe.confirm(__("Use the deposit to pay this rental's open bills and refund the rest in cash?"), () =>
		frappe
			.call({
				method: "rao_rental.rental.deposit.settle_deposit",
				args: { rental_order: frm.doc.name },
				freeze: true,
			})
			.then(({ message: name }) => frappe.set_route("Form", "Journal Entry", name)),
	);
}
