from __future__ import annotations

import html
import json
import math
import os
import re
import requests
from datetime import date, datetime, timezone
from statistics import median
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

from src.amazon_creators import AmazonCreatorsClient
from src.ebay import EbayClient
from src.product_image_quality import checked_product_image, product_image_html
from src.product_relevance import streaming_player, streaming_player_aspects, streaming_query, product_mismatch_reason
from src.price_tracking import refresh_tracked_prices
from src.google_trends import rank_topics_by_trends, trend_keyword_for_title
from src.google_shopping_trends import rank_topics_by_google_shopping
from src.editorial_policy import (
    publication_day, distinct_products, comparison_decisions,
    observed_research_topics, ready_for_edition, commissionable_product_links,
)
from src.publication_quality import repair_affiliate_links
from src.traffic_growth import (
    buyer_fit_copy,
    ctr_description,
    ctr_title,
    factual_pros_cons,
    pick_badges,
    traffic_opportunity_score,
    worth_buying_score,
)
from src.usa_conversion import (
    relevant_product, live_listing, cards_html, amazon_direct, tracking_script, EXPERIMENT,
)


ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / "state" / "daily_article_generator.json"
PRICE_HISTORY_PATH = ROOT / "state" / "daily_price_history.json"
REFRESH_AFTER_DAYS = 56
LONDON_TZ = ZoneInfo("Europe/London")

# Prefer observed commercial search demand over a simple topic rotation.
# If optional Google sources are unavailable, retain seasonal shopping intent.
MIN_FRESH_TREND_SCORE = 55.0
MIN_TREND_DEMAND_SCORE = 40.0
MIN_GSC_DEMAND_SCORE = 50.0
MIN_GSC_IMPRESSIONS = 10.0
MIN_COMBINED_DEMAND_SCORE = 40.0


# Live-data outages do not create extra posts or productless editions.
# The fallback order is seasonal first, then evergreen high-intent shopping.
SEASONAL_FALLBACKS = {
    1: ("portable-heaters", "electric-blankets", "dehumidifiers", "air-purifiers", "coffee-machines", "slow-cookers", "jump-starters", "battery-chargers"),
    2: ("portable-heaters", "electric-blankets", "dehumidifiers", "air-purifiers", "coffee-machines", "jump-starters", "battery-chargers", "robot-vacuums"),
    3: ("pressure-washers", "garden-tool-sets", "cordless-drills", "storage-bins", "steam-mops", "carpet-cleaners", "air-purifiers", "robot-vacuums"),
    4: ("lawn-mowers", "garden-tool-sets", "hedge-trimmers", "pressure-washers", "cordless-drills", "storage-bins", "carpet-cleaners", "robot-vacuums"),
    5: ("lawn-mowers", "hedge-trimmers", "garden-tool-sets", "pressure-washers", "portable-griddles", "tower-fans", "luggage", "power-banks"),
    6: ("tower-fans", "portable-griddles", "luggage", "power-banks", "bluetooth-speakers", "car-phone-mounts", "dash-cams", "portable-gaming-systems"),
    7: ("tower-fans", "portable-griddles", "luggage", "power-banks", "bluetooth-speakers", "car-phone-mounts", "dash-cams", "portable-gaming-systems"),
    8: ("tower-fans", "luggage", "power-banks", "backpacks", "printers", "tablets", "laptops", "wireless-earbuds"),
    9: ("dehumidifiers", "portable-heaters", "electric-blankets", "dash-cams", "jump-starters", "battery-chargers", "air-purifiers", "coffee-machines", "slow-cookers"),
    10: ("dehumidifiers", "portable-heaters", "electric-blankets", "jump-starters", "battery-chargers", "dash-cams", "air-purifiers", "coffee-machines", "slow-cookers"),
    11: ("portable-heaters", "electric-blankets", "dehumidifiers", "jump-starters", "battery-chargers", "air-fryers", "large-capacity-air-fryers", "coffee-machines", "gaming-headsets"),
    12: ("portable-heaters", "electric-blankets", "dehumidifiers", "air-fryers", "large-capacity-air-fryers", "coffee-machines", "gaming-headsets", "bluetooth-speakers", "streaming-devices"),
}

EVERGREEN_HIGH_INTENT = (
    "air-fryers",
    "large-capacity-air-fryers",
    "cordless-vacuums",
    "robot-vacuums",
    "coffee-machines",
    "tvs",
    "soundbars",
    "wireless-earbuds",
    "smartwatches",
    "tablets",
    "dash-cams",
    "power-banks",
    "security-cameras",
    "video-doorbells",
    "pressure-washers",
    "cordless-drills",
    "tyre-inflators",
    "jump-starters",
    "battery-chargers",
    "gaming-headsets",
)


# Concentrate publishing into a handful of commercial clusters so WorthBuying
# builds topical authority instead of scattering one-off articles everywhere.
# These clusters also map cleanly to products people commonly buy online.
AUTHORITY_CLUSTERS = {
    "Kitchen & Small Appliances": (
        "air-fryers", "large-capacity-air-fryers", "coffee-machines",
        "food-processors", "slow-cookers", "blenders", "stand-mixers",
    ),
    "Cleaning & Home Climate": (
        "cordless-vacuums", "robot-vacuums", "dehumidifiers", "air-purifiers",
        "portable-heaters", "electric-blankets", "carpet-cleaners", "steam-mops",
        "storage-bins", "non-slip-hangers",
    ),
    "Consumer Tech": (
        "tvs", "soundbars", "wireless-earbuds", "smartwatches", "tablets",
        "power-banks", "ssds", "security-cameras", "video-doorbells",
    ),
    "Motoring": (
        "dash-cams", "tyre-inflators", "jump-starters", "battery-chargers",
        "car-phone-mounts", "car-vacuums",
    ),
    "DIY & Garden": (
        "pressure-washers", "cordless-drills", "lawn-mowers", "hedge-trimmers",
        "leaf-blowers", "garden-tool-sets",
    ),
    "Gaming & Entertainment": (
        "gaming-headsets", "gaming-keyboards", "gaming-mice", "game-controllers",
        "portable-gaming-systems", "streaming-devices", "bluetooth-speakers", "projectors",
    ),
    "Smart Home & Connectivity": (
        "wifi-routers", "mesh-wifi", "security-cameras", "video-doorbells",
        "smart-plugs", "smart-light-switches", "webcams", "printers",
    ),
    "Lifestyle & Personal Care": (
        "hair-dryers", "electric-toothbrushes", "electric-shavers", "hair-straighteners",
        "loungewear", "beauty-sets", "seasonal-hobby-kits", "luggage",
        "backpacks", "office-chairs",
    ),
}
AUTHORITY_CORE_KEYS = tuple(
    dict.fromkeys(
        key
        for cluster_keys in AUTHORITY_CLUSTERS.values()
        for key in cluster_keys
    )
)


def authority_cluster_for_topic(topic_key: str) -> str:
    for name, keys in AUTHORITY_CLUSTERS.items():
        if topic_key in keys:
            return name
    return "Other"



def shopping_candidate_topics(
    available: list[tuple],
    month: int,
    limit: int = 36,
) -> list[tuple]:
    """Shortlist commercial product topics for external Google Shopping research."""
    by_key = {topic[0]: topic for topic in available}
    chosen: list[tuple] = []
    seen: set[str] = set()

    def add(key: str) -> None:
        topic = by_key.get(key)
        if topic and key not in seen and len(chosen) < limit:
            chosen.append(topic)
            seen.add(key)

    for key in SEASONAL_FALLBACKS.get(month, ()):
        add(key)

    # Guarantee the Google Shopping comparison sees a genuinely mixed shortlist.
    # Without this pass, the seasonal and evergreen lists can fill the shortlist
    # before gaming, lifestyle, smart-home and other commercial categories are
    # ever considered.
    for cluster_keys in AUTHORITY_CLUSTERS.values():
        added = 0
        for key in cluster_keys:
            before = len(chosen)
            add(key)
            if len(chosen) > before:
                added += 1
            if added >= 2 or len(chosen) >= limit:
                break

    for key in EVERGREEN_HIGH_INTENT:
        add(key)

    # Keep broad coverage after seasonal + proven commercial-intent topics.
    for topic in available:
        if len(chosen) >= limit:
            break
        if topic[0] not in seen:
            chosen.append(topic)
            seen.add(topic[0])

    return chosen


