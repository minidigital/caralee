"""Create and update Odoo products from a normalized AliExpress listing.

No stock move or quant is created. Sale prices stay at 0 unless the user
opts into a markup. Barcodes stay empty unless the user opts into the
internal 9354134 series.
"""

import base64
import html
import logging

from markupsafe import Markup
from psycopg2 import IntegrityError

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from ..services import images as image_service
from ..services.background import prepare_main_image
from ..services.barcode import PREFIX, next_internal_barcode
from ..services.images import ImageFetchError
from ..services.variants import plan_variants

_logger = logging.getLogger(__name__)
VENDOR_NAME = "AliExpress"


class MdgAliExpressProductImporter(models.AbstractModel):
    _name = "mdg.aliexpress.product.importer"
    _description = "AliExpress listing importer"

    def import_listing(self, normalized, options):
        mode = options["mode"]
        selected_ids = {str(sku_id) for sku_id in options.get("selected_sku_ids") or []}
        skus = [sku for sku in normalized.get("skus") or [] if str(sku.get("sku_id")) in selected_ids]
        if not selected_ids or not skus:
            raise UserError("Select at least one AliExpress SKU.")
        if len(skus) != len(selected_ids):
            raise UserError("One of the selected SKUs is no longer in the preview. Fetch the listing again.")
        for sku in skus:
            if not sku.get("currency"):
                sku["currency"] = options.get("currency")
        plan = plan_variants(skus)
        product_id = str(normalized["product_id"])
        existing = self.env["product.template"].search([
            ("mdg_aliexpress_product_id", "=", product_id),
        ], limit=1)
        template = self.env["product.template"].browse(options.get("template_id") or False).exists()
        if mode == "create":
            if existing:
                raise UserError(
                    "This AliExpress product is already linked to %s. Update that product "
                    "or link this listing to it, instead of creating another one."
                    % existing.display_name
                )
            self._ensure_skus_free(skus)
            template = self._create_template(normalized, options)
            self._apply_attributes(template, plan)
        elif mode == "update":
            if not template:
                template = existing
            if not template:
                raise UserError("There is no linked Odoo product to update.")
            if existing and existing != template:
                raise UserError(
                    "This AliExpress product is already linked to %s." % existing.display_name
                )
            if template.mdg_aliexpress_product_id and template.mdg_aliexpress_product_id != product_id:
                raise UserError("That product is already linked to a different AliExpress listing.")
            self._write_template_content(template, normalized, options, overwrite=True)
            self._prepare_update_attributes(template, plan)
        elif mode == "link":
            if not template:
                raise UserError("Choose the Odoo product to link.")
            if existing and existing != template:
                raise UserError(
                    "This AliExpress product is already linked to %s." % existing.display_name
                )
            if template.mdg_aliexpress_product_id and template.mdg_aliexpress_product_id != product_id:
                raise UserError("That product is already linked to a different AliExpress listing.")
            template.mdg_aliexpress_product_id = product_id
            template.mdg_aliexpress_url = normalized.get("url")
            self._write_dimensions(template, normalized, overwrite=False)
        else:
            raise UserError("Choose whether to create, update or link the product.")

        if mode == "link":
            bound_pairs = self._bind_for_link(template, plan["skus"])
        else:
            bound_pairs = self._bind_skus(template, plan)
        warnings = list(normalized.get("warnings") or [])
        if plan.get("warning"):
            warnings.append(plan["warning"])
        if normalized.get("status") and normalized["status"] != "onSelling":
            warnings.append("AliExpress listing status is %s." % normalized["status"])
        bound = []
        vendor = self._vendor()
        for variant, sku in bound_pairs:
            company_cost, cost_warning, currency = self._costs_for_sku(sku, options)
            if cost_warning:
                warnings.append(cost_warning)
            self._write_variant(variant, sku, normalized, company_cost, cost_warning is None, mode)
            self._upsert_supplierinfo(template, variant, vendor, sku, currency, normalized)
            bound.append((variant, sku, company_cost, cost_warning is None))
        warnings.extend(self._apply_sale_prices(template, bound, plan, options, mode))
        if mode in ("create", "update"):
            warnings.extend(self._apply_images(template, normalized, bound_pairs, options))
        if options.get("assign_barcode"):
            self._assign_barcodes(self.env["product.product"].browse([variant.id for variant, _sku in bound_pairs]))
        template.mdg_aliexpress_last_sync = fields.Datetime.now()
        try:
            with self.env.cr.savepoint():
                self.env.flush_all()
        except IntegrityError as exc:
            raise UserError(
                "This AliExpress product or SKU is already linked to an Odoo product."
            ) from exc
        self._note(template, warnings)
        return template

    def _create_template(self, normalized, options):
        description = normalized.get("description") or False
        vals = {
            "name": normalized["name"],
            "detailed_type": "product",
            "categ_id": options["categ_id"],
            "list_price": 0.0,
            "sale_ok": True,
            "purchase_ok": True,
            "tracking": "none",
            "description": description,
            "description_sale": (description or "")[:5000] or False,
            "mdg_aliexpress_product_id": str(normalized["product_id"]),
            "mdg_aliexpress_url": normalized.get("url"),
            "mdg_aliexpress_length_cm": normalized.get("length_cm") or 0.0,
            "mdg_aliexpress_width_cm": normalized.get("width_cm") or 0.0,
            "mdg_aliexpress_height_cm": normalized.get("height_cm") or 0.0,
        }
        template = self.env["product.template"].create(vals)
        physical = self._physical_vals(normalized)
        if physical:
            template.product_variant_ids.write(physical)
        return template

    def _write_template_content(self, template, normalized, options, overwrite):
        description = normalized.get("description") or False
        vals = {
            "mdg_aliexpress_product_id": str(normalized["product_id"]),
            "mdg_aliexpress_url": normalized.get("url"),
        }
        if overwrite:
            vals["name"] = normalized["name"]
            if options.get("categ_id"):
                vals["categ_id"] = options["categ_id"]
            if description:
                vals["description"] = description
                vals["description_sale"] = description[:5000]
        template.write(vals)
        self._write_dimensions(template, normalized, overwrite=overwrite)

    def _write_dimensions(self, template, normalized, overwrite):
        vals = {}
        for key, field in (
            ("length_cm", "mdg_aliexpress_length_cm"),
            ("width_cm", "mdg_aliexpress_width_cm"),
            ("height_cm", "mdg_aliexpress_height_cm"),
        ):
            if normalized.get(key) is None:
                continue
            if overwrite or not template[field]:
                vals[field] = normalized[key]
        if vals:
            template.write(vals)

    def _prepare_update_attributes(self, template, plan):
        if not template.attribute_line_ids:
            if len(plan["skus"]) == 1 and len(template.product_variant_ids) == 1:
                return
            raise UserError(
                "This Odoo product has a single variant and no attributes. "
                "Select one AliExpress SKU to update it, or create a new product "
                "when you want several SKUs."
            )
        self._sync_attribute_lines(template, plan)

    def _apply_attributes(self, template, plan):
        if not plan["attributes"]:
            return
        commands = []
        for spec in plan["attributes"]:
            attribute = self._ensure_attribute(spec["name"])
            values = [self._ensure_value(attribute, value) for value in spec["values"]]
            commands.append((0, 0, {
                "attribute_id": attribute.id,
                "value_ids": [(6, 0, [value.id for value in values])],
            }))
        template.write({"attribute_line_ids": commands})

    def _sync_attribute_lines(self, template, plan):
        if not plan["attributes"]:
            raise UserError(
                "The selected AliExpress SKU has no attributes, but this product already has variants."
            )
        lines = {line.attribute_id.name: line for line in template.attribute_line_ids}
        plan_names = [spec["name"] for spec in plan["attributes"]]
        if set(lines) != set(plan_names):
            raise UserError(
                "The selected SKUs use attributes (%s) that do not match this product (%s)."
                % (", ".join(plan_names), ", ".join(lines))
            )
        new_keys = {tuple(sorted(sku["combination"])) for sku in plan["skus"]}
        existing_keys = {self._combination_key(variant) for variant in template.product_variant_ids}
        values_by_name = {
            name: list(line.value_ids.mapped("name"))
            for name, line in lines.items()
        }
        for spec in plan["attributes"]:
            for value in spec["values"]:
                if value not in values_by_name[spec["name"]]:
                    values_by_name[spec["name"]].append(value)
        cartesian = set(self._cartesian([(name, values_by_name[name]) for name in plan_names]))
        if cartesian != existing_keys | new_keys:
            raise UserError(
                "Adding those SKUs would make Odoo create combinations you did not select. "
                "Create a new product, or select a set of SKUs that completes the attribute grid."
            )
        for spec in plan["attributes"]:
            line = lines[spec["name"]]
            missing = [value for value in spec["values"] if value not in set(line.value_ids.mapped("name"))]
            if not missing:
                continue
            new_values = [self._ensure_value(line.attribute_id, value) for value in missing]
            line.write({"value_ids": [(4, value.id) for value in new_values]})

    def _bind_skus(self, template, plan):
        if plan["mode"] == "none":
            variant = template.product_variant_ids[:1]
            if not variant:
                raise UserError("Odoo did not create a variant for this product.")
            self._claim_variant(variant, plan["skus"][0])
            return [(variant, plan["skus"][0])]
        by_key = {}
        for variant in template.product_variant_ids:
            by_key[self._combination_key(variant)] = variant
        bound = []
        for sku in plan["skus"]:
            key = tuple(sorted(sku["combination"]))
            variant = by_key.get(key)
            if not variant and len(plan["skus"]) == 1 and len(template.product_variant_ids) == 1 and not template.attribute_line_ids:
                variant = template.product_variant_ids
            if not variant:
                raise UserError("Could not match AliExpress SKU %s to an Odoo variant." % sku["sku_id"])
            self._claim_variant(variant, sku)
            bound.append((variant, sku))
        return bound

    def _bind_for_link(self, template, skus):
        variants = template.product_variant_ids
        if len(skus) == 1 and len(variants) == 1:
            self._claim_variant(variants, skus[0])
            return [(variants, skus[0])]
        bound = []
        used = set()
        for sku in skus:
            wanted = {value for _name, value in sku.get("combination") or []}
            match = self.env["product.product"]
            for variant in variants:
                if variant.id in used:
                    continue
                current = set(variant.product_template_attribute_value_ids.mapped("name"))
                if wanted and wanted == current:
                    match = variant
                    break
            if not match:
                raise UserError(
                    "Could not match AliExpress SKU %s to a variant of %s. "
                    "Link one SKU at a time, or create a new product."
                    % (sku["sku_id"], template.display_name)
                )
            used.add(match.id)
            self._claim_variant(match, sku)
            bound.append((match, sku))
        return bound

    def _claim_variant(self, variant, sku):
        other = self.env["product.product"].search([
            ("mdg_aliexpress_sku_id", "=", sku["sku_id"]),
            ("id", "!=", variant.id),
        ], limit=1)
        if other:
            raise UserError(
                "AliExpress SKU %s is already linked to %s."
                % (sku["sku_id"], other.display_name)
            )
        if variant.mdg_aliexpress_sku_id and variant.mdg_aliexpress_sku_id != sku["sku_id"]:
            raise UserError(
                "%s is already linked to AliExpress SKU %s."
                % (variant.display_name, variant.mdg_aliexpress_sku_id)
            )
        variant.mdg_aliexpress_sku_id = sku["sku_id"]
        variant.mdg_aliexpress_sku_attr = sku.get("sku_attr") or False
        variant.mdg_aliexpress_sku_code = sku.get("sku_code") or False
        if not variant.default_code:
            variant.default_code = sku["sku_id"]

    def _write_variant(self, variant, sku, normalized, company_cost, cost_ok, mode):
        if cost_ok and (mode == "create" or mode == "update" or mode == "link"):
            if cost_ok:
                variant.standard_price = company_cost
        elif mode == "create":
            variant.standard_price = 0.0
        physical = self._physical_vals(normalized)
        if mode == "create":
            variant.write(physical)
        elif mode == "update" and physical:
            variant.write(physical)
        elif mode == "link":
            fill = {}
            if not variant.weight and physical.get("weight"):
                fill["weight"] = physical["weight"]
            if not variant.volume and physical.get("volume"):
                fill["volume"] = physical["volume"]
            if fill:
                variant.write(fill)

    def _physical_vals(self, normalized):
        vals = {}
        if normalized.get("weight_kg") is not None:
            vals["weight"] = self._weight_from_kg(normalized["weight_kg"])
        length = normalized.get("length_cm")
        width = normalized.get("width_cm")
        height = normalized.get("height_cm")
        if length and width and height:
            vals["volume"] = self._volume_from_cm(length, width, height)
        return vals

    def _weight_from_kg(self, kilograms):
        kilogram = self.env.ref("uom.product_uom_kgm")
        target = self.env["product.template"]._get_weight_uom_id_from_ir_config_parameter()
        return kilogram._compute_quantity(kilograms, target, round=False)

    def _volume_from_cm(self, length_cm, width_cm, height_cm):
        cubic_m = (length_cm * width_cm * height_cm) / 1000000.0
        if self.env["ir.config_parameter"].sudo().get_param("product.volume_in_cubic_feet") == "1":
            cubic_meter = self.env.ref("uom.product_uom_cubic_meter")
            cubic_foot = self.env.ref("uom.product_uom_cubic_foot")
            return cubic_meter._compute_quantity(cubic_m, cubic_foot, round=False)
        return cubic_m

    def _costs_for_sku(self, sku, options):
        if sku.get("price") is None:
            return 0.0, "SKU %s had no AliExpress price. Its cost was left at 0.00." % sku["sku_id"], self.env.company.currency_id
        code = sku.get("currency") or options.get("currency") or self.env.company.currency_id.name
        currency = self._currency(code)
        company = self.env.company
        if currency == company.currency_id:
            cost = float_round(sku["price"], precision_rounding=company.currency_id.rounding)
            return cost, None, currency
        has_rate = self.env["res.currency.rate"].search_count([
            ("currency_id", "=", currency.id),
            ("company_id", "in", (False, company.id)),
        ])
        if not has_rate:
            return 0.0, (
                "No exchange rate from %s to %s. The vendor price was stored in %s "
                "and the product cost was left at 0.00."
                % (currency.name, company.currency_id.name, currency.name)
            ), currency
        converted = currency._convert(
            sku["price"],
            company.currency_id,
            company,
            fields.Date.context_today(self),
        )
        return float_round(converted, precision_rounding=company.currency_id.rounding), None, currency

    def _currency(self, code):
        currency = self.env["res.currency"].with_context(active_test=False).search([
            ("name", "=", code),
        ], limit=1)
        if not currency:
            raise UserError("Odoo has no currency %s." % code)
        return currency

    def _apply_sale_prices(self, template, bound, plan, options, mode):
        warnings = []
        if not options.get("apply_markup"):
            if mode == "create":
                template.list_price = 0.0
            return warnings
        if any(not converted for _variant, _sku, _cost, converted in bound):
            warnings.append(
                "The sales price was not calculated because a cost could not be converted "
                "into the company currency."
            )
            if mode == "create":
                template.list_price = 0.0
            return warnings
        if mode == "link" and template.list_price:
            return warnings
        sales = [(variant, self._sale_price(cost, options)) for variant, _sku, cost, _ok in bound]
        if not sales:
            if mode == "create":
                template.list_price = 0.0
            return warnings
        base = min(price for _variant, price in sales)
        template.list_price = base
        if len(plan["attributes"]) == 1 and any(price != base for _variant, price in sales):
            attr_name = plan["attributes"][0]["name"]
            rounding = self.env.company.currency_id.rounding or 0.01
            for variant, price in sales:
                ptavs = variant.product_template_attribute_value_ids.filtered(
                    lambda ptav, attr_name=attr_name: ptav.attribute_id.name == attr_name
                )
                if len(ptavs) == 1:
                    ptavs.price_extra = float_round(price - base, precision_rounding=rounding)
        elif any(price != base for _variant, price in sales):
            warnings.append(
                "These SKUs have different sale prices. The product sales price is the lowest. "
                "Each variant still has its own cost."
            )
        return warnings

    def _sale_price(self, cost, options):
        price = cost * (1.0 + (options.get("markup_percent") or 0.0) / 100.0)
        if options.get("include_gst"):
            rate = options.get("gst_rate")
            if rate is None:
                rate = 10.0
            price *= 1.0 + (rate / 100.0)
        rounding = self.env.company.currency_id.rounding or 0.01
        return float_round(price, precision_rounding=rounding)

    def _apply_images(self, template, normalized, bound_pairs, options):
        warnings = []
        cache = {}
        urls = list(normalized.get("image_urls") or [])
        main_url = options.get("main_image_url")
        if main_url:
            urls = [main_url] + [url for url in urls if url != main_url]
        listing_images = []
        for url in urls:
            data = self._cached_image(url, cache, warnings)
            if data:
                listing_images.append((url, data))
        if listing_images:
            _main_url, main_encoded = listing_images[0]
            extras = listing_images[1:]
            try:
                main_bytes = base64.b64decode(main_encoded)
            except Exception:
                main_bytes = b""
            if main_bytes and options.get("whiten_background"):
                settings = self._image_settings()
                whitened, keep_original, warning = prepare_main_image(
                    main_bytes,
                    whiten=True,
                    backend=settings["backend"],
                    api_key=settings["api_key"],
                    model_name=settings["model"],
                )
                if warning:
                    warnings.append(warning)
                    template.image_1920 = main_encoded
                else:
                    template.image_1920 = base64.b64encode(whitened).decode("ascii")
                    if keep_original:
                        extras = [(_main_url, main_encoded)] + extras
            else:
                template.image_1920 = main_encoded
            template.mdg_aliexpress_image_ids.unlink()
            gallery = self.env["mdg.aliexpress.image"]
            for sequence, (url, data) in enumerate(extras, start=1):
                gallery.create({
                    "name": "%s %s" % (template.name[:80], sequence),
                    "sequence": sequence,
                    "image_1920": data,
                    "product_tmpl_id": template.id,
                })
            self._sync_website_gallery(template, extras)
        for variant, sku in bound_pairs:
            url = sku.get("image_url")
            if not url:
                continue
            data = self._cached_image(url, cache, warnings)
            if data:
                variant.image_variant_1920 = data
        return warnings

    def _cached_image(self, url, cache, warnings):
        if url in cache:
            return cache[url]
        try:
            data = image_service.fetch_image(url)
        except ImageFetchError as exc:
            warnings.append("Image skipped: %s" % exc)
            data = None
        cache[url] = data
        return data

    def _sync_website_gallery(self, template, images):
        if "product.image" not in self.env:
            return
        images_model = self.env["product.image"].sudo()
        images_model.search([("product_tmpl_id", "=", template.id)]).unlink()
        for sequence, (_url, data) in enumerate(images, start=1):
            images_model.create({
                "name": "%s %s" % (template.name[:80], sequence),
                "image_1920": data,
                "product_tmpl_id": template.id,
                "sequence": sequence,
            })

    def _upsert_supplierinfo(self, template, variant, vendor, sku, currency, normalized):
        supplierinfo = self.env["product.supplierinfo"]
        domain = [
            ("partner_id", "=", vendor.id),
            ("product_id", "=", variant.id),
        ]
        vals = {
            "partner_id": vendor.id,
            "product_tmpl_id": template.id,
            "product_id": variant.id,
            "price": sku.get("price") or 0.0,
            "currency_id": currency.id,
            "product_code": sku["sku_id"],
            "product_name": template.name,
            "min_qty": 1.0,
            "mdg_aliexpress_url": normalized.get("url"),
        }
        if normalized.get("lead_time_days"):
            vals["delay"] = normalized["lead_time_days"]
        info = supplierinfo.search(domain, limit=1)
        if info:
            info.write(vals)
        else:
            supplierinfo.create(vals)

    def _vendor(self):
        partner = self.env["res.partner"]
        vendor = partner.search([
            ("name", "=", VENDOR_NAME),
            ("supplier_rank", ">", 0),
        ], limit=1)
        if not vendor:
            vendor = partner.search([("name", "=", VENDOR_NAME)], limit=1)
        if not vendor:
            vendor = partner.create({
                "name": VENDOR_NAME,
                "is_company": True,
                "supplier_rank": 1,
                "customer_rank": 0,
                "website": "https://www.aliexpress.com",
                "comment": "Vendor created by AliExpress Product Import.",
            })
        elif vendor.supplier_rank < 1:
            vendor.supplier_rank = 1
        return vendor

    def _image_settings(self):
        params = self.env["ir.config_parameter"].sudo()
        return {
            "backend": params.get_param("mdg_aliexpress_import.background_backend") or "auto",
            "api_key": params.get_param("mdg_aliexpress_import.removebg_api_key") or "",
            "model": params.get_param("mdg_aliexpress_import.rembg_model") or "u2net",
        }

    def _existing_series_barcodes(self):
        """Barcodes in the 9354134 series on active and archived products."""
        domain = [("barcode", "=like", PREFIX + "%")]
        products = self.env["product.product"].with_context(active_test=False).search(domain)
        templates = self.env["product.template"].with_context(active_test=False).search(domain)
        return [barcode for barcode in products.mapped("barcode") + templates.mapped("barcode") if barcode]

    def _assign_barcodes(self, variants):
        todo = variants.filtered(lambda variant: not variant.barcode)
        if not todo:
            return []
        self.env.cr.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            ["mdg_aliexpress_import.internal_barcode"],
        )
        used = set(self._existing_series_barcodes())
        assigned = []
        for variant in todo:
            code = next_internal_barcode(used)
            if self.env["product.product"].with_context(active_test=False).search_count([
                ("barcode", "=", code),
            ]):
                used.add(code)
                code = next_internal_barcode(used)
            variant.barcode = code
            used.add(code)
            assigned.append(code)
        return assigned

    def _ensure_skus_free(self, skus):
        linked = self.env["product.product"].search([
            ("mdg_aliexpress_sku_id", "in", [sku["sku_id"] for sku in skus]),
        ])
        if linked:
            names = ", ".join(linked.mapped("display_name"))
            raise UserError(
                "An AliExpress SKU in this listing is already linked to %s. "
                "Update or link that product instead of creating a new one." % names
            )

    def _ensure_attribute(self, name):
        attribute = self.env["product.attribute"].search([("name", "=", name)], limit=1)
        if attribute and attribute.create_variant != "always":
            raise UserError(
                'The product attribute "%s" exists but does not create variants. '
                "Set its variant creation mode to Instantly, or rename it, before importing."
                % name
            )
        if not attribute:
            attribute = self.env["product.attribute"].create({
                "name": name,
                "create_variant": "always",
                "display_type": "select",
            })
        return attribute

    def _ensure_value(self, attribute, value_name):
        value = self.env["product.attribute.value"].search([
            ("attribute_id", "=", attribute.id),
            ("name", "=", value_name),
        ], limit=1)
        if not value:
            value = self.env["product.attribute.value"].create({
                "attribute_id": attribute.id,
                "name": value_name,
            })
        return value

    def _combination_key(self, variant):
        pairs = []
        for ptav in variant.product_template_attribute_value_ids:
            pairs.append((ptav.attribute_id.name, ptav.product_attribute_value_id.name))
        return tuple(sorted(pairs))

    @staticmethod
    def _cartesian(attributes):
        combos = [()]
        for name, values in attributes:
            combos = [
                combo + ((name, value),)
                for combo in combos
                for value in values
            ]
        return [tuple(sorted(combo)) for combo in combos]

    def _note(self, template, messages):
        messages = [message for message in messages if message]
        if not messages:
            return
        body = Markup("<br/>").join(Markup(html.escape(message)) for message in messages)
        try:
            template.message_post(body=body, subtype_xmlid="mail.mt_note")
        except Exception:
            _logger.info("AliExpress import note was not posted on product %s.", template.id)
