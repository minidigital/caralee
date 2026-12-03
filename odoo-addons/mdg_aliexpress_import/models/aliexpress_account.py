"""AliExpress credentials live in system parameters, readable by Settings admins."""

import logging
import time
import urllib.parse
from datetime import datetime, timezone

from odoo import api, models
from odoo.exceptions import UserError
from odoo.http import request

from ..services.client import AliExpressClient, AliExpressError, extract_token

_logger = logging.getLogger(__name__)

KEY_APP_KEY = "mdg_aliexpress_import.app_key"
KEY_APP_SECRET = "mdg_aliexpress_import.app_secret"
KEY_ACCESS = "mdg_aliexpress_import.access_token"
KEY_REFRESH = "mdg_aliexpress_import.refresh_token"
KEY_ACCESS_EXPIRES = "mdg_aliexpress_import.access_expires_at"
KEY_REFRESH_EXPIRES = "mdg_aliexpress_import.refresh_expires_at"
KEY_SHIP_TO = "mdg_aliexpress_import.ship_to_country"
KEY_CURRENCY = "mdg_aliexpress_import.target_currency"
KEY_LANGUAGE = "mdg_aliexpress_import.target_language"
REFRESH_MARGIN_SECONDS = 30 * 60
OAUTH_STATE_KEY = "mdg_aliexpress_oauth_state"


class MdgAliExpressAccount(models.AbstractModel):
    _name = "mdg.aliexpress.account"
    _description = "AliExpress API credentials"

    def _params(self):
        return self.env["ir.config_parameter"].sudo()

    def _remember_oauth_state(self, state):
        try:
            session = request.session
        except RuntimeError:
            return
        if session is not None:
            session[OAUTH_STATE_KEY] = state

    def callback_url(self):
        base = (self._params().get_param("web.base.url") or "").rstrip("/")
        return f"{base}/mdg_aliexpress/oauth/callback"

    def build_authorize_url(self):
        app_key = self._params().get_param(KEY_APP_KEY)
        if not app_key:
            raise UserError("Save the AliExpress App Key in Settings before authorizing.")
        import secrets

        state = secrets.token_urlsafe(24)
        self._remember_oauth_state(state)
        query = urllib.parse.urlencode({
            "response_type": "code",
            "force_auth": "true",
            "redirect_uri": self.callback_url(),
            "client_id": app_key,
            "state": state,
        })
        return f"https://api-sg.aliexpress.com/oauth/authorize?{query}"

    def exchange_code(self, code):
        if not code:
            raise UserError("AliExpress did not return an authorization code.")
        client = self._client(with_token=False)
        try:
            payload = client.create_token(code)
            token = extract_token(payload)
        except AliExpressError as exc:
            raise UserError(str(exc)) from exc
        self.store_token(token)
        _logger.info("AliExpress access token stored after authorization.")

    def refresh(self):
        refresh_token = self._params().get_param(KEY_REFRESH)
        if not refresh_token:
            raise UserError("There is no AliExpress refresh token to use. Authorize again.")
        self._ensure_refresh_still_valid()
        client = self._client(with_token=False)
        try:
            payload = client.refresh_token(refresh_token)
            token = extract_token(payload)
        except AliExpressError as exc:
            raise UserError(str(exc)) from exc
        self.store_token(token)
        _logger.info("AliExpress access token refreshed.")

    def store_token(self, token):
        """Persist the token pair and expiries. Never persist account identifiers."""
        params = self._params()
        params.set_param(KEY_ACCESS, token["access_token"])
        if token.get("refresh_token"):
            params.set_param(KEY_REFRESH, token["refresh_token"])
        access_expires = _expiry_unix(token.get("expire_time"), token.get("expires_in"))
        if access_expires:
            params.set_param(KEY_ACCESS_EXPIRES, str(int(access_expires)))
        refresh_expires = _expiry_unix(
            token.get("refresh_token_valid_time"),
            token.get("refresh_expires_in"),
        )
        if refresh_expires:
            params.set_param(KEY_REFRESH_EXPIRES, str(int(refresh_expires)))

    def token_status(self):
        raw = self._params().get_param(KEY_ACCESS_EXPIRES)
        if not raw:
            return "No expiry stored. Paste a token or use Authorize."
        try:
            stamp = float(raw)
        except ValueError:
            return "The stored token expiry could not be read."
        when = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if stamp < time.time():
            return f"Access token expired at {when}."
        return f"Access token expires at {when}."

    def ensure_fresh_token(self):
        params = self._params()
        raw = params.get_param(KEY_ACCESS_EXPIRES)
        if not raw or not params.get_param(KEY_REFRESH):
            return
        try:
            expires = float(raw)
        except ValueError:
            return
        remaining = expires - time.time()
        if remaining > REFRESH_MARGIN_SECONDS:
            return
        if remaining <= 0 and not self._refresh_still_valid():
            raise UserError(
                "The AliExpress access token has expired. Refresh it or authorize again "
                "in Settings → Inventory → AliExpress."
            )
        if self._refresh_still_valid():
            self.refresh()

    def fetch_product(self, product_id, ship_to_country, target_currency, target_language):
        self.ensure_fresh_token()
        client = self._client(with_token=True)
        try:
            return client.get_product(
                product_id,
                ship_to_country,
                target_currency,
                target_language,
            )
        except AliExpressError as exc:
            raise UserError(str(exc)) from exc

    def _client(self, with_token):
        params = self._params()
        app_key = params.get_param(KEY_APP_KEY) or ""
        app_secret = params.get_param(KEY_APP_SECRET) or ""
        token = params.get_param(KEY_ACCESS) or ""
        if not app_key or not app_secret or (with_token and not token):
            raise UserError(
                "AliExpress is not configured. A settings administrator needs to save the "
                "App Key, App Secret and access token under Settings → Inventory → AliExpress."
            )
        return AliExpressClient(app_key, app_secret, token if with_token else None)

    def _refresh_still_valid(self):
        raw = self._params().get_param(KEY_REFRESH_EXPIRES)
        if not raw:
            return True
        try:
            return float(raw) > time.time()
        except ValueError:
            return True

    def _ensure_refresh_still_valid(self):
        if not self._refresh_still_valid():
            raise UserError(
                "The AliExpress refresh token has expired. Authorize the application again."
            )

    @api.model
    def default_ship_to(self):
        return self._params().get_param(KEY_SHIP_TO) or "AU"

    @api.model
    def default_currency(self):
        return self._params().get_param(KEY_CURRENCY) or "AUD"

    @api.model
    def default_language(self):
        return self._params().get_param(KEY_LANGUAGE) or "EN"


def _expiry_unix(absolute_ms, relative_seconds):
    if absolute_ms not in (None, "", False):
        try:
            return float(absolute_ms) / 1000.0
        except (TypeError, ValueError):
            pass
    if relative_seconds not in (None, "", False):
        try:
            return time.time() + float(relative_seconds)
        except (TypeError, ValueError):
            pass
    return None