TOPICS = [
    ("air-fryers", "Air Fryers", "air fryer", 450, 500, "Home & Kitchen", "AIR FRYER GUIDE"),
    ("large-capacity-air-fryers", "Large Capacity Air Fryers", "large family air fryer", 550, 600, "Home & Kitchen", "FAMILY AIR FRYER GUIDE"),
    ("tvs", "TVs", "4K smart TV", 1400, 1800, "Tech", "TV BUYING GUIDE"),
    ("cordless-vacuums", "Cordless Vacuum Cleaners", "cordless vacuum cleaner", 600, 700, "Home & Kitchen", "VACUUM BUYING GUIDE"),
    ("coffee-machines", "Coffee Machines", "coffee machine", 900, 1000, "Home & Kitchen", "COFFEE MACHINE GUIDE"),
    ("dehumidifiers", "Dehumidifiers", "dehumidifier", 450, 500, "Home & Kitchen", "DEHUMIDIFIER GUIDE"),
    ("robot-vacuums", "Robot Vacuum Cleaners", "robot vacuum cleaner", 900, 1000, "Home & Kitchen", "ROBOT VACUUM GUIDE"),
    ("soundbars", "Soundbars", "soundbar", 900, 1000, "Tech", "SOUNDBAR BUYING GUIDE"),
    ("monitors", "Computer Monitors", "27 inch monitor", 700, 800, "Tech", "MONITOR BUYING GUIDE"),
    ("dash-cams", "Dash Cams", "dash cam", 450, 500, "Motoring", "DASH CAM BUYING GUIDE"),
    ("wireless-earbuds", "Wireless Earbuds", "wireless earbuds", 350, 400, "Tech", "EARBUDS BUYING GUIDE"),
    ("smartwatches", "Smartwatches", "smartwatch", 700, 800, "Tech", "SMARTWATCH BUYING GUIDE"),
    ("tablets", "Tablets", "tablet", 1000, 1200, "Tech", "TABLET BUYING GUIDE"),
    ("blenders", "Blenders", "blender", 400, 450, "Home & Kitchen", "BLENDER BUYING GUIDE"),
    ("kettles", "Kettles", "electric kettle", 250, 300, "Home & Kitchen", "KETTLE BUYING GUIDE"),
    ("microwaves", "Microwaves", "microwave oven", 450, 500, "Home & Kitchen", "MICROWAVE BUYING GUIDE"),
    ("slow-cookers", "Slow Cookers", "slow cooker", 250, 300, "Home & Kitchen", "SLOW COOKER GUIDE"),
    ("stand-mixers", "Stand Mixers", "stand mixer", 800, 900, "Home & Kitchen", "STAND MIXER GUIDE"),
    ("food-processors", "Food Processors", "food processor", 500, 600, "Home & Kitchen", "FOOD PROCESSOR GUIDE"),
    ("steam-mops", "Steam Mops", "steam mop", 300, 350, "Home & Kitchen", "STEAM MOP GUIDE"),
    ("carpet-cleaners", "Carpet Cleaners", "carpet cleaning machine washer", 600, 700, "Home & Kitchen", "CARPET CLEANER GUIDE"),
    ("air-purifiers", "Air Purifiers", "air purifier", 600, 700, "Home & Kitchen", "AIR PURIFIER GUIDE"),
    ("tower-fans", "Tower Fans", "tower fan", 300, 350, "Home & Kitchen", "FAN BUYING GUIDE"),
    ("portable-heaters", "Portable Heaters", "portable electric heater", 250, 300, "Home & Kitchen", "HEATER BUYING GUIDE"),
    ("power-banks", "Power Banks", "USB C power bank", 180, 200, "Tech", "POWER BANK GUIDE"),
    ("usb-c-chargers", "USB-C Chargers", "USB C charger", 150, 180, "Tech", "CHARGER BUYING GUIDE"),
    ("keyboards", "Computer Keyboards", "computer keyboard", 300, 350, "Tech", "KEYBOARD BUYING GUIDE"),
    ("computer-mice", "Computer Mice", "computer mouse", 220, 250, "Tech", "MOUSE BUYING GUIDE"),
    ("webcams", "Webcams", "webcam", 250, 300, "Tech", "WEBCAM BUYING GUIDE"),
    ("printers", "Home Printers", "home printer", 450, 500, "Tech", "PRINTER BUYING GUIDE"),
    ("wifi-routers", "Wi-Fi Routers", "wifi router", 450, 500, "Tech", "WI-FI ROUTER GUIDE"),
    ("mesh-wifi", "Mesh Wi-Fi Systems", "mesh wifi system", 700, 800, "Tech", "MESH WI-FI GUIDE"),
    ("security-cameras", "Home Security Cameras", "home security camera", 500, 600, "Tech", "SECURITY CAMERA GUIDE"),
    ("video-doorbells", "Video Doorbells", "video doorbell", 350, 400, "Tech", "VIDEO DOORBELL GUIDE"),
    ("smart-plugs", "Smart Plugs", "smart plug", 120, 150, "Tech", "SMART PLUG GUIDE"),
    ("bluetooth-speakers", "Bluetooth Speakers", "bluetooth speaker", 450, 500, "Tech", "SPEAKER BUYING GUIDE"),
    ("projectors", "Home Projectors", "home projector", 1200, 1400, "Tech", "PROJECTOR BUYING GUIDE"),
    ("office-chairs", "Office Chairs", "office chair", 700, 800, "Home & Kitchen", "OFFICE CHAIR GUIDE"),
    ("luggage", "Luggage", "suitcase luggage", 450, 500, "Home & Kitchen", "LUGGAGE BUYING GUIDE"),
    ("backpacks", "Backpacks", "backpack", 250, 300, "Home & Kitchen", "BACKPACK BUYING GUIDE"),
    ("cordless-drills", "Cordless Drills", "cordless drill", 450, 500, "Home & Kitchen", "CORDLESS DRILL GUIDE"),
    ("pressure-washers", "Pressure Washers", "pressure washer", 700, 800, "Home & Kitchen", "PRESSURE WASHER GUIDE"),
    ("tool-sets", "Tool Sets", "tool set", 500, 600, "Motoring", "TOOL SET BUYING GUIDE"),
    ("tyre-inflators", "Tyre Inflators", "tyre inflator", 220, 250, "Motoring", "TYRE INFLATOR GUIDE"),
    ("jump-starters", "Car Jump Starters", "car jump starter", 300, 350, "Motoring", "JUMP STARTER GUIDE"),
    ("car-vacuums", "Car Vacuum Cleaners", "car vacuum cleaner", 180, 200, "Motoring", "CAR VACUUM GUIDE"),
    ("car-phone-mounts", "Car Phone Mounts", "car phone mount", 120, 150, "Motoring", "CAR PHONE MOUNT GUIDE"),
    ("battery-chargers", "Car Battery Chargers", "car battery charger", 250, 300, "Motoring", "BATTERY CHARGER GUIDE"),
    ("gaming-headsets", "Gaming Headsets", "gaming headset", 350, 400, "Gaming", "GAMING HEADSET GUIDE"),
    ("gaming-keyboards", "Gaming Keyboards", "gaming keyboard", 350, 400, "Gaming", "GAMING KEYBOARD GUIDE"),
    ("gaming-mice", "Gaming Mice", "gaming mouse", 250, 300, "Gaming", "GAMING MOUSE GUIDE"),
    ("game-controllers", "Game Controllers", "gaming controller", 220, 250, "Gaming", "CONTROLLER BUYING GUIDE"),
    ("ssds", "Solid-State Drives", "SSD drive", 600, 700, "Tech", "SSD BUYING GUIDE"),
    ("external-hard-drives", "External Hard Drives", "external hard drive", 500, 600, "Tech", "STORAGE BUYING GUIDE"),
    ("mini-pcs", "Mini PCs", "mini PC", 900, 1000, "Tech", "MINI PC BUYING GUIDE"),
    ("headphones", "Headphones", "headphones", 600, 700, "Tech", "HEADPHONE BUYING GUIDE"),
    ("hair-dryers", "Hair Dryers", "hair dryer", 450, 500, "Home & Kitchen", "HAIR DRYER GUIDE"),
    ("electric-toothbrushes", "Electric Toothbrushes", "electric toothbrush", 350, 400, "Home & Kitchen", "TOOTHBRUSH BUYING GUIDE"),
    ("electric-shavers", "Electric Shavers", "electric shaver", 450, 500, "Home & Kitchen", "SHAVER BUYING GUIDE"),
    ("hair-straighteners", "Hair Straighteners", "hair straightener", 350, 400, "Home & Kitchen", "HAIR STYLING GUIDE"),
    ("rice-cookers", "Rice Cookers", "rice cooker", 300, 350, "Home & Kitchen", "RICE COOKER GUIDE"),
    ("multicookers", "Multicookers", "multicooker", 500, 600, "Home & Kitchen", "MULTICOOKER GUIDE"),
    ("juicers", "Juicers", "juicer", 400, 450, "Home & Kitchen", "JUICER BUYING GUIDE"),
    ("ice-makers", "Countertop Ice Makers", "countertop ice maker", 450, 500, "Home & Kitchen", "ICE MAKER GUIDE"),
    ("bread-makers", "Bread Makers", "bread maker", 350, 400, "Home & Kitchen", "BREAD MAKER GUIDE"),
    ("electric-blankets", "Electric Blankets", "electric blanket", 180, 220, "Home & Kitchen", "ELECTRIC BLANKET GUIDE"),
    ("leaf-blowers", "Leaf Blowers", "leaf blower", 450, 500, "Home & Kitchen", "LEAF BLOWER GUIDE"),
    ("hedge-trimmers", "Hedge Trimmers", "hedge trimmer", 450, 500, "Home & Kitchen", "HEDGE TRIMMER GUIDE"),
    ("lawn-mowers", "Lawn Mowers", "lawn mower", 900, 1000, "Home & Kitchen", "LAWN MOWER GUIDE"),
    ("storage-bins", "Storage Bins & Organisers", "plastic storage boxes with lids home organisation", 180, 220, "Home & Kitchen", "HOME ORGANISATION GUIDE"),
    ("non-slip-hangers", "Non-Slip Hangers", "non slip hangers", 120, 150, "Home & Kitchen", "HOME ORGANISATION GUIDE"),
    ("cleaning-bundles", "Multi-Purpose Cleaning Bundles", "household cleaning bundle", 180, 220, "Home & Kitchen", "CLEANING BUYING GUIDE"),
    ("portable-griddles", "Portable Griddles", "portable griddle", 700, 800, "Home & Kitchen", "OUTDOOR COOKING GUIDE"),
    ("smart-light-switches", "Smart Light Switches", "smart light switch", 220, 260, "Tech", "SMART HOME GUIDE"),
    ("apple-watches", "Apple Watches", "Apple Watch", 900, 1000, "Tech", "APPLE WATCH BUYING GUIDE"),
    ("iphone-18-accessories", "iPhone 18 Accessories", "iPhone 18 Pro MagSafe accessories", 350, 400, "Tech", "IPHONE ACCESSORIES GUIDE"),
    ("airpods", "AirPods & Wireless Earbuds", "Apple AirPods wireless earbuds", 450, 500, "Tech", "EARBUDS BUYING GUIDE"),
    ("streaming-devices", "Streaming Devices", "Fire TV Roku streaming device", 220, 250, "Tech", "STREAMING DEVICE GUIDE"),
    ("portable-gaming-systems", "Portable Gaming Systems", "handheld gaming console", 900, 1000, "Gaming", "PORTABLE GAMING GUIDE"),
    ("loungewear", "Comfortable Loungewear", "loungewear set", 220, 250, "Home & Kitchen", "LIFESTYLE BUYING GUIDE"),
    ("beauty-sets", "Beauty & Self-Care Sets", "beauty self care set", 220, 250, "Home & Kitchen", "BEAUTY BUYING GUIDE"),
    ("seasonal-hobby-kits", "Seasonal Hobby & Craft Kits", "craft hobby kit", 220, 250, "Home & Kitchen", "HOBBY BUYING GUIDE"),
    ("garden-tool-sets", "Garden Tool Sets", "garden tool set", 300, 350, "Home & Kitchen", "GARDEN TOOL GUIDE"),
]


US_TOPIC_COPY = {
    "coffee-machines": ("Coffee Makers", "coffee maker", "COFFEE MAKER GUIDE"),
    "cordless-vacuums": ("Cordless Vacuums", "cordless vacuum", "VACUUM BUYING GUIDE"),
    "robot-vacuums": ("Robot Vacuums", "robot vacuum", "ROBOT VACUUM GUIDE"),
    "tyre-inflators": ("Tire Inflators", "tire inflator", "TIRE INFLATOR GUIDE"),
    "car-vacuums": ("Car Vacuums", "car vacuum", "CAR VACUUM GUIDE"),
    "storage-bins": ("Storage Bins & Organizers", "plastic storage bins with lids home organization", "HOME ORGANIZATION GUIDE"),
}

US_ENGLISH_REPLACEMENTS = (
    ("organisers", "organizers"),
    ("organiser", "organizer"),
    ("prioritise", "prioritize"),
    ("tyres", "tires"),
    ("tyre", "tire"),
    ("colour", "color"),
    ("centre", "center"),
)


def localise_topic(topic: tuple, market: str) -> tuple:
    """Use natural US product names and search terms for USA articles."""
    if market != "us":
        return topic
    key, display, query, max_uk, max_us, category, kicker = topic
    us_copy = US_TOPIC_COPY.get(key)
    if us_copy:
        display, query, kicker = us_copy
    return key, display, query, max_uk, max_us, category, kicker


def localise_template_text(value: str, market: str) -> str:
    if market != "us":
        return value
    result = value
    for british, american in US_ENGLISH_REPLACEMENTS:
        result = result.replace(british, american).replace(british.title(), american.title())
    return result

SATURDAY_PRIORITY = (
    "storage-bins",
    "cleaning-bundles",
    "non-slip-hangers",
    "cordless-vacuums",
    "robot-vacuums",
    "steam-mops",
    "carpet-cleaners",
    "pressure-washers",
    "cordless-drills",
    "tool-sets",
    "garden-tool-sets",
    "lawn-mowers",
    "hedge-trimmers",
    "leaf-blowers",
    "portable-griddles",
    "smart-light-switches",
    "portable-gaming-systems",
    "projectors",
    "gaming-headsets",
    "bluetooth-speakers",
    "seasonal-hobby-kits",
    "luggage",
    "beauty-sets",
)

SUNDAY_PRIORITY = (
    # Sunday is deliberately home-only. Google demand can rank products inside
    # this pool, but it must not move the daily guide into tech, gaming or motoring.
    "storage-bins",
    "non-slip-hangers",
    "cleaning-bundles",
    "cordless-vacuums",
    "robot-vacuums",
    "steam-mops",
    "carpet-cleaners",
    "air-purifiers",
    "dehumidifiers",
    "air-fryers",
    "large-capacity-air-fryers",
    "coffee-machines",
    "slow-cookers",
    "blenders",
    "kettles",
    "microwaves",
    "stand-mixers",
    "food-processors",
    "rice-cookers",
    "multicookers",
    "juicers",
    "ice-makers",
    "bread-makers",
    "electric-blankets",
    "office-chairs",
    "loungewear",
    "beauty-sets",
    "seasonal-hobby-kits",
)


def weekend_candidate_topics(available: list[tuple], weekday: int) -> list[tuple]:
    """Restrict weekend selection before applying Google demand ranking.

    Saturday favours practical home/DIY topics. Sunday is strictly home-focused.
    If the named priority list has been exhausted for the year, Sunday falls back
    to any remaining Home & Kitchen topic before the absolute never-skip fallback.
    """
    if weekday == 5:
        priority = SATURDAY_PRIORITY
    elif weekday == 6:
        priority = SUNDAY_PRIORITY
    else:
        return available

    by_key = {topic[0]: topic for topic in available}
    focused = [by_key[key] for key in priority if key in by_key]
    if focused:
        return focused

    if weekday == 6:
        home_only = [
            topic
            for topic in available
            if len(topic) > 5 and topic[5] == "Home & Kitchen"
        ]
        if home_only:
            return home_only

    return available


CATEGORY_CHECKS = {
    "Tech": [
        "Check the exact model number and generation rather than relying on the headline product name.",
        "Compare warranty, condition and returns, especially for refurbished or open-box items.",
        "Confirm ports, connectivity and compatibility with the devices you already own.",
        "Compare the live price with at least one other retailer before buying.",
    ],
    "Home & Kitchen": [
        "Measure the space available and check the full product dimensions before ordering.",
        "Look at capacity, power use and cleaning or maintenance requirements, not just headline features.",
        "Check warranty, returns and whether replacement parts or consumables are easy to obtain.",
        "Compare the live price with another retailer before buying.",
    ],
    "Motoring": [
        "Check vehicle compatibility and fitment carefully before ordering.",
        "For safety-related equipment, prioritise clear specifications, warranty and a reputable seller.",
        "Check what is included in the box because accessories and adapters can vary by listing.",
        "Compare the live price and returns policy before buying.",
    ],
    "Gaming": [
        "Confirm platform and device compatibility before ordering.",
        "Compare wired versus wireless connectivity, battery life and included accessories.",
        "For used or refurbished products, check condition, warranty and controller or cable inclusions.",
        "Compare the live price with another retailer before buying.",
    ],
}


