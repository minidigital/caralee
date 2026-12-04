"""AliExpress Open Platform (IOP) request signing.

Documented in Open Platform guides 1366 and 1367:

* Sort every parameter except ``sign`` by name (ASCII).
* Skip empty values.
* Concatenate ``name`` + ``value``.
* For system APIs whose path contains ``/``, put that path in front.
* HMAC-SHA256 with the App Secret, uppercase hexadecimal.

``sign_method`` is ``sha256``. That name means HMAC-SHA256, not a bare digest.
"""

import hashlib
import hmac


def sign_iop(app_secret, params, api_path=""):
    """Return the uppercase HMAC-SHA256 signature for ``params``."""
    if not app_secret:
        raise ValueError("An AliExpress App Secret is required to sign the request.")
    pieces = []
    if api_path and "/" in api_path:
        pieces.append(api_path)
    for key in sorted(params):
        if key == "sign":
            continue
        value = params[key]
        if value is None or value == "":
            continue
        pieces.append(f"{key}{value}")
    payload = "".join(pieces).encode("utf-8")
    digest = hmac.new(app_secret.encode("utf-8"), payload, hashlib.sha256)
    return digest.hexdigest().upper()
