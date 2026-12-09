# Worth Buying design defaults

Both UK and USA use the same design rules for new articles and pages.

## Automatic presentation

The live Blogger `HTML2` homepage gadget renders the approved homepage. It reads the public publication feed, displays real product photographs beside the guide text, and uses a simple icon when no suitable product photo exists. It excludes article hero banners from card thumbnails. No per-post homepage edit is required.

The live `HTML1` gadget retains its original affiliate disclosure and appends scoped table styles and the shared inner-page header, footer and category-card enhancement. These apply to future published posts and hub updates without modifying the article publisher. The CSS/JS snapshots here document that installation; changing these snapshots alone does not deploy Blogger gadget changes. Back up and preserve the original gadget content before applying a revised installation.

All existing content links remain ordinary links. If category-photo enrichment fails, the readable cards retain guide icons and links. Homepage feed enrichment falls back to its curated links. Canonicals, article URLs, regional affiliate parameters and retailer-click measurement are not changed by the presentation layer.

## Images

`src/ai_visuals.py` keeps current cached artwork unless the normal freshness check requires a replacement. New or refreshed artwork first uses a validated retailer product photo in the clean white layout, with the short title beside the photo. The legacy air-fryer path retains its basket/oven filter. When no usable photograph is available, a simple guide-icon graphic uses the same layout. New images do not require Cloudflare image-generation credentials or synthesize a product/lifestyle photograph. Optional image failures retain the existing non-blocking fallback behavior.

## Comparison tables

`src/owner_reviews.py` emits comparison tables with readable column minimums, normal word wrapping, no forced hyphenation, unbroken listing-button labels and a keyboard-focusable horizontal-scroll wrapper. The shared live CSS also covers other existing and future article tables. Wide tables scroll within their container rather than splitting words or widening the page.

## Publishing protections

The existing UK/USA publishing workflows, concurrency queue, generation schedules, publication state and promotion tokens remain authoritative. Do not create an extra daily publishing run to test styling. Validate optional image fallback and table behavior with the existing content tests, then inspect normal publishing results. No new service dependency or required approval is introduced into daily publishing.

## Reach and natural titles (30 November 2026)

Both homepages now retain five permanent links to the detailed, sourced Amazon comparisons, alongside their automatic recent-post feed. Homepage WebSite and Organization structured data identifies the regional brand. Every recent-post card uses a real retailer product photo or a clean topic illustration when no suitable product photograph is available; text-heavy hero banners remain excluded. Older advice titles receive readable card labels without changing article URLs.

Daily titles use curated regional product-category names rather than treating raw search queries as grammatical phrases. Advice titles use 13 complete editorial headlines and four angle variants, preserving all existing slugs and rotation dates. Reviewed offer, event and market-watch templates already use complete title phrases. Do not title-case customer search queries or retailer model names blindly. A copy correction must preserve the subject, product count, supported claims, brand spelling, regional wording and publication identity. No network grammar-checking dependency or new publishing gate is required.

`homepage-uk.html` and `homepage-us.html` are deployment snapshots. They were installed through Blogger HTML2; editing a snapshot does not deploy it automatically.

## Comparison-card product photographs (9 December 2026)

The five permanent comparison cards on each homepage use verified photographs of a named model actually compared in the linked guide. `comparison-product-photos.json` records the guide, exact model and photo URL. Each `.wb-curated-art` anchor carries `data-product-image` and `data-product-model`, with an ordinary initial `<img>` and descriptive alt text. Keep the 100px contained photograph beside the existing copy; do not replace it with `guideArtwork()` or an article title banner.

For every new comparison card, supply a verified exact-model photo and update that manifest. If a future card has no explicit mapping, the homepage can optionally read a non-hero `img.wb-product-image` from its same-origin guide. This enrichment is isolated from the recent-post feed and publishing. Unavailable images must not become invented product photos or category illustrations. Recent and rotating featured cards continue to take actual product images from the public article feed; no per-publication homepage edit or publisher dependency is introduced.

The live change was a narrow patch to the current HTML2 gadgets, preserving the newer automatic featured rotation. These source snapshots predate that rotation; never overwrite a current live gadget wholesale from a snapshot. Back up the current editor content and patch only the relevant cards, scoped image CSS and comparison-photo helper. Publishing workflows, publication state, affiliate links and measurement are outside this presentation change.
