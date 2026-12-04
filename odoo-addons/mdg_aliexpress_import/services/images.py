"""Download AliExpress gallery images without following them off the CDN."""

import base64
import ipaddress
import socket
import urllib.error
import urllib.request
from urllib.parse import urlparse

MAX_IMAGE_BYTES = 8 * 1024 * 1024
_ALLOWED_SUFFIXES = ("alicdn.com", "aliexpress-media.com")


class ImageFetchError(Exception):
    """The image URL is not safe to download or is not an image."""


def host_allowed(host):
    host = (host or "").lower().rstrip(".")
    return any(host == suffix or host.endswith("." + suffix) for suffix in _ALLOWED_SUFFIXES)


def validate_image_url(url):
    """Reject anything that is not an https URL on an AliExpress image host."""
    parsed = urlparse(url or "")
    if parsed.scheme != "https":
        raise ImageFetchError("Only https image URLs are downloaded.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or not host_allowed(host):
        raise ImageFetchError("That image host is not an AliExpress image host.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return parsed
    raise ImageFetchError("Image URLs must use a host name, not an IP address.")


def _assert_public_dns(host):
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ImageFetchError("The image host could not be resolved.") from exc
    if not infos:
        raise ImageFetchError("The image host could not be resolved.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ImageFetchError("The image host does not resolve to a public address.")


def _looks_like_image(data, content_type):
    content_type = (content_type or "").lower()
    if "svg" in content_type or data[:200].lstrip().lower().startswith(b"<"):
        return False
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    if data.startswith(b"\xff\xd8\xff"):
        return True
    if data.startswith((b"GIF87a", b"GIF89a")):
        return True
    if data.startswith(b"RIFF") and b"WEBP" in data[:16]:
        return True
    return False


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_image_url(newurl)
        _assert_public_dns(urlparse(newurl).hostname)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_image(url, timeout=20):
    """Return a base64 ASCII string, or raise ImageFetchError."""
    parsed = validate_image_url(url)
    _assert_public_dns(parsed.hostname)
    opener = urllib.request.build_opener(_SafeRedirect)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Odoo-MdgAliExpressImport/17.0", "Accept": "image/*"},
        method="GET",
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            final = urlparse(response.geturl())
            validate_image_url(response.geturl())
            _assert_public_dns(final.hostname)
            content_type = response.headers.get("Content-Type", "")
            chunks = []
            total = 0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    raise ImageFetchError("The image is larger than 8 MB.")
                chunks.append(chunk)
    except ImageFetchError:
        raise
    except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
        raise ImageFetchError("The image could not be downloaded.") from exc
    data = b"".join(chunks)
    if not data or not _looks_like_image(data, content_type):
        raise ImageFetchError("The URL did not return a PNG, JPEG, GIF or WebP image.")
    return base64.b64encode(data).decode("ascii")
