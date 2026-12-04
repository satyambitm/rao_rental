"""Shared fixtures: a small fleet in the yard, a walk-in and a contractor, and helpers.

The fleet is committed once (like ERPNext's own test records); each test then rolls back
to it, so tests never see each other's rentals.
"""

import frappe
from frappe.tests import IntegrationTestCase

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings

STOCK_DATE = "2026-05-01"
WALK_IN = "Walk-in Ravi"
CONTRACTOR = "Deshmukh Builders"

# code: (serial numbers or qty, daily, weekly)
FLEET = {
	"GEN-5KVA": (["GEN-5KVA-001", "GEN-5KVA-002"], 1000, 5000),
	"DRILL": (["DRILL-001", "DRILL-002", "DRILL-003"], 100, 500),
	"FRAME": (40, 10, 50),
	"BRACE": (48, 5, 25),
	"PLANK": (72, 5, 25),
}
SET = "SCAFFOLD-SET"  # 10 frames + 12 braces + 18 planks, 4 sets in the yard
SET_RATES = (300, 1500)
VALUATION = {"GEN-5KVA": 40000, "DRILL": 3000, "FRAME": 800, "BRACE": 300, "PLANK": 500}


class RentalTestCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_fleet()
		frappe.db.commit()  # nosemgrep: fixtures shared by every test, rolled back to in tearDown
		cls.settings = get_settings()

	def tearDown(self):
		frappe.db.rollback()
		frappe.local.future_sle = {}  # ERPNext caches future stock entries per request
		frappe.clear_document_cache("Rental Settings", "Rental Settings")


def make_fleet():
	settings = get_settings()
	for name, account in ((WALK_IN, 0), (CONTRACTOR, 1)):
		if not frappe.db.exists("Customer", name):
			frappe.get_doc(
				{"doctype": "Customer", "customer_name": name, "rental_account_customer": account}
			).insert()

	for code, (stock, daily, weekly) in FLEET.items():
		if frappe.db.exists("Item", code):
			set_prices(code, daily, weekly)
			continue
		serials = stock if isinstance(stock, list) else None
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"has_serial_no": 1 if serials else 0,
				"valuation_rate": VALUATION[code],
			}
		).insert()
		set_prices(code, daily, weekly)
		receive(code, serials or stock, settings.yard_warehouse)

	if not frappe.db.exists("Item", SET):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": SET,
				"item_group": "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 0,
			}
		).insert()
		frappe.get_doc(
			{
				"doctype": "Product Bundle",
				"new_item_code": SET,
				"items": [
					{"item_code": "FRAME", "qty": 10},
					{"item_code": "BRACE", "qty": 12},
					{"item_code": "PLANK", "qty": 18},
				],
			}
		).insert()
		set_prices(SET, *SET_RATES)


def set_prices(item_code, daily, weekly):
	settings = get_settings()
	for price_list, rate in ((settings.daily_price_list, daily), (settings.weekly_price_list, weekly)):
		if frappe.db.exists("Item Price", {"price_list": price_list, "item_code": item_code}):
			continue
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"price_list": price_list,
				"item_code": item_code,
				"price_list_rate": rate,
				"valid_from": "2026-01-01",  # the default is today, after the test dates
			}
		).insert()


def receive(item_code, stock, warehouse):
	serials = stock if isinstance(stock, list) else None
	entry = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": "Material Receipt",
			"company": get_settings().company,
			"posting_date": STOCK_DATE,
			"set_posting_time": 1,
			"items": [
				{
					"item_code": item_code,
					"qty": len(serials) if serials else stock,
					"t_warehouse": warehouse,
					"basic_rate": VALUATION[item_code],
					"serial_no": "\n".join(serials) if serials else None,
					"use_serial_batch_fields": 1 if serials else 0,
				}
			],
		}
	)
	entry.insert()
	entry.submit()


def make_order(
	customer=WALK_IN,
	items=(("GEN-5KVA", 1),),
	start="2026-06-05",
	end="2026-06-08",
	deposit=None,
	submit=True,
):
	order = frappe.get_doc(
		{
			"doctype": "Rental Order",
			"customer": customer,
			"start_date": start,
			"end_date": end,
			"deposit_amount": (2000 if customer == WALK_IN else 0) if deposit is None else deposit,
			"items": [{"item_code": code, "qty": qty} for code, qty in items],
		}
	)
	order.insert()
	if submit:
		order.submit()
	return order


def issue(order, posting_date=None, serials=None):
	"""Send everything booked on `order` out of the yard. `serials` overrides the pre-filled ones."""
	from rao_rental.rao_rental.doctype.rental_order.rental_order import make_issue

	entry = make_issue(order.name, posting_date or order.start_date)
	if serials:
		for row in entry.items:
			if row.item_code in serials:
				row.serial_no = "\n".join(serials[row.item_code])
	entry.insert()
	entry.submit()
	return entry


def stock_qty(item_code, warehouse):
	return frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty") or 0


def gl_balance(account):
	"""Debit minus credit on an account, from ERPNext's GL."""
	return frappe.db.sql(
		"select ifnull(sum(debit - credit), 0) from `tabGL Entry` where account = %s and is_cancelled = 0",
		account,
	)[0][0]


def stock_account():
	return frappe.get_cached_value("Company", get_settings().company, "default_inventory_account")


def return_items(order, posting_date, counts=None, all_back=False):
	"""Submit a Rental Return. `counts` maps item code (or serial) to dict(returned/damaged/lost/found/charge).
	all_back=True counts everything back in good shape."""
	from rao_rental.rao_rental.doctype.rental_return.rental_return import make_return

	doc = make_return(order.name, posting_date)
	for row in doc.items:
		count = (counts or {}).get(row.serial_no or row.item_code, {})
		if row.qty_lost_before:  # a piece written off earlier: it can only be found
			row.qty_found = count.get("found", 0)
			row.charge = count.get("charge", 0) if row.qty_found else 0
			continue
		row.qty_returned = count.get("returned", row.qty_out if all_back else 0)
		row.qty_damaged = count.get("damaged", 0)
		row.qty_lost = count.get("lost", 0)
		row.charge = count.get("charge", 0)
	doc.insert()
	doc.submit()
	return doc


def status(order):
	return frappe.db.get_value("Rental Order", order.name, "status")


def bill(order, upto, submit=True):
	"""Make (and submit) the invoices for `order` up to `upto`; returns the Sales Invoice docs."""
	from rao_rental.rental.billing import make_invoice

	invoices = [frappe.get_doc("Sales Invoice", name) for name in make_invoice(order.name, upto)]
	if submit:
		for invoice in invoices:
			invoice.submit()
	return invoices


def extend(order, new_end_date):
	doc = frappe.get_doc(
		{"doctype": "Rental Extension", "rental_order": order.name, "new_end_date": new_end_date}
	)
	doc.insert()
	doc.submit()
	return doc
