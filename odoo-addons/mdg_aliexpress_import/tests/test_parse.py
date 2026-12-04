import json

from odoo.tests.common import TransactionCase

from odoo.addons.mdg_aliexpress_import.services.htmltext import html_to_text
from odoo.addons.mdg_aliexpress_import.services.parse import (
    ParseError,
    normalize_product,
    parse_product_id,
)


def _payload():
    return {
        "aliexpress_ds_product_get_response": {
            "rsp_code": 200,
            "rsp_msg": "Call succeeds",
            "result": {
                "ae_item_base_info_dto": {
                    "product_id": 1005006057059635,
                    "subject": "USB mini juicer",
                    "product_status_type": "onSelling",
                    "detail": "<script>alert(1)</script><p>Fresh juice cup</p>",
                    "buyer_name": "should-not-be-kept",
                },
                "ae_multimedia_info_dto": {
                    "image_urls": "https://ae01.alicdn.com/kf/a.jpg;https://ae01.alicdn.com/kf/b.jpg",
                },
                "package_info_dto": {
                    "package_width": 15,
                    "package_height": 28,
                    "package_length": 18,
                    "gross_weight": "0.900",
                },
                "logistics_info_dto": {"delivery_time": 7, "ship_to_country": "AU"},
                "ae_item_sku_info_dtos": {
                    "ae_item_sku_info_d_t_o": [
                        {
                            "sku_id": "1200001",
                            "sku_attr": "14:193#Red",
                            "sku_code": "SELLER-1",
                            "offer_sale_price": "12.50",
                            "sku_price": "20.00",
                            "currency_code": "AUD",
                            "sku_available_stock": 4,
                            "ae_sku_property_dtos": {
                                "ae_sku_property_d_t_o": [{
                                    "sku_property_name": "Color",
                                    "sku_property_value": "Red",
                                    "property_value_definition_name": "Wine Red",
                                    "sku_image": "https://ae01.alicdn.com/kf/red.jpg",
                                }],
                            },
                        },
                    ],
                },
            },
        },
    }


class TestAliExpressParse(TransactionCase):
    def test_product_id_from_url_and_bare_id(self):
        self.assertEqual(parse_product_id("1005006057059635"), "1005006057059635")
        self.assertEqual(
            parse_product_id("https://www.aliexpress.com/item/1005006057059635.html"),
            "1005006057059635",
        )
        self.assertEqual(
            parse_product_id("https://www.aliexpress.com/item/usb-juicer/1005006057059635.html?spm=1"),
            "1005006057059635",
        )

    def test_short_link_and_unrelated_url_are_rejected(self):
        with self.assertRaises(ParseError):
            parse_product_id("https://a.aliexpress.com/_mABC123")
        with self.assertRaises(ParseError):
            parse_product_id("https://example.com/item/1005006057059635.html")

    def test_normalize_wrapped_sku_and_drops_buyer_data(self):
        normalized = normalize_product(_payload(), "1005006057059635")
        self.assertEqual(normalized["product_id"], "1005006057059635")
        self.assertEqual(normalized["name"], "USB mini juicer")
        self.assertEqual(normalized["weight_kg"], 0.9)
        self.assertEqual(normalized["length_cm"], 18)
        self.assertEqual(normalized["width_cm"], 15)
        self.assertEqual(normalized["height_cm"], 28)
        self.assertEqual(normalized["lead_time_days"], 7)
        self.assertEqual(normalized["image_urls"], [
            "https://ae01.alicdn.com/kf/a.jpg",
            "https://ae01.alicdn.com/kf/b.jpg",
        ])
        sku = normalized["skus"][0]
        self.assertEqual(sku["price"], 12.5)
        self.assertEqual(sku["currency"], "AUD")
        self.assertEqual(sku["properties"][0]["value"], "Wine Red")
        self.assertIn("Fresh juice cup", normalized["description"])
        self.assertNotIn("alert", normalized["description"])
        blob = json.dumps(normalized)
        self.assertNotIn("should-not-be-kept", blob)
        self.assertNotIn("buyer_name", blob)

    def test_error_response(self):
        with self.assertRaises(ParseError):
            normalize_product({
                "error_response": {"code": "IllegalAccessToken", "msg": "The specified access token is invalid"},
            }, "1005006057059635")

    def test_html_strips_script(self):
        text = html_to_text("<style>body{}</style><script>alert(1)</script><div>Safe text</div>")
        self.assertEqual(text, "Safe text")
