from odoo.tests.common import TransactionCase

from odoo.addons.mdg_aliexpress_import.services.barcode import (
    ean13_check_digit,
    is_valid_ean13,
    next_internal_barcode,
)


class TestInternalBarcode(TransactionCase):
    def test_gs1_example(self):
        self.assertEqual(ean13_check_digit("400638133393"), "1")
        self.assertTrue(is_valid_ean13("4006381333931"))
        self.assertFalse(is_valid_ean13("4006381333932"))

    def test_first_code_in_the_series(self):
        self.assertEqual(next_internal_barcode([]), "9354134000001")
        self.assertTrue(is_valid_ean13("9354134000001"))

    def test_skips_used_item_references_and_exact_codes(self):
        self.assertEqual(next_internal_barcode(["9354134000001"]), "9354134000018")
        self.assertEqual(
            next_internal_barcode(["9354134000001", "9354134000018"]),
            next_internal_barcode(["9354134000009", "9354134000018"]),
        )
        nxt = next_internal_barcode(["9354134000001", "not-a-barcode", None, ""])
        self.assertNotIn(nxt, {"9354134000001", "not-a-barcode"})
        self.assertTrue(nxt.startswith("9354134"))
        self.assertEqual(len(nxt), 13)
        self.assertTrue(is_valid_ean13(nxt))

    def test_series_exhaustion(self):
        with self.assertRaises(ValueError):
            next_internal_barcode(["9354134999990"])
