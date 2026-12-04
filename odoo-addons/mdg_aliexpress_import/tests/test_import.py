import base64
import io
import json
from unittest.mock import patch

from PIL import Image

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase

from odoo.addons.mdg_aliexpress_import.services.background import score_background
from odoo.addons.mdg_aliexpress_import.services.barcode import ean13_check_digit, is_valid_ean13
from odoo.addons.mdg_aliexpress_import.tests.test_background import _busy_product, _white_product

PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _sku(sku_id, price="10.00", currency="USD", properties=None, stock=4):
    sku = {
        "sku_id": sku_id,
        "sku_attr": "attr-%s" % sku_id,
        "offer_sale_price": price,
        "sku_price": "99.00",
        "currency_code": currency,
        "sku_available_stock": stock,
    }
    if properties:
        sku["ae_sku_property_dtos"] = {
            "ae_sku_property_d_t_o": [
                {
                    "sku_property_name": name,
                    "sku_property_value": value,
                    "property_value_definition_name": value,
                }
                for name, value in properties
            ],
        }
    return sku


def _payload(skus, product_id="1005001", name="USB cable"):
    return {
        "aliexpress_ds_product_get_response": {
            "rsp_code": 200,
            "rsp_msg": "Call succeeds",
            "result": {
                "ae_item_base_info_dto": {
                    "product_id": product_id,
                    "subject": name,
                    "product_status_type": "onSelling",
                    "detail": "<p>A cable</p><script>alert(1)</script>",
                    "buyer_name": "should-not-be-kept",
                },
                "ae_multimedia_info_dto": {
                    "image_urls": "https://ae01.alicdn.com/kf/main.jpg;https://ae01.alicdn.com/kf/side.jpg",
                },
                "package_info_dto": {
                    "package_length": 50,
                    "package_width": 20,
                    "package_height": 10,
                    "gross_weight": "0.900",
                },
                "logistics_info_dto": {"delivery_time": 7},
                "ae_item_sku_info_dtos": {"ae_item_sku_info_d_t_o": skus},
            },
        }
    }


