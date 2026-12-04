"""Score product photos for a plain white background, and place a cut-out on white.

Background removal is optional. ``rembg`` is imported only when a photo is
actually whitened. ``remove.bg`` is used only when an API key is set.
"""

import importlib.util
import io
import math
import urllib.error
import urllib.request

from PIL import Image

NEAR_WHITE = 235
# A flat white border scores 100. Variance is measured on 0-255 luminance.
_STDEV_FULL_SCALE = 25.0
DEFAULT_WHITENESS_THRESHOLD = 70.0
MIN_CANVAS = 1000
MAX_CANVAS = 2000
PADDING_RATIO = 0.08
_REMBG_SESSIONS = {}


class BackgroundRemovalError(Exception):
    """The background could not be removed. The import can continue."""


def score_background(image_bytes):
    """Return 0-100 for how white and even the border band is.

    The score is the share of near-white pixels in a band around the edges,
    reduced when those pixels vary in colour. A plain white studio background
    scores high. A photo whose edges are busy scores low.
    """
    image = _open_rgb(image_bytes)
    if image is None:
        return 0.0
    samples = _border_samples(image)
    if not samples:
        return 0.0
    white_share, stdev = _border_stats(samples)
    plain = max(0.0, 1.0 - (stdev / _STDEV_FULL_SCALE))
    score = white_share * plain * 100.0
    return round(max(0.0, min(100.0, score)), 2)


def choose_main_index(scores):
    """Index of the highest score. Equal scores keep the earlier image."""
    if not scores:
        return None
    best = 0
    for index, score in enumerate(scores):
        if score > scores[best]:
            best = index
    return best


def needs_whitening(best_score, threshold):
    """True when no image is white enough and a cut-out should be offered."""
    if best_score is None:
        return False
    return best_score < threshold


def thumbnail_base64(image_bytes, size=128):
    """Small PNG, base64, for the preview list. Empty when the file is unreadable."""
    import base64

    image = _open_rgb(image_bytes)
    if image is None:
        return False
    image.thumbnail((size, size))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def prepare_main_image(image_bytes, whiten, backend="auto", api_key=None, model_name="u2net"):
    """Return ``(image_bytes, keep_original_as_extra, warning)``.

    ``warning`` is set when whitening was asked for and could not be done.
    The original bytes are returned in that case and the import must continue.
    """
    if not whiten:
        return image_bytes, False, None
    try:
        cutout = remove_background(image_bytes, backend=backend, api_key=api_key, model_name=model_name)
        return composite_on_white(cutout), True, None
    except BackgroundRemovalError as exc:
        return image_bytes, False, (
            "The background was not removed (%s). The original image was kept." % exc
        )


def remove_background(image_bytes, backend="auto", api_key=None, model_name="u2net"):
    """Return PNG bytes with a transparent background."""
    backend = (backend or "auto").strip().lower()
    if backend == "off":
        raise BackgroundRemovalError("background removal is turned off in Settings")
    if backend == "rembg":
        return _remove_with_rembg(image_bytes, model_name)
    if backend == "removebg":
        return _remove_with_removebg(image_bytes, api_key)
    if backend != "auto":
        raise BackgroundRemovalError("unknown background removal backend")
    if importlib.util.find_spec("rembg"):
        return _remove_with_rembg(image_bytes, model_name)
    if api_key:
        return _remove_with_removebg(image_bytes, api_key)
    raise BackgroundRemovalError(
        "no background removal backend is available. Install rembg on the Odoo server, "
        "or save a remove.bg API key"
    )


def composite_on_white(cutout_bytes):
    """Centre the opaque subject on pure white, in a square of at least 1000px."""
    cutout = _open_rgba(cutout_bytes)
    if cutout is None:
        raise BackgroundRemovalError("the cut-out image could not be read")
    alpha = cutout.getchannel("A").point(lambda pixel: 255 if pixel > 16 else 0)
    bbox = alpha.getbbox()
    if not bbox:
        raise BackgroundRemovalError("background removal did not leave a product")
    subject = cutout.crop(bbox)
    subject_w, subject_h = subject.size
    inner_ratio = 1.0 - (2.0 * PADDING_RATIO)
    needed = int(math.ceil(max(subject_w, subject_h) / inner_ratio))
    side = max(MIN_CANVAS, min(MAX_CANVAS, needed))
    inner = max(1, int(side * inner_ratio))
    scale = min(inner / float(subject_w), inner / float(subject_h))
    resized = (
        max(1, int(round(subject_w * scale))),
        max(1, int(round(subject_h * scale))),
    )
    if resized != subject.size:
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        subject = subject.resize(resized, resample)
    canvas = Image.new("RGB", (side, side), (255, 255, 255))
    left = (side - subject.size[0]) // 2
    top = (side - subject.size[1]) // 2
    canvas.paste(subject, (left, top), subject)
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG")
    return buffer.getvalue()


