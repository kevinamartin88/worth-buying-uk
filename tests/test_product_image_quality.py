from io import BytesIO

import pytest
from PIL import Image

from src import product_image_quality as quality


def test_large_variant_is_verified_and_keeps_same_listing(monkeypatch):
    seen = []
    def dimensions(url):
        seen.append(url)
        return 1200, 900
    monkeypatch.setattr(quality, "image_dimensions", dimensions)
    url, width, height = quality.checked_product_image("https://i.ebayimg.com/images/g/product/s-l225.jpg")
    assert url == "https://i.ebayimg.com/images/g/product/s-l1600.jpg"
    assert seen == [url]
    assert (width, height) == (1200, 900)


def test_missing_large_variant_falls_back_to_adequate_original(monkeypatch):
    def dimensions(url):
        if "s-l1600" in url:
            raise OSError("missing")
        return 800, 600
    monkeypatch.setattr(quality, "image_dimensions", dimensions)
    original = "https://i.ebayimg.com/images/g/product/s-l800.jpg"
    assert quality.checked_product_image(original)[0] == original


def test_tiny_photo_blocks_publication_instead_of_being_stretched(monkeypatch):
    monkeypatch.setattr(quality, "image_dimensions", lambda url: (225, 225))
    with pytest.raises(RuntimeError, match="Replace the image before publishing"):
        quality.prepare_product_images('<img src="https://i.ebayimg.com/images/g/a/s-l225.jpg">')


def test_portrait_and_landscape_photos_share_a_frame_and_keep_product_identity(monkeypatch):
    monkeypatch.setattr(quality, "image_dimensions", lambda url: (600, 1200) if "portrait" in url else (1200, 600))
    content = '<img src="https://i.ebayimg.com/images/g/portrait/s-l225.jpg" alt="Tall product"><img src="https://i.ebayimg.com/images/g/wide/s-l225.jpg" alt="Wide product"><img src="https://example.com/chart.png">'
    result = quality.prepare_product_images(content)
    assert result.count(quality.FRAME_STYLE) == 2
    assert result.count("object-fit:contain!important") == 2
    assert 'alt="Tall product"' in result and 'alt="Wide product"' in result
    assert '<img src="https://example.com/chart.png">' in result
    assert quality.prepare_product_images(result) == result


def test_corrupt_remote_image_is_rejected(monkeypatch):
    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def raise_for_status(self): pass
        def iter_content(self, size): yield b"not an image"
    monkeypatch.setattr(quality.requests, "get", lambda *a, **k: Response())
    quality.image_dimensions.cache_clear()
    with pytest.raises(OSError):
        quality.image_dimensions("https://i.ebayimg.com/images/g/corrupt/s-l1600.jpg")


def test_remote_image_is_fully_decoded(monkeypatch):
    out = BytesIO()
    Image.new("RGB", (800, 600), "white").save(out, format="JPEG")
    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def raise_for_status(self): pass
        def iter_content(self, size): yield out.getvalue()
    monkeypatch.setattr(quality.requests, "get", lambda *a, **k: Response())
    quality.image_dimensions.cache_clear()
    assert quality.image_dimensions("https://i.ebayimg.com/images/g/valid/s-l1600.jpg") == (800, 600)



def test_official_amazon_product_image_is_preserved_and_standardised():
    content = (
        '<img class="wb-product-image" '
        'src="https://m.media-amazon.com/images/I/example._SL1200_.jpg" '
        'alt="Amazon product">'
    )
    result = quality.prepare_product_images(content)
    assert quality.FRAME_STYLE in result
    assert 'https://m.media-amazon.com/images/I/example._SL1200_.jpg' in result
    assert 'alt="Amazon product"' in result


def test_transient_timeout_retries_same_photo(monkeypatch):
    calls = []
    def dimensions(url):
        calls.append(url)
        if len(calls) < 3:
            raise quality.requests.Timeout("temporary CDN timeout")
        return 800, 600
    monkeypatch.setattr(quality, "image_dimensions", dimensions)
    monkeypatch.setattr(quality.time, "sleep", lambda _: None)
    url = "https://i.ebayimg.com/images/g/retry/s-l1600.jpg"
    assert quality.checked_product_image(url) == (url, 800, 600)
    assert calls == [url] * 3