SEO_STOPWORDS = {
    "best", "buying", "worth", "guide", "guides", "current", "compare",
    "the", "and", "for", "with", "from", "into", "your", "this", "that",
    "uk", "usa", "2026", "home", "kitchen",
}


def meaningful_tokens(*values: str) -> set[str]:
    tokens: set[str] = set()
    for value in values:
        for token in normalise(value).split():
            if len(token) >= 3 and token not in SEO_STOPWORDS:
                tokens.add(token)
    return tokens


def published_state_path(market: str) -> Path:
    return ROOT / "state" / (
        "articles_published.json" if market == "uk" else "articles_us_published.json"
    )


def published_article_dir(market: str) -> Path:
    return ROOT / ("articles" if market == "uk" else "articles-us")


def related_guides(
    market: str,
    current_slug: str,
    display: str,
    query: str,
    category: str,
    limit: int = 4,
) -> list[dict]:
    state = load_json(published_state_path(market))
    article_dir = published_article_dir(market)
    from src.site_pages import article_topic, TOPIC_TO_CLUSTER
    current_topic = article_topic({'title': display}, current_slug)
    current_cluster = TOPIC_TO_CLUSTER.get(current_topic, '')
    target_tokens = meaningful_tokens(display, query, category)
    candidates: list[tuple[int, str, dict]] = []

    for slug, entry in state.items():
        if slug == current_slug:
            continue
        if entry.get("status") != "published" or not entry.get("url"):
            continue

        title = str(entry.get("title", "")).strip()
        if not title:
            continue

        candidate_category = str(entry.get("primary_category", "")).strip()
        source_article = {}
        source_file = str(entry.get("source_file", "")).strip()
        if source_file:
            source_path = article_dir / source_file
            if source_path.exists():
                try:
                    source_article = json.loads(source_path.read_text(encoding="utf-8"))
                    candidate_category = str(
                        source_article.get("primary_category")
                        or candidate_category
                        or ""
                    ).strip()
                    title = str(source_article.get("title") or title).strip()
                except (OSError, json.JSONDecodeError):
                    pass

        candidate_topic = article_topic({**source_article, 'title': title}, slug)
        candidate_cluster = TOPIC_TO_CLUSTER.get(candidate_topic, '')
        same_topic = bool(current_topic and current_topic == candidate_topic)
        same_cluster = bool(current_cluster and current_cluster == candidate_cluster)
        specific_category = category not in {'Home & Kitchen', 'Seasonal'} and candidate_category == category
        if not (same_topic or same_cluster or specific_category):
            continue
        score = 8 * int(same_topic) + 4 * int(same_cluster)
        if specific_category:
            score += 5

        candidate_tokens = meaningful_tokens(title, candidate_category)
        score += len(target_tokens & candidate_tokens) * 2

        # Match product context before using title words to rank related guides.
        candidates.append(
            (
                score,
                title.casefold(),
                {
                    "title": title,
                    "url": str(entry["url"]),
                    "category": candidate_category,
                },
            )
        )

    candidates.sort(key=lambda row: (-row[0], row[1]))
    return [item for score, _, item in candidates if score > 0][:limit]


def _authority_page_key(cluster: str) -> str:
    return "cluster-" + cluster.casefold().replace("&", "and").replace(" ", "-")


def authority_hub_html(market: str, topic_key: str) -> str:
    cluster = authority_cluster_for_topic(topic_key)
    state_path = ROOT / "state" / (
        "site_pages_uk.json" if market == "uk" else "site_pages_us.json"
    )
    state = load_json(state_path)
    page = state.get(_authority_page_key(cluster)) or {}
    url = str(page.get("url") or "").strip()
    if not url:
        return ""
    return (
        '<p style="margin:18px 0"><strong>Explore this topic:</strong> '
        f'<a href="{html.escape(url, quote=True)}">'
        f'{html.escape(cluster)} buying guides</a></p>\n'
    )


def related_guides_html(guides: list[dict]) -> str:
    if not guides:
        return ""
    items = "\n".join(
        f'<li><a href="{html.escape(guide["url"], quote=True)}">'
        f'{html.escape(guide["title"])}</a></li>'
        for guide in guides
    )
    return (
        "<h2>Related Worth Buying guides</h2>\n"
        "<p>If you are still comparing options, these related guides may help:</p>\n"
        f"<ul>{items}</ul>\n"
    )


def quick_picks_html(items: list[dict], market: str, query: str) -> str:
    if not items:
        return ""
    if market == "us":
        return cards_html(items, retailer_urls, query)

    retailer = "eBay UK" if market == "uk" else "eBay"
    amazon = "Amazon UK" if market == "uk" else "Amazon"
    exact_offers = [bool(verified_amazon_offer(item, market, query)) for item in items]
    badges = pick_badges(items, exact_offers)
    cards: list[str] = []

    for index, item in enumerate(items, start=1):
        title = " ".join(str(item.get("title", "")).split())
        price = price_text(item, market) or "Check live price"
        condition = str(item.get("condition", "")).strip() or "Check listing"
        ebay_url, amazon_url, exact_model = retailer_urls(item, market, query)
        amazon_offer = verified_amazon_offer(item, market, query)
        if amazon_offer.get("url"):
            amazon_url = str(amazon_offer["url"])

        image_url = str(((item.get("image") or {}).get("imageUrl") or "")).strip()
        seller = item.get("seller") or {}
        feedback_pct = safe_float(seller.get("feedbackPercentage"))
        seller_signal = (
            f"{feedback_pct:.1f}% positive seller feedback"
            if feedback_pct is not None
            else "Check current seller feedback"
        )
        score = worth_buying_score(item, items, bool(amazon_offer))
        pros, cons = factual_pros_cons(item, items, bool(amazon_offer))
        best_for, avoid_if = buyer_fit_copy(item, bool(amazon_offer))
        pros_html = "".join(f"<li>{html.escape(value)}</li>" for value in pros)
        cons_html = "".join(f"<li>{html.escape(value)}</li>" for value in cons)

        history = item.get("_worthbuying_price_history") or {}
        history_line = ""
        if (
            safe_int(history.get("observations")) is not None
            and int(history.get("observations") or 0) >= 3
        ):
            difference = safe_float(history.get("difference_pct")) or 0.0
            if difference >= 5:
                history_line = (
                    f'<p style="margin:8px 0;color:#0b6b3a"><strong>WorthBuying price signal:</strong> '
                    f'currently about {difference:.0f}% below this listing\'s observed median '
                    f'from {int(history["observations"])} checks.</p>'
                )

        amazon_label = (
            f"Check exact match on {amazon}"
            if amazon_offer
            else (f"Search {amazon} for this model" if exact_model else f"Search {amazon} for this product")
        )
        amazon_link = (
            f'<a href="{html.escape(amazon_url, quote=True)}" rel="sponsored nofollow" '
            'data-wb-retailer="amazon" '
            f'data-wb-product-title="{html.escape(title, quote=True)}" '
            'data-wb-placement="' + ('quick-pick-exact' if amazon_offer else 'search-alternative') + '" '
            'style="display:inline-block;padding:11px 16px;margin:0 8px 8px 0;'
            'background:#f2f4f7;color:#082f5b;text-decoration:none;border-radius:8px;font-weight:700">'
            f'{html.escape(amazon_label)}</a>'
        )
        image_html = product_image_html(image_url, title) if image_url else ""
        cards.append(
            '<article class="wb-buying-card" data-wb-product="' + html.escape(title, quote=True) + '" '
            'style="border:1px solid #dfe6ee;border-radius:14px;padding:18px;margin:14px 0;background:#fff;">'
            f'<p style="margin:0 0 6px"><strong>Option {index} to compare</strong></p>'
            f'{image_html}'
            f'<h3 style="margin:4px 0 8px">{html.escape(title)}</h3>'
            f'<p style="margin:6px 0"><strong>eBay price checked:</strong> {html.escape(price)}'
            f' · {html.escape(condition)}</p>'
            f'<p style="margin:6px 0">{html.escape(seller_signal)}</p>'
            f'{history_line}'
            f'<p><strong>Best for:</strong> {html.escape(best_for)}.</p>'
            f'<p><strong>Consider another option if:</strong> {html.escape(avoid_if)}.</p>'
            f'<p><strong>Why it made the shortlist</strong></p><ul>{pros_html}</ul>'
            f'<p><strong>Trade-offs to check</strong></p><ul>{cons_html}</ul>'
            '<p style="margin:14px 0 2px">'
            f'<a href="{html.escape(ebay_url, quote=True)}" rel="sponsored nofollow" '
            'data-wb-retailer="ebay" data-wb-placement="quick-pick" '
            f'data-wb-product-title="{html.escape(title, quote=True)}" '
            'style="display:inline-block;padding:11px 16px;margin:0 8px 8px 0;'
            'background:#082f5b;color:#fff;text-decoration:none;border-radius:8px;font-weight:700">'
            f'Check {retailer} price</a>'
            f'{amazon_link}'
            '</p></article>'
        )

    return (
        "<h2>Best current options at a glance</h2>\n"
        "<p>These labels and scores are based on the retailer data available when checked, not hands-on lab testing.</p>"
        + "".join(cards)
    )

def _site_page_url(market: str, key: str) -> str:
    state_path = ROOT / "state" / (
        "site_pages_uk.json" if market == "uk" else "site_pages_us.json"
    )
    state = load_json(state_path)
    return str((state.get(key) or {}).get("url") or "").strip()


def editorial_trust_html(market: str, checked_date: str) -> str:
    methodology_url = _site_page_url(market, "methodology") or (
        "https://www.worthbuyinguk.co.uk/p/how-worth-buying-chooses-products.html"
        if market == "uk"
        else "https://www.worthbuyingusa.com/p/how-worth-buying-chooses-products.html"
    )
    return (
        '<aside style="border-left:4px solid #082f5b;background:#f6f8fb;'
        'padding:16px 18px;margin:20px 0;">'
        '<p style="margin-top:0"><strong>How we choose our picks:</strong> '
        'We compare products using current pricing, specifications, customer feedback, retailer data '
        'and other relevant buying signals to help identify products we believe offer strong value. '
        'These are data-led comparisons rather than market hype. You can read more about '
        f'<a href="{html.escape(methodology_url, quote=True)}">how we choose and review products</a>.</p>'
        f'<p><small><strong>Prices checked:</strong> {html.escape(checked_date)}.</small></p>'
        '<p style="margin-bottom:0">Retailer links may be affiliate links. Recommendations are based on '
        'our published selection process, not on which retailer pays the highest commission.</p>'
        '</aside>\n'
    )


def retailer_comparison_html(market: str, topic_name: str) -> str:
    ebay = "eBay UK" if market == "uk" else "eBay"
    amazon = "Amazon UK" if market == "uk" else "Amazon"
    return (
        f"<h2>{ebay} vs {amazon}: where should you compare?</h2>\n"
        f"<p>For {html.escape(topic_name)}, it is worth checking both retailers rather than assuming one is always cheaper. "
        f"{ebay} can be useful for new, refurbished and open-box stock and exposes seller feedback clearly. "
        f"{amazon} can be useful for comparing new-stock availability, delivery options and retailer returns where offered. "
        "Always compare the exact model number, condition, warranty, delivery cost and returns policy before deciding.</p>\n"
    )


def category_faqs(topic_name: str, category: str, market: str) -> list[tuple[str, str]]:
    region = "UK" if market == "uk" else "USA"
    topic = topic_name.lower()

    common = [
        (
            f"How much should I spend on {topic}?",
            f"There is no single right budget for {topic}. Start with the features you actually need, then compare current prices for equivalent models in the {region}. Paying more only makes sense when the extra specification, warranty or build quality is useful to you.",
        ),
        (
            f"Should I buy {topic} from eBay or Amazon?",
            "Compare both for the exact same model. Check condition, seller or retailer, warranty, delivery and returns as well as the headline price. A cheaper listing is not automatically better value if the terms are weaker.",
        ),
    ]

    if category == "Tech":
        common.extend([
            (
                f"What should I check before buying {topic}?",
                "Confirm the exact model number or generation, compatibility, ports or connectivity, included accessories and warranty. For refurbished or open-box products, read the condition description carefully.",
            ),
            (
                f"Is refurbished {topic} worth considering?",
                "It can be, particularly when the seller has strong feedback and the listing clearly explains condition, battery or cosmetic wear where relevant, warranty and returns. Compare the saving against a new equivalent before buying.",
            ),
        ])
    elif category == "Motoring":
        common.extend([
            (
                f"How do I know whether {topic} will fit my car?",
                "Check the vehicle compatibility or fitment information on the live listing and confirm dimensions, connectors and included adapters. Do not rely on a generic product title alone.",
            ),
            (
                f"What matters most when comparing {topic}?",
                "Compatibility, clear specifications, seller reputation, warranty, included accessories and returns matter more than a large claimed discount.",
            ),
        ])
    elif category == "Gaming":
        common.extend([
            (
                f"How do I choose compatible {topic}?",
                "Check the exact console, PC or handheld platform supported, connection type, included cables or adapters and whether any features depend on proprietary software.",
            ),
            (
                f"Are cheaper {topic} good value?",
                "Sometimes, but compare build quality, compatibility, warranty and included accessories. A lower price can be good value when it still meets the features you need.",
            ),
        ])
    else:
        common.extend([
            (
                f"What should I look for when choosing {topic}?",
                "Check dimensions, capacity or coverage, power use where relevant, cleaning or maintenance requirements, warranty and replacement parts or consumables. The most useful features depend on how often and where you will use the product.",
            ),
            (
                f"Is it worth paying more for {topic}?",
                "Only when the extra capacity, convenience, durability or warranty is useful for your needs. Compare like-for-like models and avoid paying for features you are unlikely to use.",
            ),
        ])

    return common[:4]


