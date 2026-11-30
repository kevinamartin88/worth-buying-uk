from PIL import Image, ImageDraw

from src import ai_visuals


def test_new_guide_uses_verified_photo_before_curated_scene(monkeypatch, tmp_path):
    from unittest.mock import Mock
    photo = Mock(return_value=True)
    monkeypatch.setattr(ai_visuals, '_generate_verified_product_hero', photo)
    monkeypatch.setattr(ai_visuals, 'curated_background', Mock(side_effect=AssertionError('Scene must not replace a product photo')))
    monkeypatch.setattr(ai_visuals.requests, 'post', Mock(side_effect=AssertionError('No generated lifestyle scene')))
    monkeypatch.setattr(ai_visuals, '_write_style_marker', Mock())
    article = {'slug': 'new-smartwatches', 'title': 'Smartwatches buying guide'}
    assert ai_visuals.generate_image(article, 'uk', tmp_path / 'hero.jpg', '', '')
    photo.assert_called_once()


def test_missing_photo_creates_clean_fallback_without_credentials_or_generation(monkeypatch, tmp_path):
    from unittest.mock import Mock
    monkeypatch.setattr(ai_visuals, '_generate_verified_product_hero', lambda *args: False)
    monkeypatch.setattr(ai_visuals.requests, 'post', Mock(side_effect=AssertionError('No generated product')))
    article = {'slug': 'new-advice', 'title': 'A clearer buying decision'}
    output = tmp_path / 'hero.jpg'
    assert ai_visuals.generate_image(article, 'us', output, '', '')
    with Image.open(output) as image:
        assert image.size == (ai_visuals.OUTPUT_WIDTH, ai_visuals.OUTPUT_HEIGHT)
        assert all(channel > 235 for channel in image.getpixel((10, 100)))
    assert ai_visuals.generate_image(article, 'us', output, '', '') is False


def test_market_builds_new_hero_without_cloudflare_credentials(monkeypatch, tmp_path):
    import json
    folder = tmp_path / 'articles'
    folder.mkdir()
    (folder / 'new.json').write_text(json.dumps({'slug': 'new-guide', 'title': 'New guide', 'mode': 'publish'}))
    monkeypatch.setattr(ai_visuals, 'ROOT', tmp_path)
    monkeypatch.delenv('CLOUDFLARE_ACCOUNT_ID', raising=False)
    monkeypatch.delenv('CLOUDFLARE_API_TOKEN', raising=False)
    monkeypatch.setattr(ai_visuals, '_generate_verified_product_hero', lambda *args: False)
    assert ai_visuals.generate_market('uk') == 1
    assert (tmp_path / 'assets/ai/uk/new-guide.jpg').is_file()


def test_flux_schnell_payload_matches_provider_contract(monkeypatch):
    monkeypatch.setattr(ai_visuals, "MODEL", "@cf/black-forest-labs/flux-1-schnell")
    monkeypatch.setattr(ai_visuals, "build_prompt", lambda *args: "x" * 2500)
    payload = ai_visuals.image_request_payload({}, "uk")
    assert set(payload) == {'prompt', 'steps'}
    assert payload['steps'] == 4
    assert len(payload['prompt']) <= 2048
    assert 'no text' in payload['prompt']
    assert 'No typography' in payload['prompt']


def test_verified_product_photo_is_preferred_and_unrelated_hosts_ignored(monkeypatch):
    from unittest.mock import Mock
    import cloud_editorial
    from src import product_image_quality
    checked = Mock(return_value=('https://i.ebayimg.com/images/g/product/s-l1600.jpg', 800, 800))
    render = Mock()
    monkeypatch.setattr(product_image_quality, 'checked_product_image', checked)
    monkeypatch.setattr(cloud_editorial, 'create_hero', render)
    article = {'slug': 'example', 'content_html': '<img src="https://example.com/ad.jpg" alt="Ad"><img src="https://i.ebayimg.com/images/g/product/s-l800.jpg" alt="Advertised product">'}
    assert ai_visuals._generate_verified_product_hero(article, 'uk')
    checked.assert_called_once_with('https://i.ebayimg.com/images/g/product/s-l800.jpg')
    assert render.call_args.args[2][0]['item']['image']['imageUrl'].endswith('/s-l1600.jpg')


