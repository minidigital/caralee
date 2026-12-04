from odoo.tests.common import TransactionCase

from odoo.addons.mdg_aliexpress_import.services.variants import plan_variants


def _sku(sku_id, properties):
    return {
        "sku_id": sku_id,
        "properties": [{"name": name, "value": value} for name, value in properties],
    }


class TestVariantPlan(TransactionCase):
    def test_single_sku_without_properties(self):
        plan = plan_variants([_sku("1", [])])
        self.assertEqual(plan["mode"], "none")
        self.assertEqual(plan["attributes"], [])

    def test_complete_matrix_keeps_attributes(self):
        plan = plan_variants([
            _sku("1", [("Color", "Red"), ("Size", "S")]),
            _sku("2", [("Color", "Red"), ("Size", "M")]),
            _sku("3", [("Color", "Blue"), ("Size", "S")]),
            _sku("4", [("Color", "Blue"), ("Size", "M")]),
        ])
        self.assertEqual(plan["mode"], "matrix")
        self.assertEqual(
            [spec["name"] for spec in plan["attributes"]],
            ["Color", "Size"],
        )

    def test_incomplete_matrix_uses_one_variant_attribute(self):
        plan = plan_variants([
            _sku("1", [("Color", "Red"), ("Size", "S")]),
            _sku("2", [("Color", "Blue"), ("Size", "M")]),
        ])
        self.assertEqual(plan["mode"], "combined")
        self.assertEqual(plan["attributes"][0]["name"], "Variant")
        self.assertEqual(plan["attributes"][0]["values"], ["Red / S", "Blue / M"])
        self.assertTrue(plan["warning"])
