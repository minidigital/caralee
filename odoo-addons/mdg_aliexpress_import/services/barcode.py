"""GS1 check digit and the Mini Digital internal barcode series.

The series is an EAN-13 whose first 7 digits are the company prefix
``9354134``. The next 5 digits are the item reference. The last digit is the
GS1 check digit.
"""

import re

PREFIX = "9354134"
ITEM_WIDTH = 5
# 9354134032125 is already issued (item reference 03212). Anything at or
# below that is in use, including codes this database has not stored.
SERIES_FLOOR_ITEM = 3212
_SERIES = re.compile(r"^9354134(\d{5})(\d)$")


def ean13_check_digit(body12):
    """Return the EAN-13 check digit for 12 data digits.

    Odd positions from the left (1, 3, 5, ...) have weight 1. Even positions
    have weight 3. This matches GS1's published example ``4006381333931``.
    """
    if not isinstance(body12, str) or len(body12) != 12 or not body12.isdigit():
        raise ValueError("An EAN-13 body must be 12 digits.")
    total = 0
    for index, character in enumerate(body12):
        weight = 1 if index % 2 == 0 else 3
        total += int(character) * weight
    return str((10 - (total % 10)) % 10)


def is_valid_ean13(code):
    if not isinstance(code, str) or len(code) != 13 or not code.isdigit():
        return False
    return ean13_check_digit(code[:12]) == code[12]


def next_internal_barcode(existing):
    """Return the next barcode after the highest ``9354134`` code.

    ``existing`` is an iterable of barcode strings from active and archived
    products and variants. The next item reference is one past the highest
    5-digit reference already present, and never at or below item ``03212``
    (``9354134032125``). Holes under that high-water mark are left empty.
    The check digit is computed again for the new 12-digit body. A code whose
    check digit is wrong still counts toward the high-water mark, so that
    item reference is not issued again.
    """
    used = set()
    max_item = SERIES_FLOOR_ITEM
    for code in existing:
        if not code:
            continue
        used.add(str(code).strip())
        match = _SERIES.match(str(code).strip())
        if match:
            max_item = max(max_item, int(match.group(1)))
    item = max_item
    while True:
        item += 1
        if item > 99999:
            raise ValueError("The internal barcode series 9354134 is exhausted (item 99999).")
        body = f"{PREFIX}{item:0{ITEM_WIDTH}d}"
        code = body + ean13_check_digit(body)
        if code not in used:
            return code
