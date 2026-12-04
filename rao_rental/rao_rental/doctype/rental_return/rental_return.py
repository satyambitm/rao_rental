# Copyright (c) 2026, satyam kumar and contributors
# For license information, please see license.txt

"""The counter check-in. Staff count every piece against what went out: back good, back damaged,
or lost. Whatever they do not count stays out on the order as missing, visible on the day it
comes back instead of weeks later."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings
from rao_rental.rental import ledger


class RentalReturn(Document):
	def validate(self):
		ledger.lock_order(self.rental_order)
		order = frappe.get_doc("Rental Order", self.rental_order)
		if order.docstatus != 1:
			frappe.throw(_("Rental Order {0} is not submitted.").format(order.name))
		self.customer = order.customer
		lines = {line.name for line in order.items}

		# What was with the customer on the return date. A backdated return cannot bring back
		# stock that had not gone out yet...
		all_moves = ledger.movements(order.name)
		moves = [m for m in all_moves if getdate(m.posting_date) <= getdate(self.posting_date)]
		# ...nor what a later return already brought back.
		out_now = ledger.outstanding(all_moves)
		out = {key: min(qty, out_now.get(key, 0)) for key, qty in ledger.outstanding(moves).items()}
		serials_now = ledger.outstanding_serials(all_moves)
		serials_out = {
			key: serials & serials_now.get(key, set())
			for key, serials in ledger.outstanding_serials(moves).items()
		}
		counted: dict = defaultdict(float)

		self.total_charges = 0
		for row in self.items:
			if row.rental_order_item not in lines:
				frappe.throw(_("Row {0} is not a line of {1}.").format(row.idx, order.name))
			key = (row.rental_order_item, row.item_code)
			this_row = (row.qty_returned or 0) + (row.qty_damaged or 0) + (row.qty_lost or 0)
			if frappe.get_cached_value("Item", row.item_code, "has_serial_no"):
				if not row.serial_no or row.serial_no not in serials_out.get(key, set()):
					frappe.throw(
						_("Row {0}: serial {1} is not out on this order.").format(row.idx, row.serial_no)
					)
				if this_row > 1:
					frappe.throw(_("Row {0}: one serial number is one unit.").format(row.idx))
			row.qty_out = out.get(key, 0) - counted[key]
			counted[key] += this_row
			if counted[key] > out.get(key, 0) + ledger.EPSILON:
				frappe.throw(
					_("Row {0}: only {1} {2} were out on {3}.").format(
						row.idx, out.get(key, 0), row.item_code, self.posting_date
					)
				)
			row.qty_missing = row.qty_out - this_row
			self.total_charges += row.charge or 0

		if not any(counted.values()) and not self.total_charges:
			frappe.throw(_("Nothing was counted back, damaged, lost or charged."))

	def on_submit(self):
		self.make_stock_entries()
		frappe.get_doc("Rental Order", self.rental_order).refresh_state()

	def on_cancel(self):
		# Our docstatus is already 2 in the database, which is what lets these entries cancel.
		for name in frappe.get_all(
			"Stock Entry", filters={"rental_return": self.name, "docstatus": 1}, pluck="name"
		):
			frappe.get_doc("Stock Entry", name).cancel()
		frappe.get_doc("Rental Order", self.rental_order).refresh_state()

	def make_stock_entries(self):
		"""Back good -> Yard, back damaged -> Repair (one Material Transfer); lost -> written off to
		Rental Fleet Loss (a Material Issue). ERPNext posts the stock and the GL."""
		settings = get_settings()
		back = self.new_entry("Material Transfer", "Return")
		lost = self.new_entry("Material Issue", "Lost")
		for row in self.items:
			for entry, qty, target in (
				(back, row.qty_returned, settings.yard_warehouse),
				(back, row.qty_damaged, settings.repair_warehouse),
				(lost, row.qty_lost, None),
			):
				if not qty:
					continue
				entry.append(
					"items",
					{
						"item_code": row.item_code,
						"qty": qty,
						"s_warehouse": settings.on_rent_warehouse,
						"t_warehouse": target,
						"rental_order_item": row.rental_order_item,
						"serial_no": row.serial_no,
						"use_serial_batch_fields": 1 if row.serial_no else 0,
						"expense_account": settings.fleet_loss_account if entry is lost else None,
					},
				)
		for entry in (back, lost):
			if entry.items:
				entry.insert()
				entry.submit()

	def new_entry(self, entry_type, movement):
		entry = frappe.new_doc("Stock Entry")
		entry.stock_entry_type = entry_type
		entry.company = frappe.db.get_value("Rental Order", self.rental_order, "company")
		entry.posting_date = self.posting_date
		entry.set_posting_time = 1
		entry.rental_order = self.rental_order
		entry.rental_movement = movement
		entry.rental_return = self.name
		return entry


@frappe.whitelist()
def make_return(rental_order: str, posting_date: str | None = None):
	"""A draft Rental Return listing everything still out: one row per serial number, one row per
	bulk piece. Every count starts at 0 on purpose: staff count what is on the counter."""
	order = frappe.get_doc("Rental Order", rental_order)
	order.check_permission("read")
	moves = ledger.movements(order.name)
	serials = ledger.outstanding_serials(moves)

	doc = frappe.new_doc("Rental Return")
	doc.rental_order = order.name
	doc.customer = order.customer
	if posting_date:
		doc.posting_date = posting_date
	for (line, item_code), qty in sorted(ledger.outstanding(moves).items()):
		if qty <= ledger.EPSILON:
			continue
		if serials.get((line, item_code)):
			for serial in sorted(serials[(line, item_code)]):
				doc.append(
					"items",
					{"rental_order_item": line, "item_code": item_code, "serial_no": serial, "qty_out": 1},
				)
		else:
			doc.append("items", {"rental_order_item": line, "item_code": item_code, "qty_out": qty})
	if not doc.items:
		frappe.throw(_("Nothing is out on {0}.").format(order.name))
	return doc
