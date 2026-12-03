"""HTTP client for the AliExpress Open Platform IOP gateway.

Business calls, including ``aliexpress.ds.product.get``, are POST form
requests to ``https://api-sg.aliexpress.com/sync``. The API name is a signed
parameter and is not prefixed.

Token calls are POST form requests to ``https://api-sg.aliexpress.com/rest``
plus the API path. That path is prefixed to the signature. The App Secret is
the HMAC key and is never sent as a parameter.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .signing import sign_iop

GATEWAY = "https://api-sg.aliexpress.com"
PRODUCT_METHOD = "aliexpress.ds.product.get"
TOKEN_CREATE_PATH = "/auth/token/create"
TOKEN_REFRESH_PATH = "/auth/token/refresh"
USER_AGENT = "Odoo-MdgAliExpressImport/17.0"
_TOKEN_KEYS = (
    "access_token",
    "refresh_token",
    "expires_in",
    "refresh_expires_in",
    "expire_time",
    "refresh_token_valid_time",
)


class AliExpressError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class AliExpressClient:
    def __init__(self, app_key, app_secret, access_token=None, transport=None, timeout=30):
        self.app_key = app_key
        self.app_secret = app_secret
        self.access_token = access_token
        self.transport = transport or self._default_transport
        self.timeout = timeout

    def get_product(self, product_id, ship_to_country, target_currency, target_language):
        return self.call_business(PRODUCT_METHOD, {
            "product_id": str(product_id),
            "ship_to_country": ship_to_country,
            "target_currency": target_currency,
            "target_language": target_language,
        })

    def create_token(self, code):
        return self.call_system(TOKEN_CREATE_PATH, {"code": code})

    def refresh_token(self, refresh_token):
        return self.call_system(TOKEN_REFRESH_PATH, {"refresh_token": refresh_token})

    def call_business(self, method, business_params):
        params = {
            "method": method,
            "app_key": self.app_key,
            "timestamp": str(int(time.time() * 1000)),
            "sign_method": "sha256",
        }
        if self.access_token:
            params["access_token"] = self.access_token
        params.update(_string_params(business_params))
        params["sign"] = sign_iop(self.app_secret, params, api_path="")
        return self.transport(f"{GATEWAY}/sync", params, self.timeout)

    def call_system(self, api_path, business_params):
        params = {
            "app_key": self.app_key,
            "timestamp": str(int(time.time() * 1000)),
            "sign_method": "sha256",
        }
        params.update(_string_params(business_params))
        params["sign"] = sign_iop(self.app_secret, params, api_path=api_path)
        return self.transport(f"{GATEWAY}/rest{api_path}", params, self.timeout)

    @staticmethod
    def _default_transport(url, form, timeout):
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "api-sg.aliexpress.com":
            raise AliExpressError("Refusing to call a host other than api-sg.aliexpress.com.")
        data = urllib.parse.urlencode(form).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read(2_000_000)
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as exc:
            raw = exc.read(2_000_000)
            status = exc.code
        except urllib.error.URLError as exc:
            raise AliExpressError("Could not reach AliExpress.") from exc
        return _decode_response(raw, status)


def extract_token(payload):
    """Copy token fields only. Account and buyer identifiers are dropped."""
    if not isinstance(payload, dict):
        raise AliExpressError("AliExpress returned a token response that was not JSON.")
    error = payload.get("error_response")
    if isinstance(error, dict):
        raise AliExpressError(
            str(error.get("msg") or "AliExpress token request failed.")[:300],
            code=error.get("code"),
        )
    found = {}

    def walk(node, depth):
        if not isinstance(node, dict) or depth > 4:
            return
        for key in _TOKEN_KEYS:
            value = node.get(key)
            if value not in (None, "") and key not in found:
                found[key] = value
        for value in node.values():
            if isinstance(value, dict):
                walk(value, depth + 1)

    walk(payload, 0)
    if not found.get("access_token"):
        raise AliExpressError("AliExpress did not return an access token.")
    return {key: found[key] for key in _TOKEN_KEYS if key in found}


def _string_params(params):
    cleaned = {}
    for key, value in params.items():
        if value is None or value == "":
            continue
        cleaned[str(key)] = str(value)
    return cleaned


def _decode_response(raw, status):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AliExpressError(f"AliExpress returned HTTP {status} that was not text.") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AliExpressError(f"AliExpress returned HTTP {status} that was not JSON.") from exc
    if not isinstance(payload, dict):
        raise AliExpressError("AliExpress returned an unexpected response.")
    error = payload.get("error_response")
    if isinstance(error, dict):
        raise AliExpressError(
            str(error.get("msg") or error.get("code") or "AliExpress request failed.")[:300],
            code=error.get("code"),
        )
    if status >= 400:
        raise AliExpressError(f"AliExpress returned HTTP {status}.")
    return payload
