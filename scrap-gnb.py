"""
scrap-gnb.py - Banco GNB benefits (https://www.beneficiosbancognb.com.py/v2/beneficios)

The site is a single-page app: the HTML is an empty shell and every card comes
from the site's own JSON calls (benefits?pageSize=20..., categories, labels).
Instead of guessing those API URLs, this scraper opens the real page in a
browser (Playwright), clicks each of the 3 main tiles
    Todas  |  Días GNB  |  Cuotas sin intereses
scrolls until everything is loaded, and records the JSON the page itself
receives. Each benefit is then turned into the normalized row used by all the
other scrapers (promo_common.py). For every benefit it then opens the business'
detail page (/v2/beneficios/categorias/<id>) to read the full conditions.

Requires:  pip install playwright pypdf && playwright install chromium
First run: look at gnb_debug/ (captured API calls + raw samples). If a field
is misread, that folder is all that is needed to adjust it.
"""
import hashlib
import html as htmllib
import io
import json
import logging
import os
import random
import re
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse

import pypdf

from promo_common import (
    ANALYSIS_TEXT_MAX,
    build_row,
    print_summary,
    write_rows,
)

logging.getLogger("pypdf").setLevel(logging.ERROR)

# --- Configuration -----------------------------------------------------------
INSTITUTION_NAME = "Banco GNB"
BASE_URL = "https://www.beneficiosbancognb.com.py"
START_URL = f"{BASE_URL}/v2/beneficios"
CSV_FILENAME = "csv-gnb_promociones.csv"
DEBUG_DIR = "gnb_debug"

# The 3 main parts of the site: (name used in the CSV, regex of the tile text)
SECTIONS = [
    ("Todas", r"^\s*todas\s*$"),
    ("Días GNB", r"d[ií]as\s*gnb"),
    ("Cuotas sin intereses", r"cuotas\s*sin\s*inter"),
]

HEADLESS = False         # a visible window is far less likely to be blocked than headless mode
BROWSER_CHANNEL = "chrome"   # use the Chrome installed on this PC ("" = Playwright's bundled Chromium)
TILE_WAIT_MS = 20000     # how long to wait for the 3 main tiles to appear on the home page

# Direct URLs of the main parts, when known. A part with no URL here is reached by
# clicking its tile (or by finding its link on the home page).
SECTION_URLS = {
    "Todas": f"{BASE_URL}/v2/beneficios/categorias",
}
SKIP_EXPIRED = True      # "current promotions" only: drop offers whose end date has passed
FETCH_DETAILS = True     # open each business' detail page (.../v2/beneficios/categorias/<id>) for its full conditions
FETCH_PDFS = True        # read the "bases y condiciones" PDF of each benefit (validity, days, terms)
DETAIL_URL_TEMPLATE = BASE_URL + "/v2/beneficios/categorias/{id}"
DETAIL_WAIT_MS = 5000    # max wait for a detail page's data to arrive
DETAIL_TEXT_MAX = 3000   # characters of rendered detail-page text kept as a fallback for the terms

MAX_ROUNDS = 80          # max scroll / "load more" rounds per section
STABLE_ROUNDS = 3        # stop after this many rounds without new benefits
WAIT_MS = 1500           # wait after each scroll for the next batch to arrive
MIN_DELAY, MAX_DELAY = 0.5, 1.5   # pause between PDF downloads

# --- Field recognition (names are matched accent- and case-insensitively) ----
NAME_KEYS = ["nombre", "name", "titulo", "title", "comercio", "commerce", "empresa",
             "merchant", "business", "razonsocial"]
DESC_KEY_RE = re.compile(
    r"descripcion|description|detalle|detail|resumen|summary|subtitulo|subtitle|"
    r"texto|text|bajada|beneficio|benefit|promocion|oferta|leyenda")
