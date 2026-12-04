# Copyright (c) 2026, satyam kumar and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class RentalSettings(Document):
	def validate(self):
		warehouses = (self.yard_warehouse, self.on_rent_warehouse, self.repair_warehouse)
		if len(set(warehouses)) != 3:
			frappe.throw(_("Yard, On Rent and Repair must be three different warehouses."))
		for warehouse in warehouses:
			if frappe.db.get_value("Warehouse", warehouse, "company") != self.company:
				frappe.throw(_("Warehouse {0} does not belong to {1}.").format(warehouse, self.company))

		# The deposit is money Rao owes back, so it must sit in a liability account.
		self.check_account(self.deposit_account, "Liability")
		self.check_account(self.fleet_loss_account, "Expense")

		for item in (self.rent_item, self.charge_item):
			if frappe.db.get_value("Item", item, "is_stock_item"):
				frappe.throw(
					_("{0} must be a non-stock (service) item: rent never moves stock.").format(item)
				)

	def check_account(self, account, root_type):
		company, actual_root, is_group = frappe.db.get_value(
			"Account", account, ["company", "root_type", "is_group"]
		)
		if company != self.company or actual_root != root_type or is_group:
			frappe.throw(
				_("{0} must be a {1} ledger account of {2}.").format(account, root_type, self.company)
			)


def get_settings():
	"""Rental Settings, checked to be filled in. Every rental document reads its accounts from here."""
	settings = frappe.get_cached_doc("Rental Settings")
	if not settings.company:
		frappe.throw(_("Set up Rental Settings first."))
	return settings
