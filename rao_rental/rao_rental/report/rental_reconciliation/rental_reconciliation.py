# Copyright (c) 2026, satyam kumar and contributors
# For license information, please see license.txt

from frappe import _

from rao_rental.rental.reconcile import reconcile


def execute(filters=None):
	result = reconcile()
	columns = [
		{"fieldname": "item_code", "label": _("Item"), "fieldtype": "Link", "options": "Item", "width": 160},
		{"fieldname": "yard", "label": _("In Yard"), "fieldtype": "Float", "width": 100},
		{"fieldname": "repair", "label": _("In Repair"), "fieldtype": "Float", "width": 100},
		{"fieldname": "on_rent", "label": _("On Rent (Stock Ledger)"), "fieldtype": "Float", "width": 170},
		{
			"fieldname": "out_per_orders",
			"label": _("Out per Rental Orders"),
			"fieldtype": "Float",
			"width": 170,
		},
		{"fieldname": "difference", "label": _("Difference"), "fieldtype": "Float", "width": 110},
	]

	def tile(label, value):
		return {
			"label": label,
			"value": value,
			"datatype": "Currency",
			"indicator": "Green" if not value else "Red",
		}

	summary = [
		tile(_("Deposits: GL minus orders"), result.deposit_difference),
		tile(_("Stock: GL minus stock ledger"), result.stock_value_difference),
		{
			"label": _("Items with a stock difference"),
			"value": sum(1 for row in result.stock_rows if row.difference),
			"datatype": "Int",
			"indicator": "Green" if not any(row.difference for row in result.stock_rows) else "Red",
		},
	]
	return columns, result.stock_rows, None, None, summary
