"""Hooks on ERPNext's Stock Entry for the ones that belong to a rental.

ERPNext does the stock work: valuation, serial checks, negative stock, GL. These hooks only check
that the movement fits the order, and recompute the order afterwards.
"""

import frappe
from frappe import _
from frappe.utils import getdate

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings
from rao_rental.rental import ledger
from rao_rental.rental.items import row_pieces


def validate(doc, method=None):
	if not doc.rental_order:
		guard_on_rent_warehouse(doc)
		return
	ledger.lock_order(doc.rental_order)
	order = frappe.get_doc("Rental Order", doc.rental_order)
	# A closed rental can still have a written-off piece turn up.
	closed = order.status == "Closed" and doc.rental_movement != "Found"
	if order.docstatus != 1 or closed:
		frappe.throw(_("Rental Order {0} is not open.").format(order.name))
	if doc.company != order.company:
		frappe.throw(_("Stock Entry and Rental Order are in different companies."))

	if doc.rental_movement == "Issue":
		validate_issue(doc, order)
	elif not doc.rental_return:
		# Stock coming back must be counted against what went out; that is the Rental Return's job.
		frappe.throw(_("Record stock coming back with a Rental Return, not a Stock Entry."))


def guard_on_rent_warehouse(doc):
	"""Stock in On Rent is, by definition, with a customer on some order. A stock entry that moves
	it without an order would make the yard and the books disagree, so refuse it.
	(Read raw, not via get_settings: this runs on every Stock Entry, even before the app is set up.)"""
	on_rent = frappe.db.get_single_value("Rental Settings", "on_rent_warehouse")
	if on_rent and any(on_rent in (row.s_warehouse, row.t_warehouse) for row in doc.items):
		frappe.throw(_("Only rental documents move stock in or out of {0}.").format(on_rent))


def guard_stock_ledger_entry(sle, method=None):
	"""The backstop for every ERPNext document that moves stock (Stock Reconciliation, Delivery Note,
	Purchase Receipt...): each writes a Stock Ledger Entry, and only a rental Stock Entry may write
	one for On Rent. This reads the entry ERPNext is about to post; it never writes one."""
	on_rent = frappe.db.get_single_value("Rental Settings", "on_rent_warehouse")
	if not on_rent or sle.warehouse != on_rent:
		return
	if sle.voucher_type != "Stock Entry" or not frappe.db.get_value(
		"Stock Entry", sle.voucher_no, "rental_order"
	):
		frappe.throw(_("Only rental documents move stock in or out of {0}.").format(on_rent))


def validate_issue(doc, order):
	settings = get_settings()
	if doc.purpose != "Material Transfer":
		frappe.throw(_("Rental stock goes out as a Material Transfer."))
	if getdate(doc.posting_date) < getdate(order.start_date):
		frappe.throw(_("The rental starts on {0}; stock cannot go out before that.").format(order.start_date))

	if not order.account_customer:
		from rao_rental.rental.deposit import deposit_held

		if deposit_held(order.name) < order.deposit_amount:
			frappe.throw(_("Collect the deposit for {0} before the stock goes out.").format(order.name))

	lines = {line.name: line for line in order.items}
	already = ledger.issued(ledger.movements(order.name, exclude_stock_entry=doc.name))
	this_entry: dict = {}
	for row in doc.items:
		if row.s_warehouse != settings.yard_warehouse or row.t_warehouse != settings.on_rent_warehouse:
			frappe.throw(
				_("Row {0}: rental stock goes from {1} to {2}.").format(
					row.idx, settings.yard_warehouse, settings.on_rent_warehouse
				)
			)
		line = lines.get(row.rental_order_item)
		pieces = row_pieces(line) if line else {}
		if row.item_code not in pieces:
			frappe.throw(_("Row {0}: {1} is not booked on {2}.").format(row.idx, row.item_code, order.name))
		key = (line.name, row.item_code)
		this_entry[key] = this_entry.get(key, 0) + row.transfer_qty
		booked = line.qty * pieces[row.item_code]
		if already.get(key, 0) + this_entry[key] > booked + ledger.EPSILON:
			frappe.throw(
				_("Row {0}: {1} {2} booked, {3} already out.").format(
					row.idx, booked, row.item_code, already.get(key, 0)
				)
			)


def before_cancel(doc, method=None):
	if not doc.rental_order:
		return
	if doc.rental_movement == "Issue":
		# Without this entry, would the customer have returned more than ever went out?
		remaining = ledger.outstanding(ledger.movements(doc.rental_order, exclude_stock_entry=doc.name))
		if any(qty < -ledger.EPSILON for qty in remaining.values()):
			frappe.throw(_("Some of this stock has already come back. Cancel the Rental Return first."))
	elif frappe.db.get_value("Rental Return", doc.rental_return, "docstatus") != 2:
		frappe.throw(_("Cancel Rental Return {0} instead; it cancels this entry.").format(doc.rental_return))


def on_change(doc, method=None):
	"""After submit or cancel: recompute the order from the ledger."""
	if doc.rental_order:
		frappe.get_doc("Rental Order", doc.rental_order).refresh_state()