def _remove_with_rembg(image_bytes, model_name):
    try:
        from rembg import new_session, remove
    except ImportError as exc:
        raise BackgroundRemovalError(
            "rembg is not installed in the Python environment that runs Odoo"
        ) from exc
    model_name = (model_name or "u2net").strip() or "u2net"
    try:
        session = _REMBG_SESSIONS.get(model_name)
        if session is None:
            session = new_session(model_name)
            _REMBG_SESSIONS[model_name] = session
        result = remove(image_bytes, session=session)
    except Exception as exc:
        raise BackgroundRemovalError("rembg could not remove the background") from exc
    if not result:
        raise BackgroundRemovalError("rembg returned an empty image")
    return result


def _remove_with_removebg(image_bytes, api_key):
    api_key = (api_key or "").strip()
    if not api_key:
        raise BackgroundRemovalError("no remove.bg API key is saved in Settings")
    boundary = "----MdgAliExpressBoundary"
    body = _multipart(image_bytes, boundary)
    request = urllib.request.Request(
        "https://api.remove.bg/v1.0/removebg",
        data=body,
        method="POST",
        headers={
            "X-Api-Key": api_key,
            "Content-Type": "multipart/form-data; boundary=%s" % boundary,
            "Accept": "image/png",
            "User-Agent": "Odoo-MdgAliExpressImport/17.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = response.read(12 * 1024 * 1024)
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        detail = _removebg_error(exc.read(8000))
        raise BackgroundRemovalError("remove.bg returned HTTP %s (%s)" % (exc.code, detail)) from exc
    except urllib.error.URLError as exc:
        raise BackgroundRemovalError("remove.bg could not be reached") from exc
    if status >= 400 or not payload or not payload.startswith(b"\x89PNG"):
        raise BackgroundRemovalError("remove.bg did not return a PNG")
    return payload


def _removebg_error(raw):
    text = ""
    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        text = ""
    if '"title"' in text:
        start = text.find('"title"')
        snippet = text[start:start + 120]
        return snippet.replace("\n", " ")[:80]
    return "request rejected"


def _multipart(image_bytes, boundary):
    chunks = []

    def field(name, value):
        chunks.append(
            (
                "--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                % (boundary, name, value)
            ).encode("utf-8")
        )

    field("size", "auto")
    field("format", "png")
    chunks.append(
        (
            "--%s\r\nContent-Disposition: form-data; name=\"image_file\"; filename=\"product.png\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n" % boundary
        ).encode("utf-8")
    )
    chunks.append(image_bytes)
    chunks.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(chunks)


def _open_rgb(image_bytes):
    try:
        return Image.open(io.BytesIO(image_bytes)).convert("RGB")
    except Exception:
        return None


def _open_rgba(image_bytes):
    try:
        return Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    except Exception:
        return None


def _border_samples(image):
    width, height = image.size
    if width < 1 or height < 1:
        return []
    if min(width, height) < 8:
        return list(image.getdata())
    band = max(2, min(40, int(round(min(width, height) * 0.08))))
    strips = [
        image.crop((0, 0, width, band)),
        image.crop((0, max(band, height - band), width, height)),
        image.crop((0, band, band, max(band, height - band))),
        image.crop((max(band, width - band), band, width, max(band, height - band))),
    ]
    samples = []
    for strip in strips:
        if strip.size[0] and strip.size[1]:
            samples.extend(strip.getdata())
    return samples


def _border_stats(samples):
    count = len(samples)
    white = 0
    total = 0.0
    for red, green, blue in samples:
        if red >= NEAR_WHITE and green >= NEAR_WHITE and blue >= NEAR_WHITE:
            white += 1
        total += (red + green + blue) / 3.0
    mean = total / count
    variance = 0.0
    for red, green, blue in samples:
        luminance = (red + green + blue) / 3.0
        variance += (luminance - mean) ** 2
    return white / float(count), (variance / count) ** 0.5
