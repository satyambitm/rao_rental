// Copyright (c) 2026, satyam kumar and contributors
// For license information, please see license.txt

const STATUS_COLOURS = {
	Draft: "gray",
	Booked: "blue",
	Out: "orange",
	"Partly Returned": "yellow",
	Returned: "purple",
	Closed: "green",
	Cancelled: "red",
};

frappe.listview_settings["Rental Order"] = {
	add_fields: ["status", "current_end_date"],
	get_indicator(doc) {
		const out = ["Out", "Partly Returned"].includes(doc.status);
		if (out && doc.current_end_date < frappe.datetime.get_today()) {
			return [__("Overdue"), "red", "status,in,Out|Partly Returned"];
		}
		return [__(doc.status), STATUS_COLOURS[doc.status], `status,=,${doc.status}`];
	},
};
