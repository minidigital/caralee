from odoo import fields, models


class ProductProduct(models.Model):
    _inherit = "product.product"

    # The template form is shared with the variant form, so these names also
    # exist here and follow the product template.
    mdg_aliexpress_product_id = fields.Char(
        related="product_tmpl_id.mdg_aliexpress_product_id",
        readonly=False,
    )
    mdg_aliexpress_url = fields.Char(
        related="product_tmpl_id.mdg_aliexpress_url",
        readonly=False,
    )
    mdg_aliexpress_length_cm = fields.Float(
        related="product_tmpl_id.mdg_aliexpress_length_cm",
        readonly=False,
    )
    mdg_aliexpress_width_cm = fields.Float(
        related="product_tmpl_id.mdg_aliexpress_width_cm",
        readonly=False,
    )
    mdg_aliexpress_height_cm = fields.Float(
        related="product_tmpl_id.mdg_aliexpress_height_cm",
        readonly=False,
    )
    mdg_aliexpress_last_sync = fields.Datetime(
        related="product_tmpl_id.mdg_aliexpress_last_sync",
        readonly=True,
    )
    mdg_aliexpress_image_ids = fields.One2many(
        related="product_tmpl_id.mdg_aliexpress_image_ids",
        readonly=False,
    )
    mdg_aliexpress_sku_id = fields.Char(
        string="AliExpress SKU",
        index=True,
        copy=False,
        help="AliExpress sku_id linked to this variant.",
    )
    mdg_aliexpress_sku_attr = fields.Char(
        string="AliExpress SKU key",
        copy=False,
        help="AliExpress sku_attr value for this variant. Used to tell the SKUs apart.",
    )
    mdg_aliexpress_sku_code = fields.Char(
        string="AliExpress seller SKU",
        copy=False,
    )

    _sql_constraints = [
        (
            "mdg_aliexpress_sku_id_uniq",
            "unique(mdg_aliexpress_sku_id)",
            "This AliExpress SKU is already linked to an Odoo variant.",
        ),
    ]