def faq_html(topic_name: str, category: str, market: str) -> str:
    blocks = []
    for question, answer in category_faqs(topic_name, category, market):
        blocks.append(
            f"<h3>{html.escape(question)}</h3>\n"
            f"<p>{html.escape(answer)}</p>"
        )
    return "<h2>Frequently asked questions</h2>\n" + "\n".join(blocks) + "\n"


def buyer_intro(display: str, region: str, year: int, live: bool) -> str:
    topic = display.lower()
    if live:
        return (
            f"Shopping for {topic} in the {region}? We have narrowed the current market to a practical "
            "shortlist worth comparing, focusing on useful features, realistic prices and seller quality "
            "so you can get to the strongest options faster."
        )
    return (
        f"Shopping for {topic} in the {region}? This guide focuses on the features and buying checks that "
        "matter most, with live retailer searches so you can compare current stock and prices before deciding."
    )


def seo_description(display: str, region: str, year: int) -> str:
    return (
        f"Compare {display.lower()} in the {region} for {year}, with current marketplace picks, "
        "buying advice, retailer comparison, FAQs and related Worth Buying guides."
    )


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def topic_already_covered(article_dir: Path, topic: tuple, year: int) -> bool:
    key, display = topic[0], topic[1]
    wanted = normalise(display)
    for path in article_dir.glob("*.json"):
        try:
            article = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

        generator_topic = normalise(str((article.get("_generator") or {}).get("topic", "")))
        title = str(article.get("title", ""))
        slug = str(article.get("slug", path.stem))
        source_sha = str(article.get("source_sha", ""))
        same_year = str(year) in title or str(year) in slug or str(year) in source_sha
        if same_year and generator_topic and generator_topic == normalise(key):
            return True

        if str(year) in title and wanted and wanted in normalise(title):
            return True
    return False


def _article_generated_date(article: dict) -> date | None:
    seo_date = str((article.get("_seo") or {}).get("last_checked_iso") or "").strip()
    source_sha = str(article.get("source_sha") or "").strip()
    candidate = seo_date[:10] or source_sha[:10]
    try:
        return date.fromisoformat(candidate)
    except ValueError:
        return None


def topic_last_generated_date(
    article_dir: Path,
    topic: tuple,
    year: int,
) -> date | None:
    topic_key = normalise(topic[0])
    latest: date | None = None
    for path in article_dir.glob("*.json"):
        try:
            article = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

        generator_topic = normalise(str((article.get("_generator") or {}).get("topic", "")))
        if generator_topic != topic_key:
            continue
        generated = _article_generated_date(article)
        if generated is None or generated.year != year:
            continue
        if latest is None or generated > latest:
            latest = generated
    return latest


def authority_candidate_pool(
    article_dir: Path,
    year: int,
    weekday: int,
) -> list[tuple]:
    core = [topic for topic in TOPICS if topic[0] in AUTHORITY_CORE_KEYS]
    focused = weekend_candidate_topics(core, weekday)
    today = datetime.now(LONDON_TZ).date()

    # A daily slot can be either a new authority article or a commercially
    # useful refresh. Refreshed guides are promoted as today's feature and
    # moved back to the top of Blogger without creating a duplicate URL.
    due: list[tuple] = []
    dated: list[tuple[date, tuple]] = []
    for topic in focused:
        last = topic_last_generated_date(article_dir, topic, year)
        if last is None:
            due.append(topic)
            continue
        dated.append((last, topic))
        if (today - last).days >= REFRESH_AFTER_DAYS:
            due.append(topic)

    # Prefer an uncovered shopping question, then improve its permanent guide.
    fresh_focused = [topic for topic in focused if not topic_already_covered(article_dir, topic, year)]
    if fresh_focused:
        return fresh_focused
    # Do not force repeated weekend topics when the weekend pool is exhausted.
    fresh_all = [topic for topic in core if not topic_already_covered(article_dir, topic, year)]
    if fresh_all:
        return fresh_all
    # Covered topics reuse their permanent URLs instead of competing dated copies.
    if due:
        return due
    dated.sort(key=lambda row: row[0])
    return [topic for _, topic in dated[:12]] or focused


def _fallback_topic(
    available: list[tuple],
    month: int,
) -> tuple:
    by_key = {topic[0]: topic for topic in available}

    for key in SEASONAL_FALLBACKS.get(month, ()):
        topic = by_key.get(key)
        if topic:
            return topic

    for key in EVERGREEN_HIGH_INTENT:
        topic = by_key.get(key)
        if topic:
            return topic

    # Absolute last resort: publish the next available curated product topic.
    # This keeps the daily cadence intact even when stronger seasonal options
    # have already been covered.
    return available[0]


def pick_topic(
    article_dir: Path,
    year: int,
    weekday: int,
    market: str,
    month: int | None = None,
    excluded_topic_keys: set[str] | None = None,
) -> tuple[tuple, dict | None, dict | None, float | None]:
    available = authority_candidate_pool(article_dir, year, weekday)
    if excluded_topic_keys:
        varied = [topic for topic in available if topic[0] not in excluded_topic_keys]
        if varied:
            available = varied
    if not available:
        raise RuntimeError("No authority-cluster topics are available for publication.")

    if month is None:
        month = datetime.now(LONDON_TZ).month

    candidate_pool = available
    if weekday == 5:
        print(
            f"[weekend-focus] {market.upper()}: Saturday home/DIY pool "
            f"({len(candidate_pool)} available topic(s))"
        )
    elif weekday == 6:
        print(
            f"[weekend-focus] {market.upper()}: Sunday home-only pool "
            f"({len(candidate_pool)} available topic(s))"
        )

    # Primary signal: external Google Shopping search interest in GB/US.
    # This measures what people are searching for on Google Shopping and does
    # not use WorthBuying Search Console or any traffic from our own sites.
    shopping_candidates = shopping_candidate_topics(candidate_pool, month)
    shopping_ranked = rank_topics_by_google_shopping(
        shopping_candidates,
        market,
    )
    if shopping_ranked:
        rescored = []
        for candidate_topic, signal in shopping_ranked:
            raw_score = float(signal.get("score") or 0)
            query_text = str(signal.get("query") or candidate_topic[2])
            composite = traffic_opportunity_score(
                candidate_topic[0],
                raw_score,
                month=month,
                seasonal_keys=SEASONAL_FALLBACKS.get(month, ()),
                evergreen_keys=EVERGREEN_HIGH_INTENT,
                previously_covered=topic_last_generated_date(article_dir, candidate_topic, year) is not None,
                query=query_text,
            )
            rescored.append((composite, raw_score, candidate_topic, signal))
        rescored.sort(key=lambda row: (row[0], row[1]), reverse=True)
        composite, shopping_score, topic, shopping_signal = rescored[0]
        if shopping_score >= MIN_TREND_DEMAND_SCORE:
            print(
                f"[google-shopping-pick] {market.upper()}: {topic[1]} "
                f"(query='{shopping_signal.get('query')}', "
                f"demand={shopping_score:.2f}, opportunity={composite:.2f}, "
                f"current={float(shopping_signal.get('shopping_current') or 0):.2f}, "
                f"momentum={float(shopping_signal.get('shopping_momentum') or 0):.3f}, "
                f"vs_air_fryer={float(shopping_signal.get('shopping_relative_to_anchor') or 0):.3f})"
            )
            return topic, shopping_signal, None, shopping_score
        print(
            f"[google-shopping-skip] {market.upper()}: top opportunity for {topic[1]} "
            f"had weak live demand (score={shopping_score:.2f}; minimum={MIN_TREND_DEMAND_SCORE:.2f})"
        )

    # Secondary external signal: Google's Trending Now feed. This is broader
    # than shopping intent and is often news/sport-led, so it is used only if
    # the Shopping comparison endpoint is unavailable or returns no product data.
    trend_ranked = rank_topics_by_trends(candidate_pool, market)
    if trend_ranked:
        rescored = []
        for candidate_topic, signal in trend_ranked:
            raw_score = float(signal.get("score") or 0)
            query_text = str(signal.get("query") or candidate_topic[2])
            composite = traffic_opportunity_score(
                candidate_topic[0],
                raw_score,
                month=month,
                seasonal_keys=SEASONAL_FALLBACKS.get(month, ()),
                evergreen_keys=EVERGREEN_HIGH_INTENT,
                previously_covered=topic_last_generated_date(article_dir, candidate_topic, year) is not None,
                query=query_text,
            )
            rescored.append((composite, raw_score, candidate_topic, signal))
        rescored.sort(key=lambda row: (row[0], row[1]), reverse=True)
        composite, trend_score, topic, trend_signal = rescored[0]
        if trend_score >= MIN_FRESH_TREND_SCORE:
            print(
                f"[google-web-trend-pick] {market.upper()}: {topic[1]} matched "
                f"'{trend_signal.get('query')}' "
                f"(demand={trend_score:.2f}, opportunity={composite:.2f}, "
                f"traffic={trend_signal.get('traffic_label') or trend_signal.get('traffic')})"
            )
            return topic, trend_signal, None, trend_score
        print(
            f"[google-web-trend-skip] {market.upper()}: top opportunity for {topic[1]} "
            f"had weak web demand (score={trend_score:.2f}; minimum={MIN_FRESH_TREND_SCORE:.2f})"
        )

    researched = observed_research_topics(
        load_json(ROOT / 'state' / 'guide_research.json'), market, candidate_pool,
        datetime.now(LONDON_TZ),
    )
    if researched:
        topic, signal = researched[0]
        print(f"[weekly-research-pick] {market.upper()}: {topic[1]}")
        if signal.get('source') == 'google-search-console':
            return topic, None, signal, float(signal['score'])
        return topic, signal, None, float(signal['score'])

    # Optional trend services must not stop a scheduled commercial edition.
    topic = _fallback_topic(candidate_pool, month)
    print(
        f"[seasonal-fallback-pick] {market.upper()}: {topic[1]} "
        f"(month={month}; external Google Shopping/Trends data unavailable today)"
    )
    return topic, None, None, None


def safe_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _implausible_marketplace_title(title: str) -> bool:
    value = " ".join(str(title).split())
    lowered = value.casefold()

    # Common low-quality/spam patterns that can surface in broad marketplace
    # searches and are poor products for an editorial recommendation.
    blocked_phrases = (
        "mystery box",
        "empty box",
        "box only",
        "manual only",
        "for parts",
        "not working",
        "spares repair",
        "read description",
    )
    if any(term in lowered for term in blocked_phrases):
        return True

    # Reject physically implausible battery-capacity claims such as
    # "9000000mAh power bank", which are a strong trust warning.
    for match in re.finditer(r"\b(\d{6,})\s*mah\b", lowered):
        try:
            if int(match.group(1)) > 200_000:
                return True
        except ValueError:
            pass

    # Excessively promotional titles are a weak editorial signal.
    promo_tokens = re.findall(r"\b(?:hot|wow|sale|cheap|bargain)\b", lowered)
    return len(promo_tokens) >= 3


def _query_relevant(title: str, query: str) -> bool:
    if streaming_query(query):
        return streaming_player(title)
    query_tokens = meaningful_tokens(query)
    if not query_tokens:
        return True
    title_tokens = meaningful_tokens(title)
    return bool(query_tokens & title_tokens)


