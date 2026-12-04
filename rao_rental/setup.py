"""Install-time setup: custom fields on ERPNext doctypes, default masters, and the test site bootstrap."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

# Links from ERPNext's own documents back to the rental. Every number on a Rental Order is
# computed by following these links, so they are the backbone of the app.
CUSTOM_FIELDS = {
	"Customer": [
		{
			"fieldname": "rental_account_customer",
			"fieldtype": "Check",
			"label": "Rental Account Customer",
			"description": "Contractor with an account: no deposit, billed monthly.",
			"insert_after": "customer_group",
		},
	],
	"Stock Entry": [
		{
			"fieldname": "rental_order",
			"fieldtype": "Link",
			"label": "Rental Order",
			"options": "Rental Order",
			"insert_after": "stock_entry_type",
			"search_index": 1,
		},
		{
			"fieldname": "rental_movement",
			"fieldtype": "Select",
			"label": "Rental Movement",
			"options": "\nIssue\nReturn\nLost\nFound",
			"insert_after": "rental_order",
			"depends_on": "rental_order",
		},
		{
			"fieldname": "rental_return",
			"fieldtype": "Link",
			"label": "Rental Return",
			"options": "Rental Return",
			"insert_after": "rental_movement",
			"read_only": 1,
			"depends_on": "rental_return",
		},
	],
	"Stock Entry Detail": [
		{
			"fieldname": "rental_order_item",
			"fieldtype": "Data",
			"label": "Rental Order Item",
			"insert_after": "t_warehouse",
			"read_only": 1,
		},
	],
	"Sales Invoice": [
		{
			"fieldname": "rental_order",
			"fieldtype": "Link",
			"label": "Rental Order",
			"options": "Rental Order",
			"insert_after": "customer",
			"search_index": 1,
		},
		{
			"fieldname": "rental_billed_upto",
			"fieldtype": "Date",
			"label": "Rent Billed Up To",
			"insert_after": "rental_order",
			"read_only": 1,
			"depends_on": "rental_order",
		},
	],
	"Sales Invoice Item": [
		{
			"fieldname": "rental_order_item",
			"fieldtype": "Data",
			"label": "Rental Order Item",
			"insert_after": "item_name",
			"read_only": 1,
		},
		{
			"fieldname": "rental_return",
			"fieldtype": "Link",
			"label": "Rental Return",
			"options": "Rental Return",
			"insert_after": "rental_order_item",
			"read_only": 1,
		},
	],
	"Journal Entry": [
		{
			"fieldname": "rental_order",
			"fieldtype": "Link",
			"label": "Rental Order",
			"options": "Rental Order",
			"insert_after": "voucher_type",
			"search_index": 1,
		},
	],
}


def after_install():
	create_custom_fields(CUSTOM_FIELDS, update=True)


def after_migrate():
	create_custom_fields(CUSTOM_FIELDS, update=True)


def setup_defaults(company: str):
	"""Create the warehouses, accounts, service items and price lists the app needs, and fill
	Rental Settings. Safe to run again.

	bench --site <site> execute rao_rental.setup.setup_defaults --kwargs "{'company': 'Rao Tool Hire'}"
	"""
	abbr = frappe.get_cached_value("Company", company, "abbr")

	def group(name):
		return f"{name} - {abbr}"

	settings = frappe.get_single("Rental Settings")
	settings.company = company
	settings.yard_warehouse = _warehouse("Yard", company)
	settings.on_rent_warehouse = _warehouse("On Rent", company)
	settings.repair_warehouse = _warehouse("Repair", company)
	settings.deposit_account = _account("Customer Security Deposits", group("Current Liabilities"), company)
	settings.fleet_loss_account = _account("Rental Fleet Loss", group("Indirect Expenses"), company)
	settings.rent_item = _service_item(
		"RENTAL-CHARGES",
		"Rental Charges",
		company,
		_account("Rental Income", group("Direct Income"), company),
	)
	settings.charge_item = _service_item(
		"RENTAL-DAMAGE",
		"Damage and Loss Charges",
		company,
		_account("Damage Recovery", group("Indirect Income"), company),
	)
	currency = frappe.get_cached_value("Company", company, "default_currency")
	settings.daily_price_list = _price_list("Rental Daily", currency)
	settings.weekly_price_list = _price_list("Rental Weekly", currency)
	settings.save()

	# Generators and tools are tracked by serial number. ERPNext v16 ships with serial numbers
	# switched off, and we use the plain Serial No field on stock rows (ERPNext makes the
	# Serial and Batch Bundle from it on submit).
	stock_settings = frappe.get_single("Stock Settings")
	stock_settings.enable_serial_and_batch_no_for_item = 1
	stock_settings.use_serial_batch_fields = 1
	stock_settings.save()


def _warehouse(name, company):
	abbr = frappe.get_cached_value("Company", company, "abbr")
	if not frappe.db.exists("Warehouse", f"{name} - {abbr}"):
		frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": name,
				"company": company,
				"parent_warehouse": f"All Warehouses - {abbr}",
			}
		).insert()
	return f"{name} - {abbr}"


def _account(name, parent, company):
	abbr = frappe.get_cached_value("Company", company, "abbr")
	if not frappe.db.exists("Account", f"{name} - {abbr}"):
		frappe.get_doc(
			{"doctype": "Account", "account_name": name, "parent_account": parent, "company": company}
		).insert()
	return f"{name} - {abbr}"


def _service_item(item_code, item_name, company, income_account):
	if not frappe.db.exists("Item", item_code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": item_code,
				"item_name": item_name,
				"item_group": "Services" if frappe.db.exists("Item Group", "Services") else "All Item Groups",
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"include_item_in_manufacturing": 0,
				"item_defaults": [{"company": company, "income_account": income_account}],
			}
		).insert()
	return item_code


def _price_list(name, currency):
	if not frappe.db.exists("Price List", name):
		frappe.get_doc(
			{"doctype": "Price List", "price_list_name": name, "selling": 1, "currency": currency}
		).insert()
	return name


def before_tests():
	"""ERPNext v16 has no before_tests hook of its own, so on a fresh site nothing runs the setup
	wizard before our tests. Do it here, then create the rental masters."""
	from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

	frappe.clear_cache()
	if not frappe.is_setup_complete():
		setup_complete(
			{
				"language": "English",
				"country": "India",
				"timezone": "Asia/Kolkata",
				"currency": "INR",
				"company_name": "Rao Tool Hire",
				"company_abbr": "RTH",
				"chart_of_accounts": "Standard",
				"fy_start_date": "2026-04-01",
				"fy_end_date": "2027-03-31",
			}
		)
	company = frappe.defaults.get_global_default("company") or frappe.get_all("Company", pluck="name")[0]
	setup_defaults(company)
	frappe.db.commit()  # nosemgrep: the test runner reads these from a fresh transaction
