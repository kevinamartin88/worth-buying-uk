from src.public_urls import canonical_public_url
from src.internal_links import related_graph, update_discovery_links
from src.site_pages import article_topic, article_categories, TOPIC_TO_CLUSTER


def test_mobile_links_consolidate_without_touching_retailer_tracking():
    assert canonical_public_url('http://worthbuyingusa.blogspot.com/2026/10/a.html?m=1&utm_source=test#pick') == (
        'https://www.worthbuyingusa.com/2026/10/a.html?utm_source=test#pick')
    assert canonical_public_url('https://worthbuyinguk.co.uk/p/cleaning.html?m=0') == (
        'https://www.worthbuyinguk.co.uk/p/cleaning.html')
    for url in ['https://www.ebay.com/itm/123?m=1&campid=45',
                'https://www.worthbuyingusa.com.evil.test/a?m=1',
                'https://www.worthbuyinguk.co.uk:8443/a?m=1']:
        assert canonical_public_url(url) == url


def test_related_links_connect_complementary_guides_and_preserve_existing_body():
    topics = ['battery-chargers', 'jump-starters', 'tyre-inflators', 'dash-cams']
    catalog = [dict(slug=t, title=t.replace('-', ' '), topic=t, cluster='Motoring',
                    categories=['Motoring'], checked='2026-10-01',
                    url='https://www.worthbuyingusa.com/' + t + '.html?m=1') for t in topics]
    graph = related_graph(catalog)
    assert {r['topic'] for r in graph['battery-chargers']} >= {'jump-starters', 'tyre-inflators'}
    for slug, related in graph.items():
        assert all(slug in {r['slug'] for r in graph[other['slug']]} for other in related)
    body = '<p>Original review</p><a href="https://www.ebay.com/itm/1?m=1&campid=3">Offer</a>'
    updated = update_discovery_links(body, catalog[0], graph['battery-chargers'], {})
    assert body in updated
    assert '?m=1' not in updated[len(body):]
    assert update_discovery_links(updated, catalog[0], graph['battery-chargers'], {}) == updated


def test_legacy_toaster_can_link_to_related_kitchen_guides_and_both_hubs():
    article = {'slug': 'best-toasters-worth-buying-uk-2026', 'title': 'Best Toasters Worth Buying'}
    topic = article_topic(article, article['slug'])
    assert topic == 'toasters'
    row = dict(slug=article['slug'], title=article['title'], topic=topic,
               cluster=TOPIC_TO_CLUSTER[topic], categories=article_categories(article),
               url='https://www.worthbuyinguk.co.uk/2026/09/toasters.html')
    blender = dict(slug='blenders', title='Best Blenders', topic='blenders',
                   cluster='Kitchen & Small Appliances', categories=['Home & Kitchen'],
                   url='https://www.worthbuyinguk.co.uk/2026/10/blenders.html')
    graph = related_graph([row, blender])
    assert [x['slug'] for x in graph[row['slug']]] == ['blenders']
    assert [x['slug'] for x in graph['blenders']] == [row['slug']]
    pages = {'cluster-kitchen-and-small-appliances': {'url': 'https://www.worthbuyinguk.co.uk/p/kitchen-small-appliances-buying-guides.html'},
             'category-home-and-kitchen': {'url': 'https://www.worthbuyinguk.co.uk/p/home-kitchen-buying-guides.html'}}
    original = '<p>Existing review copy.</p><a href="https://www.ebay.co.uk/itm/1?campid=3">Offer</a>'
    updated = update_discovery_links(original, row, graph[row['slug']], pages)
    assert updated.startswith(original)
    assert all(p['url'] in updated for p in pages.values())
    assert blender['url'] in updated
    assert update_discovery_links(updated, row, graph[row['slug']], pages) == updated


def test_topic_inference_keeps_explicit_topics_and_avoids_substring_matches():
    assert article_topic({'_generator': {'topic': 'tower-fans'}, 'title': 'Best fans'}) == 'tower-fans'
    assert article_topic({'title': 'A fantastic shopping checklist'}) == ''
    assert article_topic({'title': 'Best refurbished Apple Watch models'}) == 'smartwatches'
    assert article_topic({'title': 'Best Wi-Fi routers'}) == 'wifi-routers'
    assert article_topic({'title': 'How to compare prices before shopping'}) == ''


