#!/usr/bin/env python3
"""
Short-Term Memory Builder — Chrome real-time activity → LLM-ready context.

Produces:
  • memory.json          — rolling LLM-ready short-term memory snapshot
  • activity_log.jsonl   — append-only event journal (one JSON object per line)
  • terminal output      — human-readable live feed

Usage: python test2.py
"""

import sys, os, subprocess, time, json, hashlib, socket
from urllib.request import urlopen
from urllib.parse import urlparse, parse_qs, unquote_plus
from datetime import datetime, timezone
from typing import List, Dict, Optional, Callable
from html import unescape
from collections import OrderedDict

# ═══════════════════════════════════════════════════════════════════════════
#  CONFIG
# ═══════════════════════════════════════════════════════════════════════════
DEBUG_PORT     = 9222
POLL_INTERVAL  = 2
MEMORY_FILE    = "memory.json"       # rolling LLM context window
EVENT_LOG      = "activity_log.jsonl" # append-only journal
MAX_MEMORY_EVENTS = 60               # keep last N events in memory.json
SCROLL_STEPS   = 3
SCROLL_PAUSE   = 400                 # ms

# ═══════════════════════════════════════════════════════════════════════════
#  HELPERS
# ═══════════════════════════════════════════════════════════════════════════
def _h(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8", "ignore")).hexdigest()[:16]

def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def _iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def _dom(url: str) -> str:
    try: return urlparse(url).netloc or ""
    except: return ""

def _clean(t: str, n: int = 400) -> str:
    return " ".join((t or "").split())[:n]

# ═══════════════════════════════════════════════════════════════════════════
#  BROWSER BOOTSTRAP  (unchanged logic, compact)
# ═══════════════════════════════════════════════════════════════════════════
def _port_open(p=DEBUG_PORT):
    try:
        s = socket.socket(); s.settimeout(1)
        ok = s.connect_ex(("localhost", p)) == 0; s.close(); return ok
    except: return False

def _find_browser():
    from shutil import which
    cc = []
    if sys.platform.startswith("win"):
        for r in (os.environ.get("LOCALAPPDATA",""), os.environ.get("PROGRAMFILES",""),
                  os.environ.get("PROGRAMFILES(X86)","")):
            cc += [os.path.join(r,"Google","Chrome","Application","chrome.exe"),
                   os.path.join(r,"Microsoft","Edge","Application","msedge.exe")]
    elif sys.platform == "darwin":
        cc += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
               "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    else:
        cc += ["google-chrome","google-chrome-stable","chromium-browser","chromium","microsoft-edge"]
    for c in cc:
        if os.path.isabs(c) and os.path.exists(c): return c
        w = which(c)
        if w: return w
    return None

def _start_browser(port=DEBUG_PORT):
    exe = _find_browser()
    if not exe: return False
    d = os.path.abspath("./chrome-debug-profile"); os.makedirs(d, exist_ok=True)
    args = [exe, f"--remote-debugging-port={port}", f"--user-data-dir={d}"]
    kw = {}
    if sys.platform.startswith("win"):
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["stdout"] = kw["stderr"] = subprocess.DEVNULL
    try: subprocess.Popen(args, **kw); return True
    except: return False

def _wait_port(port=DEBUG_PORT, t=15):
    end = time.time()+t
    while time.time() < end:
        if _port_open(port): return True
        time.sleep(0.4)
    return False

def ensure_browser(port=DEBUG_PORT):
    if _port_open(port): return True
    print(f"🔧 Lancement navigateur (port {port})…", flush=True)
    return _start_browser(port) and _wait_port(port)

def cdp_targets(port=DEBUG_PORT):
    try:
        with urlopen(f"http://localhost:{port}/json/list", timeout=3) as r:
            return [t for t in json.loads(r.read()) if t.get("type")=="page"]
    except: return []

# ═══════════════════════════════════════════════════════════════════════════
#  PAGE INTELLIGENCE  — JS that runs inside each tab
# ═══════════════════════════════════════════════════════════════════════════
JS_EXTRACT = r"""() => {
    const R = {};

    /* ── visible text (truncated) ── */
    R.text = (document.body ? document.body.innerText : '').substring(0, 1500);

    /* ── meta ── */
    const m = {};
    document.querySelectorAll('meta[name],meta[property]').forEach(e => {
        const k = e.getAttribute('name') || e.getAttribute('property');
        if (k) m[k] = (e.content||'').substring(0,300);
    });
    R.meta = m;
    R.lang = document.documentElement.lang || '';
    R.canonical = (document.querySelector('link[rel="canonical"]')||{}).href || '';

    /* ── search query detection ── */
    const qInput = document.querySelector(
        'input[name="q"],input[name="query"],input[name="search_query"],' +
        'input[type="search"],textarea[name="q"]'
    );
    R.searchQuery = qInput ? qInput.value : '';

    /* ── breadcrumb (category path) ── */
    const bc = [];
    const bcContainer = document.querySelector(
        'nav[aria-label*="readcrumb"],ol.breadcrumb,.breadcrumb,[class*="breadcrumb"]:not(nav):not(header)'
    );
    if (bcContainer) {
        bcContainer.querySelectorAll('a,span[itemprop="name"],li').forEach(el => {
            const t = el.innerText.trim().replace(/[>\/>]/g,'').trim();
            if (t && t.length > 1 && t.length < 80 && !bc.includes(t)) bc.push(t);
        });
    }
    R.breadcrumb = bc.slice(0, 8);

    /* ── headings structure ── */
    const heads = [];
    document.querySelectorAll('h1,h2,h3').forEach(h => {
        const t = h.innerText.trim();
        if (t && t.length < 120) heads.push({level: parseInt(h.tagName[1]), text: t});
    });
    R.headings = heads.slice(0, 12);

    /* ── prices (deep extraction) ── */
    const prices = new Set();
    document.querySelectorAll(
        '[class*="price"],[class*="Price"],[data-price],' +
        '[class*="prix"],[class*="Prix"],[class*="cost"],[class*="amount"],' +
        '[itemprop="price"],[class*="current-price"],[class*="our_price"]'
    ).forEach(e => {
        const t = e.innerText.trim().replace(/\s+/g,' ');
        if (t && t.length < 60 && /\d/.test(t)) prices.add(t);
    });
    document.querySelectorAll('script[type="application/ld+json"]').forEach(s => {
        try {
            const w = o => {
                if (!o || typeof o !== 'object') return;
                if (o.price) prices.add((o.priceCurrency||'') + ' ' + o.price);
                if (o.lowPrice) prices.add((o.priceCurrency||'') + ' ' + o.lowPrice + '–' + (o.highPrice||''));
                Object.values(o).forEach(w);
            }; w(JSON.parse(s.textContent));
        } catch {}
    });
    R.prices = [...prices].slice(0, 12);

    /* ── product names ── */
    const prods = new Set();
    document.querySelectorAll(
        '[class*="product-name"],[class*="productName"],[class*="product-title"],' +
        '[class*="productTitle"],[class*="product_name"],[class*="item-name"],' +
        '[data-testid*="product"],[itemprop="name"],h1'
    ).forEach(e => {
        const t = e.innerText.trim();
        if (t && t.length > 2 && t.length < 150) prods.add(t);
    });
    R.products = [...prods].slice(0, 10);

    /* ── brand ── */
    let brand = '';
    const brandIt = document.querySelector('[itemprop="brand"]');
    if (brandIt) {
        brand = (brandIt.querySelector('[itemprop="name"]') || brandIt).innerText ||
                brandIt.content || '';
    }
    if (!brand) {
        const bl = document.querySelector('[class*="manufacturer"] a,[data-manufacturer] a,a[class*="brand-name"]');
        if (bl) brand = bl.innerText;
    }
    if (!brand) brand = m['og:brand'] || m['product:brand'] || '';
    R.brand = brand.trim().replace(/\s+/g,' ').substring(0,60);

    /* ── reference / SKU ── */
    let ref = '';
    const refIt = document.querySelector('[itemprop="sku"],[itemprop="mpn"]');
    if (refIt) ref = refIt.content || refIt.innerText || '';
    if (!ref) {
        const refEl = document.querySelector('[data-sku],[class*="product-reference"] span,[class*="product_reference"] span');
        if (refEl) ref = refEl.innerText || refEl.content || '';
    }
    /* strip common label prefixes */
    ref = ref.trim().replace(/^(R[ée]f[ée]rence|SKU|Ref|R[ée]f)\s*[:.]?\s*/i, '');
    R.reference = ref.substring(0,60);

    /* ── availability / stock ── */
    let avail = '';
    const availIt = document.querySelector('[itemprop="availability"]');
    if (availIt) avail = (availIt.content || availIt.href || availIt.innerText || '')
        .replace('http://schema.org/','').replace('https://schema.org/','');
    if (!avail) {
        const stockEl = document.querySelector(
            '#product-availability,[class*="product-availability"],' +
            '[class*="stock-status"],[class*="stockStatus"]'
        );
        if (stockEl) avail = stockEl.innerText.trim();
    }
    /* Clean up: single line, max 40 chars */
    avail = avail.replace(/\s+/g,' ').trim();
    if (!avail) {
        const body = R.text.toLowerCase();
        if (body.includes('en stock') || body.includes('in stock')) avail = 'En stock';
        else if (body.includes('rupture') || body.includes('out of stock')) avail = 'Rupture de stock';
        else if (body.includes('non disponible') || body.includes('unavailable')) avail = 'Non disponible';
    }
    R.availability = avail.substring(0,50);

    /* ── product specs / features table ── */
    const specs = {};
    document.querySelectorAll(
        'table.product-features td, table[class*="spec"] td,' +
        'table[class*="feature"] td, table[class*="technic"] td,' +
        '.product-features li, dl.data-sheet dt, dl.data-sheet dd,' +
        '[class*="specification"] li, table.table-data-sheet td'
    ).forEach((td, i, arr) => {
        if (i % 2 === 0 && arr[i+1]) {
            const k = td.innerText.trim(), v = arr[i+1].innerText.trim();
            if (k && v && k.length < 60 && v.length < 120) specs[k] = v;
        }
    });
    /* also try dt/dd pairs */
    document.querySelectorAll('dl').forEach(dl => {
        const dts = dl.querySelectorAll('dt'), dds = dl.querySelectorAll('dd');
        dts.forEach((dt, i) => {
            if (dds[i]) {
                const k = dt.innerText.trim(), v = dds[i].innerText.trim();
                if (k && v && k.length < 60 && v.length < 120) specs[k] = v;
            }
        });
    });
    R.specs = specs;

    /* ── product description (not full page text, specific description block) ── */
    const descEl = document.querySelector(
        '#product-description,[itemprop="description"],' +
        '[class*="product-description"],[class*="productDescription"],' +
        '[class*="product_desc"],[id*="description"],[class*="rte-content"]'
    );
    R.productDescription = descEl ? descEl.innerText.trim().substring(0,500) : '';

    /* ── rating / reviews ── */
    const ratingEl = document.querySelector(
        '[itemprop="ratingValue"],[class*="rating"],[class*="Rating"],' +
        '[class*="stars"],[class*="Stars"],[data-rating]'
    );
    R.rating = ratingEl ? (ratingEl.content || ratingEl.getAttribute('data-rating') ||
                ratingEl.innerText || '').trim().substring(0,30) : '';
    const reviewCount = document.querySelector(
        '[itemprop="reviewCount"],[class*="review-count"],[class*="reviews-count"]'
    );
    R.reviewCount = reviewCount ? reviewCount.innerText.trim().substring(0,20) : '';

    /* ── product images ── */
    const pImgs = [];
    document.querySelectorAll(
        '[class*="product-image"] img,[class*="gallery"] img,[class*="product-cover"] img,' +
        '[id*="product"] img,[class*="swiper"] img'
    ).forEach(img => {
        const src = img.src || img.dataset.src || img.dataset.lazySrc || '';
        if (src && !src.includes('pixel') && !src.includes('spacer')) pImgs.push(src.substring(0,200));
    });
    R.productImages = [...new Set(pImgs)].slice(0, 5);

    /* ── structured data (JSON-LD types + full product data) ── */
    const ldTypes = new Set();
    let ldProduct = null;
    document.querySelectorAll('script[type="application/ld+json"]').forEach(s => {
        try {
            const w = o => {
                if (!o || typeof o !== 'object') return;
                if (o['@type']) {
                    ldTypes.add(o['@type']);
                    if (o['@type'] === 'Product' && !ldProduct) {
                        ldProduct = {
                            name: (o.name||'').substring(0,120),
                            brand: (typeof o.brand === 'object' ? o.brand.name : o.brand || '').substring(0,60),
                            sku: (o.sku||'').substring(0,40),
                            description: (o.description||'').substring(0,300),
                            image: typeof o.image === 'string' ? o.image.substring(0,200) : '',
                        };
                        if (o.offers) {
                            const off = Array.isArray(o.offers) ? o.offers[0] : o.offers;
                            if (off) {
                                ldProduct.price = (off.price||'') + ' ' + (off.priceCurrency||'');
                                ldProduct.availability = (off.availability||'').replace('http://schema.org/','');
                            }
                        }
                        if (o.aggregateRating) {
                            ldProduct.rating = o.aggregateRating.ratingValue;
                            ldProduct.ratingCount = o.aggregateRating.reviewCount || o.aggregateRating.ratingCount;
                        }
                    }
                }
                Object.values(o).forEach(w);
            }; w(JSON.parse(s.textContent));
        } catch {}
    });
    R.schemaTypes = [...ldTypes].slice(0, 8);
    if (ldProduct) R.ldProduct = ldProduct;

    /* ── forms classification ── */
    const forms = [];
    document.querySelectorAll('form').forEach(f => {
        const ins = [...f.querySelectorAll('input,select,textarea')].map(i => i.type||i.tagName.toLowerCase());
        forms.push({action:(f.action||'').substring(0,200), id:f.id||'', inputs:ins.slice(0,15)});
    });
    R.forms = forms.slice(0, 5);

    /* ── media / interaction signals ── */
    const video = document.querySelector('video');
    R.hasVideo       = !!video;
    R.videoPlaying   = video ? !video.paused : false;
    R.imageCount     = document.images.length;
    R.linkCount      = document.links.length;
    R.scrollY        = Math.round(window.scrollY);
    R.pageHeight     = document.documentElement.scrollHeight;
    R.viewportHeight = window.innerHeight;

    /* ── selected text (user is highlighting something) ── */
    R.selectedText = (window.getSelection()||'').toString().substring(0, 300);

    /* ── active element (what input is focused) ── */
    const ae = document.activeElement;
    if (ae && ae.tagName !== 'BODY') {
        R.focusedElement = {tag: ae.tagName, type: ae.type||'', id: ae.id||'',
                           value: (ae.value||'').substring(0,200)};
    }

    /* ── page-type detection signals (no hardcoded domains) ── */
    const sig = {};

    /* shopping signals */
    sig.hasAddToCart = !!document.querySelector(
        '[class*="add-to-cart"],[class*="addToCart"],[class*="add_to_cart"],' +
        '[class*="ajouter-panier"],[class*="ajouterPanier"],' +
        'button[name="add"],form[action*="cart"],form[action*="panier"],' +
        '[data-button-action="add-to-cart"],[id*="add-to-cart"],[id*="addToCart"]'
    );
    sig.hasCartIcon = !!document.querySelector(
        '[class*="cart-icon"],[class*="shopping-cart"],[class*="panier"],' +
        'a[href*="/cart"],a[href*="/panier"],a[href*="/basket"]'
    );
    sig.hasProductGallery = !!document.querySelector(
        '[class*="product-image"],[class*="product-cover"],[class*="product-gallery"],' +
        '[class*="productImage"],[class*="product-photos"]'
    );
    sig.hasQuantitySelector = !!document.querySelector(
        'input[name="qty"],input[name="quantity"],[class*="quantity"]' +
        '[type="number"],[class*="qty-input"]'
    );

    /* chat / conversational UI signals */
    sig.hasChatInterface = !!document.querySelector(
        '[class*="conversation"],[class*="chat-message"],[class*="message-bubble"],' +
        '[role="log"],[class*="prompt-textarea"],[class*="chat-input"],' +
        '[class*="composer"],[class*="chat-turn"],[id*="prompt"],' +
        'textarea[rows][placeholder]'
    );
    sig.hasAssistantResponse = !!document.querySelector(
        '[data-message-author-role="assistant"],[class*="assistant"],' +
        '[class*="bot-message"],[class*="ai-message"],[class*="response-turn"]'
    );

    /* search results signals */
    sig.hasSearchResults = !!document.querySelector(
        '[class*="search-result"],[class*="searchResult"],[id*="search-result"],' +
        '[class*="result-item"],[data-result],[class*="search-list"],' +
        '#rso,#search,[class*="serp"]'
    );
    sig.hasSearchInput = !!(qInput && qInput.value);

    /* video signals */
    sig.hasVideoPlayer = !!document.querySelector(
        'video[src],video source,[class*="video-player"],[class*="videoPlayer"],' +
        '[class*="html5-video"],[class*="player-container"],[id*="movie_player"]'
    );
    sig.hasVideoMeta = !!(m['og:type'] && m['og:type'].includes('video'));

    /* social / feed signals */
    sig.hasFeed = !!document.querySelector(
        '[role="feed"],[class*="feed"],[class*="timeline"],[class*="newsfeed"],' +
        '[class*="posts-list"],[class*="post-stream"]'
    );
    sig.hasPostCompose = !!document.querySelector(
        '[class*="compose"],[class*="new-post"],[class*="create-post"],' +
        '[class*="post-editor"],[role="textbox"][aria-label]'
    );
    sig.hasProfile = !!document.querySelector(
        '[class*="profile-header"],[class*="user-profile"],[class*="profileCard"],' +
        '[class*="author-bio"],[itemtype*="ProfilePage"]'
    );
    sig.hasSocialMeta = !!(m['og:type'] && (m['og:type'].includes('profile') || m['og:type'].includes('social')));

    /* article / news signals */
    sig.hasArticleTag = !!document.querySelector('article,[role="article"]');
    sig.hasArticleMeta = !!(m['og:type'] && m['og:type'] === 'article');
    sig.hasPublishDate = !!document.querySelector(
        'time[datetime],[class*="publish-date"],[class*="published"],' +
        '[itemprop="datePublished"],[class*="article-date"],[class*="post-date"]'
    );
    sig.hasAuthorByline = !!document.querySelector(
        '[class*="author"],[itemprop="author"],[rel="author"],' +
        '[class*="byline"],[class*="writer"]'
    );

    /* documentation / code signals */
    sig.codeBlockCount = document.querySelectorAll('pre code,code[class*="language-"]').length;
    sig.hasApiDocs = !!document.querySelector(
        '[class*="api-doc"],[class*="method-doc"],[class*="endpoint"],' +
        '[class*="code-sample"],[class*="swagger"],[class*="openapi"]'
    );
    sig.hasTOC = !!document.querySelector(
        '[class*="table-of-contents"],[class*="toc "],[id="toc"],' +
        'nav[class*="sidebar"]>[class*="nav"]'
    );

    /* email signals */
    sig.hasEmailInterface = !!document.querySelector(
        '[class*="inbox"],[class*="mail-list"],[class*="message-list"],' +
        '[role="listbox"][aria-label*="mail"],[role="listbox"][aria-label*="Mail"],' +
        '[class*="email-list"],[class*="compose-button"]'
    );

    /* learning / course signals */
    sig.hasCourseContent = !!document.querySelector(
        '[class*="lesson"],[class*="course"],[class*="curriculum"],' +
        '[class*="lecture"],[class*="module-list"],[class*="progress-bar"]'
    );

    R.signals = sig;

    return R;
}"""

JS_SCROLL = """async (steps, pause) => {
    const y = window.scrollY;
    for (let i = 0; i < steps; i++) { window.scrollBy(0, window.innerHeight); await new Promise(r=>setTimeout(r,pause)); }
    window.scrollTo(0, y);
}"""

# ═══════════════════════════════════════════════════════════════════════════
#  PAGE CLASSIFIER  — 100% signal-based, zero hardcoded domains
#
#  Classification relies entirely on:
#    • JSON-LD @type schemas
#    • OpenGraph meta tags (og:type)
#    • DOM structural signals (extracted in JS_EXTRACT → R.signals)
#    • URL path/query patterns (universal conventions, not domain names)
#    • Page content heuristics (prices, headings, code blocks…)
# ═══════════════════════════════════════════════════════════════════════════

def classify_page(url: str, domain: str, raw: Dict) -> str:
    """Classify page type from its content signals — no domain lists."""
    schemas  = set(raw.get("schemaTypes", []))
    sig      = raw.get("signals", {})
    meta     = raw.get("meta", {})
    og_type  = (meta.get("og:type") or "").lower()
    parsed   = urlparse(url)
    path     = parsed.path.lower()
    query    = parsed.query.lower()

    # ── 1. Search results ──
    #    search query in URL + search input filled, or search result DOM
    has_search_query = any(k in query for k in ("q=", "query=", "search_query=", "search="))
    if has_search_query and (sig.get("hasSearchResults") or sig.get("hasSearchInput")):
        return "search_results"
    if sig.get("hasSearchResults") and sig.get("hasSearchInput"):
        return "search_results"

    # ── 2. AI chat ──
    #    conversational UI with assistant responses
    if sig.get("hasChatInterface") and sig.get("hasAssistantResponse"):
        return "ai_chat"
    if sig.get("hasChatInterface") and "/chat" in path:
        return "ai_chat"

    # ── 3. Email ──
    if sig.get("hasEmailInterface"):
        return "email"

    # ── 4. Video ──
    if sig.get("hasVideoPlayer") and (sig.get("hasVideoMeta") or "VideoObject" in schemas):
        return "video"
    if og_type.startswith("video"):
        return "video"
    if sig.get("hasVideoPlayer") and ("/watch" in path or "/video" in path):
        return "video"

    # ── 5. Shopping / e-commerce ──
    #    product schema is the strongest signal
    if schemas & {"Product", "ProductGroup", "OfferCatalog"}:
        return "shopping"
    if og_type == "product" or og_type.startswith("product"):
        return "shopping"
    #    add-to-cart + prices = definitive
    if sig.get("hasAddToCart") and raw.get("prices"):
        return "shopping"
    #    product gallery + quantity selector = product page
    if sig.get("hasProductGallery") and sig.get("hasQuantitySelector"):
        return "shopping"
    #    cart icon + prices + product-like URL
    if sig.get("hasCartIcon") and raw.get("prices"):
        return "shopping"
    #    product specs table present = product page
    if raw.get("specs") and raw.get("prices"):
        return "shopping"
    #    breadcrumb + prices (category listing)
    if raw.get("breadcrumb") and raw.get("prices") and len(raw.get("prices",[])) >= 2:
        return "shopping"
    #    URL path + prices as fallback
    if raw.get("prices") and any(kw in path for kw in ("/product", "/item", "/shop", "/buy", "/p/")):
        return "shopping"

    # ── 6. Social media ──
    if sig.get("hasFeed") and (sig.get("hasPostCompose") or sig.get("hasProfile")):
        return "social_media"
    if sig.get("hasSocialMeta") or og_type == "profile":
        return "social_media"
    if sig.get("hasFeed") and sig.get("hasProfile"):
        return "social_media"

    # ── 7. News article ──
    if schemas & {"NewsArticle"}:
        return "news_article"
    if og_type == "article" and sig.get("hasPublishDate") and sig.get("hasAuthorByline"):
        return "news_article"

    # ── 8. Learning / course ──
    if sig.get("hasCourseContent"):
        return "learning"
    if schemas & {"Course", "LearningResource"}:
        return "learning"

    # ── 9. Documentation / code ──
    if sig.get("codeBlockCount", 0) >= 2 and sig.get("hasTOC"):
        return "documentation"
    if sig.get("hasApiDocs"):
        return "documentation"
    if sig.get("codeBlockCount", 0) >= 3:
        return "documentation"

    # ── 10. Article / blog ──
    if schemas & {"Article", "BlogPosting", "TechArticle"}:
        return "article"
    if og_type == "article":
        return "article"
    if sig.get("hasArticleTag") and sig.get("hasPublishDate"):
        return "article"
    #    long-form content with structure
    headings = raw.get("headings", [])
    text_len = len(raw.get("text", ""))
    if sig.get("hasArticleTag") and len(headings) >= 2 and text_len > 500:
        return "article"

    # ── 11. Reference (wiki-like) ──
    if sig.get("hasTOC") and len(headings) >= 4 and text_len > 800:
        return "reference"

    # ── 12. Fallback: shopping if there are prices + products ──
    if raw.get("prices") and raw.get("products"):
        return "shopping"

    # ── 13. Video fallback (video element playing) ──
    if raw.get("hasVideo") and raw.get("videoPlaying"):
        return "video"

    return "webpage"

# ═══════════════════════════════════════════════════════════════════════════
#  INTENT DETECTOR  — what is the user *doing*?
# ═══════════════════════════════════════════════════════════════════════════
def detect_user_intent(page_type: str, raw: Dict, url: str, title: str) -> Dict:
    """Return {action, subject, detail} describing user behavior."""
    intent: Dict = {}

    # search query extraction
    sq = raw.get("searchQuery", "")
    if not sq:
        qs = parse_qs(urlparse(url).query)
        sq = (qs.get("q") or qs.get("query") or qs.get("search_query") or [""])[0]
    sq = unquote_plus(sq).strip()

    if page_type == "search_results":
        intent["action"]  = "searching"
        intent["subject"] = sq or title
        headings = [h["text"] for h in raw.get("headings", []) if h.get("level") <= 2]
        intent["top_results"] = headings[:5]

    elif page_type == "shopping":
        products = raw.get("products", [])
        prices   = raw.get("prices", [])
        specs    = raw.get("specs", {})
        brand    = raw.get("brand", "")
        ref      = raw.get("reference", "")
        avail    = raw.get("availability", "")
        rating   = raw.get("rating", "")
        desc     = raw.get("productDescription", "")
        breadcrumb = raw.get("breadcrumb", [])
        ldp      = raw.get("ldProduct", {})
        scroll_pct = _scroll_pct(raw)

        # determine if product detail page vs catalog/listing
        is_product_page = bool(specs or desc or ref or ldp)
        if is_product_page:
            intent["action"] = "viewing_product"
        elif scroll_pct > 40:
            intent["action"] = "browsing_products"
        elif products and len(products) <= 2:
            intent["action"] = "viewing_product"
        else:
            intent["action"] = "browsing_catalog"

        # product name — best source wins
        pname = ldp.get("name") or (products[0] if products else "") or title
        intent["subject"] = pname

        # brand
        b = brand or ldp.get("brand", "")
        if b: intent["brand"] = b

        # reference
        r = ref or ldp.get("sku", "")
        if r: intent["reference"] = r

        # price — prefer structured data price, fallback to scraped
        lp = ldp.get("price", "")
        all_prices = ([lp] if lp else []) + prices[:5]
        all_prices = [p for p in all_prices if p and p.strip()]
        if all_prices: intent["prices"] = all_prices[:6]

        # availability
        a = avail or ldp.get("availability", "")
        # clean schema.org prefix from availability
        a = a.replace("https://schema.org/","").replace("http://schema.org/","")
        if a: intent["availability"] = a

        # category from breadcrumb
        if breadcrumb: intent["category"] = " > ".join(breadcrumb)

        # specs (key product features)
        if specs: intent["specs"] = dict(list(specs.items())[:10])

        # description
        if desc: intent["description"] = _clean(desc, 300)

        # rating
        rat = rating or ldp.get("rating", "")
        if rat: intent["rating"] = str(rat)
        rc = raw.get("reviewCount") or ldp.get("ratingCount", "")
        if rc: intent["review_count"] = str(rc)

        # product images
        imgs = raw.get("productImages", [])
        if imgs: intent["images"] = imgs[:3]

    elif page_type == "ai_chat":
        intent["action"]  = "chatting_with_ai"
        intent["subject"] = _dom(url).split(".")[0]
        # extract last visible exchange from text
        text = raw.get("text", "")
        intent["conversation_snippet"] = _extract_chat_tail(text)

    elif page_type == "video":
        intent["action"]  = "watching_video" if raw.get("videoPlaying") else "browsing_video"
        intent["subject"] = title

    elif page_type == "social_media":
        intent["action"]  = "browsing_social"
        intent["subject"] = _dom(url).split(".")[0]

    elif page_type in ("article", "news_article", "documentation", "reference"):
        scroll_pct = _scroll_pct(raw)
        if scroll_pct > 30:
            intent["action"] = "reading"
        else:
            intent["action"] = "viewing"
        intent["subject"] = title
        headings = [h["text"] for h in raw.get("headings", []) if h.get("level") <= 2]
        intent["sections"] = headings[:5]

    elif page_type == "learning":
        intent["action"]  = "learning"
        intent["subject"] = title

    elif page_type == "email":
        intent["action"]  = "checking_email"
        intent["subject"] = _dom(url)

    else:
        intent["action"]  = "viewing"
        intent["subject"] = title

    # user is highlighting text → signals interest
    sel = raw.get("selectedText", "")
    if sel:
        intent["highlighted_text"] = sel
        intent["action"] = "reading_closely"

    # user is typing somewhere
    focus = raw.get("focusedElement")
    if focus and focus.get("value"):
        intent["typing_in"] = focus.get("type") or focus.get("tag")
        intent["typing_value"] = focus["value"]

    return intent

def _scroll_pct(raw: Dict) -> int:
    ph = raw.get("pageHeight", 0)
    if not ph: return 0
    return int(raw.get("scrollY", 0) / ph * 100)

def _extract_chat_tail(text: str, max_chars: int = 400) -> str:
    """Get the last ~400 chars of a chat-like page, which is the latest exchange."""
    clean = " ".join(text.split())
    return clean[-max_chars:] if len(clean) > max_chars else clean

# ═══════════════════════════════════════════════════════════════════════════
#  SMART CONTENT EXTRACTOR  — type-appropriate summary, not raw dump
# ═══════════════════════════════════════════════════════════════════════════
def extract_smart_content(page_type: str, raw: Dict, title: str) -> str:
    """Return a concise, type-appropriate content summary."""
    meta = raw.get("meta", {})
    desc = meta.get("description", meta.get("og:description", ""))
    text = raw.get("text", "")
    headings = [h["text"] for h in raw.get("headings", []) if h["text"]]

    if page_type == "search_results":
        # just the top result titles — not the boilerplate
        return " → ".join(headings[:6]) if headings else _clean(text, 200)

    if page_type == "shopping":
        ldp = raw.get("ldProduct", {})
        specs = raw.get("specs", {})
        parts = []
        # product name
        pname = ldp.get("name") or (raw.get("products",[""])[0] if raw.get("products") else "")
        if pname: parts.append(pname)
        # brand
        brand = raw.get("brand") or ldp.get("brand", "")
        if brand: parts.append(f"Marque: {brand}")
        # price
        price = ldp.get("price") or (raw.get("prices",[""])[0] if raw.get("prices") else "")
        if price: parts.append(f"Prix: {price}")
        # availability
        avail = raw.get("availability") or ldp.get("availability", "")
        if avail: parts.append(avail)
        # top specs
        for k, v in list(specs.items())[:4]:
            parts.append(f"{k}: {v}")
        # product description fallback
        pdesc = raw.get("productDescription", "")
        if not parts:
            return _clean(pdesc or desc or text, 300)
        if pdesc and len(parts) < 6:
            parts.append(_clean(pdesc, 150))
        return " | ".join(parts)

    if page_type == "ai_chat":
        return _extract_chat_tail(text, 500)

    if page_type == "video":
        return _clean(desc or title, 200)

    if page_type in ("article", "news_article", "documentation", "reference", "learning"):
        # description + section outline
        summary = _clean(desc, 200) if desc else ""
        if headings:
            summary += " [Sections: " + " / ".join(headings[:6]) + "]"
        return summary or _clean(text, 300)

    if page_type == "social_media":
        return _clean(desc or text, 200)

    # generic
    return _clean(desc or text, 250)

# ═══════════════════════════════════════════════════════════════════════════
#  BUILD SEMANTIC TAB RECORD
# ═══════════════════════════════════════════════════════════════════════════
def build_tab_record(url: str, title: str, raw: Dict) -> Dict:
    title = unescape(title or "Sans titre")
    domain = _dom(url)
    page_type = classify_page(url, domain, raw)
    intent = detect_user_intent(page_type, raw, url, title)
    content = extract_smart_content(page_type, raw, title)

    rec = {
        "id":           "",
        "url":          url,
        "title":        title,
        "domain":       domain,
        "page_type":    page_type,
        "lang":         raw.get("lang", ""),
        "intent":       intent,
        "content":      content,
        "content_hash": _h(content),
        "prices":       raw.get("prices", []),
        "products":     raw.get("products", []),
        "scroll_pct":   _scroll_pct(raw),
        "has_video":    raw.get("hasVideo", False),
        "video_playing":raw.get("videoPlaying", False),
        "image_count":  raw.get("imageCount", 0),
        "link_count":   raw.get("linkCount", 0),
    }
    # enrich shopping records with structured product data
    if page_type == "shopping":
        rec["brand"]       = raw.get("brand", "")
        rec["reference"]   = raw.get("reference", "")
        rec["availability"]= raw.get("availability", "")
        rec["specs"]       = raw.get("specs", {})
        rec["breadcrumb"]  = raw.get("breadcrumb", [])
        rec["rating"]      = raw.get("rating", "")
        rec["review_count"]= raw.get("reviewCount", "")
    return rec

# ═══════════════════════════════════════════════════════════════════════════
#  PLAYWRIGHT FETCHER
# ═══════════════════════════════════════════════════════════════════════════
def create_pw_fetcher(port=DEBUG_PORT):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.connect_over_cdp(f"http://localhost:{port}")
    except Exception:
        return None

    scrolled: set[int] = set()

    def _extract(page) -> Optional[Dict]:
        try:
            url = page.url or ""; title = page.title() or "Sans titre"
        except: return None
        pid = id(page)
        if pid not in scrolled:
            try: page.evaluate(JS_SCROLL, [SCROLL_STEPS, SCROLL_PAUSE])
            except: pass
            scrolled.add(pid)
        try: raw = page.evaluate(JS_EXTRACT)
        except: raw = {}
        return build_tab_record(url, title, raw)

    def fetch() -> List[Dict]:
        targets = cdp_targets(port)
        pw_data: Dict[str, Dict] = {}
        for ctx in browser.contexts:
            for pg in ctx.pages:
                rec = _extract(pg)
                if rec: pw_data[rec["url"]] = rec
        tabs = []
        if targets:
            for t in targets:
                url = t.get("url","")
                rec = pw_data.get(url, build_tab_record(url, t.get("title",""), {}))
                rec["id"] = f"cdp-{t.get('id','')}"
                tabs.append(rec)
        else:
            for url, rec in pw_data.items():
                rec["id"] = f"fb-{_h(url)}"; tabs.append(rec)
        return tabs

    def close():
        try: browser.close()
        except: pass
        try: pw.stop()
        except: pass

    return fetch, close

# ═══════════════════════════════════════════════════════════════════════════
#  SESSION STATE  — tracks user tasks/focus across time
# ═══════════════════════════════════════════════════════════════════════════
class SessionState:
    """Maintains a high-level understanding of the user's browsing session."""

    def __init__(self):
        self.active_tab_id: str = ""
        self.focus_domain: str = ""
        self.current_task: str = ""        # inferred high-level task
        self.task_domains: list[str] = []  # domains visited for current task
        self.search_queries: list[str] = []
        self.events: list[Dict] = []       # rolling window

    def update(self, event: str, tab: Dict):
        intent = tab.get("intent", {})

        # track searches
        if intent.get("action") == "searching" and intent.get("subject"):
            q = intent["subject"]
            if not self.search_queries or self.search_queries[-1] != q:
                self.search_queries.append(q)
                if len(self.search_queries) > 20:
                    self.search_queries = self.search_queries[-20:]

        # infer current task from latest search + page type
        if intent.get("action") == "searching":
            self.current_task = f"Recherche: {intent.get('subject','')}"
        elif tab.get("page_type") == "shopping":
            self.current_task = f"Shopping: {intent.get('subject', tab.get('domain',''))}"
        elif tab.get("page_type") == "ai_chat":
            self.current_task = f"Chat IA: {tab.get('domain','')}"
        elif tab.get("page_type") == "learning":
            self.current_task = f"Apprentissage: {intent.get('subject','')}"
        elif tab.get("page_type") == "video" and intent.get("action") == "watching_video":
            self.current_task = f"Vidéo: {intent.get('subject','')}"

        # track domains
        d = tab.get("domain","")
        if d and d not in self.task_domains[-5:]:
            self.task_domains.append(d)
            if len(self.task_domains) > 30:
                self.task_domains = self.task_domains[-30:]

        # append event
        entry = {
            "time":      _iso(),
            "event":     event,
            "tab_id":    tab.get("id"),
            "page_type": tab.get("page_type"),
            "title":     tab.get("title","")[:80],
            "domain":    d,
            "intent":    intent,
            "content":   tab.get("content","")[:400],
        }
        self.events.append(entry)
        if len(self.events) > MAX_MEMORY_EVENTS:
            self.events = self.events[-MAX_MEMORY_EVENTS:]

    def to_memory(self, active_tabs: List[Dict]) -> Dict:
        """Build the LLM-ready short-term memory snapshot."""
        # summarise open tabs
        tabs_summary = []
        for t in active_tabs:
            ts = {
                "title":     t.get("title","")[:80],
                "domain":    t.get("domain"),
                "page_type": t.get("page_type"),
                "intent":    t.get("intent",{}),
            }
            if t.get("content"):
                ts["content"] = t["content"][:300]
            if t.get("prices"):
                ts["prices"] = t["prices"][:6]
            if t.get("products"):
                ts["products"] = t["products"][:5]
            # include rich product info in memory
            if t.get("page_type") == "shopping":
                for k in ("brand","reference","availability","specs","breadcrumb","rating"):
                    v = t.get(k)
                    if v: ts[k] = v if not isinstance(v, dict) else dict(list(v.items())[:8])
            tabs_summary.append(ts)

        return OrderedDict([
            ("generated_at",      _iso()),
            ("current_task",      self.current_task),
            ("recent_searches",   self.search_queries[-8:]),
            ("open_tabs_count",   len(active_tabs)),
            ("open_tabs",         tabs_summary),
            ("recent_activity",   self.events[-20:]),
            ("visited_domains",   list(dict.fromkeys(self.task_domains[-15:]))),
        ])

# ═══════════════════════════════════════════════════════════════════════════
#  PERSISTENCE
# ═══════════════════════════════════════════════════════════════════════════
def save_memory(memory: Dict, path: str = MEMORY_FILE):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)

