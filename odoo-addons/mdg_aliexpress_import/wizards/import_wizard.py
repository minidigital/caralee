import base64
import json

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..services import images as image_service
from ..services.background import (
    DEFAULT_WHITENESS_THRESHOLD,
    choose_main_index,
    needs_whitening,
    score_background,
    thumbnail_base64,
)
from ..services.images import ImageFetchError
from ..services.parse import ParseError, normalize_product, parse_product_id
from ..services.variants import plan_variants

LANGUAGES = {
    "EN", "RU", "PT", "ES", "FR", "ID", "IT", "TH", "JA", "AR", "VI", "TR",
    "DE", "HE", "KO", "NL", "PL", "MX", "CL", "IW", "IN",
}


class MdgAliExpressImportWizard(models.TransientModel):
    _name = "mdg.aliexpress.import.wizard"
    _description = "Import an AliExpress listing"

    state = fields.Selection(
        [("draft", "Listing"), ("preview", "Preview")],
        default="draft",
        required=True,
    )
    source = fields.Char(
        string="AliExpress URL or product ID",
        required=True,
    )

    @api.depends("source")
    def _compute_display_name(self):
        for wizard in self:
            wizard.display_name = wizard.source or "Import from AliExpress"
    categ_id = fields.Many2one(
        "product.category",
        string="Product category",
        required=True,
        default=lambda self: self.env.ref("product.product_category_all", raise_if_not_found=False),
    )
    ship_to_country = fields.Char(
        string="Ship to",
        required=True,
        default=lambda self: self.env["mdg.aliexpress.account"].default_ship_to(),
    )
    target_currency = fields.Char(
        string="Currency",
        required=True,
        default=lambda self: self.env["mdg.aliexpress.account"].default_currency(),
    )
    target_language = fields.Char(
        string="Language",
        required=True,
        default=lambda self: self.env["mdg.aliexpress.account"].default_language(),
    )
    apply_markup = fields.Boolean(
        string="Set a sales price from a markup",
        help="Leave this off to keep the sales price at 0.00. "
             "Sales prices in this company are GST-inclusive, so include GST in the "
             "markup or tick Add GST.",
    )
    markup_percent = fields.Float(string="Markup (%)")
    include_gst = fields.Boolean(string="Add GST to the sales price")
    gst_rate = fields.Float(string="GST (%)", default=10.0)
    assign_barcode = fields.Boolean(
        string="Assign next internal barcode",
        help="Fills an empty barcode with the next 9354134 number. "
             "That is one item reference past the highest existing code in the series, "
             "including archived products, with a new check digit. "
             "It does not restart at 9354134000001 or fill gaps below the highest code.",
    )
    import_mode = fields.Selection(
        [
            ("create", "Create a new product"),
            ("update", "Update the linked product"),
            ("link", "Link an existing product"),
        ],
        default="create",
        required=True,
    )
    existing_template_id = fields.Many2one("product.template", string="Already linked product", readonly=True)
    link_template_id = fields.Many2one(
        "product.template",
        string="Odoo product to link",
    )
    aliexpress_product_id = fields.Char(readonly=True)
    preview_name = fields.Char(string="Name", readonly=True)
    preview_url = fields.Char(string="Listing URL", readonly=True)
    preview_status = fields.Char(string="AliExpress status", readonly=True)
    preview_weight_kg = fields.Float(string="Weight (kg)", readonly=True)
    preview_dimensions = fields.Char(string="Package", readonly=True)
    preview_plan = fields.Char(string="Variants", compute="_compute_preview_plan")
    preview_note = fields.Text(string="Notes", readonly=True)
    preview_json = fields.Text(readonly=True)
    whiten_background = fields.Boolean(
        string="Put the main image on white",
        help="Ticked when no gallery photo has a plain white background. "
             "The product is cut out onto pure white. The original photo stays in the gallery. "
             "If removal is not available, the original photo is kept and the import continues.",
    )
    whiteness_threshold = fields.Float(string="White-background threshold", readonly=True)
    main_preview = fields.Image(string="Chosen main image", compute="_compute_main_preview")
    main_score = fields.Float(string="Background score", compute="_compute_main_preview")
    image_ids = fields.One2many(
        "mdg.aliexpress.import.wizard.image",
        "wizard_id",
        string="Gallery",
    )
    line_ids = fields.One2many(
        "mdg.aliexpress.import.wizard.line",
        "wizard_id",
        string="SKUs",
    )

    @api.depends("image_ids.is_main", "image_ids.score", "image_ids.image_128")
    def _compute_main_preview(self):
        for wizard in self:
            main = wizard.image_ids.filtered("is_main")[:1]
            wizard.main_preview = main.image_128 if main else False
            wizard.main_score = main.score if main else 0.0

    @api.depends("line_ids.selected", "preview_json")
    def _compute_preview_plan(self):
        for wizard in self:
            wizard.preview_plan = wizard._plan_message()

    def _plan_message(self):
        self.ensure_one()
        if not self.preview_json:
            return ""
        try:
            normalized = json.loads(self.preview_json)
        except json.JSONDecodeError:
            return ""
        selected = set(self.line_ids.filtered("selected").mapped("sku_id"))
        skus = [sku for sku in normalized.get("skus") or [] if sku.get("sku_id") in selected]
        if not skus:
            return "Select at least one SKU. Nothing is created until you confirm."
        plan = plan_variants(skus)
        if plan["mode"] == "none":
            return "One SKU, with no colour or size, will be a single product variant."
        names = ", ".join(
            "%s (%s)" % (spec["name"], ", ".join(spec["values"]))
            for spec in plan["attributes"]
        )
        message = "Odoo attributes: %s." % names
        if plan.get("warning"):
            message = "%s %s" % (message, plan["warning"])
        return message

    def action_fetch(self):
        self.ensure_one()
        self._check_request_options()
        try:
            product_id = parse_product_id(self.source)
        except ParseError as exc:
            raise UserError(str(exc)) from exc
        payload = self.env["mdg.aliexpress.account"].fetch_product(
            product_id,
            self.ship_to_country.strip().upper(),
            self.target_currency.strip().upper(),
            self.target_language.strip().upper(),
        )
        try:
            normalized = normalize_product(payload, product_id)
        except ParseError as exc:
            raise UserError(str(exc)) from exc
        for sku in normalized["skus"]:
            if not sku.get("currency"):
                sku["currency"] = self.target_currency.strip().upper()
        if not normalized.get("currency"):
            normalized["currency"] = self.target_currency.strip().upper()
        self._load_preview(normalized)
        return self._reopen()

    def action_back(self):
        self.ensure_one()
        self.state = "draft"
        return self._reopen()

    def action_select_all(self):
        self.line_ids.write({"selected": True})
        return self._reopen()

    def action_select_none(self):
        self.line_ids.write({"selected": False})
        return self._reopen()

    def action_confirm(self):
        self.ensure_one()
        if self.state != "preview" or not self.preview_json:
            raise UserError("Fetch a preview before creating a product.")
        self._check_price_options()
        selected = self.line_ids.filtered("selected")
        if not selected:
            raise UserError("Select at least one AliExpress SKU.")
        if self.import_mode == "link" and not self.link_template_id:
            raise UserError("Choose the Odoo product to link.")
        try:
            normalized = json.loads(self.preview_json)
        except json.JSONDecodeError as exc:
            raise UserError("The preview could not be read. Fetch the listing again.") from exc
        template_id = False
        if self.import_mode == "update":
            template_id = self.existing_template_id.id
        elif self.import_mode == "link":
            template_id = self.link_template_id.id
        template = self.env["mdg.aliexpress.product.importer"].import_listing(normalized, {
            "mode": self.import_mode,
            "categ_id": self.categ_id.id,
            "template_id": template_id,
            "selected_sku_ids": selected.mapped("sku_id"),
            "apply_markup": self.apply_markup,
            "markup_percent": self.markup_percent,
            "include_gst": self.include_gst if self.apply_markup else False,
            "gst_rate": self.gst_rate,
            "assign_barcode": self.assign_barcode,
            "currency": self.target_currency.strip().upper(),
            "main_image_url": (self.image_ids.filtered("is_main")[:1].url or False),
            "whiten_background": bool(self.whiten_background),
        })
        return {
            "type": "ir.actions.act_window",
            "name": template.display_name,
            "res_model": "product.template",
            "res_id": template.id,
            "view_mode": "form",
            "target": "current",
        }

    def _load_preview(self, normalized):
        product_id = normalized["product_id"]
        template = self.env["product.template"].search([
            ("mdg_aliexpress_product_id", "=", product_id),
        ], limit=1)
        commands = [(5, 0, 0)]
        sku_templates = set()
        only_one = len(normalized["skus"]) == 1
        for sku in normalized["skus"]:
            variant = self.env["product.product"].search([
                ("mdg_aliexpress_sku_id", "=", sku["sku_id"]),
            ], limit=1)
            warning = False
            if variant and template and variant.product_tmpl_id != template:
                warning = "SKU %s is already on %s." % (sku["sku_id"], variant.display_name)
            elif variant and not template:
                warning = "SKU %s is already on %s." % (sku["sku_id"], variant.display_name)
                sku_templates.add(variant.product_tmpl_id.id)
            elif variant:
                warning = "Already linked. Update will refresh this variant."
            stock = sku.get("stock")
            if stock is None:
                stock_note = "Not imported."
            else:
                stock_note = "Not imported. AliExpress shows %s available." % stock
            commands.append((0, 0, {
                "selected": only_one,
                "sku_id": sku["sku_id"],
                "attribute_display": sku.get("label") or sku["sku_id"],
                "price": sku.get("price") or 0.0,
                "currency": sku.get("currency") or normalized.get("currency") or "",
                "stock_note": stock_note,
                "existing_product_id": variant.id if variant else False,
                "duplicate_warning": warning or False,
            }))
        notes = list(normalized.get("warnings") or [])
        if normalized.get("status") and normalized["status"] != "onSelling":
            notes.append("AliExpress status is %s." % normalized["status"])
        mode = "create"
        link_template = self.env["product.template"]
        if template:
            mode = "update"
            link_template = template
            notes.append(
                "This listing is already linked to %s. Update it, or link a different product. "
                "Creating another product is blocked." % template.display_name
            )
        elif len(sku_templates) == 1:
            mode = "link"
            link_template = self.env["product.template"].browse(next(iter(sku_templates)))
            notes.append(
                "A SKU is already linked to %s. Link that product, or update it, "
                "instead of creating a new one." % link_template.display_name
            )
        elif len(sku_templates) > 1:
            mode = "link"
            notes.append(
                "SKUs in this listing are already linked to more than one Odoo product. "
                "Pick the product to link, or update those products separately."
            )
        notes.append(
            "No on-hand stock is created. The sales price stays 0.00 unless you tick a markup. "
            "The barcode stays empty unless you tick the internal barcode."
        )
        image_values = self._score_gallery(normalized.get("image_urls") or [])
        notes.extend(image_values.pop("notes"))
        self.write({
            "state": "preview",
            "aliexpress_product_id": product_id,
            "preview_json": json.dumps(normalized),
            "preview_name": normalized["name"],
            "preview_url": normalized["url"],
            "preview_status": normalized.get("status") or "",
            "preview_weight_kg": normalized.get("weight_kg") or 0.0,
            "preview_dimensions": _format_dimensions(normalized),
            "existing_template_id": template.id if template else False,
            "link_template_id": link_template.id if link_template else False,
            "import_mode": mode,
            "line_ids": commands,
            "preview_note": "\n".join(notes),
            **image_values,
        })

    def _score_gallery(self, urls):
        threshold = _whiteness_threshold(self.env)
        scored = []
        notes = []
        for url in urls:
            try:
                encoded = image_service.fetch_image(url)
                raw = base64.b64decode(encoded)
                score = score_background(raw)
                thumb = thumbnail_base64(raw)
            except ImageFetchError as exc:
                notes.append("Image skipped: %s" % exc)
                continue
            except Exception:
                notes.append("Image skipped: it could not be read.")
                continue
            if not thumb:
                notes.append("Image skipped: it could not be read.")
                continue
            scored.append((url, score, thumb))
        best = choose_main_index([item[1] for item in scored])
        commands = [(5, 0, 0)]
        for index, (url, score, thumb) in enumerate(scored):
            commands.append((0, 0, {
                "sequence": index,
                "url": url,
                "score": score,
                "is_main": index == best,
                "image_128": thumb,
            }))
        whiten = needs_whitening(scored[best][1] if best is not None else None, threshold)
        if scored and whiten:
            notes.append(
                "No image reaches the white-background threshold of %s (best score %s). "
                "White background is ticked. Untick it to keep the photo as it is."
                % (threshold, scored[best][1])
            )
        elif scored:
            notes.append(
                "Main image background score %s (threshold %s)."
                % (scored[best][1], threshold)
            )
        return {
            "notes": notes,
            "image_ids": commands,
            "whiten_background": whiten,
            "whiteness_threshold": threshold,
        }

    def _check_request_options(self):
        country = (self.ship_to_country or "").strip().upper()
        currency = (self.target_currency or "").strip().upper()
        language = (self.target_language or "").strip().upper()
        if len(country) != 2 or not country.isalpha():
            raise UserError("Ship-to country must be a 2-letter code such as AU.")
        if len(currency) != 3 or not currency.isalpha():
            raise UserError("Currency must be a 3-letter code such as AUD.")
        if language not in LANGUAGES:
            raise UserError("Language must be an AliExpress code such as EN.")
        self.ship_to_country = country
        self.target_currency = currency
        self.target_language = language
        self._check_price_options()

    def _check_price_options(self):
        if self.apply_markup and self.markup_percent < 0:
            raise UserError("Markup percent cannot be negative. Leave the markup off to keep the sales price at 0.00.")
        if self.apply_markup and self.markup_percent > 10000:
            raise UserError("Markup percent is too large.")
        if self.include_gst and self.gst_rate < 0:
            raise UserError("GST percent cannot be negative.")

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "current",
        }