def test_comparison_words_do_not_link_unrelated_amazon_guides():
    def row(slug, title, topic, cluster, categories):
        return dict(slug=slug, title=title, topic=topic, cluster=cluster,
                    categories=categories, checked='2026-11-30',
                    url='https://www.worthbuyingusa.com/2026/10/' + slug + '.html')
    catalog = [
        row('drills', 'Cordless Drills USA: DeWalt DCD777C2 vs Bosch Flexiclick',
            'cordless-drills', 'DIY & Garden', ['Home & Kitchen']),
        row('mixers', 'Stand Mixers USA: KitchenAid 4.5-Qt vs 5.5-Qt Compared',
            'stand-mixers', 'Kitchen & Small Appliances', ['Home & Kitchen']),
        row('washers', 'Electric Pressure Washers USA: Greenworks vs Sun Joe',
            'pressure-washers', 'DIY & Garden', ['Cleaning']),
        row('vacuums', 'Cordless Vacuums USA: Dyson vs Shark Compared',
            'cordless-vacuums', 'Cleaning & Home Climate', ['Cleaning']),
    ]
    graph = related_graph(catalog)
    assert 'mixers' not in {r['slug'] for r in graph['drills']}
    assert 'vacuums' not in {r['slug'] for r in graph['drills']}
    assert 'washers' in {r['slug'] for r in graph['drills']}
    assert 'drills' in {r['slug'] for r in graph['washers']}


def test_keyword_only_similarity_does_not_override_missing_topic_context():
    catalog = [dict(slug='a', title='Cordless model comparison', topic='',
                    cluster='', categories=['Home & Kitchen'], url='https://example.com/a'),
               dict(slug='b', title='Cordless model comparison', topic='',
                    cluster='', categories=['Home & Kitchen'], url='https://example.com/b')]
    assert related_graph(catalog) == {'a': [], 'b': []}


def test_obsolete_automatic_related_module_is_replaced_without_changing_review():
    original = '<p>Original review and recommendation.</p><a href="https://www.amazon.com/s?k=drill&tag=test-20">Amazon</a>'
    legacy = '<h2>Related Worth Buying guides</h2>\n<p>If you are still comparing options, these related guides may help:</p>\n<ul><li><a href="https://example.com/mixer">Mixer</a></li></ul>'
    custom = '<h2>Related Worth Buying guides</h2><p>Our editor selected these resources.</p>'
    row = dict(title='Drills', categories=['Home & Kitchen'])
    pages = {'category-home-and-kitchen': {'url': 'https://www.worthbuyingusa.com/p/home-kitchen-buying-guides.html'}}
    repaired = update_discovery_links(original + legacy + custom, row, [], pages)
    assert original in repaired
    assert custom in repaired
    assert 'https://example.com/mixer' not in repaired
    assert update_discovery_links(repaired, row, [], pages) == repaired


def test_new_daily_related_links_use_topics_instead_of_broad_home_category(monkeypatch, tmp_path):
    import generate_daily_articles as daily
    entries = {
        'best-stand-mixers-worth-buying-us': {'status': 'published', 'title': 'Stand Mixers USA: KitchenAid vs Bosch', 'primary_category': 'Home & Kitchen', 'url': 'https://example.com/mixer'},
        'best-pressure-washers-worth-buying-us': {'status': 'published', 'title': 'Electric Pressure Washers USA', 'primary_category': 'Home & Kitchen', 'url': 'https://example.com/washer'},
        'best-refurbished-cordless-drills-usa': {'status': 'published', 'title': 'Refurbished Cordless Drills USA', 'primary_category': 'Home & Kitchen', 'url': 'https://example.com/refurbished-drill'},
    }
    monkeypatch.setattr(daily, 'load_json', lambda path: entries)
    monkeypatch.setattr(daily, 'published_article_dir', lambda market: tmp_path)
    results = daily.related_guides('us', 'best-cordless-drills-worth-buying-us', 'Cordless Drills', 'cordless drill', 'Home & Kitchen')
    assert [r['url'] for r in results] == ['https://example.com/refurbished-drill', 'https://example.com/washer']