TERMS_KEY_RE = re.compile(r"condicion|legal|termino|bases|tyc")
START_KEY_RE = re.compile(r"inicio|desde|start|from|begin")
END_KEY_RE = re.compile(r"fin\b|final|hasta|end|until|expir|venc")
URL_KEY_RE = re.compile(r"^(url|link|href|permalink)$")
PERCENT_KEY_RE = re.compile(r"descuento|discount|porcentaje|percent|reintegro|cashback")
CUOTAS_KEY_RE = re.compile(r"cuota|installment")
ID_KEYS = ("id", "idbeneficio", "benefitid", "codigo", "code")
SKIP_KEY_RE = re.compile(
    r"^(?:id|uuid|guid|slug|orden|order|position|posicion|status|estado|activo|active|"
    r"views?|vistas|visitas|mostviewed|latitud\w*|longitud\w*|lat|lng|priority|prioridad|"
    r"version|created\w*|updated\w*|published\w*|color\w*|icon\w*|logo\w*|image\w*|"
    r"imagen\w*|img\w*|foto\w*|banner\w*|thumbnail\w*)$|.+id$")
DATE_VALUE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ].*)?$|^\d{1,2}/\d{1,2}/\d{4}$")
IMAGE_RE = re.compile(r"\.(?:jpe?g|png|gif|webp|svg|ico)(?:\?|$)", re.I)
PDF_RE = re.compile(r"[^\s\"'<>]+\.pdf", re.I)


# --- Small helpers -------------------------------------------------------------
def kfold(text):
    import unicodedata
    text = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def clean_value(value):
    """Strips HTML tags/entities and collapses whitespace."""
    text = htmllib.unescape(re.sub(r"<[^>]+>", " ", str(value)))
    return re.sub(r"\s+", " ", text).strip()


def humanize(key):
    return re.sub(r"[_\-]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", str(key))).strip().capitalize()


def to_iso(value):
    value = str(value)
    if re.match(r"^\d{4}-\d{2}-\d{2}", value):
        return value[:10]
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", value)
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else ""