def _topic_specific_listing_match(title: str, query: str) -> bool:
    """Reject common marketplace false positives for deliberately narrow topics."""
    text = normalise(title)
    query_cf = query.casefold()

    if "storage" in query_cf and any(word in query_cf for word in ("box", "bin", "organ")):
        blocked = (
            "garage", "workshop", "small parts", "parts rack", "parts organizer",
            "parts organiser", "tool rack", "tool organiser", "tool organizer",
            "wall mount", "wall mounted", "peg board", "pegboard", "screw",
            "screws", "nail", "nails", "bolt", "bolts", "nut storage",
            "hardware storage", "component storage", "shed tool",
            "waste bin", "trash bin", "garbage bin", "wheelie bin", "recycling bin",
        )
        if any(term in text for term in blocked):
            return False

        household_signals = (
            "storage box", "storage boxes", "storage bin", "storage bins",
            "storage container", "storage containers", "stackable", "stacking",
            "lidded", "lid", "latch", "underbed", "under bed", "closet",
            "wardrobe", "home organisation", "home organization", "clear plastic",
        )
        return any(term in text for term in household_signals)

    if "carpet" in query_cf and any(word in query_cf for word in ("cleaner", "cleaning", "washer", "machine", "extractor")):
        blocked = (
            "solution", "shampoo solution", "cleaning solution", "detergent", "deodoriser",
            "deodorizer", "stain remover", "refill", "concentrate", "formula", "liquid",
            "5l", "4 x 5l", "2l", "1l", "500ml", "1 litre", "2 litre", "5 litre",
            "bottle", "fluid", "chemical", "spray", "powder", "tablet", "tabs",
            "brush head", "replacement brush", "hose only", "spare hose", "filter only",
        )
        if any(term in text for term in blocked):
            return False

        machine_signals = (
            "carpet cleaner machine", "carpet cleaning machine", "carpet washer",
            "carpet extractor", "carpet shampooer", "upright carpet cleaner",
            "deep cleaner", "spot cleaner", "wet dry vacuum", "wet and dry vacuum",
            "rug doctor", "bissell", "vax", "hoover smartwash", "shark stainstriker",
        )
        return any(term in text for term in machine_signals)

    return True


def _topic_specific_aspect_match(item: dict, query: str) -> bool:
    """Reject obviously contradictory retailer metadata when a type is supplied."""
    if streaming_query(query):
        return streaming_player_aspects(item)
    query_cf = query.casefold()
    type_values = []
    for aspect in item.get("localizedAspects") or []:
        if normalise(str(aspect.get("name") or "")) == "type":
            value = normalise(str(aspect.get("value") or ""))
            if value:
                type_values.append(value)

    if not type_values:
        return True

    if "food processor" in query_cf:
        return any(
            any(term in value for term in ("food processor", "processor", "food chopper", "chopper"))
            for value in type_values
        )

    if "lawn mower" in query_cf:
        return any(
            any(term in value for term in ("lawn mower", "lawnmower", "mower"))
            and not any(term in value for term in ("tire", "tyre", "wheel", "part", "accessory"))
            for value in type_values
        )

    return True


def _has_product_image(item: dict) -> bool:
    return bool(str(((item.get("image") or {}).get("imageUrl") or "")).strip())


def listing_score(
    item: dict,
    max_price: float,
    expected_currency: str,
    query: str = "",
) -> float | None:
    title_raw = " ".join(str(item.get("title", "")).split())
    title = title_raw.casefold()
    condition = str(item.get("condition", "")).casefold()
    if "refurbished" in query.casefold() and "refurbished" not in condition:
        return None

    if _implausible_marketplace_title(title_raw):
        return None
    if product_mismatch_reason(title_raw, query, 'us' if expected_currency == 'USD' else 'uk'):
        return None
    if query and not _query_relevant(title_raw, query):
        return None
    if query and not _topic_specific_listing_match(title_raw, query):
        return None
    if query and not _topic_specific_aspect_match(item, query):
        return None
    if expected_currency == "USD" and not relevant_product(title_raw, query):
        return None
    if expected_currency == "GBP":
        from src.uk_editorial import relevant_uk_product
        if not relevant_uk_product(title_raw, query):
            return None
    if not _has_product_image(item):
        return None

    price = safe_float((item.get("price") or {}).get("value"))
    currency = str((item.get("price") or {}).get("currency", ""))
    minimum_price = max(8.0, max_price * 0.05)
    if (
        price is None
        or price < minimum_price
        or price > max_price
        or currency != expected_currency
    ):
        return None

    buying_options = item.get("buyingOptions") or []
    if buying_options and "FIXED_PRICE" not in buying_options:
        return None

    seller = item.get("seller") or {}
    feedback_pct = safe_float(seller.get("feedbackPercentage"))
    feedback_count = safe_int(seller.get("feedbackScore"))

    if feedback_pct is not None and feedback_pct < 98.0:
        return None
    if feedback_count is not None and feedback_count < 100:
        return None

    score = 45.0

    if feedback_pct is not None:
        if feedback_pct >= 99.5:
            score += 16
        elif feedback_pct >= 99.0:
            score += 13
        else:
            score += 8

    if feedback_count is not None:
        if feedback_count >= 10_000:
            score += 8
        elif feedback_count >= 1_000:
            score += 6
        elif feedback_count >= 250:
            score += 4
        else:
            score += 2

    marketing = item.get("marketingPrice") or {}
    discount = safe_float(marketing.get("discountPercentage"))
    if discount and discount > 0:
        score += min(discount, 15)

    ratio = price / max_price if max_price else 1
    if 0.10 <= ratio <= 0.60:
        score += 7
    elif ratio <= 0.80:
        score += 4

    condition = str(item.get("condition", "")).casefold()
    if "new" in condition:
        score += 3
    elif any(term in condition for term in ("refurbished", "open box")):
        score += 2

    # Brand/model-like identifiers make exact cross-retailer comparison more
    # useful and more commercially valuable than generic marketplace titles.
    _, exact_model = amazon_model_query(title_raw, query or title_raw)
    if exact_model:
        score += 6

    return round(score, 2)


def _record_price_history(items: list[dict], market: str, article_slug: str) -> None:
    state = load_json(PRICE_HISTORY_PATH)
    now = datetime.now(LONDON_TZ)
    today = now.date().isoformat()

    for item in items:
        item_id = str(item.get("itemId") or "").strip()
        price = safe_float((item.get("price") or {}).get("value"))
        currency = str((item.get("price") or {}).get("currency") or "").strip()
        if not item_id or price is None or not currency:
            continue

        key = f"daily|{market}|{item_id}"
        entry = state.setdefault(
            key,
            {"title": str(item.get("title") or ""), "observations": []},
        )
        entry["title"] = str(item.get("title") or entry.get("title") or "")
        entry["article_slug"] = article_slug
        entry["tracking_status"] = "active"
        entry["last_attempt_date"] = today
        observations = entry.setdefault("observations", [])

        # One observation per listing/day is enough for editorial price history
        # and prevents retry runs from bloating the file.
        observations = [
            obs for obs in observations
            if str(obs.get("date") or "") != today
        ]
        observations.append(
            {
                "date": today,
                "ts": now.isoformat(),
                "price": price,
                "currency": currency,
            }
        )
        observations = observations[-90:]
        entry["observations"] = observations

        historic = [
            safe_float(obs.get("price"))
            for obs in observations
            if safe_float(obs.get("price")) is not None
        ]
        if len(historic) >= 3:
            typical = float(median(historic))
            difference = ((typical - price) / typical * 100) if typical > 0 else 0.0
            item["_worthbuying_price_history"] = {
                "observations": len(historic),
                "median": round(typical, 2),
                "difference_pct": round(difference, 1),
                "currency": currency,
            }

    save_json(PRICE_HISTORY_PATH, state)


SMARTWATCH_BRANDS = (
    "apple",
    "samsung",
    "garmin",
    "fitbit",
    "google",
    "amazfit",
    "huawei",
    "xiaomi",
    "polar",
    "oneplus",
    "withings",
)

COLOUR_VARIANT_WORDS = {
    "black", "white", "silver", "gold", "rose", "pink", "blue", "green",
    "grey", "gray", "graphite", "cream", "beige", "red", "purple",
    "orange", "navy", "midnight", "starlight", "titanium", "bronze",
    "brown", "charcoal", "yellow", "aqua", "teal", "burgundy",
}


def listing_variant_fingerprint(title: str, query: str) -> str:
    """Normalize retailer titles so colour-only variants cannot fill multiple slots.

    Query words are protected: if a colour word is part of the actual shopping
    topic (for example "white noise machine"), it remains meaningful rather
    than being stripped as a cosmetic variant.
    """
    query_tokens = set(re.findall(r"[a-z0-9+-]+", normalise(query)))
    tokens = []
    for token in re.findall(r"[a-z0-9+-]+", normalise(title)):
        if token in {"colour", "color", "colours", "colors"}:
            continue
        if token in COLOUR_VARIANT_WORDS and token not in query_tokens:
            continue
        tokens.append(token)
    return " ".join(tokens[:12])


def _smartwatch_brand(title: str) -> str:
    text = normalise(title)
    for brand in SMARTWATCH_BRANDS:
        if re.search(r"\b" + re.escape(brand) + r"\b", text):
            return brand
    words = text.split()
    return words[0] if words else "unknown"


