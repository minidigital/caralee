from odoo import fields, models

from .aliexpress_account import (
    KEY_ACCESS,
    KEY_APP_KEY,
    KEY_APP_SECRET,
    KEY_CURRENCY,
    KEY_LANGUAGE,
    KEY_REFRESH,
    KEY_SHIP_TO,
)


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    mdg_aliexpress_app_key = fields.Char(
        string="App Key",
        config_parameter=KEY_APP_KEY,
    )
    mdg_aliexpress_app_secret = fields.Char(
        string="App Secret",
        config_parameter=KEY_APP_SECRET,
    )
    mdg_aliexpress_access_token = fields.Char(
        string="Access Token",
        config_parameter=KEY_ACCESS,
    )
    mdg_aliexpress_refresh_token = fields.Char(
        string="Refresh Token",
        config_parameter=KEY_REFRESH,
    )
    mdg_aliexpress_ship_to_country = fields.Char(
        string="Ship-to country",
        default="AU",
        config_parameter=KEY_SHIP_TO,
    )
    mdg_aliexpress_target_currency = fields.Char(
        string="AliExpress currency",
        default="AUD",
        config_parameter=KEY_CURRENCY,
    )
    mdg_aliexpress_target_language = fields.Char(
        string="Language",
        default="EN",
        config_parameter=KEY_LANGUAGE,
    )
    # Plain fields, filled in get_values. Computed fields are left out of the
    # settings form onchange and render blank.
    mdg_aliexpress_token_status = fields.Char(string="Token status", readonly=True)
    mdg_aliexpress_callback_url = fields.Char(string="OAuth callback URL", readonly=True)

    def get_values(self):
        res = super().get_values()
        account = self.env["mdg.aliexpress.account"]
        res.update({
            "mdg_aliexpress_token_status": account.token_status(),
            "mdg_aliexpress_callback_url": account.callback_url(),
        })
        return res

    def action_mdg_aliexpress_authorize(self):
        self.ensure_one()
        url = self.env["mdg.aliexpress.account"].build_authorize_url()
        return {
            "type": "ir.actions.act_url",
            "url": url,
            "target": "self",
        }

    def action_mdg_aliexpress_refresh_token(self):
        self.ensure_one()
        self.env["mdg.aliexpress.account"].refresh()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": "AliExpress",
                "message": "The access token was refreshed.",
                "type": "success",
                "sticky": False,
            },
        }