class TestAliExpressImport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.category = cls.env.ref("product.product_category_all")

    def _patched(self, payload):
        account = type(self.env["mdg.aliexpress.account"])
        return patch.object(account, "fetch_product", return_value=payload), patch(
            "odoo.addons.mdg_aliexpress_import.services.images.fetch_image",
            return_value=PNG,
        )

    def _wizard(self, payload, freeze_whiten=True, **vals):
        fetch_patch, image_patch = self._patched(payload)
        wizard = self.env["mdg.aliexpress.import.wizard"].create({
            "source": "https://www.aliexpress.com/item/1005001.html",
            "categ_id": self.category.id,
            "ship_to_country": "AU",
            "target_currency": "AUD",
            "target_language": "EN",
            **vals,
        })
        with fetch_patch, image_patch:
            wizard.action_fetch()
        if freeze_whiten:
            wizard.whiten_background = False
        return wizard

    def _confirm(self, wizard):
        _fetch_patch, image_patch = self._patched({})
        with image_patch:
            action = wizard.action_confirm()
        return self.env["product.template"].browse(action["res_id"])

    def test_settings_form_includes_callback_and_token_status(self):
        values = self.env["res.config.settings"].get_values()
        self.assertIn("/mdg_aliexpress/oauth/callback", values["mdg_aliexpress_callback_url"])
        self.assertIn("No expiry stored", values["mdg_aliexpress_token_status"])
        defaults = self.env["res.config.settings"].default_get([
            "mdg_aliexpress_callback_url",
            "mdg_aliexpress_token_status",
        ])
        self.assertEqual(defaults["mdg_aliexpress_callback_url"], values["mdg_aliexpress_callback_url"])
        self.assertEqual(defaults["mdg_aliexpress_token_status"], values["mdg_aliexpress_token_status"])

    def test_manifest_depends_on_community_modules_only(self):
        module = self.env["ir.module.module"].search([("name", "=", "mdg_aliexpress_import")])
        self.assertEqual(
            set(module.dependencies_id.mapped("name")),
            {"product", "stock", "purchase"},
        )

    def test_create_maps_fields_and_creates_no_stock(self):
        wizard = self._wizard(_payload([_sku("1200001")]))
        self.assertEqual(wizard.state, "preview")
        self.assertEqual(wizard.line_ids.stock_note, "Not imported. AliExpress shows 4 available.")
        self.assertTrue(wizard.line_ids.selected)
        template = self._confirm(wizard)
        variant = template.product_variant_ids
        self.assertEqual(template.name, "USB cable")
        self.assertEqual(template.categ_id, self.category)
        self.assertEqual(template.detailed_type, "product")
        self.assertEqual(template.mdg_aliexpress_product_id, "1005001")
        self.assertEqual(template.mdg_aliexpress_url, "https://www.aliexpress.com/item/1005001.html")
        self.assertEqual(template.mdg_aliexpress_length_cm, 50)
        self.assertEqual(template.mdg_aliexpress_width_cm, 20)
        self.assertEqual(template.mdg_aliexpress_height_cm, 10)
        self.assertAlmostEqual(variant.weight, 0.9, places=2)
        self.assertAlmostEqual(variant.volume, 0.01, places=2)
        self.assertAlmostEqual(variant.standard_price, 10.0, places=2)
        self.assertEqual(template.list_price, 0.0)
        self.assertFalse(variant.barcode)
        self.assertEqual(variant.default_code, "1200001")
        self.assertEqual(variant.mdg_aliexpress_sku_id, "1200001")
        self.assertIn("A cable", template.description_sale)
        self.assertNotIn("alert", template.description_sale or "")
        self.assertTrue(template.image_1920)
        self.assertEqual(len(template.mdg_aliexpress_image_ids), 1)
        vendor_line = template.seller_ids
        self.assertEqual(vendor_line.partner_id.name, "AliExpress")
        self.assertEqual(vendor_line.partner_id.customer_rank, 0)
        self.assertGreaterEqual(vendor_line.partner_id.supplier_rank, 1)
        self.assertFalse(vendor_line.partner_id.email)
        self.assertEqual(vendor_line.price, 10.0)
        self.assertEqual(vendor_line.currency_id.name, "USD")
        self.assertEqual(vendor_line.product_code, "1200001")
        self.assertEqual(vendor_line.mdg_aliexpress_url, template.mdg_aliexpress_url)
        self.assertEqual(vendor_line.delay, 7)
        self.assertFalse(self.env["stock.quant"].search([("product_id", "=", variant.id)]))
        self.assertFalse(self.env["stock.move"].search([("product_id", "=", variant.id)]))
        self.assertFalse(self.env["purchase.order.line"].search([("product_id", "=", variant.id)]))
        self.assertEqual(
            self.env["product.template"].search_count([("mdg_aliexpress_product_id", "=", "1005001")]),
            1,
        )

    def test_markup_is_optional_and_gst_is_not_added_unless_asked(self):
        plain = self._confirm(self._wizard(
            _payload([_sku("1200001")]),
            apply_markup=False,
            markup_percent=50,
            include_gst=True,
        ))
        self.assertEqual(plain.list_price, 0.0)

        marked = self._confirm(self._wizard(
            _payload([_sku("1200002")], product_id="1005002"),
            source="1005002",
            apply_markup=True,
            markup_percent=50,
            include_gst=False,
        ))
        self.assertAlmostEqual(marked.list_price, 15.0, places=2)

        with_gst = self._confirm(self._wizard(
            _payload([_sku("1200003")], product_id="1005003"),
            source="1005003",
            apply_markup=True,
            markup_percent=0,
            include_gst=True,
            gst_rate=10,
        ))
        self.assertAlmostEqual(with_gst.list_price, 11.0, places=2)

    def test_only_selected_skus_are_created(self):
        wizard = self._wizard(_payload([
            _sku("1200001", properties=[("Color", "Red")]),
            _sku("1200002", price="14.00", properties=[("Color", "Blue")]),
        ]))
        self.assertFalse(wizard.line_ids.filtered("selected"))
        wizard.line_ids.filtered(lambda line: line.sku_id == "1200002").selected = True
        template = self._confirm(wizard)
        self.assertEqual(template.product_variant_ids.mdg_aliexpress_sku_id, "1200002")
        self.assertEqual(
            template.attribute_line_ids.value_ids.mapped("name"),
            ["Blue"],
        )

    def test_incomplete_matrix_does_not_create_missing_combinations(self):
        wizard = self._wizard(_payload([
            _sku("1", properties=[("Color", "Red"), ("Size", "S")]),
            _sku("2", price="11.00", properties=[("Color", "Blue"), ("Size", "M")]),
        ]))
        wizard.line_ids.write({"selected": True})
        template = self._confirm(wizard)
        self.assertEqual(template.attribute_line_ids.attribute_id.name, "Variant")
        self.assertEqual(len(template.product_variant_ids), 2)
        self.assertFalse(self.env["product.attribute"].search([
            ("name", "=", "Color"),
            ("id", "in", template.attribute_line_ids.attribute_id.ids),
        ]))

    def test_complete_matrix_uses_real_attributes(self):
        wizard = self._wizard(_payload([
            _sku("1", properties=[("Color", "Red"), ("Size", "S")]),
            _sku("2", properties=[("Color", "Red"), ("Size", "M")]),
            _sku("3", properties=[("Color", "Blue"), ("Size", "S")]),
            _sku("4", properties=[("Color", "Blue"), ("Size", "M")]),
        ]))
        wizard.line_ids.write({"selected": True})
        template = self._confirm(wizard)
        self.assertEqual(
            set(template.attribute_line_ids.attribute_id.mapped("name")),
            {"Color", "Size"},
        )
        self.assertEqual(len(template.product_variant_ids), 4)

    def test_duplicate_updates_instead_of_creating(self):
        first = self._confirm(self._wizard(_payload([_sku("1200001", price="10.00")])))
        wizard = self._wizard(_payload([_sku("1200001", price="12.50")]))
        self.assertEqual(wizard.import_mode, "update")
        self.assertEqual(wizard.existing_template_id, first)
        wizard.import_mode = "create"
        with self.assertRaises(UserError):
            self._confirm(wizard)
        wizard.import_mode = "update"
        updated = self._confirm(wizard)
        self.assertEqual(updated, first)
        self.assertAlmostEqual(updated.product_variant_ids.standard_price, 12.5, places=2)
        self.assertEqual(self.env["res.partner"].search_count([("name", "=", "AliExpress")]), 1)
        self.assertEqual(
            self.env["product.template"].search_count([("mdg_aliexpress_product_id", "=", "1005001")]),
            1,
        )

    def test_link_keeps_the_odoo_name_and_sale_price(self):
        local = self.env["product.template"].create({
            "name": "Shelf bracket",
            "detailed_type": "product",
            "list_price": 25.0,
            "categ_id": self.category.id,
        })
        wizard = self._wizard(_payload([_sku("1200001")], name="AliExpress bracket"))
        wizard.import_mode = "link"
        wizard.link_template_id = local
        linked = self._confirm(wizard)
        self.assertEqual(linked, local)
        self.assertEqual(local.name, "Shelf bracket")
        self.assertEqual(local.list_price, 25.0)
        self.assertEqual(local.mdg_aliexpress_product_id, "1005001")
        self.assertEqual(local.product_variant_ids.mdg_aliexpress_sku_id, "1200001")
        self.assertEqual(local.seller_ids.partner_id.name, "AliExpress")
        self.assertAlmostEqual(local.product_variant_ids.standard_price, 10.0, places=2)
        self.assertFalse(local.product_variant_ids.barcode)

    def test_internal_barcode_continues_after_highest_including_archived(self):
        low = self.env["product.template"].create({
            "name": "Low barcode",
            "detailed_type": "consu",
        })
        low.product_variant_ids.barcode = "9354134000001"
        archived = self.env["product.template"].create({
            "name": "Archived high barcode",
            "detailed_type": "consu",
        })
        archived.product_variant_ids.barcode = "9354134032125"
        archived.active = False
        self.assertFalse(archived.with_context(active_test=False).product_variant_ids.active)
        wizard = self._wizard(
            _payload([
                _sku("1", properties=[("Color", "Red"), ("Size", "S")]),
                _sku("2", properties=[("Color", "Blue"), ("Size", "M")]),
            ]),
            assign_barcode=True,
        )
        wizard.line_ids.write({"selected": True})
        template = self._confirm(wizard)
        barcodes = sorted(template.product_variant_ids.mapped("barcode"))
        self.assertEqual(barcodes, ["9354134032132", "9354134032149"])
        self.assertNotIn("9354134000001", barcodes)
        self.assertNotIn("9354134000018", barcodes)
        for barcode in barcodes:
            self.assertEqual(barcode[12], ean13_check_digit(barcode[:12]))
            self.assertTrue(is_valid_ean13(barcode))
            self.assertGreater(int(barcode[7:12]), 3212)
            self.assertEqual(
                self.env["product.product"].with_context(active_test=False).search_count([
                    ("barcode", "=", barcode),
                ]),
                1,
            )

    def test_foreign_currency_without_a_rate_does_not_invent_a_cost(self):
        wizard = self._wizard(_payload([_sku("1200001", price="15.00", currency="AUD")]))
        template = self._confirm(wizard)
        self.assertEqual(template.product_variant_ids.standard_price, 0.0)
        self.assertEqual(template.seller_ids.price, 15.0)
        self.assertEqual(template.seller_ids.currency_id.name, "AUD")
        note = self.env["mail.message"].search([
            ("model", "=", "product.template"),
            ("res_id", "=", template.id),
            ("body", "ilike", "No exchange rate"),
        ])
        self.assertTrue(note)

    def test_foreign_currency_uses_the_company_rate(self):
        aud = self.env.ref("base.AUD")
        self.env["res.currency.rate"].create({
            "currency_id": aud.id,
            "rate": 1.5,
            "name": "2020-01-01",
            "company_id": self.env.company.id,
        })
        wizard = self._wizard(_payload([_sku("1200001", price="15.00", currency="AUD")]))
        template = self._confirm(wizard)
        self.assertAlmostEqual(template.product_variant_ids.standard_price, 10.0, places=2)

    def test_stock_manager_can_import(self):
        user = self.env["res.users"].create({
            "name": "Inventory Admin",
            "login": "inventory.admin.aliexpress",
            "email": "inventory.admin.aliexpress@example.com",
            "groups_id": [(6, 0, [self.env.ref("stock.group_stock_manager").id])],
        })
        payload = _payload([_sku("1200009")], product_id="1005009")
        fetch_patch, image_patch = self._patched(payload)
        wizard = self.env["mdg.aliexpress.import.wizard"].with_user(user).create({
            "source": "1005009",
            "categ_id": self.category.id,
            "ship_to_country": "AU",
            "target_currency": "AUD",
            "target_language": "EN",
        })
        with fetch_patch, image_patch:
            wizard.action_fetch()
            action = wizard.action_confirm()
        template = self.env["product.template"].browse(action["res_id"])
        self.assertEqual(template.mdg_aliexpress_product_id, "1005009")
        self.assertEqual(template.create_uid, user)

    def test_token_storage_drops_account_identifiers(self):
        params = self.env["ir.config_parameter"].sudo()
        params.set_param("mdg_aliexpress_import.app_key", "123456")
        params.set_param("mdg_aliexpress_import.app_secret", "test-secret")
        payload = {
            "access_token": "access-1",
            "refresh_token": "refresh-1",
            "expires_in": 3600,
            "user_nick": "buyer-nick",
            "account": "person@example.com",
            "user_id": "999",
        }
        with patch(
            "odoo.addons.mdg_aliexpress_import.models.aliexpress_account.AliExpressClient.create_token",
            return_value=payload,
        ):
            self.env["mdg.aliexpress.account"].exchange_code("auth-code")
        stored = " ".join(self.env["ir.config_parameter"].sudo().search([
            ("key", "=like", "mdg_aliexpress_import.%"),
        ]).mapped("value"))
        self.assertIn("access-1", stored)
        self.assertNotIn("buyer-nick", stored)
        self.assertNotIn("person@example.com", stored)
        self.assertNotIn("999", stored)

    def test_preview_json_has_no_buyer_field(self):
        wizard = self._wizard(_payload([_sku("1200001")]))
        blob = wizard.preview_json
        self.assertNotIn("should-not-be-kept", blob)
        self.assertNotIn("buyer_name", blob)
        self.assertEqual(json.loads(blob)["product_id"], "1005001")

    def _gallery_payload(self):
        payload = _payload([_sku("1200001")])
        payload["aliexpress_ds_product_get_response"]["result"]["ae_multimedia_info_dto"]["image_urls"] = (
            "https://ae01.alicdn.com/kf/busy.jpg;https://ae01.alicdn.com/kf/white.jpg"
        )
        return payload

    def _fetch_by_url(self, url, timeout=20):
        raw = _white_product() if url.endswith("white.jpg") else _busy_product()
        return base64.b64encode(raw).decode("ascii")

    def test_preview_picks_the_whiter_image_and_can_be_overridden(self):
        account = type(self.env["mdg.aliexpress.account"])
        with patch.object(account, "fetch_product", return_value=self._gallery_payload()), patch(
            "odoo.addons.mdg_aliexpress_import.services.images.fetch_image",
            side_effect=self._fetch_by_url,
        ):
            wizard = self.env["mdg.aliexpress.import.wizard"].create({
                "source": "1005001",
                "categ_id": self.category.id,
                "ship_to_country": "AU",
                "target_currency": "AUD",
                "target_language": "EN",
            })
            wizard.action_fetch()
        main = wizard.image_ids.filtered("is_main")
        self.assertEqual(len(main), 1)
        self.assertTrue(main.url.endswith("white.jpg"))
        self.assertGreater(main.score, wizard.image_ids.filtered(lambda line: line.url.endswith("busy.jpg")).score)
        self.assertTrue(wizard.main_preview)
        self.assertEqual(wizard.main_score, main.score)
        self.assertFalse(wizard.whiten_background)
        busy = wizard.image_ids.filtered(lambda line: line.url.endswith("busy.jpg"))
        busy.action_use_as_main()
        self.assertTrue(busy.is_main)
        self.assertFalse(wizard.image_ids.filtered(lambda line: line.url.endswith("white.jpg")).is_main)
        with patch(
            "odoo.addons.mdg_aliexpress_import.services.images.fetch_image",
            side_effect=self._fetch_by_url,
        ):
            action = wizard.action_confirm()
        template = self.env["product.template"].browse(action["res_id"])
        self.assertLess(score_background(base64.b64decode(template.image_1920)), 30)

    def test_busy_gallery_offers_whitening_and_a_missing_backend_does_not_fail(self):
        payload = _payload([_sku("1200001")], product_id="1005011")
        payload["aliexpress_ds_product_get_response"]["result"]["ae_multimedia_info_dto"]["image_urls"] = (
            "https://ae01.alicdn.com/kf/busy.jpg"
        )
        account = type(self.env["mdg.aliexpress.account"])
        with patch.object(account, "fetch_product", return_value=payload), patch(
            "odoo.addons.mdg_aliexpress_import.services.images.fetch_image",
            side_effect=self._fetch_by_url,
        ):
            wizard = self.env["mdg.aliexpress.import.wizard"].create({
                "source": "1005011",
                "categ_id": self.category.id,
                "ship_to_country": "AU",
                "target_currency": "AUD",
                "target_language": "EN",
            })
            wizard.action_fetch()
        self.assertTrue(wizard.whiten_background)
        self.assertIn("White background is ticked", wizard.preview_note)
        self.env["ir.config_parameter"].sudo().set_param(
            "mdg_aliexpress_import.background_backend", "off",
        )
        with patch(
            "odoo.addons.mdg_aliexpress_import.services.images.fetch_image",
            side_effect=self._fetch_by_url,
        ):
            action = wizard.action_confirm()
        template = self.env["product.template"].browse(action["res_id"])
        self.assertTrue(template.image_1920)
        note = self.env["mail.message"].search([
            ("model", "=", "product.template"),
            ("res_id", "=", template.id),
            ("body", "ilike", "was not removed"),
        ])
        self.assertTrue(note)
        self.assertFalse(self.env["stock.quant"].search([
            ("product_id", "in", template.product_variant_ids.ids),
        ]))

    def test_whitening_keeps_the_original_and_uses_a_white_square(self):
        def fake_prepare(image_bytes, whiten, backend="auto", api_key=None, model_name="u2net"):
            from odoo.addons.mdg_aliexpress_import.tests.test_background import _red_cutout
            from odoo.addons.mdg_aliexpress_import.services.background import composite_on_white
            return composite_on_white(_red_cutout()), True, None

        wizard = self._wizard(self._gallery_payload(), freeze_whiten=False)
        wizard.whiten_background = True
        with patch(
            "odoo.addons.mdg_aliexpress_import.services.images.fetch_image",
            side_effect=self._fetch_by_url,
        ), patch(
            "odoo.addons.mdg_aliexpress_import.models.importer.prepare_main_image",
            side_effect=fake_prepare,
        ):
            action = wizard.action_confirm()
        template = self.env["product.template"].browse(action["res_id"])
        image = Image.open(io.BytesIO(base64.b64decode(template.image_1920))).convert("RGB")
        self.assertGreaterEqual(min(image.size), 1000)
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        self.assertGreaterEqual(len(template.mdg_aliexpress_image_ids), 2)