def walk(node, path=()):
    """Yields (path, primitive_value) for every leaf of a JSON structure."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from walk(value, path + (str(key),))
    elif isinstance(node, list):
        for value in node:
            yield from walk(value, path)
    else:
        yield path, node


def number_text(value):
    return str(int(value)) if float(value).is_integer() else str(value)


# --- JSON -> benefit items --------------------------------------------------------
def classify(url):
    path = urlparse(url).path.lower()
    if re.search(r"/categor", path):
        return "categories"
    if re.search(r"/label|/etiqueta", path):
        return "labels"
    if re.search(r"/benefit|/beneficio", path):
        return "benefits"
    return "other"


def looks_like_item(d):
    return isinstance(d, dict) and any(kfold(k) in NAME_KEYS for k in d)


def extract_items(data):
    """Largest list of benefit-like dicts inside a response (or the object itself)."""
    best = []

    def search(node, depth=0):
        nonlocal best
        if depth > 5:
            return
        if isinstance(node, list):
            dicts = [x for x in node if isinstance(x, dict)]
            if dicts and sum(looks_like_item(x) for x in dicts) >= len(dicts) * 0.6 and len(dicts) > len(best):
                best = dicts
            for x in node:
                search(x, depth + 1)
        elif isinstance(node, dict):
            for v in node.values():
                search(v, depth + 1)

    search(data)
    if not best and looks_like_item(data):
        best = [data]
    return best


def build_lookup(data):
    """{id: name} from a categories / labels response."""
    lookup = {}
    for item in extract_items(data):
        name = next((clean_value(item[k]) for k in item if kfold(k) in NAME_KEYS and item[k]), "")
        for k in item:
            if kfold(k) in ID_KEYS and name:
                lookup[str(item[k])] = name
                break
    return lookup


def item_key(raw):
    for k, v in raw.items():
        if kfold(k) in ID_KEYS and v not in (None, ""):
            return str(v)
    blob = json.dumps(raw, sort_keys=True, ensure_ascii=False)
    return "h" + hashlib.md5(blob.encode("utf-8")).hexdigest()[:12]


def normalize_item(raw, lookups):
    """
    Turns one raw benefit (any JSON layout) into:
    id, name, offer_parts, terms, valid_from, valid_until, pdfs, url.
    """
    name_candidates, desc, other, terms, pdfs = [], [], [], [], []
    valid_from = valid_until = detail_url = item_id = ""

    for path, value in walk(raw):
        if value is None or isinstance(value, bool) or not path:
            continue
        key = kfold(path[-1])
        full = ".".join(kfold(p) for p in path)

        if len(path) == 1 and key in ID_KEYS and not item_id:
            item_id = str(value)

        # numeric ids of categories / labels -> readable names
        if isinstance(value, (int, float)) and re.search(r"categor|label|etiqueta", full):
            kind = "categories" if "categor" in full else "labels"
            resolved = lookups[kind].get(number_text(value))
            if resolved:
                other.append(f"{'Categoría' if kind == 'categories' else 'Etiqueta'}: {resolved}")
            continue
        if isinstance(value, (int, float)):
            if PERCENT_KEY_RE.search(key) and 0 < value <= 100:
                other.append(f"Descuento: {number_text(value)}%")
            elif CUOTAS_KEY_RE.search(key) and 1 < value <= 60:
                other.append(f"{number_text(value)} cuotas")
            continue

        text = clean_value(value)
        if not text:
            continue

        for m in PDF_RE.finditer(text):
            pdfs.append(urljoin(BASE_URL + "/", m.group(0)))
        if PDF_RE.search(text) and len(text) < 300:
            continue
        if IMAGE_RE.search(text) and len(text) < 300:
            continue
        if URL_KEY_RE.match(key) and text.startswith(("/", "http")):
            detail_url = detail_url or urljoin(BASE_URL + "/", text)
            continue
        if DATE_VALUE_RE.match(text):
            if START_KEY_RE.search(key):
                valid_from = valid_from or to_iso(text)
            elif END_KEY_RE.search(key):
                valid_until = valid_until or to_iso(text)
            continue
        if SKIP_KEY_RE.match(key):
            continue
        if TERMS_KEY_RE.search(key):
            terms.append(text)
            continue

        in_category = re.search(r"categor|label|etiqueta", full)
        if not in_category and key in NAME_KEYS:
            name_candidates.append((len(path), NAME_KEYS.index(key), text))
            continue
        if in_category:
            other.append(f"{'Categoría' if 'categor' in full else 'Etiqueta'}: {text}")
        elif DESC_KEY_RE.search(key):
            desc.append(text)
        elif len(text) <= 300:
            other.append(f"{humanize(path[-1])}: {text}")

    name = min(name_candidates)[2] if name_candidates else "Unnamed"
    offer_parts = []
    for part in desc + other:
        if part not in offer_parts:
            offer_parts.append(part)
    if valid_from and valid_until:
        offer_parts.append(f"Vigencia: desde {valid_from} hasta {valid_until}")
    elif valid_until:
        offer_parts.append(f"Vigencia: hasta {valid_until}")
    elif valid_from:
        offer_parts.append(f"Vigencia: desde {valid_from}")

    return {
        "id": item_id, "name": name, "offer_parts": offer_parts,
        "terms": " | ".join(dict.fromkeys(terms)), "pdfs": list(dict.fromkeys(pdfs)),
        "url": detail_url,
    }


# --- Network capture ---------------------------------------------------------------
class Capture:
    """Records the JSON the page receives, filed under the section being browsed."""

    def __init__(self):
        self.section = None
        self.items = {name: {} for name, _ in SECTIONS}   # section -> {item_key: raw}
        self.dom_cards = {}                               # section -> fallback cards
        self.lookups = {"categories": {}, "labels": {}}
        self.calls = []                                   # (section, status, kind, url, keys)
        self.dom_links = {}                               # section -> [{href, text}] of detail links
        self.detail_id = None                             # set while a detail page is being loaded
        self.detail_raw = None                            # JSON of that detail page
        self.all_calls = []                               # every xhr/fetch/document response
        self.problems = []                                # console errors, page errors, failed requests

    def on_any_response(self, response):
        try:
            rtype = response.request.resource_type
            if rtype in ("xhr", "fetch", "document") and len(self.all_calls) < 1500:
                self.all_calls.append((self.section or "-", response.status, rtype,
                                       response.headers.get("content-type", ""), response.url))
        except Exception:
            pass

    def on_console(self, message):
        if message.type == "error" and len(self.problems) < 100:
            self.problems.append(f"console error: {message.text[:200]}")

    def on_page_error(self, error):
        if len(self.problems) < 100:
            self.problems.append(f"page error: {str(error)[:200]}")

    def on_request_failed(self, request):
        if len(self.problems) < 100:
            self.problems.append(f"request failed: {request.url[:160]} ({request.failure})")

    def on_response(self, response):
        try:
            if response.request.resource_type not in ("xhr", "fetch"):
                return
            if "json" not in (response.headers.get("content-type") or ""):
                return
            data = response.json()
        except Exception:
            return

        kind = classify(response.url)
        keys = list(data.keys())[:8] if isinstance(data, dict) else f"list[{len(data)}]"
        self.calls.append((self.section or "-", response.status, kind, response.url, keys))

        if kind in ("categories", "labels"):
            self.lookups[kind].update(build_lookup(data))
        elif kind == "benefits" and self.detail_id:
            for raw in extract_items(data):
                if item_key(raw) == self.detail_id or urlparse(response.url).path.rstrip("/").endswith("/" + self.detail_id):
                    self.detail_raw = {**(self.detail_raw or {}), **raw}
        elif kind == "benefits" and self.section:
            for raw in extract_items(data):
                self.items[self.section].setdefault(item_key(raw), raw)


# --- Browser navigation ---------------------------------------------------------------
LOAD_MORE_RE = re.compile(r"(ver|cargar|mostrar)\s+m[aá]s|m[aá]s\s+(beneficios|resultados)", re.I)
NEXT_PAGE_RE = re.compile(r"^(siguiente|next|›|»|>)$", re.I)

SCROLL_JS = """
() => {
  const targets = [document.scrollingElement || document.documentElement];
  document.querySelectorAll('*').forEach(e => {
    const s = getComputedStyle(e).overflowY;
    if ((s === 'auto' || s === 'scroll') && e.scrollHeight > e.clientHeight + 50) targets.push(e);
  });
  targets.forEach(t => { t.scrollTop = t.scrollHeight; });
  return targets.length;
}
"""

ALL_LINKS_JS = """
() => Array.from(document.querySelectorAll('a[href], [routerlink], [ng-reflect-router-link]')).map(a => ({
  href: a.getAttribute('href') || a.getAttribute('routerlink') || a.getAttribute('ng-reflect-router-link') || '',
  text: ((a.innerText || '') + ' ' + Array.from(a.querySelectorAll('img')).map(i => i.alt || '').join(' ')).trim()
}))
"""

DETAIL_LINKS_JS = """
() => Array.from(document.querySelectorAll('a[href*="/categorias/"]'))
  .map(a => ({href: a.getAttribute('href'), text: a.innerText.trim()}))
  .filter(x => /\\/categorias\\/\\d+/.test(x.href))
