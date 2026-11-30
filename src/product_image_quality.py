"""Consistent, verified retailer photographs for article product cards."""
from __future__ import annotations

import html
import logging
import re
import time
from functools import lru_cache
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urlsplit, urlunsplit

import requests
from PIL import Image

DISPLAY_SIZE = 280
MIN_SOURCE_EDGE = DISPLAY_SIZE * 2
MAX_BYTES = 8 * 1024 * 1024
FRAME_STYLE = (
    "width:280px!important;max-width:100%!important;aspect-ratio:1/1;"
    "margin:0 auto 14px;display:flex;align-items:center;justify-content:center;"
    "background:#fff;overflow:hidden;"
)
IMAGE_STYLE = (
    "width:100%!important;height:100%!important;max-width:100%!important;"
    "max-height:100%!important;object-fit:contain!important;"
    "display:block;margin:0!important;border-radius:10px;"
)
LOG = logging.getLogger(__name__)


class ProductImageUnavailable(RuntimeError):
    """The retailer could not serve the photograph; no quality verdict exists."""


def _unavailable_response(error):
    if isinstance(error, (requests.Timeout, requests.ConnectionError)):
        return True
    response = getattr(error, 'response', None)
    return isinstance(error, requests.HTTPError) and response is not None and (
        response.status_code in (404, 410, 429) or response.status_code >= 500
    )


def is_ebay_image(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.hostname == "i.ebayimg.com" and parsed.port in (None, 443)


def is_amazon_image(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in {
            "m.media-amazon.com",
            "images-na.ssl-images-amazon.com",
            "images-eu.ssl-images-amazon.com",
        }
        and parsed.port in (None, 443)
    )


@lru_cache(maxsize=512)
def image_dimensions(url: str) -> tuple[int, int]:
    """Read bounded image bytes and decode the entire image, not just its header."""
    if not is_ebay_image(url):
        raise ValueError("Unsupported retailer image host")
    with requests.get(url, timeout=(5, 10), stream=True, allow_redirects=False) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Image did not return HTTP 200")
        payload = bytearray()
        for chunk in response.iter_content(65536):
            payload.extend(chunk)
            if len(payload) > MAX_BYTES:
                raise ValueError("Retailer image exceeds 8 MB")
    with Image.open(BytesIO(payload)) as image:
        image.verify()
    with Image.open(BytesIO(payload)) as image:
        image.load()
        return image.size


def checked_product_image(url: str) -> tuple[str, int, int]:
    """Try the same listing image at larger resolution; never swap products."""
    parts = urlsplit(url)
    larger_path = re.sub(r"/s-l\d+(?=\.[A-Za-z]+$)", "/s-l1600", parts.path)
    larger = urlunsplit(parts._replace(path=larger_path))
    errors = []
    unavailable = []
    for candidate in dict.fromkeys((larger, url)):
        try:
            for attempt in range(3):
                try:
                    width, height = image_dimensions(candidate)
                    break
                except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as exc:
                    response = getattr(exc, "response", None)
                    status = getattr(response, "status_code", None)
                    transient = isinstance(exc, (requests.Timeout, requests.ConnectionError)) or (
                        isinstance(exc, requests.HTTPError)
                        and status is not None
                        and (status == 429 or status >= 500)
                    )
                    if not transient or attempt == 2:
                        raise
                    LOG.warning(
                        "[product-image-retry] Retrying same retailer image after %s (attempt %s/3): %s",
                        status or type(exc).__name__, attempt + 1, candidate,
                    )
                    time.sleep(attempt + 1)
            if max(width, height) < MIN_SOURCE_EDGE:
                raise ValueError(f"only {width}x{height}; need at least {MIN_SOURCE_EDGE}px on the long edge")
            if min(width, height) < 100:
                raise ValueError("image is too narrow to present a useful product photograph")
            LOG.info("[product-image-ok] %sx%s in %spx frame: %s", width, height, DISPLAY_SIZE, candidate)
            return candidate, width, height
        except (requests.RequestException, OSError, ValueError) as exc:
            errors.append(str(exc))
            unavailable.append(_unavailable_response(exc))
    if unavailable and all(unavailable):
        raise ProductImageUnavailable(f"Retailer photograph unavailable for {url}: {'; '.join(errors)}")
    raise RuntimeError(f"Product image quality check failed for {url}: {'; '.join(errors)}. Replace the image before publishing.")


def product_image_html(url: str, title: str) -> str:
    return (
        f'<div class="wb-product-image-frame" style="{FRAME_STYLE}">'
        f'<img class="wb-product-image" src="{html.escape(url, quote=True)}" '
        f'alt="{html.escape(title, quote=True)}" loading="lazy" decoding="async" '
        f'style="{IMAGE_STYLE}"></div>'
    )


def unavailable_product_image_html(title: str) -> str:
    label = html.escape(f"Product photograph unavailable: {title}", quote=True)
    return (f'<div class="wb-product-image-frame wb-product-image-fallback" style="{FRAME_STYLE}">'
            f'<span role="img" aria-label="{label}" style="display:flex;align-items:center;justify-content:center;width:100%;height:100%;background:#e5f3f0;border-radius:14px;color:#007f7d">'
            '<svg width="72" height="72" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">'
            '<rect x="10" y="7" width="28" height="35" rx="3"/><path d="M17 16h14m-14 8h14m-14 8h10"/>'
            '</svg></span></div>')


class _ImageTag(HTMLParser):
    def handle_starttag(self, tag, attrs):
        self.attrs = dict(attrs)


def prepare_product_images(content: str) -> str:
    """Validate photos; an unavailable optional photo cannot stop publishing."""
    content = re.sub(
        r'<div class="wb-product-image-frame"[^>]*>\s*(<img\b[^>]*>)\s*</div>',
        r'\1', content, flags=re.IGNORECASE,
    )
    unavailable_urls = set()
    def replace(match):
        parser = _ImageTag()
        parser.feed(match.group(0))
        attrs = parser.attrs
        url = attrs.get("src", "")
        if is_amazon_image(url):
            # Amazon Creators API images.primary.large is already the official
            # product image resource, so preserve it and standardise the card.
            return product_image_html(url, attrs.get("alt", "Product photograph"))
        if not is_ebay_image(url):
            if "wb-product-image" in (attrs.get("class") or "").split():
                raise RuntimeError(f"Product image quality check requires a supported retailer image: {url}")
            return match.group(0)
        if url in unavailable_urls:
            return unavailable_product_image_html(attrs.get("alt", "Product"))
        try:
            checked_url, _, _ = checked_product_image(url)
        except ProductImageUnavailable as error:
            unavailable_urls.add(url)
            LOG.warning("[product-image-unavailable] Optional photo replaced by a guide icon: %s", error)
            return unavailable_product_image_html(attrs.get("alt", "Product"))
        # A fixed square viewport gives every product the same visual allocation.
        # Contain preserves portrait/landscape product shapes without cropping.
        return product_image_html(checked_url, attrs.get("alt", "Product photograph"))

    return re.sub(r"<img\b[^>]*>", replace, content, flags=re.IGNORECASE)

