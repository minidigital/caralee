import io
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image

from odoo.tests.common import TransactionCase

from odoo.addons.mdg_aliexpress_import.services.background import (
    BackgroundRemovalError,
    choose_main_index,
    composite_on_white,
    needs_whitening,
    prepare_main_image,
    remove_background,
    score_background,
)


def _png(size, fill, paint=None):
    image = Image.new("RGB", size, fill)
    if paint:
        paint(image)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _white_product():
    def paint(image):
        for x in range(30, 50):
            for y in range(30, 50):
                image.putpixel((x, y), (20, 40, 180))

    return _png((80, 80), (255, 255, 255), paint)


def _busy_product():
    def paint(image):
        width, height = image.size
        for x in range(width):
            colour = (220, 20, 20) if (x // 4) % 2 == 0 else (20, 20, 220)
            for y in range(height):
                image.putpixel((x, y), colour)

    return _png((80, 80), (0, 0, 0), paint)


def _red_cutout():
    image = Image.new("RGBA", (24, 48), (200, 15, 15, 255))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class TestBackgroundScore(TransactionCase):
    def test_white_border_scores_higher_than_a_busy_border(self):
        white = score_background(_white_product())
        busy = score_background(_busy_product())
        self.assertGreaterEqual(white, 70)
        self.assertLess(busy, 30)
        self.assertGreater(white, busy)

    def test_highest_score_is_chosen_and_ties_keep_the_first(self):
        self.assertEqual(choose_main_index([10, 80, 40]), 1)
        self.assertEqual(choose_main_index([55, 55, 10]), 0)
        self.assertIsNone(choose_main_index([]))

    def test_unreadable_image_scores_zero(self):
        self.assertEqual(score_background(b"not-an-image"), 0.0)

    def test_whitening_is_offered_only_below_the_threshold(self):
        self.assertFalse(needs_whitening(70, 70))
        self.assertTrue(needs_whitening(69.9, 70))
        self.assertFalse(needs_whitening(None, 70))

    def test_cutout_is_centred_on_a_white_square(self):
        result = composite_on_white(_red_cutout())
        image = Image.open(io.BytesIO(result)).convert("RGB")
        self.assertGreaterEqual(image.size[0], 1000)
        self.assertEqual(image.size[0], image.size[1])
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        self.assertEqual(image.getpixel((image.size[0] - 1, image.size[1] // 2)), (255, 255, 255))
        centre = image.getpixel((image.size[0] // 2, image.size[1] // 2))
        self.assertGreater(centre[0], 150)
        self.assertGreater(centre[0], centre[1])

    def test_missing_backend_keeps_the_original(self):
        original = _busy_product()
        with patch(
            "odoo.addons.mdg_aliexpress_import.services.background.importlib.util.find_spec",
            return_value=None,
        ):
            result, keep_original, warning = prepare_main_image(original, whiten=True, backend="auto")
        self.assertEqual(result, original)
        self.assertFalse(keep_original)
        self.assertIn("no background removal backend", warning)

    def test_mocked_removal_replaces_the_background_and_keeps_a_flag_for_the_original(self):
        def fake_remove(image_bytes, backend="auto", api_key=None, model_name="u2net"):
            return _red_cutout()

        with patch(
            "odoo.addons.mdg_aliexpress_import.services.background.remove_background",
            side_effect=fake_remove,
        ):
            result, keep_original, warning = prepare_main_image(_busy_product(), whiten=True, backend="rembg")
        self.assertIsNone(warning)
        self.assertTrue(keep_original)
        image = Image.open(io.BytesIO(result)).convert("RGB")
        self.assertEqual(image.getpixel((2, 2)), (255, 255, 255))
        self.assertGreaterEqual(image.size[0], 1000)

    def test_removebg_error_does_not_include_the_api_key(self):
        def http_error(request, timeout=60):
            raise HTTPError(
                "https://api.remove.bg/v1.0/removebg",
                403,
                "Forbidden",
                Message(),
                io.BytesIO(b'{"title":"Forbidden"}'),
            )

        with patch(
            "odoo.addons.mdg_aliexpress_import.services.background.urllib.request.urlopen",
            side_effect=http_error,
        ):
            with self.assertRaises(BackgroundRemovalError) as caught:
                remove_background(b"png", backend="removebg", api_key="super-secret-key")
        self.assertNotIn("super-secret-key", str(caught.exception))
