from odoo import fields, models


class ProductSupplierinfo(models.Model):
    _inherit = "product.supplierinfo"

    mdg_aliexpress_url = fields.Char(string="AliExpress URL")