def test_persistent_timeout_does_not_approve_an_unfetched_photo(monkeypatch):
    calls = []
    def dimensions(url):
        calls.append(url)
        raise quality.requests.Timeout("still unavailable")
    monkeypatch.setattr(quality, "image_dimensions", dimensions)
    monkeypatch.setattr(quality.time, "sleep", lambda _: None)
    with pytest.raises(quality.ProductImageUnavailable, match="still unavailable"):
        quality.checked_product_image("https://i.ebayimg.com/images/g/retry/s-l1600.jpg")
    assert len(calls) == 3


@pytest.mark.parametrize('status', [404, 429, 500, 502, 503, 504])
def test_unavailable_optional_photo_does_not_block_other_products(monkeypatch, status):
    calls = []
    monkeypatch.setattr(quality.time, "sleep", lambda _: None)
    def dimensions(url):
        calls.append(url)
        if '/unavailable/' in url:
            response = quality.requests.Response()
            response.status_code = status
            raise quality.requests.HTTPError('Retailer unavailable', response=response)
        return 800, 600
    monkeypatch.setattr(quality, 'image_dimensions', dimensions)
    unavailable = '<img class="wb-product-image" src="https://i.ebayimg.com/images/g/unavailable/s-l1600.jpg" alt="First model">'
    valid = '<img class="wb-product-image" src="https://i.ebayimg.com/images/g/valid/s-l1600.jpg" alt="Second model">'
    result = quality.prepare_product_images(unavailable + unavailable + valid + '<a href="https://example.com">Original product link</a>')
    assert result.count('wb-product-image-fallback') == 2
    assert 'Product photograph unavailable: First model' in result
    assert '/valid/s-l1600.jpg' in result and 'alt="Second model"' in result
    assert '/unavailable/s-l1600.jpg' not in result
    assert 'Original product link' in result
    # One bounded fetch sequence per image, not another sequence for its duplicate.
    assert len([url for url in calls if '/unavailable/' in url]) == (1 if status == 404 else 3)
    assert len([url for url in calls if '/valid/' in url]) == 1
    assert quality.prepare_product_images(result) == result


def test_permanent_timeout_uses_optional_photo_fallback(monkeypatch):
    monkeypatch.setattr(quality, 'image_dimensions', lambda _: (_ for _ in ()).throw(quality.requests.Timeout('timeout')))
    monkeypatch.setattr(quality.time, 'sleep', lambda _: None)
    result = quality.prepare_product_images('<img src="https://i.ebayimg.com/images/g/timeout/s-l1600.jpg" alt="Exact model">')
    assert 'wb-product-image-fallback' in result and 'Exact model' in result


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_transient_http_error_retries_same_product_image(monkeypatch, status):
    calls = []
    def dimensions(url):
        calls.append(url)
        if len(calls) < 3:
            response = quality.requests.Response()
            response.status_code = status
            raise quality.requests.HTTPError("temporary CDN failure", response=response)
        return 800, 600
    monkeypatch.setattr(quality, "image_dimensions", dimensions)
    monkeypatch.setattr(quality.time, "sleep", lambda _: None)
    url = "https://i.ebayimg.com/images/g/retry-http/s-l1600.jpg"
    assert quality.checked_product_image(url) == (url, 800, 600)
    assert calls == [url] * 3


def test_persistent_http_504_uses_safe_optional_image_fallback(monkeypatch):
    calls = []
    def dimensions(url):
        calls.append(url)
        response = quality.requests.Response()
        response.status_code = 504
        raise quality.requests.HTTPError("gateway timeout", response=response)
    monkeypatch.setattr(quality, "image_dimensions", dimensions)
    monkeypatch.setattr(quality.time, "sleep", lambda _: None)
    url = "https://i.ebayimg.com/images/g/persistent-504/s-l1600.jpg"
    result = quality.prepare_product_images(f'<img src="{url}" alt="Verified listing">')
    assert "wb-product-image-fallback" in result
    assert "Verified listing" in result
    assert url not in result
    assert len(calls) == 3