class MdgAliExpressImportWizardImage(models.TransientModel):
    _name = "mdg.aliexpress.import.wizard.image"
    _description = "AliExpress gallery image"
    _order = "sequence, id"

    wizard_id = fields.Many2one(
        "mdg.aliexpress.import.wizard",
        required=True,
        ondelete="cascade",
    )
    sequence = fields.Integer(default=10)
    url = fields.Char(readonly=True)
    score = fields.Float(string="Background score", readonly=True, digits=(16, 2))
    is_main = fields.Boolean(string="Main image", readonly=True)
    image_128 = fields.Image(string="Preview", max_width=128, max_height=128)

    def action_use_as_main(self):
        self.ensure_one()
        (self.wizard_id.image_ids - self).write({"is_main": False})
        self.is_main = True
        return self.wizard_id._reopen()


class MdgAliExpressImportWizardLine(models.TransientModel):
    _name = "mdg.aliexpress.import.wizard.line"
    _description = "AliExpress SKU to import"
    _order = "id"

    wizard_id = fields.Many2one(
        "mdg.aliexpress.import.wizard",
        required=True,
        ondelete="cascade",
    )
    selected = fields.Boolean(default=False)
    sku_id = fields.Char(string="SKU", readonly=True)
    attribute_display = fields.Char(string="Attributes", readonly=True)
    price = fields.Float(string="AliExpress price", readonly=True, digits="Product Price")
    currency = fields.Char(readonly=True)
    stock_note = fields.Char(string="Stock", readonly=True)
    existing_product_id = fields.Many2one("product.product", string="Linked variant", readonly=True)
    duplicate_warning = fields.Char(string="Duplicate", readonly=True)


def _whiteness_threshold(env):
    raw = env["ir.config_parameter"].sudo().get_param("mdg_aliexpress_import.whiteness_threshold")
    if raw in (None, False, ""):
        return DEFAULT_WHITENESS_THRESHOLD
    try:
        return float(raw)
    except (TypeError, ValueError):
        return DEFAULT_WHITENESS_THRESHOLD


def _format_dimensions(normalized):
    parts = []
    for key, label in (("length_cm", "L"), ("width_cm", "W"), ("height_cm", "H")):
        value = normalized.get(key)
        if value:
            parts.append("%s %s cm" % (label, value))
    return " x ".join(parts)
