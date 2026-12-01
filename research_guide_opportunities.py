"""Collect market-specific demand observations without creating/publishing posts."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import generate_daily_articles as daily
from src.search_console import rank_topics_by_search_console

ROOT = Path(__file__).resolve().parent
PLAN_PATH = ROOT / 'state' / 'guide_research.json'


def collect(now=None):
    now = now or datetime.now(daily.LONDON_TZ)
    plan = daily.load_json(PLAN_PATH)
    for market in ('uk', 'us'):
        topics = daily.shopping_candidate_topics(
            [t for t in daily.TOPICS if t[0] in daily.AUTHORITY_CORE_KEYS], now.month,
        )
        previous = plan.get(market, {}).get('observations', [])
        observations = []
        for row in previous:
            try:
                if timedelta(0) <= now - datetime.fromisoformat(row['observed_at']) <= timedelta(days=7):
                    observations.append(row)
            except (KeyError, ValueError, TypeError):
                continue
        errors = []
        for source, ranker in (
            ('google-trends-google-shopping', daily.rank_topics_by_google_shopping),
            ('google-trends-trending-now-rss', daily.rank_topics_by_trends),
            ('google-search-console', rank_topics_by_search_console),
        ):
            try:
                for topic, signal in ranker(topics, market):
                    if float(signal.get('score') or 0) <= 0:
                        continue
                    at = now.isoformat()
                    if isinstance(signal.get('observed_at'), (int, float)):
                        at = datetime.fromtimestamp(signal['observed_at'], timezone.utc).isoformat()
                    observations.append({'topic': topic[0], 'observed_at': at,
                                         'signal': {**signal, 'source': signal.get('source') or source}})
            except Exception as exc:
                errors.append({'source': source, 'error': type(exc).__name__})
        unique = {(r['topic'], r['signal']['source'], r['observed_at']): r for r in observations}
        plan[market] = {'checked_at': now.isoformat(), 'observations': list(unique.values()),
                        'source_errors': errors, 'publication_performed': False}
        print(f'[guide-research] {market.upper()}: {len(unique)} observed signals; {len(errors)} unavailable source(s); no publishing')
    daily.save_json(PLAN_PATH, plan)
    return plan


if __name__ == '__main__':
    collect()
