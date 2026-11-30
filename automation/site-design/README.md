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
