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

    def test_does_not_start_at_the_bottom_of_the_series(self):
        nxt = next_internal_barcode([])
        self.assertNotEqual(nxt, "9354134000001")
        self.assertEqual(nxt, "9354134032132")
        self.assertTrue(is_valid_ean13(nxt))

    def test_continues_after_highest_and_does_not_fill_gaps(self):
        # 9354134032125 is item 03212. Lower codes, including holes, stay unused.
        high = "9354134032125"
        self.assertTrue(is_valid_ean13(high))
        self.assertEqual(ean13_check_digit(high[:12]), "5")
        nxt = next_internal_barcode([
            "9354134000001",
            "9354134000018",
            high,
            "9354134010008",
            "not-a-barcode",
            None,
            "",
        ])
        self.assertEqual(nxt, "9354134032132")
        self.assertEqual(nxt[:12], "935413403213")
        self.assertEqual(nxt[12], ean13_check_digit("935413403213"))
        self.assertGreater(int(nxt[7:12]), 3212)
        # A higher item reference wins over the 03212 floor.
        above = next_internal_barcode(["9354134032125", "9354134050007"])
        self.assertEqual(above[:12], "935413405001")
        self.assertEqual(above[12], ean13_check_digit(above[:12]))
        self.assertTrue(is_valid_ean13(above))

    def test_series_exhaustion(self):
        with self.assertRaises(ValueError):
            next_internal_barcode(["9354134999990"])
