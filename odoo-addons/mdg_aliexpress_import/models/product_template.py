from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    mdg_aliexpress_product_id = fields.Char(
        string="AliExpress product ID",
        index=True,
        copy=False,
        help="Numeric AliExpress product id for this listing.",
    )
    mdg_aliexpress_url = fields.Char(string="AliExpress URL", copy=False)
    mdg_aliexpress_length_cm = fields.Float(string="Package length (cm)", digits=(16, 2))
    mdg_aliexpress_width_cm = fields.Float(string="Package width (cm)", digits=(16, 2))
    mdg_aliexpress_height_cm = fields.Float(string="Package height (cm)", digits=(16, 2))
    mdg_aliexpress_last_sync = fields.Datetime(string="AliExpress last import", copy=False)
    mdg_aliexpress_image_ids = fields.One2many(
        "mdg.aliexpress.image",
        "product_tmpl_id",
        string="AliExpress gallery",
    )
    mdg_aliexpress_sku_id = fields.Char(
        string="AliExpress SKU",
        compute="_compute_mdg_aliexpress_sku_id",
        inverse="_set_mdg_aliexpress_sku_id",
        help="Shown when the product has a single variant.",
    )

    _sql_constraints = [
        (
            "mdg_aliexpress_product_id_uniq",
            "unique(mdg_aliexpress_product_id)",
            "This AliExpress product is already linked to an Odoo product.",
        ),
    ]

    def _compute_mdg_aliexpress_sku_id(self):
        self._compute_template_field_from_variant_field("mdg_aliexpress_sku_id")

    def _set_mdg_aliexpress_sku_id(self):
        self._set_product_variant_field("mdg_aliexpress_sku_id")