def _smartwatch_model_key(title: str) -> str:
    """Collapse colour/strap/storage variants of the same smartwatch model."""
    text = normalise(title)
    brand = _smartwatch_brand(text)

    patterns = (
        r"apple\s+watch\s+(?:series\s+\d+|se(?:\s+\d+)?|ultra(?:\s+\d+)?)",
        r"samsung\s+galaxy\s+watch\s*\d+(?:\s+(?:classic|ultra|fe))?",
        r"google\s+pixel\s+watch\s*\d+",
        r"fitbit\s+(?:versa|sense|charge)\s*\d*",
        r"garmin\s+(?:venu|forerunner|fenix|epix|vivoactive|instinct)\s*[a-z0-9+-]*",
        r"amazfit\s+(?:active|gtr|gts|balance|bip|t-rex)\s*[a-z0-9+-]*",
        r"huawei\s+watch\s+[a-z0-9+-]+(?:\s+[a-z0-9+-]+)?",
        r"xiaomi\s+watch\s+[a-z0-9+-]+(?:\s+[a-z0-9+-]+)?",
        r"oneplus\s+watch\s*[a-z0-9+-]*",
        r"withings\s+(?:scanwatch|steel\s+hr)\s*[a-z0-9+-]*",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            return " ".join(match.group(0).casefold().split())

    # Fall back to a normalized title with common variant-only words removed.
    tokens = []
    for token in re.findall(r"[a-z0-9+-]+", text.casefold()):
        if token in COLOUR_VARIANT_WORDS:
            continue
        if re.fullmatch(r"\d{2,3}mm", token):
            continue
        if token in {"bluetooth", "lte", "gps", "wifi", "cellular", "smartwatch",
                     "watch", "strap", "band", "boxed", "new", "refurbished"}:
            continue
        tokens.append(token)
    return f"{brand}:" + " ".join(tokens[:7])


def diversify_smartwatch_picks(items: list[dict], query: str, limit: int = 4) -> list[dict]:
    """Prefer model and brand variety for smartwatch guides.

    All items passed the normal listing/image checks before reaching this point.
    Apple is included when available, then distinct brands are favoured before
    any brand receives a second slot. A brand can never occupy more than two
    positions in the final four.
    """
    if "smartwatch" not in normalise(query):
        return items[:limit]

    unique: list[dict] = []
    seen_models: set[str] = set()
    for item in items:
        model = _smartwatch_model_key(str(item.get("title") or ""))
        if model in seen_models:
            continue
        seen_models.add(model)
        unique.append(item)

    selected: list[dict] = []
    brand_counts: dict[str, int] = {}

    def add(item: dict) -> bool:
        if item in selected:
            return False
        brand = _smartwatch_brand(str(item.get("title") or ""))
        if brand_counts.get(brand, 0) >= 2:
            return False
        selected.append(item)
        brand_counts[brand] = brand_counts.get(brand, 0) + 1
        return True

    # A qualifying Apple Watch should be represented in a generic smartwatch guide.
    apple = next(
        (item for item in unique if _smartwatch_brand(str(item.get("title") or "")) == "apple"),
        None,
    )
    if apple is not None:
        add(apple)

    # First pass: maximize the number of brands represented.
    for item in unique:
        brand = _smartwatch_brand(str(item.get("title") or ""))
        if brand_counts.get(brand, 0) == 0:
            add(item)
        if len(selected) >= limit:
            return selected[:limit]

    # Second pass: fill remaining slots by score/order, max two per brand.
    for item in unique:
        add(item)
        if len(selected) >= limit:
            break

    return selected[:limit]


def current_picks(market: str, query: str, max_price: float, slug: str) -> list[dict]:
    expected_currency = "GBP" if market == "uk" else "USD"
    client = EbayClient.for_market(market)

    # Pull a broad candidate pool so a missing/bad product photo never causes
    # the article to fail or settle for an imageless product. We keep scanning
    # until four suitable products with verified retailer images are found.
    results = client.search(
        query=query,
        max_price=max_price,
        require_free_shipping=False,
        affiliate_reference=f"daily-{slug}"[:256],
        limit=100,
    )

    scored: list[tuple[float, dict]] = []

    for item in results:
        score = listing_score(item, max_price, expected_currency, query=query)
        if score is None:
            continue

        enriched = dict(item)
        enriched["_worthbuying_score"] = score
        scored.append((score, enriched))

    # Sort first so when retailer feeds contain the same product in several
    # colours, we retain the strongest listing rather than whichever colour
    # happened to appear first in the API response.
    scored.sort(key=lambda pair: pair[0], reverse=True)
    candidates: list[dict] = []
    seen_variants: set[str] = set()
    for _, item in scored:
        fingerprint = listing_variant_fingerprint(
            str(item.get("title") or ""), query
        )
        if not fingerprint or fingerprint in seen_variants:
            continue
        seen_variants.add(fingerprint)
        candidates.append(item)

    verified: list[dict] = []
    if market == "us":
        for summary in candidates:
            item_id = str(summary.get("itemId") or "")
            if not item_id:
                continue
            try:
                item = client.get_item(
                    item_id,
                    affiliate_reference=f"daily-{slug}",
                )
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code in (404, 410):
                    continue
                raise

            if item.get("itemId") != item_id or not live_listing(
                item, datetime.now(timezone.utc)
            ):
                continue

            score = listing_score(
                item,
                max_price,
                expected_currency,
                query=query,
            )
            if score is None:
                continue

            image_url = str(
                ((item.get("image") or {}).get("imageUrl") or "")
            ).strip()
            if not image_url:
                continue
            try:
                image_url, _, _ = checked_product_image(image_url)
            except (RuntimeError, ValueError):
                print(
                    f"[daily-image-skip] US {item_id}: unusable or missing product image"
                )
                continue

            item.setdefault("image", {})["imageUrl"] = image_url
            item["_worthbuying_score"] = score
            verified.append(item)
            target_pool = 12 if "smartwatch" in normalise(query) else 4
            if len(verified) >= target_pool:
                break
    else:
        for summary in candidates:
            item_id = str(summary.get("itemId") or "")
            item = summary
            if item_id:
                try:
                    detail = client.get_item(
                        item_id,
                        affiliate_reference=f"daily-{slug}",
                    )
                    if detail:
                        item = {**summary, **detail}
                except requests.HTTPError as exc:
                    if exc.response is not None and exc.response.status_code in (404, 410):
                        continue
                    print(
                        f"[daily-detail-warning] UK {item_id}: "
                        f"{type(exc).__name__}: {exc}"
                    )
                except Exception as exc:
                    print(
                        f"[daily-detail-warning] UK {item_id}: "
                        f"{type(exc).__name__}: {exc}"
                    )

            # Re-run the listing gate against the enriched item so product
            # details cannot turn an otherwise-valid summary into an invalid pick.
            score = listing_score(
                item,
                max_price,
                expected_currency,
                query=query,
            )
            if score is None:
                continue

            image_url = str(
                ((item.get("image") or {}).get("imageUrl") or "")
            ).strip()
            if not image_url:
                continue
            try:
                image_url, _, _ = checked_product_image(image_url)
            except (RuntimeError, ValueError):
                print(
                    f"[daily-image-skip] UK {item_id or 'listing'}: "
                    "unusable or missing product image"
                )
                continue

            item.setdefault("image", {})["imageUrl"] = image_url
            verified.append(item)
            target_pool = 20 if "smartwatch" in normalise(query) else 4
            if len(verified) >= target_pool:
                break

    verified = diversify_smartwatch_picks(verified, query, limit=4)

    if len(verified) < 3:
        print(
            f"[daily-image-fallback] {market.upper()}: only {len(verified)} "
            "suitable image-backed product(s) found after checking the full "
            "candidate pool; publishing the normal retailer-search fallback "
            "instead of failing the daily blog."
        )

    _record_price_history(verified, market, slug)
    return verified[:4]


def amazon_model_query(title: str, fallback_query: str) -> tuple[str, bool]:
    """Build a tighter Amazon search using brand + model number when available."""

    clean = " ".join(title.split())
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._/-]*", clean)

    model = ""
    for token in tokens:
        # Basket capacities and feature counts are specifications, not models.
        if re.fullmatch(
            r"(?:\d+(?:\.\d+)?x)?\d+(?:\.\d+)?(?:ml|l|w|v|db|hz|mah|gb|tb|inch|cm|mm)"
            r"|\d+[-/]?in[-/]?\d+",
            token, re.I,
        ):
            continue
        # Pack counts, feature counts and joined marketing phrases are not
        # manufacturer model identities (e.g. 162pc, 10-Heat, 000Pa).
        if re.match(r"^\d", token) or re.search(
            r"(?:headset|wireless|white|black|ghz)", token, re.I
        ):
            continue
        compact = re.sub(r"[^A-Za-z0-9]", "", token)
        if len(compact) < 5:
            continue
        if len(re.findall(r"[A-Za-z]", compact)) < 2:
            continue
        if len(re.findall(r"\d", compact)) < 2:
            continue

        lower = compact.casefold()
        # Skip capacity / electrical / dimension-style tokens rather than
        # mistaking them for a manufacturer model number.
        if re.fullmatch(r"\d+(?:ml|l|w|v|db|hz|mah|gb|tb|inch|cm|mm)", lower):
            continue
        if re.fullmatch(r"\d+(?:pint|pin|sqft)", lower):
            continue

        model = compact
        break

    if model:
        brand = tokens[0] if tokens else ""
        if brand and brand.casefold() not in {
            "the", "new", "best", "refurbished", "certified", "portable",
            "electric", "dehumidifier", "vacuum", "cleaner",
        }:
            return f"{brand} {model}", True
        return model, True

    # No reliable model number: use a concise version of the listing title.
    # This is still narrower than a category-only search.
    words = clean.split()
    concise = " ".join(words[:10]).strip()
    return (concise or fallback_query), False


def retailer_urls(item: dict, market: str, fallback_query: str) -> tuple[str, str, bool]:
    title = " ".join(str(item.get("title", "")).split())
    amazon_query, exact_model_search = amazon_model_query(title, fallback_query)

    ebay_url = str((item.get("itemWebUrl") if market == "us" else item.get("itemAffiliateWebUrl"))
                   or item.get("itemWebUrl") or "").strip()
    if not ebay_url:
        base = "https://www.ebay.co.uk/sch/i.html" if market == "uk" else "https://www.ebay.com/sch/i.html"
        ebay_url = f"{base}?_nkw={quote_plus(fallback_query)}&_sop=15"

    amazon_base = "https://www.amazon.co.uk/s" if market == "uk" else "https://www.amazon.com/s"
    amazon_tag = "worthbuyin008-21" if market == "uk" else "worthbuyingus-20"
    amazon_url = f"{amazon_base}?k={quote_plus(amazon_query)}&tag={amazon_tag}"
    return ebay_url, amazon_url, exact_model_search


def seller_text(item: dict) -> str:
    seller = item.get("seller") or {}
    feedback_pct = safe_float(seller.get("feedbackPercentage"))
    feedback_count = safe_int(seller.get("feedbackScore"))
    if feedback_pct is None:
        return "Seller feedback was not available in the API response, so check the live listing before buying."
    if feedback_count is None:
        return f"The seller feedback shown by eBay was {feedback_pct:.1f}% when this guide was generated."
    return (
        f"The seller feedback shown by eBay was {feedback_pct:.1f}% "
        f"from {feedback_count:,} feedback entries when this guide was generated."
    )


def price_text(item: dict, market: str) -> str:
    price = safe_float((item.get("price") or {}).get("value"))
    if price is None:
        return ""
    symbol = "£" if market == "uk" else "$"
    return f"{symbol}{price:,.2f}"


def money_text(price: float, currency: str) -> str:
    symbol = {"GBP": "£", "USD": "$", "EUR": "€"}.get(currency, f"{currency} ")
    return f"{symbol}{price:,.2f}"


def _model_token(title: str, fallback_query: str) -> str:
    query, exact = amazon_model_query(title, fallback_query)
    if not exact:
        return ""
    tokens = query.split()
    return re.sub(r"[^A-Za-z0-9]", "", tokens[-1]).casefold()


def _clean_identifier(value: object) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(value or "")).casefold()


def ebay_product_identity(item: dict, fallback_query: str = "") -> dict:
    """Extract the strongest cross-retailer identity signals available from eBay."""
    aspects: dict[str, list[str]] = {}
    for aspect in item.get("localizedAspects") or []:
        name = normalise(str(aspect.get("name") or "")).strip()
        value = " ".join(str(aspect.get("value") or "").split()).strip()
        if name and value:
            aspects.setdefault(name, []).append(value)

    def first(*names: str) -> str:
        for name in names:
            values = aspects.get(normalise(name), [])
            if values:
                return values[0]
        return ""

    def identifiers(*names: str) -> set[str]:
        found: set[str] = set()
        for name in names:
            for value in aspects.get(normalise(name), []):
                clean = _clean_identifier(value)
                if clean and clean not in {"doesnotapply", "notapplicable", "na"}:
                    found.add(clean)
        return found

    title = " ".join(str(item.get("title") or "").split())
    title_words = title.split()
    brand = str(item.get("brand") or first("Brand") or (title_words[0] if title_words else "")).strip()
    mpn = first("MPN", "Manufacturer Part Number", "Manufacturer Part Number (MPN)")
    model = first("Model", "Model Number", "Model No", "Product Model")
    eans = identifiers("EAN", "EAN13", "EAN-13", "GTIN", "GTIN13", "GTIN-13")
    upcs = identifiers("UPC", "UPC-A", "GTIN12", "GTIN-12")
    asin = first("ASIN", "Amazon ASIN")

    if not model:
        model_query, exact = amazon_model_query(title, fallback_query or title)
        if exact:
            model = model_query.split()[-1]

    return {
        "brand": brand,
        "mpn": mpn,
        "model": model,
        "eans": eans,
        "upcs": upcs,
        "asin": _clean_identifier(asin).upper(),
    }


def _amazon_identity_match(item: dict, offer: object, fallback_query: str) -> bool:
    identity = ebay_product_identity(item, fallback_query)
    offer_eans = {_clean_identifier(v) for v in getattr(offer, "eans", ()) if _clean_identifier(v)}
    offer_upcs = {_clean_identifier(v) for v in getattr(offer, "upcs", ()) if _clean_identifier(v)}

    # An explicit Amazon identifier or shared barcode is the strongest cross-retailer signal.
    ebay_asin = str(identity.get("asin") or "").upper()
    offer_asin = str(getattr(offer, "asin", "") or "").upper()
    if ebay_asin and offer_asin and ebay_asin == offer_asin:
        return True
    if identity["eans"] and offer_eans and identity["eans"] & offer_eans:
        return True
    if identity["upcs"] and offer_upcs and identity["upcs"] & offer_upcs:
        return True

    brand = normalise(identity["brand"])
    offer_brand = normalise(getattr(offer, "brand", ""))
    offer_title = normalise(getattr(offer, "title", ""))
    model = _clean_identifier(identity["mpn"] or identity["model"])
    offer_model_tokens = {
        _clean_identifier(token)
        for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9._/-]*", offer_title)
        if _clean_identifier(token)
    }

    if not brand or not model:
        return False
    if offer_brand and brand != offer_brand and brand not in offer_brand and offer_brand not in brand:
        return False
    if brand not in offer_title and (not offer_brand or brand not in offer_brand):
        return False
    return model in offer_model_tokens


def verified_amazon_offer(item: dict, market: str, fallback_query: str) -> dict:
    """Expose only a direct Amazon offer matched by barcode or strong brand/model identity."""
    offer = item.get("_amazon_offer") or {}
    try:
        parts = urlsplit(str(offer.get("url") or ""))
        price = float(offer.get("price") or 0)
        host = "amazon.co.uk" if market == "uk" else "amazon.com"
        currency = "GBP" if market == "uk" else "USD"
        if (parts.scheme != "https" or parts.hostname not in {host, "www." + host}
                or parts.username or parts.password or parts.port not in {None, 443}
                or not re.match(r"^/(?:dp|gp/product)/[A-Z0-9]{10}(?:/|$)", parts.path, re.I)
                or offer.get("currency") != currency or not math.isfinite(price) or price <= 0):
            return {}
    except (TypeError, ValueError):
        return {}

    offer_title = str(offer.get("title") or "")
    if not relevant_product(offer_title, fallback_query, market):
        return {}

    identity = ebay_product_identity(item, fallback_query)
    ebay_eans = identity["eans"]
    ebay_upcs = identity["upcs"]
    amazon_eans = {_clean_identifier(v) for v in offer.get("eans", []) if _clean_identifier(v)}
    amazon_upcs = {_clean_identifier(v) for v in offer.get("upcs", []) if _clean_identifier(v)}

    ebay_asin = str(identity.get("asin") or "").upper()
    amazon_asin = str(offer.get("asin") or "").upper()
    if ebay_asin and amazon_asin and ebay_asin == amazon_asin:
        return offer
    if ebay_eans and amazon_eans and ebay_eans & amazon_eans:
        return offer
    if ebay_upcs and amazon_upcs and ebay_upcs & amazon_upcs:
        return offer

    brand = normalise(identity["brand"])
    offer_brand = normalise(str(offer.get("brand") or ""))
    model = _clean_identifier(identity["mpn"] or identity["model"])
    offer_model_tokens = {
        _clean_identifier(token)
        for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9._/-]*", offer_title)
        if _clean_identifier(token)
    }
    if not brand or not model:
        return {}
    if offer_brand and brand != offer_brand and brand not in offer_brand and offer_brand not in brand:
        return {}
    if brand not in normalise(offer_title) and (not offer_brand or brand not in offer_brand):
        return {}
    if model not in offer_model_tokens:
        return {}
    return offer


