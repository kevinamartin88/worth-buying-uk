"""Three researched commercial editions a week; daily maintenance stays separate."""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

LONDON = ZoneInfo('Europe/London')
PUBLICATION_WEEKDAYS = {0, 2, 5}


def publication_day(now=None):
    now = now or datetime.now(LONDON)
    return now.astimezone(LONDON).weekday() in PUBLICATION_WEEKDAYS


def distinct_products(items):
    """Collapse identical named models/condition offers, preserving real variants."""
    result, seen = [], set()
    for item in items:
        aspects = {str(a.get('name', '')).casefold(): str(a.get('value', '')).strip()
                   for a in item.get('localizedAspects') or [] if isinstance(a, dict)}
        model = aspects.get('model', '')
        # Require a model identifier, not a generic merchant label like 'Air Fryer'.
        if not (re.search(r'[a-z]', model, re.I) and re.search(r'\d', model)):
            candidates = re.findall(r'\b[a-z][a-z0-9]*\d[a-z0-9-]*\b', str(item.get('title', '')), re.I)
            model = next((v for v in candidates if len(v) >= 5 and v == v.upper()), '')
        brand = aspects.get('brand', '').casefold()
        key = brand + ':' + re.sub(r'[^a-z0-9]', '', model.casefold()) if model else ''
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        result.append(item)
    return result


def commissionable_product_links(article, market):
    """Search/category links alone do not satisfy the commercial-product policy."""
    from src.publication_quality import CONFIG
    result = set()
    for href in re.findall(r'\bhref=[\"\']([^\"\']+)', article.get('content_html', ''), re.I):
        try:
            p = urlsplit(html.unescape(href))
            q = parse_qs(p.query)
            if p.scheme != 'https' or p.username or p.password or p.port not in (None, 443):
                continue
            ebay = 'ebay.co.uk' if market == 'uk' else 'ebay.com'
            amazon = 'amazon.co.uk' if market == 'uk' else 'amazon.com'
            if p.hostname in {ebay, 'www.' + ebay} and re.match(r'^/itm/(?:[^/]+/)?\d+(?:/|$)', p.path):
                if q.get('campid') == [CONFIG[market]['campid']]:
                    result.add((ebay, p.path))
            if p.hostname in {amazon, 'www.' + amazon} and re.match(r'^/(?:dp|gp/product)/[A-Z0-9]{10}(?:/|$)', p.path, re.I):
                if q.get('tag') == [CONFIG[market]['tag']]:
                    result.add((amazon, p.path))
        except ValueError:
            continue
    return len(result)


def ready_for_edition(article, market):
    # Real offers must have survived this run's existing product/image filters.
    # A preserved older editorial comparison is not a fresh availability check.
    return (bool(article.get('_generator', {}).get('live_ebay_picks'))
            and article.get('_generator', {}).get('pick_count', 0) >= 2
            and commissionable_product_links(article, market) > 0)


def comparison_decisions(items, market):
    """Turn observed specification differences into specific shopping decisions."""
    if len(items) < 2:
        return ''
    esc = lambda x: html.escape(str(x), quote=True)
    aspects = [{str(a.get('name', '')).casefold(): str(a.get('value', '')).strip()
                for a in item.get('localizedAspects') or [] if isinstance(a, dict)} for item in items]
    decisions = {
        'capacity': 'Match the capacity to the amount you normally use; check usable rather than external size.',
        'storage capacity': 'Compare capacity with the files or games you actually need to keep.',
        'voltage': 'Match the voltage to your equipment and power supply before comparing price.',
        'battery included': 'Include the cost of a compatible battery when comparing a bare tool with a kit.',
        'number of batteries': 'An extra compatible battery can reduce waiting between jobs.',
        'connectivity': 'Check that the connection works with the device you intend to use.',
        'interface': 'Match the connection and protocol to the device you already own.',
        'form factor': 'Check physical fit and mounting clearance.',
        'power source': 'Compare where you will use it and any batteries or mains connections required.',
        'dimensions': 'Measure the available space, including access and clearance.',
        'material': 'Compare the material against the intended use and care instructions.',
        'set includes': 'Compare the complete package; extra accessories are useful only if you need them.',
        'items included': 'Price any missing parts before comparing the total cost.',
        'speed settings': 'Check whether the available controls suit your intended task.',
    }
    rows = []
    for name, decision in decisions.items():
        values = [a.get(name, '') for a in aspects]
        if len({v.casefold() for v in values if v}) < 2:
            continue
        rows.append('<tr><th scope="row">' + esc(name.title()) + '</th>'
                    + ''.join('<td>' + esc(v or 'Not stated in this listing') + '</td>' for v in values)
                    + '<td>' + esc(decision) + '</td></tr>')
        if len(rows) == 4:
            break
    if not rows:
        return ''
    return ('<section class="wb-buying-decisions"><h2>Which differences matter for your purchase?</h2>'
            '<p>These differences come from the linked retailer specifications. They are not independently measured performance results.</p>'
            '<div class="wb-comparison-scroll" role="region" aria-label="Buying decisions" tabindex="0" style="overflow-x:auto;max-width:100%">'
            '<table style="min-width:900px;width:100%;table-layout:auto;word-break:normal;overflow-wrap:normal;hyphens:none">'
            '<thead><tr><th scope="col">Difference</th>'
            + ''.join('<th scope="col">' + esc(i.get('title', 'Product')) + '</th>' for i in items)
            + '<th scope="col">What it means when choosing</th></tr></thead><tbody>'
            + ''.join(rows) + '</tbody></table></div></section>')


def observed_research_topics(plan, market, available, now=None):
    """Use actual observations from the past week, never invented demand."""
    now = now or datetime.now(LONDON)
    by_key = {t[0]: t for t in available}
    result = []
    for row in plan.get(market, {}).get('observations', []):
        try:
            at = datetime.fromisoformat(row['observed_at'])
            score = float(row['signal']['score'])
            if (timedelta(0) <= now - at <= timedelta(days=7) and score >= 55
                    and row['topic'] in by_key):
                result.append((by_key[row['topic']], {**row['signal'], 'weekly_research': True,
                               'research_observed_at': row['observed_at']}))
        except (KeyError, ValueError, TypeError):
            continue
    return sorted(result, key=lambda pair: -float(pair[1]['score']))