def test_long_retailer_name_fits_inside_featured_card():
    draw = ImageDraw.Draw(Image.new("RGB", (800, 200), "white"))
    name = "Choice Furniture Superstore"

    font = ai_visuals._fit_single_line_font(
        draw,
        name,
        max_width=576,
        start_size=34,
        minimum_size=22,
    )

    assert ai_visuals._measure(draw, name, font)[0] <= 576


def test_truncated_choice_furniture_name_is_normalized_for_existing_articles():
    article = {"featured_retailer": "Choice Furniture Supersto"}

    assert ai_visuals._featured_retailer(article) == "Choice Furniture Superstore"
    assert ai_visuals._article_style_version(article).endswith("+choice-furniture-name-fit-v1")



def test_refresh_badge_uses_reader_friendly_date():
    article = {
        "_promotion": {
            "is_refresh": True,
            "daily_featured_date": "2026-10-06",
        }
    }
    assert ai_visuals._updated_badge_text(article) == "Updated on 6 October 2026"
    assert "updated-badge-v1-updated-on-6-october-2026" in ai_visuals._article_style_version(article)


def test_new_article_has_no_updated_badge():
    article = {
        "_promotion": {
            "is_refresh": False,
            "daily_featured_date": "2026-10-06",
        }
    }
    assert ai_visuals._updated_badge_text(article) == ""



def test_air_fryer_direction_forbids_ovens():
    article = {
        "title": "Best Air Fryers Worth Buying in the USA (2026)",
        "labels": ["Home & Kitchen", "Air Fryers", "USA"],
        "hero_image_kicker": "AIR FRYER GUIDE",
    }
    direction = ai_visuals._visual_direction(article)
    assert "basket-style countertop air fryer" in direction
    assert "pull-out drawer seam" in direction
    assert "built-in oven" in direction
    assert "toaster-oven shape" in direction
    assert "transparent or glass front panel" in direction
    assert "air-fryer-subject-v4" in ai_visuals._article_style_version(article)


def test_air_fryer_product_candidate_rejects_oven_and_uses_real_basket_photo():
    article = {
        "content_html": (
            '<img src="https://i.ebayimg.com/images/g/oven/s-l225.jpg" '
            'alt="Gourmia 14-Quart Air Fryer Oven Rotisserie Convection">'
            '<img src="https://i.ebayimg.com/images/g/basket/s-l225.jpg" '
            'alt="9.5 QT Dual Basket Air Fryer with Double Basket">'
        )
    }

    candidate = ai_visuals._air_fryer_product_candidate(article)

    assert candidate == (
        "https://i.ebayimg.com/images/g/basket/s-l1600.jpg",
        "9.5 QT Dual Basket Air Fryer with Double Basket",
    )


def test_air_fryer_product_candidate_returns_none_when_only_oven_products_exist():
    article = {
        "content_html": (
            '<img src="https://i.ebayimg.com/images/g/oven/s-l1600.jpg" '
            'alt="12L Air Fryer Oven with Rotisserie and French Door">'
        )
    }

    assert ai_visuals._air_fryer_product_candidate(article) is None


def test_air_fryer_negative_prompt_forbids_oven_forms():
    article = {
        "title": "Best Air Fryers Worth Buying in the USA (2026)",
        "labels": ["Air Fryers", "USA"],
    }
    prompt = ai_visuals.negative_prompt(article)
    assert "toaster oven" in prompt
    assert "glass door" in prompt
    assert "air fryer oven" in prompt
    assert "oven rack" in prompt
