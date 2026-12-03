import socket
from unittest.mock import patch

from odoo.tests.common import TransactionCase

from odoo.addons.mdg_aliexpress_import.services.images import (
    ImageFetchError,
    fetch_image,
    host_allowed,
    validate_image_url,
)


class TestImageUrls(TransactionCase):
    def test_allows_alicdn_https_only(self):
        validate_image_url("https://ae01.alicdn.com/kf/example.jpg")
        self.assertTrue(host_allowed("ae01.alicdn.com"))
        with self.assertRaises(ImageFetchError):
            validate_image_url("http://ae01.alicdn.com/kf/example.jpg")
        with self.assertRaises(ImageFetchError):
            validate_image_url("https://example.com/kf/example.jpg")
        with self.assertRaises(ImageFetchError):
            validate_image_url("https://127.0.0.1/secret")

    def test_private_dns_is_rejected_before_download(self):
        with patch(
            "odoo.addons.mdg_aliexpress_import.services.images.socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
        ):
            with self.assertRaises(ImageFetchError):
                fetch_image("https://ae01.alicdn.com/kf/example.jpg")
