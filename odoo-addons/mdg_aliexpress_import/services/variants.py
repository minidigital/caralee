"""Decide how AliExpress SKU properties become Odoo attributes.

Odoo creates every combination of the attribute values on a product. If the
selected SKUs are not that full grid, they are imported as one attribute
named "Variant" so the combinations the user did not tick are not created.
"""

COMBINED_ATTRIBUTE = "Variant"


def plan_variants(skus):
    """Return a plan for the selected SKU dicts.

    The plan's ``skus`` are copies with a ``combination`` of ``(attribute, value)``
    pairs. ``mode`` is ``none`` (one SKU, no properties), ``matrix`` (a complete
    attribute grid) or ``combined`` (one Variant attribute).
    """
    prepared = []
    for sku in skus:
        props = []
        seen = set()
        for prop in sku.get("properties") or []:
            name = (prop.get("name") or "").strip()
            value = (prop.get("value") or "").strip()
            if not name or not value:
                continue
            if name in seen:
                name = f"{name} ({len(seen) + 1})"
            seen.add(name)
            props.append((name, value))
        prepared.append((sku, tuple(props)))

    if len(prepared) == 1 and not prepared[0][1]:
        return {
            "mode": "none",
            "attributes": [],
            "skus": [{**prepared[0][0], "combination": tuple()}],
            "warning": None,
        }

    name_sets = [tuple(name for name, _value in props) for _sku, props in prepared]
    if any(not names for names in name_sets) or len(set(name_sets)) != 1:
        return _combined(
            prepared,
            "The selected SKUs do not share one attribute set, so they are imported "
            "as a single Variant attribute.",
        )

    combos = [props for _sku, props in prepared]
    if len(set(combos)) != len(combos):
        return _combined(
            prepared,
            "Two selected SKUs have the same attributes, so they are imported "
            "as a single Variant attribute.",
        )

    attr_names = list(name_sets[0])
    values_by_attr = {name: [] for name in attr_names}
    for props in combos:
        for name, value in props:
            if value not in values_by_attr[name]:
                values_by_attr[name].append(value)
    cartesian = 1
    for name in attr_names:
        cartesian *= max(len(values_by_attr[name]), 1)
    if cartesian != len(prepared):
        return _combined(
            prepared,
            "The selected SKUs are not a complete set of every combination, so they "
            "are imported as a single Variant attribute. Odoo will not create the "
            "combinations you left unticked.",
        )
    return {
        "mode": "matrix",
        "attributes": [{"name": name, "values": values_by_attr[name]} for name in attr_names],
        "skus": [{**sku, "combination": props} for sku, props in prepared],
        "warning": None,
    }


def _combined(prepared, reason):
    counts = {}
    planned = []
    for sku, props in prepared:
        if props:
            label = " / ".join(value for _name, value in props)
        else:
            label = sku.get("label") or sku["sku_id"]
        counts[label] = counts.get(label, 0) + 1
        if counts[label] > 1:
            label = f"{label} ({sku['sku_id']})"
        planned.append({**sku, "combination": ((COMBINED_ATTRIBUTE, label),)})
    values = []
    for sku in planned:
        value = sku["combination"][0][1]
        if value not in values:
            values.append(value)
    return {
        "mode": "combined",
        "attributes": [{"name": COMBINED_ATTRIBUTE, "values": values}],
        "skus": planned,
        "warning": reason,
    }
