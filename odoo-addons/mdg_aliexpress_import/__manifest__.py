{
    "name": "AliExpress Product Import",
    "version": "17.0.1.0.0",
    "category": "Inventory/Purchase",
    "summary": "Turn an AliExpress listing into an Odoo product",
    "description": """
Import an AliExpress listing into Odoo 17 Community.

A user pastes a listing URL or product ID, previews the AliExpress data,
chooses which SKUs to keep, and creates or updates an Odoo product.
""",
    "author": "Orange Technology Group",
    "website": "https://erp.minidigital.com.au",
    "license": "LGPL-3",
    "depends": [
        "product",
        "stock",
        "purchase",
    ],
    "data": [
        "security/ir.model.access.csv",
        "views/res_config_settings_views.xml",
        "views/product_views.xml",
        "views/import_wizard_views.xml",
        "views/menu.xml",
    ],
    "installable": True,
    "application": False,
}