def append_event(entry: Dict, path: str = EVENT_LOG):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

# ═══════════════════════════════════════════════════════════════════════════
#  TERMINAL OUTPUT  — concise, human-readable
# ═══════════════════════════════════════════════════════════════════════════
ICONS = {"OPENED":"🟢","UPDATED":"🔵","CLOSED":"🔴","SCROLL":"🟡"}
SEP   = "─" * 68

def print_event(event: str, tab: Dict, changes: list[str]|None = None):
    intent = tab.get("intent", {})
    action = intent.get("action","")
    subject = intent.get("subject","")

    print(f"\n{SEP}")
    print(f" {ICONS.get(event,'⚪')}  {event}  │  {_now()}  │  {tab.get('page_type','')}")
    print(SEP)
    print(f"  {tab.get('title','')[:90]}")
    print(f"  {tab.get('domain','')}  {tab.get('url','')[:100]}")

    if action:
        line = f"  ▸ {action}"
        if subject: line += f" → {subject[:80]}"
        print(line)

    # search results
    tops = intent.get("top_results")
    if tops:
        print(f"  ▸ Résultats: {' | '.join(tops[:4])}")

    # shopping details
    if tab.get("page_type") == "shopping":
        brand = intent.get("brand", "")
        ref   = intent.get("reference", "")
        if brand or ref:
            parts = []
            if brand: parts.append(f"Marque: {brand}")
            if ref:   parts.append(f"Réf: {ref}")
            print(f"  ▸ {' │ '.join(parts)}")

        prices = intent.get("prices", tab.get("prices", []))
        if prices: print(f"  ▸ Prix: {' | '.join(str(p) for p in prices[:5])}")

        avail = intent.get("availability", "")
        if avail: print(f"  ▸ Dispo: {avail}")

        cat = intent.get("category", "")
        if cat: print(f"  ▸ Catégorie: {cat}")

        rat = intent.get("rating", "")
        rc = intent.get("review_count", "")
        if rat: print(f"  ▸ Note: {rat}{' (' + rc + ' avis)' if rc else ''}")

        specs = intent.get("specs", {})
        if specs:
            spec_strs = [f"{k}: {v}" for k, v in list(specs.items())[:6]]
            print(f"  ▸ Specs: {' │ '.join(spec_strs)}")

        pdesc = intent.get("description", "")
        if pdesc: print(f"  ▸ Desc: {pdesc[:180]}{'…' if len(pdesc)>180 else ''}")
    else:
        prods = intent.get("products") or tab.get("products", [])
        prices = intent.get("prices") or tab.get("prices", [])
        if prods: print(f"  ▸ Produits: {' | '.join(p[:50] for p in prods[:4])}")
        if prices: print(f"  ▸ Prix: {' | '.join(str(p) for p in prices[:5])}")

    # chat snippet
    snip = intent.get("conversation_snippet","")
    if snip: print(f"  ▸ Chat: …{snip[-180:]}")

    # highlighted text
    hl = intent.get("highlighted_text")
    if hl: print(f"  ▸ Sélectionné: \"{hl[:120]}\"")

    # typing
    tv = intent.get("typing_value")
    if tv: print(f"  ▸ Saisie: \"{tv[:100]}\"")

    # content (compact)
    content = tab.get("content","")
    if content and not snip:
        print(f"  ░ {content[:200]}{'…' if len(content)>200 else ''}")

    if changes:
        print(f"  Δ {', '.join(changes)}")
    print()

