"""Read an ``aliexpress.ds.product.get`` payload into a fixed set of fields.

Only listing data is kept. Account, buyer and address fields are ignored even
if a response contains them.
"""

import json
import re
from urllib.parse import urlparse

from .htmltext import html_to_text

_ITEM_PATH = re.compile(r"/item/(?:[^/?#]+/)?(\d{6,20})(?:\.html)?", re.IGNORECASE)
_QUERY_ID = re.compile(r"(?:product_id|productId|item_id)=(\d{6,20})")
_SHORT = re.compile(r"aliexpress\.[a-z.]+/_[0-9a-z]+", re.IGNORECASE)


class ParseError(ValueError):
    """The listing URL or the API payload could not be read."""


def parse_product_id(value):
    """Return the numeric AliExpress product id from a URL or a bare id."""
    value = (value or "").strip()
    if re.fullmatch(r"\d{6,20}", value):
        return value
    lowered = value.lower()
    host = (urlparse(value).hostname or "").lower()
    if "aliexpress." not in lowered and "aliexpress." not in host:
        raise ParseError("Paste an AliExpress item URL or a numeric product ID.")
    match = _ITEM_PATH.search(value)
    if match:
        return match.group(1)
    match = _QUERY_ID.search(value)
    if match:
        return match.group(1)
    if _SHORT.search(value) or "/_" in lowered:
        raise ParseError(
            "This looks like a short AliExpress link. Open the listing and paste "
            "the full item URL, or paste the numeric product ID."
        )
    numbers = re.findall(r"\d{10,20}", value)
    if len(numbers) == 1:
        return numbers[0]
    raise ParseError(
        "Could not find an AliExpress product ID in that value. "
        "Paste the item URL or the numeric product ID."
    )


def product_url(product_id):
    return f"https://www.aliexpress.com/item/{product_id}.html"


def normalize_product(payload, product_id):
    """Return the listing fields this module is allowed to store."""
    result = _extract_result(payload)
    base = _first_dict(result.get("ae_item_base_info_dto"))
    package = _first_dict(result.get("package_info_dto"))
    logistics = _first_dict(result.get("logistics_info_dto"))
    multimedia = _first_dict(result.get("ae_multimedia_info_dto"))
    warnings = []
    requested = str(product_id)
    returned = str(base.get("product_id") or requested)
    if returned != requested:
        warnings.append(
            f"AliExpress returned product {returned} for requested id {requested}. "
            "The requested id is the one stored on the Odoo product."
        )
    name = (base.get("subject") or "").strip() or f"AliExpress {requested}"
    if len(name) > 1000:
        name = name[:1000].rstrip()
    description = html_to_text(base.get("detail") or base.get("mobile_detail") or "")
    skus = []
    seen = set()
    raw_skus = _as_list(
        result.get("ae_item_sku_info_dtos"),
        "ae_item_sku_info_d_t_o",
        "ae_item_sku_info_dto",
    )
    for raw in raw_skus:
        if not isinstance(raw, dict):
            continue
        sku_id = str(raw.get("sku_id") or "").strip()
        if not sku_id:
            warnings.append("A SKU without a sku_id was skipped.")
            continue
        if sku_id in seen:
            warnings.append(f"Duplicate SKU {sku_id} was skipped.")
            continue
        seen.add(sku_id)
        price = _positive_float(raw.get("offer_sale_price"))
        if price is None:
            price = _positive_float(raw.get("sku_price"))
        properties = []
        for prop in _as_list(
            raw.get("ae_sku_property_dtos"),
            "ae_sku_property_d_t_o",
            "ae_sku_property_dto",
        ):
            if not isinstance(prop, dict):
                continue
            prop_name = (prop.get("sku_property_name") or "").strip()
            prop_value = (
                prop.get("property_value_definition_name")
                or prop.get("sku_property_value")
                or ""
            ).strip()
            if not prop_name or not prop_value:
                continue
            properties.append({
                "name": prop_name,
                "value": prop_value,
                "image_url": _https_url(prop.get("sku_image")),
            })
        image_url = next((prop["image_url"] for prop in properties if prop.get("image_url")), None)
        label = " / ".join(f"{prop['name']}: {prop['value']}" for prop in properties) or sku_id
        skus.append({
            "sku_id": sku_id,
            "sku_attr": str(raw.get("sku_attr") or raw.get("id") or "") or None,
            "sku_code": str(raw.get("sku_code") or "").strip() or None,
            "price": price,
            "currency": (str(raw.get("currency_code") or "").strip().upper() or None),
            "stock": _optional_int(raw.get("sku_available_stock")),
            "image_url": image_url,
            "properties": properties,
            "label": label,
        })
    if not skus:
        raise ParseError("AliExpress returned this listing without any SKUs.")
    weight = _positive_float(package.get("gross_weight"))
    if weight is not None and weight > 100:
        warnings.append(
            "AliExpress gross weight is above 100. It was stored as kilograms, "
            "which is the unit in the API example."
        )
    currency = next((sku["currency"] for sku in skus if sku.get("currency")), None)
    return {
        "product_id": requested,
        "url": product_url(requested),
        "name": name,
        "description": description,
        "status": (base.get("product_status_type") or "") or None,
        "currency": currency,
        "image_urls": _split_urls(multimedia.get("image_urls")),
        "weight_kg": weight,
        "length_cm": _positive_float(package.get("package_length")),
        "width_cm": _positive_float(package.get("package_width")),
        "height_cm": _positive_float(package.get("package_height")),
        "lead_time_days": _optional_int(logistics.get("delivery_time")),
        "skus": skus,
        "warnings": warnings,
    }


