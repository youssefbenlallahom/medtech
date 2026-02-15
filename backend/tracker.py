"""
tracker.py — Chrome CDP-based real-time browser session tracker.
Refactored from test2.py as an importable module.
Runs in a background thread, writes memory.json and activity_log.jsonl.
"""

import sys
import os
import subprocess
import time
import json
import hashlib
import socket
import threading
from urllib.request import urlopen
from urllib.parse import urlparse, parse_qs, unquote_plus
from datetime import datetime, timezone
from typing import List, Dict, Optional, Callable
from html import unescape
from collections import OrderedDict
import desktop

# ═══════════════════════════════════════════════════════════════════════════
#  CONFIG
# ═══════════════════════════════════════════════════════════════════════════
DEBUG_PORT = 9222
POLL_INTERVAL = 2
MEMORY_FILE = os.path.join(os.path.dirname(__file__), "memory.json")
EVENT_LOG = os.path.join(os.path.dirname(__file__), "activity_log.jsonl")
# Fallback: read from hack folder if local files don't exist
_HACK_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "hack"))
HACK_MEMORY_FILE = os.path.join(_HACK_DIR, "memory.json")
HACK_EVENT_LOG = os.path.join(_HACK_DIR, "activity_log.jsonl")
MAX_MEMORY_EVENTS = 60
SCROLL_STEPS = 3
SCROLL_PAUSE = 400  # ms

# Global state
_tracker_thread: Optional[threading.Thread] = None
_desktop_tracker: Optional[desktop.WindowTracker] = None
_tracker_running = False
_latest_memory: Dict = {}
_latest_events: List[Dict] = []
_memory_lock = threading.Lock()
_event_callbacks: List[Callable] = []


