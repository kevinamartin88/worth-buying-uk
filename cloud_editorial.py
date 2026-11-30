"""Cloud-only weekly audience guides and a bounded, recorded growth experiment.

No desktop session or paid language-model API is used. Editorial briefs are
curated; marketplace inventory, prices, images and item details are fetched live.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import subprocess
from io import BytesIO
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
START = date(2026, 10, 5)
END = date(2026, 10, 19)
STATE = ROOT / "state" / "cloud_editorial.json"
MARKETS = ("uk", "us")
REJECT = re.compile(r"\b(parts? only|spares?|faulty|broken|repair|accessor(?:y|ies)|liners?|replacement basket|cover only|box only|digital download)\b", re.I)
GROWTH_KEYS = ("air-fryers", "air-purifiers", "robot-vacuums")


def load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def article_dir(market):
    return ROOT / ("articles" if market == "uk" else "articles-us")


def published(market):
    return load(ROOT / "state" / ("articles_published.json" if market == "uk" else "articles_us_published.json"))


def eligible(item, group, market):
    title = str(item.get("title", ""))
    if REJECT.search(title) or not re.search(group["match"], title, re.I):
        return False
    if group.get("exclude") and re.search(group["exclude"], title, re.I):
        return False
    if str((item.get("price") or {}).get("currency")) != ("GBP" if market == "uk" else "USD"):
        return False
    if group.get("new_only") and str(item.get("conditionId")) != "1000":
        return False
    if group.get("capacity"):
        capacities = re.findall(r"\b(\d+(?:\.\d+)?)\s*(?:l(?:itre|iter)?s?|qt|quart[s]?)\b", title, re.I)
        if not capacities or not all(2 <= float(n) <= 5 for n in capacities):
            return False
    # Accessibility claims must be supported by item specifics, not a search hit.
    if group.get("specifics"):
        evidence = " ".join(str(a.get("value", "")) for a in item.get("localizedAspects", []))
        if not re.search(group["specifics"], evidence, re.I):
            return False
    return bool(item.get("itemId") and item.get("image", {}).get("imageUrl"))


def collect(brief, market, slug):
    import generate_daily_articles as daily
    from src.ebay import EbayClient
    from src.product_image_quality import checked_product_image
    client = EbayClient.for_market(market)
    picks, seen = [], set()
    for group in brief["groups"]:
        query = group.get("query_" + market, group["query"])
        # Broaden discovery if narrow marketplace searches have no qualifying
        # inventory. Never relax the brief's capacity, price or photo checks.
        queries = [query, *group.get("fallback_queries_" + market, group.get("fallback_queries", []))]
        selected = None
        for search_query in dict.fromkeys(queries):
            try:
                if group.get("specifics"):
                    # Adaptive-product evidence must be checked BEFORE reducing
                    # the pool to the four generic daily recommendations.
                    candidates = client.search(query=search_query,
                        max_price=group["ceiling"][market], require_free_shipping=False,
                        affiliate_reference=slug, limit=40)
                    candidates.sort(key=lambda item: daily.listing_score(item,
                        group["ceiling"][market], "GBP" if market == "uk" else "USD",
                        query=search_query) or -1, reverse=True)
                else:
                    candidates = daily.current_picks(market, search_query, group["ceiling"][market], slug)
            except (RuntimeError, ValueError) as exc:
                print(f"[editorial-search-skip] {market} {search_query}: {exc}")
                continue
            for candidate in candidates:
                item_id = candidate.get("itemId")
                if not item_id or item_id in seen:
                    continue
                if REJECT.search(str(candidate.get("title", ""))):
                    continue
                try:
                    item = {**candidate, **client.get_item(item_id, affiliate_reference=slug)}
                except (RuntimeError, ValueError, KeyError) as exc:
                    print(f"[editorial-item-skip] {market} {item_id}: {exc}")
                    continue
                if not eligible(item, group, market):
                    continue
                availability = item.get("estimatedAvailabilities", [])
                if availability and not any(a.get("estimatedAvailabilityStatus") == "IN_STOCK" for a in availability):
                    continue
                if daily.listing_score(item, group["ceiling"][market], "GBP" if market == "uk" else "USD", query=search_query) is None:
                    continue
                try:
                    image, _, _ = checked_product_image(item["image"]["imageUrl"])
                except (RuntimeError, ValueError):
                    continue
                item["image"] = {**item["image"], "imageUrl": image}
                selected = {"item": item, "group": group, "query": search_query}
                seen.add(item["itemId"])
                break
            if selected is not None:
                break
        if selected is None:
            raise ValueError(f"No verified, relevant listing with a usable photo for {group['label']}")
        picks.append(selected)
    return picks


def escape(value):
    return html.escape(str(value), quote=True)


def render_brief(brief, market):
    parts = [f"<p>{escape(brief['intro_' + market])}</p>"]
    for title, text in brief["sections"]:
        parts.append(f"<h2>{escape(title)}</h2><p>{escape(text)}</p>")
    sources = brief.get("sources", [])
    if sources:
        parts.append("<h2>Sources and further checks</h2><ul>" + "".join(
            f'<li><a href="{escape(url)}">{escape(label)}</a></li>' for label, url in sources) + "</ul>")
    return "\n".join(parts)


def create_hero(article, market, picks, output=None):
    """Render a real listing photo and the actual brand logo, without AI costs."""
    import requests
    from PIL import Image, ImageDraw, ImageFont, ImageChops
    from src.product_image_quality import is_ebay_image, MAX_BYTES
    url = picks[0]["item"]["image"]["imageUrl"]
    if not is_ebay_image(url):
        raise ValueError("Unexpected product-image source")
    payload = bytearray()
    with requests.get(url, timeout=(5, 15), stream=True, allow_redirects=False) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Product photo unavailable")
        for chunk in response.iter_content(65536):
            payload.extend(chunk)
            if len(payload) > MAX_BYTES:
                raise ValueError("Product photo exceeds image limit")
    # Reuse the original editorial overlay and short image headline. The real
    # product stays on the image side, without a boxed catalogue-card layout.
    from src.ai_visuals import _save_clean_product_hero
    target = Path(output) if output is not None else ROOT / "assets" / "ai" / market / (article["slug"] + ".jpg")
    _save_clean_product_hero(bytes(payload), target, article, market)