"""

DOM_CARDS_JS = """
() => Array.from(document.querySelectorAll('a[href]'))
  .filter(a => a.querySelector('img') && a.innerText.trim().length > 3)
  .map(a => ({href: a.getAttribute('href'), text: a.innerText.trim()}))
"""


def settle(page, quiet_ms=6000):
    """
    Gives the page time to render. This site keeps making background calls and
    never goes network-idle, so idleness is only a bonus (capped), never required.
    """
    try:
        page.wait_for_load_state("networkidle", timeout=quiet_ms)
    except Exception:
        pass
    page.wait_for_timeout(1000)


def goto(page, url, timeout=45000, quiet_ms=6000):
    """Navigate and carry on even if the page does not finish loading cleanly."""
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    except Exception as e:
        print(f"    [!] Navigation to {url} did not finish cleanly "
              f"({type(e).__name__}); continuing with what loaded.")
    if quiet_ms:
        settle(page, quiet_ms)


def find_tile(page, pattern):
    """Looks for the tile in the page and in every iframe."""
    rx = re.compile(pattern, re.I)
    for frame in page.frames:
        for locator in (frame.get_by_role("link", name=rx), frame.get_by_text(rx)):
            try:
                if locator.count() > 0:
                    return locator.first
            except Exception:
                continue
    return None


def wait_for_tile(page, pattern):
    waited = 0
    while waited < TILE_WAIT_MS:
        tile = find_tile(page, pattern)
        if tile is not None:
            return tile
        page.wait_for_timeout(500)
        waited += 500
    return None


def find_section_link(page, pattern):
    """Fallback: a link on the home page whose text, image alt or URL matches the section."""
    rx = re.compile(pattern.strip("^$").replace(r"\s*$", "").replace(r"^\s*", ""), re.I)
    try:
        links = page.evaluate(ALL_LINKS_JS)
    except Exception:
        return None
    for link in links:
        href = (link.get("href") or "").strip()
        if href and not href.startswith(("#", "javascript:")) and (rx.search(link.get("text", "")) or rx.search(href)):
            return urljoin(START_URL, href)
    return None


def snapshot_page(page, tag):
    """Screenshot + HTML + links of the current page, to see what the browser really got."""
    os.makedirs(DEBUG_DIR, exist_ok=True)
    base = os.path.join(DEBUG_DIR, tag)
    try:
        page.screenshot(path=base + ".png", full_page=True)
    except Exception as e:
        print(f"    [i] screenshot failed: {e}")
    try:
        with open(base + ".html", "w", encoding="utf-8") as f:
            f.write(page.content())
    except Exception:
        pass
    try:
        links = page.evaluate(ALL_LINKS_JS)
        with open(base + "_links.txt", "w", encoding="utf-8") as f:
            for link in links[:400]:
                f.write(f"{link.get('href')}\t{link.get('text', '')[:80]!r}\n")
    except Exception:
        links = []
    try:
        text = re.sub(r"\s+", " ", page.inner_text("body")).strip()[:300]
    except Exception:
        text = ""
    print(f"    [i] Snapshot saved as {DEBUG_DIR}/{tag}.*  ({len(links)} links). Visible text: {text!r}")


def click_if_visible(locator):
    try:
        if locator.count() > 0 and locator.first.is_visible():
            locator.first.click(timeout=3000)
            return True
    except Exception:
        pass
    return False


def load_everything(page, capture, section):
    """Scrolls / presses 'load more' / 'next' until no new benefits appear."""
    last, stable = -1, 0
    for round_number in range(1, MAX_ROUNDS + 1):
        page.evaluate(SCROLL_JS)
        clicked = click_if_visible(page.get_by_role("button", name=LOAD_MORE_RE)) \
            or click_if_visible(page.get_by_role("link", name=LOAD_MORE_RE)) \
            or click_if_visible(page.get_by_role("link", name=NEXT_PAGE_RE)) \
            or click_if_visible(page.get_by_role("button", name=NEXT_PAGE_RE))
        page.wait_for_timeout(WAIT_MS)
        count = len(capture.items[section])
        stable = stable + 1 if count == last else 0
        last = count
        if round_number % 5 == 0:
            print(f"    ... round {round_number}: {count} benefits so far{' (clicked a button)' if clicked else ''}")
        if stable >= STABLE_ROUNDS:
            break
    return last


def crawl_section(page, capture, name, pattern, section_urls, first_visit):
    """Loads one main part of the site. Returns True once the home page has been diagnosed."""
    capture.section = None
    direct = SECTION_URLS.get(name)
    tile, target = None, direct

    if not direct or first_visit:
        goto(page, START_URL)
        if first_visit:
            snapshot_page(page, "home")
        if not direct:
            tile = wait_for_tile(page, pattern)
            if tile is None:
                target = find_section_link(page, pattern)

    if not (direct or tile or target):
        print(f"    [!] Could not find '{name}' on {START_URL} (no tile, no link). "
              f"See {DEBUG_DIR}/home.png and home_links.txt; or set its URL in SECTION_URLS.")
        return

    capture.section = name
    if tile is not None:
        tile.click()
        settle(page)
    else:
        goto(page, target)
    page.wait_for_timeout(WAIT_MS)
    section_urls[name] = page.url
    print(f"    -> {page.url}")

    total = load_everything(page, capture, name)
    print(f"    [✓] {total} benefits captured from the API")
    capture.dom_links[name] = page.evaluate(DETAIL_LINKS_JS)

    if not capture.items[name]:
        snapshot_page(page, "section_" + kfold(name).replace(" ", "_"))
        cards = page.evaluate(DOM_CARDS_JS)
        capture.dom_cards[name] = cards
        print(f"    [!] No API data captured; DOM fallback found {len(cards)} cards.")


def crawl(page, capture):
    section_urls = {}
    first_visit = True
    for name, pattern in SECTIONS:
        print(f"\n[*] Section: {name}")
        try:
            crawl_section(page, capture, name, pattern, section_urls, first_visit)
        except Exception as e:
            print(f"    [!] Section '{name}' failed: {type(e).__name__}: {str(e)[:200]}")
            try:
                snapshot_page(page, "error_" + kfold(name).replace(" ", "_"))
            except Exception:
                pass
        first_visit = False
        capture.section = None
    return section_urls


# --- PDFs ----------------------------------------------------------------------------
def extract_pdf_text(pdf_bytes, max_chars=ANALYSIS_TEXT_MAX):
    try:
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes), strict=False)
        text = ""
        for page in reader.pages:
            text += (page.extract_text() or "") + " "
            if len(text) >= max_chars:
                break
        text = re.sub(r"\s+", " ", text).strip()
        return (text[:max_chars], "ok") if text else ("", "empty_text (no text layer in PDF)")
    except Exception as e:
        return "", f"error: parsing PDF: {e}"


def fetch_pdf_text(context, url, cache):
    if url in cache:
        return cache[url]
    time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    try:
        response = context.request.get(url, timeout=30000)
        result = extract_pdf_text(response.body()) if response.ok else ("", f"error: HTTP {response.status} fetching PDF")
    except Exception as e:
        result = ("", f"error: fetching PDF: {e}")
    cache[url] = result
    return result


# --- Detail pages (.../v2/beneficios/categorias/<id>) -----------------------------------
def resolve_detail_id(api_id, name, capture):
    """
    The id in the detail URL is normally the benefit's API id. When the cards
    on the page link to detail pages, those links are the ground truth: use
    them to confirm the id (or to find it by business name).
    """
    link_ids, by_name = set(), {}
    for links in capture.dom_links.values():
        for link in links:
            m = re.search(r"/categorias/(\d+)", link["href"])
            if m:
                link_ids.add(m.group(1))
                first_line = kfold(link["text"].splitlines()[0]) if link["text"] else ""
                if first_line:
                    by_name.setdefault(first_line, m.group(1))
    if api_id and (not link_ids or api_id in link_ids):
        return api_id
    wanted = kfold(name).strip()
    if wanted in by_name:
        return by_name[wanted]
    for text, found in by_name.items():
        if wanted and (wanted in text or text in wanted):
            return found
    return api_id


def fetch_detail(page, capture, detail_id, name):
    """Opens one detail page. Returns {raw, text, pdfs, status}."""
    url = DETAIL_URL_TEMPLATE.format(id=detail_id)
    capture.detail_id, capture.detail_raw = str(detail_id), None
    result = {"raw": None, "text": "", "pdfs": [], "status": "ok", "url": url}
    try:
        goto(page, url, timeout=30000, quiet_ms=0)
        waited = 0
        while waited < DETAIL_WAIT_MS:        # stop as soon as the data or the business name shows up
            page.wait_for_timeout(300)
            waited += 300
            if capture.detail_raw is not None:
                break
            try:
                if name and kfold(name).strip() in kfold(page.inner_text("body")):
                    break
            except Exception:
                pass
        page.wait_for_timeout(500)
        body = page.inner_text("body")
        hrefs = page.eval_on_selector_all(
            'a[href*=".pdf"]', "els => els.map(e => e.getAttribute('href'))")
        result["pdfs"] = [urljoin(BASE_URL + "/", h) for h in hrefs if h]
        result["raw"] = capture.detail_raw

        position = kfold(body).find(kfold(name).strip()) if name else -1
        if name and position < 0 and not capture.detail_raw:
            result["status"] = f"detail_issue: page {detail_id} does not show '{name}' (wrong id?)"
        else:
            text = body[position:] if position >= 0 else body
            result["text"] = re.sub(r"\s+", " ", text).strip()[:DETAIL_TEXT_MAX]
    except Exception as e:
        result["status"] = f"detail_issue: {e}"
    finally:
        capture.detail_id = None
    time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    return result


# --- Rows ----------------------------------------------------------------------------
def merge_sections(capture):
    """One entry per benefit, with every main section it appears in."""
    merged = {}
    for name, _ in SECTIONS:
        for key, raw in capture.items[name].items():
            entry = merged.setdefault(key, {"raw": raw, "sections": [], "dom": False})
            entry["sections"].append(name)
        for card in capture.dom_cards.get(name, []):
            lines = [ln.strip() for ln in card["text"].splitlines() if ln.strip()]
            raw = {"name": lines[0], "description": " ".join(lines[1:]), "url": card["href"]}
            entry = merged.setdefault("dom:" + item_key(raw), {"raw": raw, "sections": [], "dom": True})
            entry["sections"].append(name)
    return merged


def build_rows(page, context, capture, section_urls):
    merged = merge_sections(capture)
    today = datetime.now().strftime("%Y-%m-%d")
    pdf_cache, rows, expired, detail_problems = {}, [], 0, []
    print(f"\n[*] {len(merged)} unique benefits across the sections. Building rows...")
    saved_samples = 0

    for index, (key, entry) in enumerate(merged.items(), 1):
        raw = entry["raw"]
        info = normalize_item(raw, capture.lookups)

        # 1. Detail page of the business (full conditions)
        detail, detail_url = None, ""
        api_id = info["id"] if re.fullmatch(r"\d+", info["id"] or "") else ""
        if not api_id and entry["dom"]:
            m = re.search(r"/categorias/(\d+)", info["url"] or "")
            api_id = m.group(1) if m else ""
        detail_id = resolve_detail_id(api_id, info["name"], capture) if api_id or entry["dom"] else ""
        if detail_id:
            detail_url = DETAIL_URL_TEMPLATE.format(id=detail_id)
        if FETCH_DETAILS and detail_id and page is not None:
            detail = fetch_detail(page, capture, detail_id, info["name"])
            if detail["raw"]:
                info = normalize_item({**raw, **detail["raw"]}, capture.lookups)
            if detail["status"] != "ok":
                detail_problems.append((info["name"], detail_id, detail["status"]))
            elif saved_samples < 2:
                saved_samples += 1
                os.makedirs(DEBUG_DIR, exist_ok=True)
                with open(os.path.join(DEBUG_DIR, f"detail_{detail_id}.json"), "w", encoding="utf-8") as f:
                    json.dump({"url": detail["url"], "json": detail["raw"], "text": detail["text"],
                               "pdfs": detail["pdfs"]}, f, ensure_ascii=False, indent=2)

        offer_text = " | ".join(info["offer_parts"])
        terms_text, status = info["terms"], "ok"
        pdfs = list(dict.fromkeys(info["pdfs"] + (detail["pdfs"] if detail else [])))

        # Section fallback: a benefit labelled "Días GNB" / "Cuotas sin intereses" in its own
        # JSON belongs to that part even if its tile could not be opened
        label_text = " ".join(p for p in info["offer_parts"] if p.startswith("Etiqueta:"))
        for section_name, section_pattern in SECTIONS[1:]:
            if section_name not in entry["sections"] and re.search(section_pattern, label_text, re.I):
                entry["sections"].append(section_name)
        order = [n for n, _ in SECTIONS]
        entry["sections"].sort(key=order.index)

        # 2. "Bases y condiciones" PDF
        if FETCH_PDFS and pdfs and context is not None:
            pdf_text, pdf_status = fetch_pdf_text(context, pdfs[0], pdf_cache)
            if pdf_text:
                terms_text = (terms_text + " | " if terms_text else "") + pdf_text
            else:
                status = f"pdf_issue: {pdf_status}"

        # 3. Rendered detail text only when nothing better was found
        if detail and detail["text"] and not terms_text:
            terms_text = detail["text"]
        if detail and detail["status"] != "ok":
            status = detail["status"]
        if not (offer_text or terms_text):
            status = "empty_text"

        first_section = entry["sections"][0]
        row = build_row(
            institution=INSTITUTION_NAME,
            section="; ".join(entry["sections"]),
            business=info["name"],
            source_url=detail_url or info["url"] or section_urls.get(first_section, START_URL),
            source_type="dom" if entry["dom"] else "api",
            offer_text=offer_text,
            terms_text=terms_text,
            source_id=detail_id or info["id"] or key,
            status=status,
        )
        if SKIP_EXPIRED and row["Valid Until"] and row["Valid Until"] < today:
            expired += 1
            continue
        rows.append(row)
        if index % 25 == 0:
            print(f"    ... {index}/{len(merged)}")

    if expired:
        print(f"[i] {expired} expired benefits skipped (SKIP_EXPIRED = True).")
    if detail_problems:
        print(f"[!] {len(detail_problems)} detail pages had problems, for example:")
        for name, detail_id, problem in detail_problems[:3]:
            print(f"    - {name} (id {detail_id}): {problem}")
    return rows


# --- Debug output ------------------------------------------------------------------------
def write_debug(capture):
    os.makedirs(DEBUG_DIR, exist_ok=True)
    with open(os.path.join(DEBUG_DIR, "api_calls.txt"), "w", encoding="utf-8") as f:
        f.write("=== JSON responses recognised by the scraper ===\n")
        for section, status, kind, url, keys in capture.calls:
            f.write(f"[{section}] {status} {kind:<10} {url}   keys={keys}\n")
        f.write("\n=== ALL xhr / fetch / document responses ===\n")
        for section, status, rtype, ctype, url in capture.all_calls:
            f.write(f"[{section}] {status} {rtype:<8} {ctype[:30]:<30} {url}\n")
        f.write("\n=== Console errors / page errors / failed requests ===\n")
        for problem in capture.problems:
            f.write(problem + "\n")
    for name, _ in SECTIONS:
        sample = list(capture.items[name].values())[:5]
        if sample:
            path = os.path.join(DEBUG_DIR, f"sample_{kfold(name).replace(' ', '_')}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(sample, f, ensure_ascii=False, indent=2)
    print(f"[i] Debug files written to {DEBUG_DIR}/ (api_calls.txt, home.png, sample_*.json)")


# --- Main ------------------------------------------------------------------------------
def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("[-] Playwright is required: pip install playwright && playwright install chromium")
        return

    capture = Capture()
    rows = []
    with sync_playwright() as p:
        launch_args = ["--disable-blink-features=AutomationControlled"]
        try:
            if BROWSER_CHANNEL:
                browser = p.chromium.launch(channel=BROWSER_CHANNEL, headless=HEADLESS, args=launch_args)
            else:
                browser = p.chromium.launch(headless=HEADLESS, args=launch_args)
        except Exception as e:
            print(f"[!] Could not start '{BROWSER_CHANNEL}' ({str(e)[:120]}); using Playwright's Chromium.")
            browser = p.chromium.launch(headless=HEADLESS, args=launch_args)
        context = browser.new_context(locale="es-PY", viewport={"width": 1366, "height": 900})
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        page = context.new_page()
        page.on("response", capture.on_response)
        page.on("response", capture.on_any_response)
        page.on("console", capture.on_console)
        page.on("pageerror", capture.on_page_error)
        page.on("requestfailed", capture.on_request_failed)

        section_urls = {}
        try:
            section_urls = crawl(page, capture)
            if any(capture.items[n] for n, _ in SECTIONS) or capture.dom_cards:
                rows = build_rows(page, context, capture, section_urls)
        except KeyboardInterrupt:
            print("\n[!] Interrupted; exporting what was collected so far.")
        finally:
            write_debug(capture)
            browser.close()

    seen_api = sorted({url.split("?")[0] for _, _, kind, url, _ in capture.calls if kind != "other"})
    print("[i] API endpoints seen: " + (", ".join(seen_api) if seen_api else "none"))
    if not capture.calls:
        print("[!] The page made no JSON calls. Open gnb_debug/home.png: if it is blank or shows "
              "a block/consent page, the site is not loading for the automated browser.")

    if rows:
        print(f"\n[*] Exporting normalized dataset to: {CSV_FILENAME}")
        write_rows(CSV_FILENAME, rows)
        print_summary(rows)
        print(f"[✓] Scrape complete! {len(rows)} promotions saved.")
    else:
        print("\n[-] 0 promotions produced. Check gnb_debug/api_calls.txt to see what the site called.")


if __name__ == "__main__":
    main()