def _h(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8", "ignore")).hexdigest()[:16]


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dom(url: str) -> str:
    try:
        return urlparse(url).netloc or ""
    except:
        return ""


def _clean(t: str, n: int = 400) -> str:
    return " ".join((t or "").split())[:n]


# ═══════════════════════════════════════════════════════════════════════════
#  BROWSER BOOTSTRAP
# ═══════════════════════════════════════════════════════════════════════════
def _port_open(p=DEBUG_PORT):
    try:
        s = socket.socket()
        s.settimeout(1)
        ok = s.connect_ex(("localhost", p)) == 0
        s.close()
        return ok
    except:
        return False


def _find_browser():
    from shutil import which
    cc = []
    if sys.platform.startswith("win"):
        for r in (
            os.environ.get("LOCALAPPDATA", ""),
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
        ):
            cc += [
                os.path.join(r, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(r, "Microsoft", "Edge", "Application", "msedge.exe"),
            ]
    elif sys.platform == "darwin":
        cc += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    else:
        cc += ["google-chrome", "google-chrome-stable", "chromium-browser", "chromium", "microsoft-edge"]
    for c in cc:
        if os.path.isabs(c) and os.path.exists(c):
            return c
        w = which(c)
        if w:
            return w
    return None


def _start_browser(port=DEBUG_PORT):
    exe = _find_browser()
    if not exe:
        return False
    d = os.path.abspath(os.path.join(os.path.dirname(__file__), "chrome-debug-profile"))
    os.makedirs(d, exist_ok=True)
    args = [exe, f"--remote-debugging-port={port}", f"--user-data-dir={d}"]
    kw = {}
    if sys.platform.startswith("win"):
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["stdout"] = kw["stderr"] = subprocess.DEVNULL
    try:
        subprocess.Popen(args, **kw)
        return True
    except:
        return False


def _wait_port(port=DEBUG_PORT, t=15):
    end = time.time() + t
    while time.time() < end:
        if _port_open(port):
            return True
        time.sleep(0.4)
    return False


def ensure_browser(port=DEBUG_PORT):
    if _port_open(port):
        return True
    return _start_browser(port) and _wait_port(port)


def cdp_targets(port=DEBUG_PORT):
    try:
        with urlopen(f"http://localhost:{port}/json/list", timeout=3) as r:
            return [t for t in json.loads(r.read()) if t.get("type") == "page"]
    except:
        return []


# ═══════════════════════════════════════════════════════════════════════════
#  PAGE INTELLIGENCE — JS that runs inside each tab
# ═══════════════════════════════════════════════════════════════════════════
JS_EXTRACT = r"""() => {
    const R = {};
    R.text = (document.body ? document.body.innerText : '').substring(0, 1500);
    const m = {};
    document.querySelectorAll('meta[name],meta[property]').forEach(e => {
        const k = e.getAttribute('name') || e.getAttribute('property');
        if (k) m[k] = (e.content||'').substring(0,300);
    });
    R.meta = m;
    R.lang = document.documentElement.lang || '';
    R.canonical = (document.querySelector('link[rel="canonical"]')||{}).href || '';
    const qInput = document.querySelector(
        'input[name="q"],input[name="query"],input[name="search_query"],' +
        'input[type="search"],textarea[name="q"]'
    );
    R.searchQuery = qInput ? qInput.value : '';
    const bc = [];
    const bcContainer = document.querySelector(
        'nav[aria-label*="readcrumb"],ol.breadcrumb,.breadcrumb,[class*="breadcrumb"]:not(nav):not(header)'
    );
    if (bcContainer) {
        bcContainer.querySelectorAll('a,span[itemprop="name"],li').forEach(el => {
            const t = el.innerText.trim().replace(/[>\/>/]/g,'').trim();
            if (t && t.length > 1 && t.length < 80 && !bc.includes(t)) bc.push(t);
        });
    }
    R.breadcrumb = bc.slice(0, 8);
    const heads = [];
    document.querySelectorAll('h1,h2,h3').forEach(h => {
        const t = h.innerText.trim();
        if (t && t.length < 120) heads.push({level: parseInt(h.tagName[1]), text: t});
    });
    R.headings = heads.slice(0, 12);
    const prices = new Set();
    document.querySelectorAll(
        '[class*="price"],[class*="Price"],[data-price],' +
        '[class*="prix"],[class*="Prix"],[class*="cost"],[class*="amount"],' +
        '[itemprop="price"],[class*="current-price"],[class*="our_price"]'
    ).forEach(e => {
        const t = e.innerText.trim().replace(/\s+/g,' ');
        if (t && t.length < 60 && /\d/.test(t)) prices.add(t);
    });
    R.prices = [...prices].slice(0, 12);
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

    let ref = '';
    const refIt = document.querySelector('[itemprop="sku"],[itemprop="mpn"]');
    if (refIt) ref = refIt.content || refIt.innerText || '';
    R.reference = ref.substring(0,60);

    let avail = '';
    const availIt = document.querySelector('[itemprop="availability"]');
    if (availIt) avail = (availIt.content || availIt.href || availIt.innerText || '')
        .replace('http://schema.org/','').replace('https://schema.org/','');
    R.availability = avail.substring(0,50);

    const specs = {};
    document.querySelectorAll(
        'table.product-features td, table[class*="spec"] td,' +
        'table[class*="feature"] td, .product-features li'
    ).forEach((td, i, arr) => {
        if (i % 2 === 0 && arr[i+1]) {
            const k = td.innerText.trim(), v = arr[i+1].innerText.trim();
            if (k && v && k.length < 60 && v.length < 120) specs[k] = v;
        }
    });
    R.specs = specs;

    const descEl = document.querySelector(
        '#product-description,[itemprop="description"],' +
        '[class*="product-description"],[class*="productDescription"]'
    );
    R.productDescription = descEl ? descEl.innerText.trim().substring(0,500) : '';

    const ratingEl = document.querySelector(
        '[itemprop="ratingValue"],[class*="rating"],[class*="Rating"]'
    );
    R.rating = ratingEl ? (ratingEl.content || ratingEl.getAttribute('data-rating') ||
                ratingEl.innerText || '').trim().substring(0,30) : '';
    const reviewCount = document.querySelector('[itemprop="reviewCount"]');
    R.reviewCount = reviewCount ? reviewCount.innerText.trim().substring(0,20) : '';

    const pImgs = [];
    document.querySelectorAll(
        '[class*="product-image"] img,[class*="gallery"] img,[class*="product-cover"] img'
    ).forEach(img => {
        const src = img.src || img.dataset.src || '';
        if (src && !src.includes('pixel')) pImgs.push(src.substring(0,200));
    });
    R.productImages = [...new Set(pImgs)].slice(0, 5);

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
                        };
                        if (o.offers) {
                            const off = Array.isArray(o.offers) ? o.offers[0] : o.offers;
                            if (off) {
                                ldProduct.price = (off.price||'') + ' ' + (off.priceCurrency||'');
                                ldProduct.availability = (off.availability||'').replace('http://schema.org/','');
                            }
                        }
                    }
                }
                Object.values(o).forEach(w);
            }; w(JSON.parse(s.textContent));
        } catch {}
    });
    R.schemaTypes = [...ldTypes].slice(0, 8);
    if (ldProduct) R.ldProduct = ldProduct;

    const forms = [];
    document.querySelectorAll('form').forEach(f => {
        const ins = [...f.querySelectorAll('input,select,textarea')].map(i => i.type||i.tagName.toLowerCase());
        forms.push({action:(f.action||'').substring(0,200), id:f.id||'', inputs:ins.slice(0,15)});
    });
    R.forms = forms.slice(0, 5);

    const video = document.querySelector('video');
    R.hasVideo       = !!video;
    R.videoPlaying   = video ? !video.paused : false;
    R.imageCount     = document.images.length;
    R.linkCount      = document.links.length;
    R.scrollY        = Math.round(window.scrollY);
    R.pageHeight     = document.documentElement.scrollHeight;
    R.viewportHeight = window.innerHeight;
    R.selectedText = (window.getSelection()||'').toString().substring(0, 300);

    const ae = document.activeElement;
    if (ae && ae.tagName !== 'BODY') {
        R.focusedElement = {tag: ae.tagName, type: ae.type||'', id: ae.id||'',
                           value: (ae.value||'').substring(0,200)};
    }

    const sig = {};
    sig.hasAddToCart = !!document.querySelector(
        '[class*="add-to-cart"],[class*="addToCart"],[class*="add_to_cart"],' +
        'button[name="add"],form[action*="cart"]'
    );
    sig.hasCartIcon = !!document.querySelector(
        '[class*="cart-icon"],[class*="shopping-cart"],[class*="panier"],' +
        'a[href*="/cart"],a[href*="/panier"]'
    );
    sig.hasProductGallery = !!document.querySelector(
        '[class*="product-image"],[class*="product-cover"],[class*="product-gallery"]'
    );
    sig.hasQuantitySelector = !!document.querySelector(
        'input[name="qty"],input[name="quantity"],[class*="quantity"][type="number"]'
    );
    sig.hasChatInterface = !!document.querySelector(
        '[class*="conversation"],[class*="chat-message"],[class*="message-bubble"],' +
        '[role="log"],[class*="prompt-textarea"],[class*="chat-input"]'
    );
    sig.hasAssistantResponse = !!document.querySelector(
        '[data-message-author-role="assistant"],[class*="assistant"],[class*="bot-message"]'
    );
    sig.hasSearchResults = !!document.querySelector(
        '[class*="search-result"],[class*="searchResult"],' +
        '#rso,#search,[class*="serp"]'
    );
    sig.hasSearchInput = !!(qInput && qInput.value);
    sig.hasVideoPlayer = !!document.querySelector(
        'video[src],video source,[class*="video-player"],[id*="movie_player"]'
    );
    sig.hasVideoMeta = !!(m['og:type'] && m['og:type'].includes('video'));
    sig.hasFeed = !!document.querySelector('[role="feed"],[class*="feed"],[class*="timeline"]');
    sig.hasPostCompose = !!document.querySelector('[class*="compose"],[class*="new-post"]');
    sig.hasProfile = !!document.querySelector('[class*="profile-header"],[class*="user-profile"]');
    sig.hasArticleTag = !!document.querySelector('article,[role="article"]');
    sig.hasArticleMeta = !!(m['og:type'] && m['og:type'] === 'article');
    sig.hasPublishDate = !!document.querySelector('time[datetime],[itemprop="datePublished"]');
    sig.hasAuthorByline = !!document.querySelector('[class*="author"],[itemprop="author"]');
    sig.codeBlockCount = document.querySelectorAll('pre code,code[class*="language-"]').length;
    sig.hasApiDocs = !!document.querySelector('[class*="api-doc"],[class*="swagger"]');
    sig.hasTOC = !!document.querySelector('[class*="table-of-contents"],[id="toc"]');
    sig.hasEmailInterface = !!document.querySelector('[class*="inbox"],[class*="mail-list"]');
    sig.hasCourseContent = !!document.querySelector('[class*="lesson"],[class*="course"]');
    R.signals = sig;
    return R;
}"""

JS_SCROLL = """async (steps, pause) => {
    const y = window.scrollY;
    for (let i = 0; i < steps; i++) { window.scrollBy(0, window.innerHeight); await new Promise(r=>setTimeout(r,pause)); }
    window.scrollTo(0, y);
}"""


# ═══════════════════════════════════════════════════════════════════════════
#  PAGE CLASSIFIER
# ═══════════════════════════════════════════════════════════════════════════
def classify_page(url: str, domain: str, raw: Dict) -> str:
    schemas = set(raw.get("schemaTypes", []))
    sig = raw.get("signals", {})
    meta = raw.get("meta", {})
    og_type = (meta.get("og:type") or "").lower()
    parsed = urlparse(url)
    path = parsed.path.lower()
    query = parsed.query.lower()

    has_search_query = any(k in query for k in ("q=", "query=", "search_query=", "search="))
    if has_search_query and (sig.get("hasSearchResults") or sig.get("hasSearchInput")):
        return "search_results"
    if sig.get("hasSearchResults") and sig.get("hasSearchInput"):
        return "search_results"
    if sig.get("hasChatInterface") and sig.get("hasAssistantResponse"):
        return "ai_chat"
    if sig.get("hasChatInterface") and "/chat" in path:
        return "ai_chat"
    if sig.get("hasEmailInterface"):
        return "email"
    if sig.get("hasVideoPlayer") and (sig.get("hasVideoMeta") or "VideoObject" in schemas):
        return "video"
    if og_type.startswith("video"):
        return "video"
    if sig.get("hasVideoPlayer") and ("/watch" in path or "/video" in path):
        return "video"
    if schemas & {"Product", "ProductGroup", "OfferCatalog"}:
        return "shopping"
    if og_type == "product" or og_type.startswith("product"):
        return "shopping"
    if sig.get("hasAddToCart") and raw.get("prices"):
        return "shopping"
    if sig.get("hasProductGallery") and sig.get("hasQuantitySelector"):
        return "shopping"
    if sig.get("hasCartIcon") and raw.get("prices"):
        return "shopping"
    if raw.get("specs") and raw.get("prices"):
        return "shopping"
    if raw.get("breadcrumb") and raw.get("prices") and len(raw.get("prices", [])) >= 2:
        return "shopping"
    if raw.get("prices") and any(kw in path for kw in ("/product", "/item", "/shop", "/buy", "/p/")):
        return "shopping"
    if sig.get("hasFeed") and (sig.get("hasPostCompose") or sig.get("hasProfile")):
        return "social_media"
    if sig.get("hasFeed") and sig.get("hasProfile"):
        return "social_media"
    if schemas & {"NewsArticle"}:
        return "news_article"
    if og_type == "article" and sig.get("hasPublishDate") and sig.get("hasAuthorByline"):
        return "news_article"
    if sig.get("hasCourseContent"):
        return "learning"
    if schemas & {"Course", "LearningResource"}:
        return "learning"
    if sig.get("codeBlockCount", 0) >= 2 and sig.get("hasTOC"):
        return "documentation"
    if sig.get("hasApiDocs"):
        return "documentation"
    if sig.get("codeBlockCount", 0) >= 3:
        return "documentation"
    if schemas & {"Article", "BlogPosting", "TechArticle"}:
        return "article"
    if og_type == "article":
        return "article"
    if sig.get("hasArticleTag") and sig.get("hasPublishDate"):
        return "article"
    headings = raw.get("headings", [])
    text_len = len(raw.get("text", ""))
    if sig.get("hasArticleTag") and len(headings) >= 2 and text_len > 500:
        return "article"
    if sig.get("hasTOC") and len(headings) >= 4 and text_len > 800:
        return "reference"
    if raw.get("prices") and raw.get("products"):
        return "shopping"
    if raw.get("hasVideo") and raw.get("videoPlaying"):
        return "video"
    return "webpage"


# ═══════════════════════════════════════════════════════════════════════════
#  INTENT DETECTOR
# ═══════════════════════════════════════════════════════════════════════════
def _scroll_pct(raw: Dict) -> int:
    ph = raw.get("pageHeight", 0)
    if not ph:
        return 0
    return int(raw.get("scrollY", 0) / ph * 100)


def _extract_chat_tail(text: str, max_chars: int = 400) -> str:
    clean = " ".join(text.split())
    return clean[-max_chars:] if len(clean) > max_chars else clean


def detect_user_intent(page_type: str, raw: Dict, url: str, title: str) -> Dict:
    intent: Dict = {}
    sq = raw.get("searchQuery", "")
    if not sq:
        qs = parse_qs(urlparse(url).query)
        sq = (qs.get("q") or qs.get("query") or qs.get("search_query") or [""])[0]
    sq = unquote_plus(sq).strip()

    if page_type == "search_results":
        intent["action"] = "searching"
        intent["subject"] = sq or title
        headings = [h["text"] for h in raw.get("headings", []) if h.get("level") <= 2]
        intent["top_results"] = headings[:5]
    elif page_type == "shopping":
        products = raw.get("products", [])
        prices = raw.get("prices", [])
        specs = raw.get("specs", {})
        brand = raw.get("brand", "")
        desc = raw.get("productDescription", "")
        ldp = raw.get("ldProduct", {})
        is_product_page = bool(specs or desc or ldp)
        intent["action"] = "viewing_product" if is_product_page else "browsing_catalog"
        pname = ldp.get("name") or (products[0] if products else "") or title
        intent["subject"] = pname
        b = brand or ldp.get("brand", "")
        if b:
            intent["brand"] = b
        all_prices = prices[:5]
        if all_prices:
            intent["prices"] = all_prices[:6]
    elif page_type == "ai_chat":
        intent["action"] = "chatting_with_ai"
        intent["subject"] = _dom(url).split(".")[0]
        text = raw.get("text", "")
        intent["conversation_snippet"] = _extract_chat_tail(text)
    elif page_type == "video":
        intent["action"] = "watching_video" if raw.get("videoPlaying") else "browsing_video"
        intent["subject"] = title
    elif page_type == "social_media":
        intent["action"] = "browsing_social"
        intent["subject"] = _dom(url).split(".")[0]
    elif page_type in ("article", "news_article", "documentation", "reference"):
        scroll_pct = _scroll_pct(raw)
        intent["action"] = "reading" if scroll_pct > 30 else "viewing"
        intent["subject"] = title
        headings = [h["text"] for h in raw.get("headings", []) if h.get("level") <= 2]
        intent["sections"] = headings[:5]
    elif page_type == "learning":
        intent["action"] = "learning"
        intent["subject"] = title
    elif page_type == "email":
        intent["action"] = "checking_email"
        intent["subject"] = _dom(url)
    else:
        intent["action"] = "viewing"
        intent["subject"] = title

    sel = raw.get("selectedText", "")
    if sel:
        intent["highlighted_text"] = sel
        intent["action"] = "reading_closely"
    focus = raw.get("focusedElement")
    if focus and focus.get("value"):
        intent["typing_in"] = focus.get("type") or focus.get("tag")
        intent["typing_value"] = focus["value"]
    return intent


# ═══════════════════════════════════════════════════════════════════════════
#  SMART CONTENT EXTRACTOR
# ═══════════════════════════════════════════════════════════════════════════
def extract_smart_content(page_type: str, raw: Dict, title: str) -> str:
    meta = raw.get("meta", {})
    desc = meta.get("description", meta.get("og:description", ""))
    text = raw.get("text", "")
    headings = [h["text"] for h in raw.get("headings", []) if h["text"]]

    if page_type == "search_results":
        return " → ".join(headings[:6]) if headings else _clean(text, 200)
    if page_type == "shopping":
        ldp = raw.get("ldProduct", {})
        parts = []
        pname = ldp.get("name") or (raw.get("products", [""])[0] if raw.get("products") else "")
        if pname:
            parts.append(pname)
        price = ldp.get("price") or (raw.get("prices", [""])[0] if raw.get("prices") else "")
        if price:
            parts.append(f"Price: {price}")
        return " | ".join(parts) if parts else _clean(desc or text, 300)
    if page_type == "ai_chat":
        return _extract_chat_tail(text, 500)
    if page_type == "video":
        return _clean(desc or title, 200)
    if page_type in ("article", "news_article", "documentation", "reference", "learning"):
        summary = _clean(desc, 200) if desc else ""
        if headings:
            summary += " [Sections: " + " / ".join(headings[:6]) + "]"
        return summary or _clean(text, 300)
    if page_type == "social_media":
        return _clean(desc or text, 200)
    return _clean(desc or text, 250)


# ═══════════════════════════════════════════════════════════════════════════
#  BUILD TAB RECORD
# ═══════════════════════════════════════════════════════════════════════════
def build_tab_record(url: str, title: str, raw: Dict) -> Dict:
    title = unescape(title or "Untitled")
    domain = _dom(url)
    page_type = classify_page(url, domain, raw)
    intent = detect_user_intent(page_type, raw, url, title)
    content = extract_smart_content(page_type, raw, title)

    rec = {
        "id": "",
        "url": url,
        "title": title,
        "domain": domain,
        "page_type": page_type,
        "lang": raw.get("lang", ""),
        "intent": intent,
        "content": content,
        "content_hash": _h(content),
        "prices": raw.get("prices", []),
        "products": raw.get("products", []),
        "scroll_pct": _scroll_pct(raw),
        "has_video": raw.get("hasVideo", False),
        "video_playing": raw.get("videoPlaying", False),
        "image_count": raw.get("imageCount", 0),
        "link_count": raw.get("linkCount", 0),
    }
    if page_type == "shopping":
        rec["brand"] = raw.get("brand", "")
        rec["reference"] = raw.get("reference", "")
        rec["availability"] = raw.get("availability", "")
        rec["specs"] = raw.get("specs", {})
        rec["breadcrumb"] = raw.get("breadcrumb", [])
        rec["rating"] = raw.get("rating", "")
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
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"❌ Playwright connection error: {e}")
        return None

    scrolled: set = set()

    def _extract(page) -> Optional[Dict]:
        try:
            url = page.url or ""
            title = page.title() or "Untitled"
        except:
            return None
        pid = id(page)
        if pid not in scrolled:
            try:
                page.evaluate(JS_SCROLL, [SCROLL_STEPS, SCROLL_PAUSE])
            except:
                pass
            scrolled.add(pid)
        try:
            raw = page.evaluate(JS_EXTRACT)
        except:
            raw = {}
        return build_tab_record(url, title, raw)

    def fetch() -> List[Dict]:
        targets = cdp_targets(port)
        pw_data: Dict[str, Dict] = {}
        for ctx in browser.contexts:
            for pg in ctx.pages:
                rec = _extract(pg)
                if rec:
                    pw_data[rec["url"]] = rec
        tabs = []
        if targets:
            for t in targets:
                url = t.get("url", "")
                rec = pw_data.get(url, build_tab_record(url, t.get("title", ""), {}))
                rec["id"] = f"cdp-{t.get('id', '')}"
                tabs.append(rec)
        else:
            for url, rec in pw_data.items():
                rec["id"] = f"fb-{_h(url)}"
                tabs.append(rec)
        return tabs

    def close():
        try:
            browser.close()
        except:
            pass
        try:
            pw.stop()
        except:
            pass

    return fetch, close


# ═══════════════════════════════════════════════════════════════════════════
#  SESSION STATE
# ═══════════════════════════════════════════════════════════════════════════
class SessionState:
    def __init__(self):
        self.active_tab_id: str = ""
        self.focus_domain: str = ""
        self.current_task: str = ""
        self.task_domains: list = []
        self.search_queries: list = []
        self.events: list = []
        self.desktop_events: list = []
        self.current_window: Optional[Dict] = None

    def update_desktop(self, event: Dict):
        # Merge into main event stream or keep separate?
        # Let's keep separate for now but allow unified view
        
        # event comes from desktop.py: {type, status, app, title, timestamp, duration?}
        
        evt_type = "WINDOW_FOCUS"
        
        # Update current task based on app
        if event.get("status") == "start":
            self.current_window = event
            self.current_task = f"Using {event.get('app', 'App')}"
        
        # Log to events if significant
        if event.get("status") in ("start", "end", "heartbeat"):
            full_evt = {
                "time": event["timestamp"],
                "event": evt_type,
                "tab_id": "", # No tab ID for desktop
                "page_type": "desktop_app",
                "title": event.get("title", ""),
                "domain": event.get("app", ""), # Use app name as "domain" for consistency
                "url": "", 
                "intent": {
                    "action": "using_app",
                    "subject": event.get("title", ""),
                    "app": event.get("app", ""),
                    "duration": event.get("duration", 0)
                },
                "content": ""
            }
            
            self.events.append(full_evt)
            if len(self.events) > MAX_MEMORY_EVENTS:
                self.events = self.events[-MAX_MEMORY_EVENTS:]
            
            # Also append to global log
            append_event_log(full_evt)

    def update(self, event: str, tab: Dict):
        intent = tab.get("intent", {})
        if intent.get("action") == "searching" and intent.get("subject"):
            q = intent["subject"]
            if not self.search_queries or self.search_queries[-1] != q:
                self.search_queries.append(q)
                if len(self.search_queries) > 20:
                    self.search_queries = self.search_queries[-20:]
        if intent.get("action") == "searching":
            self.current_task = f"Searching: {intent.get('subject', '')}"
        elif tab.get("page_type") == "shopping":
            self.current_task = f"Shopping: {intent.get('subject', tab.get('domain', ''))}"
        elif tab.get("page_type") == "ai_chat":
            self.current_task = f"AI Chat: {tab.get('domain', '')}"
        elif tab.get("page_type") == "learning":
            self.current_task = f"Learning: {intent.get('subject', '')}"
        elif tab.get("page_type") == "video" and intent.get("action") == "watching_video":
            self.current_task = f"Video: {intent.get('subject', '')}"

        d = tab.get("domain", "")
        if d and d not in self.task_domains[-5:]:
            self.task_domains.append(d)
            if len(self.task_domains) > 30:
                self.task_domains = self.task_domains[-30:]

        entry = {
            "time": _iso(),
            "event": event,
            "tab_id": tab.get("id"),
            "page_type": tab.get("page_type"),
            "title": tab.get("title", "")[:80],
            "domain": d,
            "url": tab.get("url", "")[:200],
            "intent": intent,
            "content": tab.get("content", "")[:400],
        }
        self.events.append(entry)
        if len(self.events) > MAX_MEMORY_EVENTS:
            self.events = self.events[-MAX_MEMORY_EVENTS:]

    def to_memory(self, active_tabs: List[Dict]) -> Dict:
        tabs_summary = []
        for t in active_tabs:
            ts = {
                "title": t.get("title", "")[:80],
                "domain": t.get("domain"),
                "url": t.get("url", "")[:200],
                "page_type": t.get("page_type"),
                "intent": t.get("intent", {}),
            }
            if t.get("content"):
                ts["content"] = t["content"][:300]
            if t.get("prices"):
                ts["prices"] = t["prices"][:6]
            if t.get("products"):
                ts["products"] = t["products"][:5]
            tabs_summary.append(ts)

        return OrderedDict([
            ("generated_at", _iso()),
            ("current_task", self.current_task),
            ("recent_searches", self.search_queries[-8:]),
            ("open_tabs_count", len(active_tabs)),
            ("open_tabs", tabs_summary),
            ("recent_activity", self.events[-20:]),
            ("visited_domains", list(dict.fromkeys(self.task_domains[-15:]))),
            ("current_window", self.current_window),
        ])


# ═══════════════════════════════════════════════════════════════════════════
#  PERSISTENCE
# ═══════════════════════════════════════════════════════════════════════════
def save_memory(memory: Dict, path: str = MEMORY_FILE):
    global _latest_memory
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(memory, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    with _memory_lock:
        _latest_memory = memory


def append_event_log(entry: Dict, path: str = EVENT_LOG):
    global _latest_events
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    with _memory_lock:
        _latest_events.append(entry)
        if len(_latest_events) > 100:
            _latest_events = _latest_events[-100:]
    # Notify callbacks
    for cb in _event_callbacks:
        try:
            cb(entry)
        except:
            pass


# ═══════════════════════════════════════════════════════════════════════════
#  PUBLIC API
# ═══════════════════════════════════════════════════════════════════════════
def get_memory() -> Dict:
    """Get the latest memory snapshot."""
    with _memory_lock:
        if _latest_memory:
            return _latest_memory
    # Fallback: read from local file, then hack folder
    for path in (MEMORY_FILE, HACK_MEMORY_FILE):
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if data.get("open_tabs"):  # only use if it has actual data
                    return data
            except:
                pass
    return {"generated_at": _iso(), "current_task": "", "recent_searches": [],
            "open_tabs_count": 0, "open_tabs": [], "recent_activity": [],
            "visited_domains": []}


def get_recent_events(n: int = 50) -> List[Dict]:
    """Get recent activity events."""
    with _memory_lock:
        if _latest_events:
            return _latest_events[-n:]
    # Fallback: read from local file, then hack folder
    for path in (EVENT_LOG, HACK_EVENT_LOG):
        if os.path.exists(path):
            try:
                events = []
                with open(path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line:
                            events.append(json.loads(line))
                if events:
                    return events[-n:]
            except:
                pass
    return []


def register_event_callback(cb: Callable):
    """Register a callback for real-time event notifications."""
    _event_callbacks.append(cb)


def is_tracking() -> bool:
    return _tracker_running


# ═══════════════════════════════════════════════════════════════════════════
#  TRACKING LOOP (runs in background thread)
# ═══════════════════════════════════════════════════════════════════════════
def _tracking_loop(fetch: Callable[[], List[Dict]]):
    global _tracker_running
    session = SessionState()
    
    # Store session globally for desktop callback access? 
    # Better: define callback here
    
    def on_desktop_event(evt):
        session.update_desktop(evt)

    if _desktop_tracker:
        _desktop_tracker._on_event = on_desktop_event

    prev: Dict[str, Dict] = {}

    while _tracker_running:
        try:
            cur_list = fetch()
        except:
            time.sleep(POLL_INTERVAL)
            continue

        cur = {t["id"]: t for t in cur_list}

        for tid, tab in cur.items():
            if tid not in prev:
                session.update("OPENED", tab)
                append_event_log(session.events[-1])
                continue

            old = prev[tid]
            ch = []
            if old.get("url") != tab.get("url"):
                ch.append("url")
            if old.get("title") != tab.get("title"):
                ch.append("title")
            if old.get("content_hash") != tab.get("content_hash"):
                ch.append("content")
            if abs(old.get("scroll_pct", 0) - tab.get("scroll_pct", 0)) > 10:
                ch.append("scroll")

            if ch:
                evt = "SCROLL" if ch == ["scroll"] else "UPDATED"
                session.update(evt, tab)
                append_event_log(session.events[-1])

        for tid, tab in prev.items():
            if tid not in cur:
                session.update("CLOSED", tab)
                append_event_log(session.events[-1])

        save_memory(session.to_memory(list(cur.values())))
        prev = cur
        time.sleep(POLL_INTERVAL)


def start_tracking():
    """Start the browser tracker in a background thread."""
    global _tracker_thread, _tracker_running

    if _tracker_running:
        return {"status": "already_running"}

    if not ensure_browser():
        return {"status": "error", "message": "Chrome/Edge not found. Please install and try again."}

    def _run():
        global _tracker_running, _desktop_tracker
        try:
            # Start desktop tracker
            if sys.platform == "win32":
                try:
                    # Initialize with dummy callback, will be replaced in loop
                    _desktop_tracker = desktop.WindowTracker(lambda e: None)
                    _desktop_tracker.start()
                except Exception as e:
                    print(f"Failed to start desktop tracker: {e}")

            # Initialize Playwright inside the thread to avoid asyncio loop conflict
            result = create_pw_fetcher()
            if not result:
                print("❌ Playwright initialization failed in background thread.")
                return

            fetch, cleanup = result
            try:
                _tracking_loop(fetch)
            finally:
                cleanup()
                if _desktop_tracker:
                    _desktop_tracker.stop()
        except Exception as e:
            print(f"Tracker error: {e}")
        finally:
            _tracker_running = False

    _tracker_running = True
    _tracker_thread = threading.Thread(target=_run, daemon=True)
    _tracker_thread.start()
    return {"status": "started"}


def stop_tracking():
    """Stop the background tracker."""
    global _tracker_running, _desktop_tracker
    _tracker_running = False
    if _desktop_tracker:
        _desktop_tracker.stop()
        _desktop_tracker = None
    return {"status": "stopped"}
