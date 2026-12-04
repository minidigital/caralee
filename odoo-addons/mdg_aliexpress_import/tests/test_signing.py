from urllib.parse import urlencode

from odoo.tests.common import TransactionCase

from odoo.addons.mdg_aliexpress_import.services.client import (
    AliExpressClient,
    extract_token,
)
from odoo.addons.mdg_aliexpress_import.services.signing import sign_iop

# Published vectors from AliExpress Open Platform HTTP sample (doc 1366),
# App Secret "helloworld".
BUSINESS_PARAMS = {
    "access_token": "test",
    "app_key": "123456",
    "timestamp": "1517820392000",
    "sign_method": "sha256",
    "aliexpress_category_id": "200135143",
    "method": "aliexpress.logistics.redefining.getonlinelogisticsinfo",
}
BUSINESS_SIGN = "F7F7926B67316C9D1E8E15F7E66940ED3059B1638C497D77973F30046EFB5BBB"
SYSTEM_PARAMS = {
    "app_key": "12345678",
    "code": "3_500102_JxZ05Ux3cnnSSUm6dCxYg6Q26",
    "timestamp": "1517820392000",
    "sign_method": "sha256",
}
SYSTEM_SIGN = "35607762342831B6A417A0DED84B79C05FEFBF116969C48AD6DC00279A9F4D81"


class TestAliExpressSigning(TransactionCase):
    def test_business_vector_does_not_prefix_the_method(self):
        self.assertEqual(sign_iop("helloworld", BUSINESS_PARAMS, api_path=""), BUSINESS_SIGN)

    def test_system_vector_prefixes_the_api_path(self):
        self.assertEqual(
            sign_iop("helloworld", SYSTEM_PARAMS, api_path="/auth/token/create"),
            SYSTEM_SIGN,
        )

    def test_empty_values_are_left_out(self):
        with_empty = dict(BUSINESS_PARAMS, optional="")
        self.assertEqual(sign_iop("helloworld", with_empty), BUSINESS_SIGN)

    def test_product_get_request_is_signed_and_hides_the_secret(self):
        captured = {}

        def transport(url, form, timeout):
            captured["url"] = url
            captured["form"] = dict(form)
            return {"aliexpress_ds_product_get_response": {"rsp_code": 200, "result": {}}}

        client = AliExpressClient("123456", "helloworld", "token-value", transport=transport)
        client.get_product("1005001", "AU", "AUD", "EN")
        form = captured["form"]
        self.assertEqual(captured["url"], "https://api-sg.aliexpress.com/sync")
        self.assertEqual(form["method"], "aliexpress.ds.product.get")
        self.assertEqual(form["ship_to_country"], "AU")
        self.assertEqual(form["target_currency"], "AUD")
        self.assertEqual(form["target_language"], "EN")
        self.assertEqual(form["product_id"], "1005001")
        self.assertNotIn("app_secret", form)
        signed = dict(form)
        sign = signed.pop("sign")
        self.assertEqual(sign, sign_iop("helloworld", signed, api_path=""))
        self.assertNotIn("helloworld", urlencode(form))

    def test_token_create_prefixes_the_path_and_omits_the_secret(self):
        captured = {}

        def transport(url, form, timeout):
            captured["url"] = url
            captured["form"] = dict(form)
            return {"access_token": "a", "refresh_token": "r", "expires_in": 60}

        client = AliExpressClient("12345678", "helloworld", transport=transport)
        client.create_token("auth-code")
        form = captured["form"]
        self.assertEqual(captured["url"], "https://api-sg.aliexpress.com/rest/auth/token/create")
        self.assertNotIn("app_secret", form)
        self.assertNotIn("access_token", form)
        signed = dict(form)
        sign = signed.pop("sign")
        self.assertEqual(sign, sign_iop("helloworld", signed, api_path="/auth/token/create"))

    def test_extract_token_drops_account_identifiers(self):
        token = extract_token({
            "access_token": "access-1",
            "refresh_token": "refresh-1",
            "expires_in": 3600,
            "user_nick": "buyer-nick",
            "account": "person@example.com",
            "user_id": "999",
        })
        self.assertEqual(token["access_token"], "access-1")
        self.assertNotIn("user_nick", token)
        self.assertNotIn("account", token)
        self.assertNotIn("user_id", token)
        self.assertNotIn("buyer-nick", str(token))