def add_amazon_prices(items: list[dict], market: str, fallback_query: str) -> None:
    """Attach the same Amazon product when cross-retailer identity can be verified."""
    client = AmazonCreatorsClient.from_env(market)
    if client is None:
        print(f"[amazon-skip] {market.upper()} Creators API credentials are not configured")
        return

    for item in items:
        item.pop("_amazon_offer", None)
        title = " ".join(str(item.get("title", "")).split())
        identity = ebay_product_identity(item, fallback_query)
        model_query, _ = amazon_model_query(title, fallback_query)

        queries: list[str] = []
        if identity.get("asin"):
            queries.append(identity["asin"])
        if identity["eans"]:
            queries.append(sorted(identity["eans"])[0])
        elif identity["upcs"]:
            queries.append(sorted(identity["upcs"])[0])
        if identity["brand"] and identity["mpn"]:
            queries.append(f'{identity["brand"]} {identity["mpn"]}')
        elif identity["brand"] and identity["model"]:
            queries.append(f'{identity["brand"]} {identity["model"]}')
        queries.append(model_query)

        seen_queries: set[str] = set()
        for search_query in queries:
            normal_query = " ".join(str(search_query).split())
            if not normal_query or normal_query.casefold() in seen_queries:
                continue
            seen_queries.add(normal_query.casefold())
            try:
                offers = client.search_offers(normal_query)
            except Exception as exc:
                print(
                    f"[amazon-warning] {market.upper()} price lookup failed for "
                    f"'{normal_query}': {type(exc).__name__}: {exc}"
                )
                break

            for offer in offers:
                if not _amazon_identity_match(item, offer, fallback_query):
                    continue
                if market == "us" and not amazon_direct({
                    "price": offer.price, "currency": offer.currency, "url": offer.url,
                }):
                    continue
                candidate = {
                    "title": offer.title,
                    "price": offer.price,
                    "currency": offer.currency,
                    "url": offer.url,
                    "asin": offer.asin,
                    "brand": offer.brand,
                    "eans": list(offer.eans),
                    "upcs": list(offer.upcs),
                }
                if verified_amazon_offer({**item, "_amazon_offer": candidate}, market, fallback_query):
                    item["_amazon_offer"] = candidate
                    print(
                        f"[amazon-match] {market.upper()}: matched eBay '{title}' "
                        f"to Amazon '{offer.title}' via cross-retailer identity"
                    )
                    break
            if item.get("_amazon_offer"):
                break


def discount_text(item: dict) -> str:
    discount = safe_float((item.get("marketingPrice") or {}).get("discountPercentage"))
    if discount and discount > 0:
        return (
            f" eBay was showing a listed discount of about {discount:.0f}% on this item "
            "when the article was generated."
        )
    return ""


def live_sections(items: list[dict], market: str, topic_name: str, query: str) -> str:
    from src.owner_reviews import owner_review_html

    parts: list[str] = []
    retailer = "eBay UK" if market == "uk" else "eBay"
    amazon = "Amazon UK" if market == "uk" else "Amazon"
    exact_flags = [
        bool(verified_amazon_offer(item, market, query) if market == "uk" else (item.get("_amazon_offer") or {}))
        for item in items
    ]
    badges = pick_badges(items, exact_flags)

    for index, item in enumerate(items, start=1):
        title = " ".join(str(item.get("title", "")).split())
        safe_title = html.escape(title)
        price = price_text(item, market)
        condition = str(item.get("condition", "")).strip()
        condition_text = (
            f" <strong>Condition shown:</strong> {html.escape(condition)}."
            if condition else ""
        )
        ebay_url, amazon_url, exact_model_search = retailer_urls(item, market, query)
        amazon_offer = (verified_amazon_offer(item, market, query) if market == "uk"
                        else item.get("_amazon_offer") or {})
        if market == "us" and not amazon_direct(amazon_offer):
            amazon_offer = {}
        if amazon_offer.get("url"):
            amazon_url = str(amazon_offer["url"])
        price_parts = [f"eBay {price}" if price else "eBay: check the live listing"]
        if amazon_offer.get("price") and amazon_offer.get("currency"):
            price_parts.append(
                "Amazon "
                + money_text(float(amazon_offer["price"]), str(amazon_offer["currency"]))
            )
        prices = "; ".join(price_parts)
        score = worth_buying_score(item, items, bool(amazon_offer))
        pros, cons = factual_pros_cons(item, items, bool(amazon_offer))
        best_for, avoid_if = buyer_fit_copy(item, bool(amazon_offer))
        pros_html = "".join(f"<li>{html.escape(value)}</li>" for value in pros)
        cons_html = "".join(f"<li>{html.escape(value)}</li>" for value in cons)

        amazon_link_label = (
            f"Search {amazon} for this model"
            if exact_model_search
            else f"Search {amazon} for this product"
        )
        if amazon_offer and (market != "us" or amazon_direct(amazon_offer)):
            amazon_link_label = f"Check exact match on {amazon}"
        ebay_attrs = (
            f' data-wb-retailer="ebay" data-wb-placement="detail" data-wb-product-title="{html.escape(title, quote=True)}"'
        )
        amazon_attrs = (
            ' data-wb-retailer="amazon" data-wb-placement="'
            + ('detail-exact' if amazon_offer and (market != "us" or amazon_direct(amazon_offer)) else 'search-alternative')
            + f'" data-wb-product-title="{html.escape(title, quote=True)}"'
        )
        amazon_link = (
            f'<a href="{html.escape(amazon_url, quote=True)}" rel="sponsored nofollow"{amazon_attrs}>'
            f"{amazon_link_label}</a>"
        )

        parts.append(
            f"<h3>{index}. {safe_title}</h3>\n"
            f"<p><strong>Prices when checked:</strong> {html.escape(prices)}."
            f"{condition_text}</p>\n"
            f"<p><strong>Best for:</strong> {html.escape(best_for)}. "
            f"<strong>Consider another option if:</strong> {html.escape(avoid_if)}.</p>\n"
            f"<p><strong>Why it made the shortlist</strong></p><ul>{pros_html}</ul>\n"
            f"<p><strong>Trade-offs to check</strong></p><ul>{cons_html}</ul>\n"
            f"<p>{html.escape(seller_text(item))} Availability, condition and price can change quickly, "
            "so verify the exact model, specification, warranty, delivery and returns on the retailer page.</p>\n"
            + (
                f"<p><strong>WorthBuying price history:</strong> this listing is currently about "
                f"{float((item.get('_worthbuying_price_history') or {}).get('difference_pct') or 0):.0f}% below "
                f"its observed median across "
                f"{int((item.get('_worthbuying_price_history') or {}).get('observations') or 0)} checks.</p>\n"
                if int((item.get('_worthbuying_price_history') or {}).get('observations') or 0) >= 3
                and float((item.get('_worthbuying_price_history') or {}).get('difference_pct') or 0) >= 5
                else ""
            )
            + f'<p><a href="{html.escape(ebay_url, quote=True)}" rel="sponsored nofollow"{ebay_attrs}>'
            f"View on {retailer}</a> "
            f"{amazon_link}</p>\n"
            + owner_review_html(item, market)
        )

    return "\n".join(parts)

def fallback_sections(market: str, topic_name: str, query: str) -> str:
    ebay_base = "https://www.ebay.co.uk/sch/i.html" if market == "uk" else "https://www.ebay.com/sch/i.html"
    amazon_base = "https://www.amazon.co.uk/s" if market == "uk" else "https://www.amazon.com/s"
    retailer = "eBay UK" if market == "uk" else "eBay"
    amazon = "Amazon UK" if market == "uk" else "Amazon"

    variants = [
        ("Best-value options", query),
        ("Higher-spec options", f"{query} premium"),
        ("Refurbished and open-box options", f"refurbished {query}"),
        ("Popular current listings", f"{query} best seller"),
    ]

    parts: list[str] = []
    for index, (heading, search_query) in enumerate(variants, start=1):
        ebay_url = f"{ebay_base}?_nkw={quote_plus(search_query)}&_sop=15"
        amazon_url = f"{amazon_base}?k={quote_plus(search_query)}"
        parts.append(
            f"<h3>{index}. {html.escape(heading)}</h3>\n"
            f"<p>Compare current {html.escape(topic_name)} listings in this part of the market. "
            "The live retailer pages are the best place to check current models, prices, seller details "
            "and availability.</p>\n"
            f'<p><a href="{html.escape(ebay_url, quote=True)}" rel="sponsored nofollow">'
            f"Compare on {retailer}</a>\n"
            f'<a href="{html.escape(amazon_url, quote=True)}" rel="sponsored nofollow">'
            f"Compare on {amazon}</a></p>\n"
        )
    return "\n".join(parts)


def evergreen_article_slug(topic_key: str, market: str) -> str:
    """Reuse the permanent buying-guide slug, never a temporary retailer roundup."""
    article_dir = published_article_dir(market)
    wanted = normalise(topic_key)
    candidates: list[tuple[int, str]] = []

    for path in article_dir.glob("*.json"):
        try:
            article = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

        generator = article.get("_generator") or {}
        if normalise(str(generator.get("topic") or "")) != wanted:
            continue

        # Supporting pages and retailer-specific roundups are separate assets.
        # They must never become the canonical evergreen URL for a daily guide.
        if str(generator.get("content_type") or "") == "authority-support":
            continue
        if str(generator.get("channel") or "").casefold() == "rakuten":
            continue

        slug = str(article.get("slug") or path.stem).strip()
        if not slug or slug.startswith("approved-retailer-"):
            continue

        expected_prefix = f"best-{topic_key}-worth-buying-{market}"
        priority = 0 if slug.startswith(expected_prefix) else 1
        candidates.append((priority, slug))

    if candidates:
        candidates.sort(key=lambda row: (row[0], row[1]))
        return candidates[0][1]

    # Early manually published guides predate _generator metadata. Their exact
    # topic-shaped filenames still identify the existing permanent article.
    for path in sorted(article_dir.glob(f"best-{topic_key}-worth-buying-{market}-*.json"), reverse=True):
        article = load_json(path)
        if not article.get("_generator") and article.get("slug") == path.stem:
            return path.stem

    return f"best-{topic_key}-worth-buying-{market}"


