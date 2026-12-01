from datetime import datetime
from pathlib import Path
import json

import pytest
import yaml

import generate_daily_articles as daily
import research_guide_opportunities as research
from src.editorial_policy import (
    LONDON, publication_day, distinct_products, commissionable_product_links,
    ready_for_edition, comparison_decisions, observed_research_topics,
)
from src.publication_quality import repair_affiliate_links

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('day,allowed', [(1,False),(2,True),(3,False),(4,False),(5,True),(6,False),(7,True)])
def test_london_publication_days(day,allowed):
    assert publication_day(datetime(2026,12,day,6,tzinfo=LONDON)) is allowed


def test_bst_previous_utc_evening_maps_to_the_next_london_day():
    assert publication_day(datetime.fromisoformat('2027-06-06T23:07:00+00:00'))
    assert not publication_day(datetime.fromisoformat('2026-12-06T23:07:00+00:00'))
    assert not publication_day(datetime.fromisoformat('2027-06-07T23:07:00+00:00'))


def test_same_model_condition_offer_is_not_an_extra_product():
    offers=[{'title':'EMtronics EMAF45L 4.5L Air Fryer Black'},
            {'title':'EMtronics EMAF45L Timer Air Fryer USED'},
            {'title':'EMtronics EMAF100L Dual Air Fryer'}]
    assert distinct_products(offers)==[offers[0],offers[2]]
    airpods=[{'title':'Apple AirPods4 ANC MXP93LL/A'}, {'title':'Apple AirPods4 MXP63LL/A'}]
    assert distinct_products(airpods)==airpods


@pytest.mark.parametrize('market,host', [('uk','ebay.co.uk'),('us','ebay.com')])
def test_tracked_real_product_required_not_search_or_wrong_market(market,host):
    article={'slug':'test','content_html':f'<a href="https://www.{host}/itm/123456789">Item</a>',
             '_generator':{'live_ebay_picks':True,'pick_count':2}}
    assert not ready_for_edition(article,market)
    article['content_html']=repair_affiliate_links(article['content_html'],market,'test')
    assert ready_for_edition(article,market)
    assert commissionable_product_links(article,'us' if market=='uk' else 'uk')==0
    article['content_html']=article['content_html'].replace('/itm/123456789','/sch/i.html')
    assert not ready_for_edition(article,market)
    article['content_html']='<a href="https://www.amazon.com/s?k=drill&tag=worthbuyingus-20">Search</a>'
    assert commissionable_product_links(article,'us')==0
    article['content_html']='<a href="https://www.amazon.com/dp/B012345678?tag=worthbuyingus-20">Model</a>'
    assert commissionable_product_links(article,'us')==1
    article['_generator']['live_ebay_picks']=False
    assert not ready_for_edition(article,'us')


def test_comparisons_explain_actual_differences_without_inventing_performance():
    items=[{'title':'Model A','localizedAspects':[{'name':'Capacity','value':'4.5 L'}]},
           {'title':'Model B','localizedAspects':[{'name':'Capacity','value':'10 L'}]}]
    rendered=comparison_decisions(items,'uk')
    assert '4.5 L' in rendered and '10 L' in rendered and 'usable rather than external' in rendered
    assert 'not independently measured' in rendered
    assert 'word-break:normal' in rendered
    assert comparison_decisions([{'title':'No specifications'},{'title':'Also unknown'}],'uk')==''


def test_weekly_research_ignores_stale_future_and_unobserved_demand():
    now=datetime(2026,12,2,6,tzinfo=LONDON)
    topic=daily.TOPICS[0]
    row={'topic':topic[0],'observed_at':'2026-12-01T14:20:00+00:00','signal':{'score':65,'source':'google-trends-google-shopping'}}
    plan={'uk':{'observations':[row,{**row,'observed_at':'2026-11-01T14:20:00+00:00'},
                                      {**row,'observed_at':'2026-12-03T14:20:00+00:00'}]}}
    result=observed_research_topics(plan,'uk',[topic],now)
    assert len(result)==1 and result[0][1]['weekly_research']
    assert observed_research_topics(plan,'us',[topic],now)==[]


def test_daily_research_does_not_create_articles_and_retains_real_history(monkeypatch,tmp_path):
    monkeypatch.setattr(research,'PLAN_PATH',tmp_path/'research.json')
    topic=daily.TOPICS[0]
    monkeypatch.setattr(daily,'rank_topics_by_google_shopping',lambda *a:[(topic,{'score':60,'query':'air fryer'})])
    monkeypatch.setattr(daily,'rank_topics_by_trends',lambda *a:[])
    monkeypatch.setattr(research,'rank_topics_by_search_console',lambda *a:[])
    plan=research.collect(datetime(2026,12,1,14,20,tzinfo=LONDON))
    assert plan['uk']['publication_performed'] is False
    assert len(plan['us']['observations'])==1
    assert sorted(p.name for p in tmp_path.iterdir())==['research.json']


