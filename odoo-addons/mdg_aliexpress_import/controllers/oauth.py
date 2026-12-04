import html
import logging

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from ..models.aliexpress_account import OAUTH_STATE_KEY

_logger = logging.getLogger(__name__)


class MdgAliExpressOAuth(http.Controller):
    @http.route("/mdg_aliexpress/oauth/callback", type="http", auth="user", methods=["GET"])
    def oauth_callback(self, code=None, state=None, error=None, error_description=None, **kwargs):
        if not request.env.user.has_group("base.group_system"):
            return request.make_response(
                "Only a settings administrator can connect AliExpress.",
                status=403,
            )
        expected = request.session.pop(OAUTH_STATE_KEY, None)
        if not expected or not state or not _same(str(expected), str(state)):
            return _page(
                "The authorization session did not match. Start Authorize again from Settings."
            )
        if error or not code:
            return _page(error_description or error or "AliExpress did not return an authorization code.")
        try:
            request.env["mdg.aliexpress.account"].sudo().exchange_code(code)
        except UserError as exc:
            return _page(str(exc))
        except Exception:
            _logger.exception("AliExpress token exchange failed.")
            return _page("AliExpress did not accept the authorization code.")
        return _page(
            "AliExpress is connected. You can close this page and return to Settings.",
            ok=True,
        )


def _same(expected, actual):
    import hmac

    return hmac.compare_digest(expected, actual)


def _page(message, ok=False):
    colour = "#0b6b3a" if ok else "#8a1f11"
    body = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>AliExpress</title></head>
<body style="font-family: sans-serif; margin: 2rem;">
<p style="color: %s;">%s</p>
</body>
</html>""" % (colour, html.escape(message))
    return request.make_response(body, headers=[("Content-Type", "text/html; charset=utf-8")])