# ═══════════════════════════════════════════════════════════════════════════
#  MAIN LOOP
# ═══════════════════════════════════════════════════════════════════════════
def track(fetch: Callable[[], List[Dict]]):
    session = SessionState()
    prev: Dict[str, Dict] = {}

    print(f"\n✅ Tracking actif  (Ctrl+C pour arrêter)")
    print(f"📝 Mémoire → {MEMORY_FILE}  │  Journal → {EVENT_LOG}\n")

    while True:
        try: cur_list = fetch()
        except: time.sleep(POLL_INTERVAL); continue

        cur = {t["id"]: t for t in cur_list}

        for tid, tab in cur.items():
            if tid not in prev:
                session.update("OPENED", tab)
                print_event("OPENED", tab)
                append_event(session.events[-1])
                continue

            old = prev[tid]
            ch: list[str] = []
            if old.get("url") != tab.get("url"):             ch.append("url")
            if old.get("title") != tab.get("title"):         ch.append("titre")
            if old.get("content_hash") != tab.get("content_hash"): ch.append("contenu")
            if abs(old.get("scroll_pct",0) - tab.get("scroll_pct",0)) > 10: ch.append("scroll")
            if sorted(old.get("prices",[])) != sorted(tab.get("prices",[])): ch.append("prix")

            if ch:
                evt = "SCROLL" if ch == ["scroll"] else "UPDATED"
                session.update(evt, tab)
                print_event(evt, tab, ch)
                append_event(session.events[-1])

        for tid, tab in prev.items():
            if tid not in cur:
                session.update("CLOSED", tab)
                print_event("CLOSED", tab)
                append_event(session.events[-1])

        # write rolling memory snapshot
        save_memory(session.to_memory(list(cur.values())))

        prev = cur
        time.sleep(POLL_INTERVAL)

# ═══════════════════════════════════════════════════════════════════════════
#  ENTRY
# ═══════════════════════════════════════════════════════════════════════════
def main():
    if not ensure_browser():
        print("❌ Chrome/Edge introuvable. Installez-le puis: python test2.py")
        sys.exit(1)
    result = create_pw_fetcher()
    if not result:
        print("❌ pip install playwright && playwright install chromium")
        sys.exit(1)
    fetch, cleanup = result
    print("🔌 Backend: playwright")
    try: track(fetch)
    except KeyboardInterrupt: print("\n🛑 Arrêté.")
    finally:
        cleanup()
        # Clear short-term memory files on exit
        for f in (MEMORY_FILE, EVENT_LOG):
            try: os.remove(f)
            except OSError: pass
        print("🧹 Mémoire court-terme effacée.")

if __name__ == "__main__":
    main()