def _extract_result(payload):
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ParseError("AliExpress returned a response that was not JSON.") from exc
    if not isinstance(payload, dict):
        raise ParseError("AliExpress returned an unexpected response.")
    error = payload.get("error_response")
    if isinstance(error, dict):
        message = error.get("msg") or error.get("code") or "AliExpress request failed."
        raise ParseError(str(message)[:300])
    response = None
    for key, value in payload.items():
        if key.endswith("_response") and isinstance(value, dict):
            response = value
            break
    if response is None and "result" in payload:
        response = payload
    if response is None:
        raise ParseError("AliExpress returned a response without a product.")
    rsp_code = response.get("rsp_code", response.get("code"))
    if rsp_code not in (None, 200, "200", 0, "0"):
        message = response.get("rsp_msg") or response.get("msg") or f"AliExpress error {rsp_code}"
        raise ParseError(str(message)[:300])
    result = response.get("result", response)
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except json.JSONDecodeError as exc:
            raise ParseError("AliExpress returned a product result that was not JSON.") from exc
    if not isinstance(result, dict):
        raise ParseError("AliExpress returned a product result that could not be read.")
    if result.get("success") is False:
        message = result.get("rsp_msg") or result.get("msg") or "AliExpress product request failed."
        raise ParseError(str(message)[:300])
    return result


def _as_list(node, *wrapper_keys):
    if not node:
        return []
    if isinstance(node, list):
        return node
    if isinstance(node, dict):
        for key in wrapper_keys:
            if key in node:
                return _as_list(node[key], *wrapper_keys)
        if len(node) == 1:
            only = next(iter(node.values()))
            if isinstance(only, list):
                return only
        if any(key in node for key in ("sku_id", "sku_property_name", "sku_property_value")):
            return [node]
    return []


def _first_dict(node):
    if isinstance(node, dict):
        return node
    if isinstance(node, list) and node and isinstance(node[0], dict):
        return node[0]
    return {}


def _positive_float(value):
    if value in (None, "", False):
        return None
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    if number < 0:
        return None
    return number


def _optional_int(value):
    if value in (None, "", False):
        return None
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _https_url(value):
    value = (value or "").strip()
    if value.startswith("https://"):
        return value
    return None


def _split_urls(value):
    if not value:
        return []
    if isinstance(value, list):
        parts = value
    else:
        parts = re.split(r"[;|]", str(value))
    urls = []
    for part in parts:
        url = _https_url(part)
        if url and url not in urls:
            urls.append(url)
    return urls
