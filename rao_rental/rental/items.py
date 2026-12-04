"""What a rentable item is made of, and what it costs."""

import frappe
from frappe import _


def get_pieces(item_code: str) -> dict[str, float]:
	"""Stock items in one unit of `item_code`, with their qty.

	A scaffold set is an ERPNext Product Bundle: one set = 10 frames + 12 braces + 18 planks.
	Anything else is just itself. Stock always moves as pieces; only booking and rent think in sets.
	"""
	bundle = frappe.db.get_value("Product Bundle", {"new_item_code": item_code, "disabled": 0})
	if not bundle:
		return {item_code: 1.0}
	pieces: dict[str, float] = {}
	for row in frappe.get_all("Product Bundle Item", filters={"parent": bundle}, fields=["item_code", "qty"]):
		pieces[row.item_code] = pieces.get(row.item_code, 0.0) + row.qty
	return pieces


def row_pieces(row) -> dict[str, float]:
	"""The pieces frozen on an order line at submit (not today's bundle, which may have changed)."""
	return frappe.parse_json(row.pieces) if row.pieces else get_pieces(row.item_code)


def get_rate(price_list: str, item_code: str, customer: str, on_date) -> float:
	"""Rate from ERPNext Item Price: a price for this customer beats the general price, and only
	prices valid on `on_date` count. Returns 0 if there is none."""
	rows = frappe.db.sql(
		"""
		select price_list_rate from `tabItem Price`
		where price_list = %(price_list)s and item_code = %(item_code)s
			and (customer = %(customer)s or ifnull(customer, '') = '')
			and ifnull(valid_from, '2000-01-01') <= %(on_date)s
			and ifnull(valid_upto, '2999-12-31') >= %(on_date)s
		order by ifnull(customer, '') = '', valid_from desc
		limit 1
		""",
		{"price_list": price_list, "item_code": item_code, "customer": customer, "on_date": on_date},
	)
	return rows[0][0] if rows else 0.0


def check_rentable(item_code: str):
	if not frappe.db.get_value("Item", item_code, "is_stock_item"):
		frappe.throw(_("{0} is not a stock item, so it cannot go out on rent.").format(item_code))
