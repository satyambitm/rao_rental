"""Do the yard and the books agree? Three checks, each comparing ERPNext's own ledgers with what
the rental orders say. Every difference should be 0; the tests assert it after every step."""

from collections import defaultdict

import frappe
from frappe.utils import flt

from rao_rental.rao_rental.doctype.rental_settings.rental_settings import get_settings
from rao_rental.rental import ledger
from rao_rental.rental.deposit import deposit_held


def reconcile() -> dict:
	settings = get_settings()
	orders = frappe.get_all("Rental Order", filters={"docstatus": 1}, pluck="name")

	# 1. Stock: what the stock ledger has in On Rent vs what the orders say customers have.
	out_per_orders: dict[str, float] = defaultdict(float)
	for order in orders:
		for (_line, item_code), qty in ledger.outstanding(ledger.movements(order)).items():
			out_per_orders[item_code] += qty
	bins = defaultdict(dict)
	for row in frappe.get_all(
		"Bin",
		filters={
			"warehouse": [
				"in",
				[settings.yard_warehouse, settings.on_rent_warehouse, settings.repair_warehouse],
			]
		},
		fields=["item_code", "warehouse", "actual_qty"],
	):
		bins[row.item_code][row.warehouse] = row.actual_qty
	items = []
	for item_code in sorted(set(bins) | set(out_per_orders)):
		on_rent = bins[item_code].get(settings.on_rent_warehouse, 0)
		items.append(
			frappe._dict(
				item_code=item_code,
				yard=bins[item_code].get(settings.yard_warehouse, 0),
				repair=bins[item_code].get(settings.repair_warehouse, 0),
				on_rent=on_rent,
				out_per_orders=out_per_orders[item_code],
				difference=flt(on_rent - out_per_orders[item_code], 6),
			)
		)

	# 2. Deposits: the liability account's balance vs the deposits the orders say Rao holds.
	deposit_gl = -_gl_balance(settings.deposit_account)
	deposits_per_orders = sum(deposit_held(order) for order in orders)

	# 3. Stock value: the stock account in the GL vs the value in the stock ledger.
	company = settings.company
	stock_account = frappe.get_cached_value("Company", company, "default_inventory_account")
	stock_gl = _gl_balance(stock_account)
	stock_ledger_value = flt(
		frappe.db.sql(
			"""select sum(b.stock_value) from `tabBin` b join `tabWarehouse` w on w.name = b.warehouse
			where w.company = %s and ifnull(w.account, '') in ('', %s)""",
			(company, stock_account),
		)[0][0]
	)

	return frappe._dict(
		stock_rows=items,
		deposit_gl=flt(deposit_gl, 2),
		deposits_per_orders=flt(deposits_per_orders, 2),
		deposit_difference=flt(deposit_gl - deposits_per_orders, 2),
		stock_gl=flt(stock_gl, 2),
		stock_ledger_value=flt(stock_ledger_value, 2),
		stock_value_difference=flt(stock_gl - stock_ledger_value, 2),
	)


def _gl_balance(account):
	return flt(
		frappe.db.sql(
			"select sum(debit - credit) from `tabGL Entry` where account = %s and is_cancelled = 0", account
		)[0][0]
	)