class Wednesday(datetime):
    @classmethod
    def now(cls,tz=None):
        return cls(2026,12,2,6,tzinfo=tz)


def setup_creator(monkeypatch,tmp_path):
    monkeypatch.setattr(daily,'datetime',Wednesday)
    monkeypatch.setattr(daily,'ROOT',tmp_path)
    monkeypatch.setattr(daily,'STATE_PATH',tmp_path/'state.json')
    monkeypatch.setattr(daily,'refresh_tracked_prices',lambda *a:None)
    monkeypatch.setattr(daily.EbayClient,'for_market',lambda *a:None)
    topic=daily.TOPICS[0]
    monkeypatch.setattr(daily,'pick_topic',lambda *a,**k:(topic,None,None,None))
    monkeypatch.setattr(daily,'evergreen_article_slug',lambda key,market:f'best-{key}-{market}')
    return topic


def test_pending_inventory_is_not_written_as_a_productless_article(monkeypatch,tmp_path):
    setup_creator(monkeypatch,tmp_path)
    monkeypatch.setattr(daily,'build_article',lambda *a,**k:{'_generator':{'live_ebay_picks':False}})
    daily.main()
    state=json.loads((tmp_path/'state.json').read_text())
    assert state['uk']['pending_edition']['date']=='2026-12-02'
    assert not list((tmp_path/'articles').glob('*.json'))
    assert not list((tmp_path/'articles-us').glob('*.json'))


def test_existing_url_refreshed_once_without_dated_duplicate(monkeypatch,tmp_path):
    topic=setup_creator(monkeypatch,tmp_path)
    for market,folder in [('uk','articles'),('us','articles-us')]:
        p=tmp_path/folder/f'best-{topic[0]}-{market}.json'
        p.parent.mkdir()
        p.write_text('{}')
    calls=[]
    def build(topic,market,year,**kw):
        calls.append(kw)
        body=repair_affiliate_links(f'<a href="https://www.{"ebay.co.uk" if market=="uk" else "ebay.com"}/itm/123456789">Product</a>',market,kw['slug_override'])
        return {'slug':kw['slug_override'],'title':'Researched comparison','content_html':body,
                '_generator':{'live_ebay_picks':True,'pick_count':2},
                '_seo':{'description':'Comparison','authority_cluster':'kitchen'},
                '_monetisation':{'primary_goal':'qualified-affiliate-click'}}
    monkeypatch.setattr(daily,'build_article',build)
    daily.main()
    daily.main()
    assert len(calls)==2 and all(c['is_refresh'] for c in calls)
    state=json.loads((tmp_path/'state.json').read_text())
    assert state['uk']['content_action']=='refreshed'
    assert len(list((tmp_path/'articles').glob('*.json')))==1
    assert not list(tmp_path.rglob('*-daily-*.json'))


def test_non_publication_day_does_not_touch_state(monkeypatch,tmp_path):
    class Tuesday(datetime):
        @classmethod
        def now(cls,tz=None):return cls(2026,12,1,6,tzinfo=tz)
    monkeypatch.setattr(daily,'datetime',Tuesday)
    monkeypatch.setattr(daily,'STATE_PATH',tmp_path/'state.json')
    daily.main()
    assert not (tmp_path/'state.json').exists()


def test_only_commercial_creator_schedules_new_editions_and_indexing_stays_daily():
    def triggers(name):
        d=yaml.safe_load((ROOT/'.github/workflows'/name).read_text())
        return d.get('on',d.get(True,{}))
    for name in ('rakuten-article-creator.yml','weekly-savvy-buyer.yml','weekly-authority-support.yml',
                 'monthly-market-watch.yml','cloud-editorial.yml','prime-big-deal-days.yml'):
        assert not triggers(name).get('schedule'),name
    assert [x['cron'] for x in triggers('daily-article-creator.yml')['schedule']]==['7 23 * * 0,2,5','7 0-6 * * 1,3,6']
    assert triggers('google-discovery-follow-up.yml')['schedule']==[{'cron':'17 9 * * *'}]
    assert triggers('guide-research.yml')['schedule']==[{'cron':'20 14 * * *'}]
    assert set(triggers('usa-conversion-pilot.yml'))=={'workflow_dispatch'}
    research_text=(ROOT/'.github/workflows/guide-research.yml').read_text()
    assert 'gh workflow run' not in research_text and 'BLOGGER_' not in research_text
