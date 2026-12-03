from odoo import fields, models


class MdgAliExpressImage(models.Model):
    _name = "mdg.aliexpress.image"
    _description = "AliExpress product gallery image"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    image_1920 = fields.Image(string="Image", required=True, max_width=1920, max_height=1920)
    product_tmpl_id = fields.Many2one(
        "product.template",
        string="Product",
        required=True,
        ondelete="cascade",
        index=True,
    )