def build_article(
    topic: tuple,
    market: str,
    year: int,
    trend_signal: dict | None = None,
    gsc_signal: dict | None = None,
    demand_score: float | None = None,
    is_refresh: bool = False,
    slug_override: str | None = None,
) -> dict:
    topic = localise_topic(topic, market)
    key, display, query, max_uk, max_us, category, kicker = topic
    region = "UK" if market == "uk" else "USA"
    directory_name = "articles" if market == "uk" else "articles-us"
    max_price = float(max_uk if market == "uk" else max_us)
    slug = slug_override or evergreen_article_slug(key, market)

    try:
        picks = current_picks(market, query, max_price, slug)
    except Exception as exc:
        print(f"[daily-warning] {market.upper()} eBay lookup failed for {display}: {type(exc).__name__}: {exc}")
        picks = []

    if picks:
        picks = distinct_products(picks)
        add_amazon_prices(picks, market, query)

    live = len(picks) >= 2
    sections = (
        live_sections(picks, market, display, query)
        if live
        else fallback_sections(market, display, query)
    )

    checks = [
        localise_template_text(check, market)
        for check in CATEGORY_CHECKS.get(category, CATEGORY_CHECKS["Home & Kitchen"])
    ]
    check_html = "\n".join(f"<li>{html.escape(check)}</li>" for check in checks)
    guides = related_guides(
        market=market,
        current_slug=slug,
        display=display,
        query=query,
        category=category,
        limit=4,
    )

    trend_title_phrase = trend_keyword_for_title(topic, trend_signal)
    # Search queries remain keyword evidence, not sentence-ready headlines.
    # Curated regional subjects preserve grammar, plurals and brand spelling.
    title_subject = display
    title = ctr_title(title_subject, region, year, picks if live else [])
    source_sha = f"{datetime.now(LONDON_TZ).date().isoformat()}-{key}-{market}-daily-v7"
    primary_keyword = f"best {title_subject.lower()} {region.lower()} {year}"
    secondary_keywords = [
        f"{display.lower()} buying guide {region.lower()}",
        f"{display.lower()} worth buying {year}",
        f"compare {display.lower()} {region.lower()}",
    ]
    if trend_signal and trend_signal.get("query"):
        trend_query = " ".join(str(trend_signal["query"]).split())
        secondary_keywords.insert(0, trend_query)
    description = ctr_description(display, region, year, picks if live else [])
    checked_at = datetime.now(LONDON_TZ)
    checked_date = (
        checked_at.strftime("%d %B %Y").lstrip("0")
        if market == "uk"
        else f"{checked_at.strftime('%B')} {checked_at.day}, {checked_at.year}"
    )

    methodology = (
        f"For this guide, our automation searched current {('eBay UK' if market == 'uk' else 'eBay')} "
        f"listings for {html.escape(display)} and applied basic fixed-price, price-ceiling and seller-feedback checks. "
        f"We also include {('Amazon UK' if market == 'uk' else 'Amazon')} comparison links for every pick: "
        "a verified exact offer when available, otherwise a focused search for the same model or product. "
        "These are current marketplace picks rather than hands-on laboratory test results."
        if live
        else
        f"Our live marketplace lookup did not return enough listings that passed the automated filters today, "
        f"so this guide links to current retailer searches for {html.escape(display)} instead of inventing product recommendations."
    )

    daily_guide_date = checked_date
    daily_freshness_label = "UPDATED BUYING GUIDE" if is_refresh else "NEW BUYING GUIDE"
    daily_freshness = (
        '<p class="wb-daily-freshness"><strong>'
        + html.escape(f"{daily_freshness_label} · {daily_guide_date.upper()}")
        + "</strong></p>\n"
    )

    from src.owner_reviews import product_comparison_html
    comparison = product_comparison_html(picks, market) if live else ''
    decisions = comparison_decisions(picks, market) if live else ''
    content = (
        daily_freshness
        + f"<p><strong>{html.escape(buyer_intro(display, region, year, live))}</strong></p>\n"
        + (quick_picks_html(picks, market, query) if live and market == "us" else "")
        +
        f"<p>{methodology} Prices and availability can change after publication, so always verify the live listing.</p>\n"
        f"{editorial_trust_html(market, checked_date)}"
        f"{quick_picks_html(picks, market, query) if live and market != 'us' else ''}"
        f"{comparison}"
        f"{decisions}"
        f"<h2>{'Current picks worth comparing' if live else 'Current retailer searches worth checking'}</h2>\n"
        f"{sections}\n"
        "<h2>How to choose the right option</h2>\n"
        f"<p>The best {html.escape(display.lower())} for you depends on your budget, how often you will use it "
        "and which features genuinely matter. Use the checks below to compare equivalent models rather than choosing "
        "only on headline price or a claimed discount.</p>\n"
        f"<ul>{check_html}</ul>\n"
        f"{retailer_comparison_html(market, display)}"
        "<h2>How we choose these products</h2>\n"
        "<p>We compare the exact models, listing specifications, included accessories, condition and current retailer offers. "
        "Where we have checked product-specific customer comments or published reviews, we link the source beside the "
        "relevant discussion and explain useful strengths and drawbacks. Seller feedback describes a transaction, not the "
        "performance of the product. We do not claim our own hands-on testing or turn a seller score into a product rating.</p>\n"
        f"{faq_html(display, category, market)}"
        f"{authority_hub_html(market, key)}"
        f"{related_guides_html(guides)}"
        "<p><em>Prices, promotions, seller feedback and availability change regularly. Always check the live retailer page "
        "before purchasing.</em></p>"
    )
    if market == "us":
        measurement = str(load_json(ROOT / "automation" / "usa_conversion_pilot.json").get("ga4_measurement_id") or "")
        content = (f'<div data-wb-article="{html.escape(slug, quote=True)}" '
                   f'data-wb-experiment="{EXPERIMENT}">{content}</div>'
                   + tracking_script(slug, measurement))

    article = {
        "slug": slug,
        "source_sha": source_sha,
        "mode": "publish",
        "title": title,
        "primary_category": category,
        "labels": [category, display, "Buying Guides", region],
        "ai_visual_enabled": True,
        "pinterest_enabled": True,
        "hero_image_kicker": kicker,
        "pinterest_title": title,
        "pinterest_subtitle": "Product differences • Buying advice • Amazon + eBay price checks",
        "x_image_title": f"Best {display} Worth Buying",
        "x_kicker": kicker,
        "x_subtitle": "Product differences • Buying advice • Amazon + eBay comparison",
        "x_text": (
            f"🔎 {title}\n\n"
            f"See our best current picks, value options, Amazon/eBay comparisons and the trade-offs to check before buying.\n\n"
            "See the full guide 👇\n"
            "Read the guide 🔗 {url}\n"
            "#BuyingGuide #WorthBuying"
        ),
        "content_html": content,
        "_seo": {
            "version": "daily-seo-v8-traffic-growth",
            "target_country": "GB" if market == "uk" else "US",
            "language": "en-GB" if market == "uk" else "en-US",
            "primary_keyword": primary_keyword,
            "secondary_keywords": secondary_keywords,
            "description": description,
            "search_intent": "commercial investigation",
            "related_guide_count": len(guides),
            "google_demand_signal": trend_signal,
            "search_console_demand_signal": gsc_signal,
            "google_demand_title_phrase": trend_title_phrase,
            "demand_score": demand_score,
            "last_checked_iso": checked_at.date().isoformat(),
            "evergreen_refresh": True,
            "stable_slug": True,
            "authority_cluster": authority_cluster_for_topic(key),
            "editorial_method": "retailer-data-plus-quality-filters",
            "traffic_opportunity_score": (
                traffic_opportunity_score(
                    key,
                    float(demand_score or 0),
                    month=checked_at.month,
                    seasonal_keys=SEASONAL_FALLBACKS.get(checked_at.month, ()),
                    evergreen_keys=EVERGREEN_HIGH_INTENT,
                    previously_covered=is_refresh,
                    query=str((trend_signal or {}).get("query") or query),
                )
                if demand_score is not None
                else None
            ),
        },
        "_monetisation": {
            "version": EXPERIMENT if market == "us" else "affiliate-conversion-v2",
            "primary_goal": "qualified-affiliate-click",
            "networks": ["eBay", "Amazon"],
            "commercial_intent": "high",
            "retailer_cta_count": len(picks) * 2 if live else 8,
            "authority_cluster": authority_cluster_for_topic(key),
        },
        "_promotion": {
            "daily_featured_date": checked_at.date().isoformat(),
            "promotion_token": f"{checked_at.date().isoformat()}:{market}:{slug}",
            "return_to_top": True,
            "is_refresh": bool(is_refresh),
        },
        "_generator": {
            "market": market,
            "topic": key,
            "live_ebay_picks": live,
            "pick_count": len(picks),
            "article_directory": directory_name,
        },
        "youtube_short_points": [
            " — ".join(
                part
                for part in (
                    str(item.get("condition") or "Current listing").strip(),
                    f"eBay {price_text(item, market)}" if price_text(item, market) else "",
                    (
                        "Amazon "
                        + money_text(
                            float((item.get("_amazon_offer") or {})["price"]),
                            str((item.get("_amazon_offer") or {})["currency"]),
                        )
                        if (item.get("_amazon_offer") or {}).get("price")
                        and (item.get("_amazon_offer") or {}).get("currency")
                        else ""
                    ),
                )
                if part
            )
            for item in picks[:3]
        ],
    }

    from src.search_guides import enhance_search_guide
    article = enhance_search_guide(article, market)
    from src.owner_reviews import preserve_researched_guide
    try:
        previous = load_json(published_article_dir(market) / f'{slug}.json')
        article = preserve_researched_guide(article, previous)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass  # Missing or malformed optional editorial history cannot stop daily publishing.
    from src.product_checks import prepare_article_products
    article = prepare_article_products(article, market)
    if not (article.get('_research') or {}).get('preserve_editorial_body'):
        article['content_html'] = repair_affiliate_links(article['content_html'], market, slug)
    article['_monetisation']['direct_product_link_count'] = commissionable_product_links(article, market)
    article['_seo']['editorial_schedule'] = 'Monday, Wednesday, Saturday — Europe/London'
    return article


def main() -> None:
    now = datetime.now(LONDON_TZ)
    if not publication_day(now):
        print('[edition-skip] No scheduled edition today (Monday, Wednesday, Saturday).')
        return
    today = now.date().isoformat()
    year = now.year
    weekday = now.weekday()
    day_name = now.strftime("%A")
    is_weekend = weekday in (5, 6)
    state = load_json(STATE_PATH)
    generated = 0
    selected_today: set[str] = set()

    for market in ("uk", "us"):
        market_state = state.get(market, {})
        pending = market_state.get('pending_edition', {})
        attempted_before = pending.get('attempted_topics', []) if pending.get('date') == today else []
        selected_today.update(attempted_before)
        if market_state.get("date") == today and market_state.get("content_action") in {"created", "refreshed"}:
            print(
                f"[daily-skip] {market.upper()}: article already generated today "
                f"({market_state.get('slug')})"
            )
            continue

        refresh_tracked_prices(PRICE_HISTORY_PATH, market, EbayClient.for_market(market))

        article_dir = ROOT / ("articles" if market == "uk" else "articles-us")
        article_dir.mkdir(parents=True, exist_ok=True)

        topic, trend_signal, gsc_signal, demand_score = pick_topic(
            article_dir,
            year,
            weekday,
            market,
            month=now.month,
            excluded_topic_keys=selected_today,
        )
        selected_today.add(topic[0])

        planned_slug = evergreen_article_slug(topic[0], market)
        planned_target = article_dir / f"{planned_slug}.json"
        refreshing = planned_target.exists()
        # A covered question updates its existing canonical. Search-only fallback
        # pages are not commercial editions: try another topic, then retry later.
        article = None
        attempts = list(attempted_before)
        for attempt in range(2):
            if attempt:
                topic, trend_signal, gsc_signal, demand_score = pick_topic(
                    article_dir, year, weekday, market, month=now.month,
                    excluded_topic_keys=selected_today,
                )
                selected_today.add(topic[0])
                planned_slug = evergreen_article_slug(topic[0], market)
                refreshing = (article_dir / f'{planned_slug}.json').exists()
            candidate = build_article(
                topic, market, year, trend_signal=trend_signal,
                gsc_signal=gsc_signal, demand_score=demand_score,
                is_refresh=refreshing, slug_override=planned_slug,
            )
            if ready_for_edition(candidate, market):
                article = candidate
                break
            attempts.append(topic[0])
        if article is None:
            state[market] = {**market_state, 'pending_edition': {
                'date': today, 'attempted_topics': attempts,
                'reason': 'No comparison with current products and attributed direct affiliate links; retry pending',
            }}
            print(f'[edition-pending] {market.upper()}: no verified commercial comparison; normal retry retained.')
            continue
        if refreshing:
            article["pinterest_title"] = article["title"]
        target = article_dir / f"{article['slug']}.json"
        article.setdefault("_promotion", {})["is_refresh"] = refreshing
        article["_promotion"]["promotion_token"] = f"{today}:{market}:{article['slug']}"

        target.write_text(
            json.dumps(article, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        state[market] = {
            "date": today,
            "slug": article["slug"],
            "title": article["title"],
            "topic": topic[0],
            "demand_score": demand_score,
            "google_query": (trend_signal or {}).get("query"),
            "google_score": (trend_signal or {}).get("score"),
            "google_source": (trend_signal or {}).get("source"),
            "google_cached": bool((trend_signal or {}).get("cached")),
            "google_observed_at": (trend_signal or {}).get("observed_at"),
            "shopping_current": (trend_signal or {}).get("shopping_current"),
            "shopping_momentum": (trend_signal or {}).get("shopping_momentum"),
            "shopping_relative_to_anchor": (trend_signal or {}).get("shopping_relative_to_anchor"),
            "trend_traffic": (trend_signal or {}).get("traffic"),
            "day": day_name,
            "weekend_priority": is_weekend,
            "weekend_focus": (
                "sunday-home"
                if weekday == 6
                else "saturday-home-diy"
                if weekday == 5
                else None
            ),
            "selection_basis": (
                "weekly-research-search-console"
                if gsc_signal
                else "weekly-research-observation"
                if (trend_signal or {}).get('weekly_research')
                else
                "google-shopping-trends-cache"
                if (trend_signal or {}).get("cached")
                else "google-shopping-trends"
                if (trend_signal or {}).get("source") == "google-trends-google-shopping"
                else "google-trending-now"
                if trend_signal
                else "seasonal-commercial-fallback"
            ),
            "live_ebay_picks": bool(article["_generator"]["live_ebay_picks"]),
            "pick_count": int(article["_generator"]["pick_count"]),
            "content_action": "refreshed" if refreshing else "created",
            "authority_cluster": article["_seo"]["authority_cluster"],
            "monetisation_goal": article["_monetisation"]["primary_goal"],
        }
        generated += 1
        action = state[market]['content_action']
        print(
            f"[daily-{action}] {market.upper()}: {target.relative_to(ROOT)} "
            f"(day={day_name}, selection_basis={state[market]['selection_basis']}, "
            f"live eBay picks={article['_generator']['pick_count']})"
        )

    save_json(STATE_PATH, state)
    print(f"Daily article generation complete: {generated} article(s) created.")


if __name__ == "__main__":
    main()





