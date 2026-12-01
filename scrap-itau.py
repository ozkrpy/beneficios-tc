import difflib
import random
import re
import time
import unicodedata
from itertools import permutations
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from promo_common import build_row, print_summary, write_rows

# Configuración
INSTITUTION_NAME = "Banco Itaú"
BASE_URL = "https://www.itau.com.py"
DETAIL_URL_TEMPLATE = BASE_URL + "/beneficios2/Detalle?b={b}&c={c}"
# The category list is shown on every benefits page; we try these in order
START_URLS = [f"{BASE_URL}/beneficios2/", f"{BASE_URL}/beneficios"]
CSV_FILENAME = "csv-itau_promociones.csv"

# Randomized delays (seconds): category pages and business detail pages
PAGE_DELAY = (2.0, 4.0)
DETAIL_DELAY = (1.0, 2.5)

# Prints the HTML of the first business card (useful to inspect how the
# detail ids are stored). It is also printed automatically if ids are missing.
DEBUG_DUMP = False

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

CATEGORY_HREF_RE = re.compile(r"/beneficios2/categoria/(\d+)", re.I)
LOGO_ALT_RE = re.compile(r"^\s*logo\s+", re.I)
SKIP_ATTRS = {"class", "alt", "src", "style", "title", "width", "height"}
KNOWN_FIELDS = ("beneficio", "vigencia", "medios de pago", "bases y condiciones")
MAX_CATEGORY_NAME = 40  # longer link texts are banners ('últimos días oferta especial Tenes 15%...')


# --- Helpers ---------------------------------------------------------------
def clean_text(text):
    """Limpia espacios en blanco redundantes y saltos de línea."""
    return re.sub(r"\s+", " ", text).strip() if text else ""


def normalize(text):
    """Lowercase, accent-free, punctuation-free text for name comparison."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return clean_text(re.sub(r"[^a-z0-9 ]", " ", text.lower()))


def names_match(a, b):
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return False
    return na in nb or nb in na or difflib.SequenceMatcher(None, na, nb).ratio() >= 0.6


def get_soup(session, url, referer=None, delay=PAGE_DELAY, retries=2):
    """GET with randomized delay and retries; returns a BeautifulSoup or None."""
    headers = {"Referer": referer} if referer else {}
    for attempt in range(1, retries + 1):
        time.sleep(random.uniform(*delay))
        try:
            res = session.get(url, timeout=20, headers=headers)
            if res.status_code == 200:
                return BeautifulSoup(res.text, "html.parser")
            print(f"   [!] HTTP {res.status_code} en {url} (intento {attempt}/{retries})")
        except Exception as e:
            print(f"   [!] Error de conexión en {url}: {e} (intento {attempt}/{retries})")
        if attempt < retries:
            time.sleep(5)
    return None


# --- Categories and cards --------------------------------------------------
def extract_categories(soup):
    """
    Returns an ordered dict {category_id: (name, url)} from the category
    tiles. Keyed by ID because some names repeat (e.g. two 'Caaguazú').
    """
    categories = {}
    for a in soup.find_all("a", href=True):
        match = CATEGORY_HREF_RE.search(a["href"])
        if not match:
            continue
        cat_id = match.group(1)
        name = clean_text(a.get_text(" ")) or clean_text((a.find("img") or {}).get("alt", ""))
        if len(name) > MAX_CATEGORY_NAME:
            name = ""  # promo banner text linking to a category, not a category name
        if cat_id not in categories or (name and not categories[cat_id][0]):
            categories[cat_id] = (name, urljoin(BASE_URL, a["href"]))
    return categories


def extract_business_cards(soup):
    """
    Business cards wrap a logo image whose alt text starts with 'Logo '
    (e.g. alt='Logo Bertoni'). Category tiles use icons, so they don't match.
    """
    for tag in soup.find_all(["footer", "header", "nav", "aside"]):
        tag.decompose()

    cards, seen = [], set()
    for img in soup.find_all("img", alt=LOGO_ALT_RE):
        card = img.find_parent("a") or img.find_parent(["li", "article", "div"])
        if card is None or id(card) in seen:
            continue
        seen.add(id(card))
        cards.append(card)
    return cards


def parse_card(card):
    img = card.find("img", alt=LOGO_ALT_RE)
    name = clean_text(LOGO_ALT_RE.sub("", img.get("alt", ""))) if img else ""
    text = clean_text(card.get_text(" "))
    if not name:
        name = text.split(" 1")[0][:60]  # last-resort guess from the text
    return name, text


def collect_numeric_ids(card):
    """
    Collects numeric ids (3+ digits) from the card's attributes, in document
    order: data-* attributes, onclick handlers, id attributes, etc.
    """
    ids = []
    for el in [card] + card.find_all(True):
        for attr, value in el.attrs.items():
            if attr in SKIP_ATTRS:
                continue
            values = value if isinstance(value, list) else [value]
            for v in values:
                for number in re.findall(r"\d{3,}", str(v)):
                    if number not in ids:
                        ids.append(number)
    return ids[:4]


# --- Business detail (Detalle?b=...&c=...) ---------------------------------
def parse_detail(soup):
    """Parses the detail fragment: name, offer badges, description and fields."""
    h2 = soup.find("h2")
    name = clean_text(h2.get_text(" ")) if h2 else ""

    fields, badges = {}, []
    for li in soup.find_all("li"):
        label_tag = li.find(["strong", "b"])
        if label_tag:
            label_raw = label_tag.get_text()
            label = clean_text(label_raw).rstrip(":").lower()
            fields[label] = clean_text(li.get_text(" ").replace(label_raw, "", 1))
        else:
            badge = clean_text(li.get_text(" "))
            if badge:
                badges.append(badge)

    description = " ".join(
        clean_text(p.get_text(" ")) for p in soup.find_all("p") if not p.find_parent("li")
    ).strip()

    return {
        "name": name,
        "badges": badges,
        "description": description,
        "fields": fields,
        "raw": clean_text(soup.get_text(" ")),
    }


def build_texts(parsed):
    """
    Splits the detail page into (offer_text, terms_text).
    Offer = what the customer gets and when; Terms = the legal fine print.
    """
    fields = parsed["fields"]
    offer_parts = []
    if parsed["badges"]:
        offer_parts.append("Oferta: " + ", ".join(parsed["badges"]))
    for label, title in (
        ("beneficio", "Beneficio"),
        ("vigencia", "Vigencia"),
        ("medios de pago", "Medios de pago"),
    ):
        if fields.get(label):
            offer_parts.append(f"{title}: {fields[label]}")
    if parsed["description"]:
        offer_parts.append(f"Descripción: {parsed['description']}")

    terms_parts = []
    if fields.get("bases y condiciones"):
        terms_parts.append(fields["bases y condiciones"])
    for label, value in fields.items():
        if label not in KNOWN_FIELDS:
            terms_parts.append(f"{label.capitalize()}: {value}")

    offer_text = " | ".join(offer_parts) or parsed["raw"]
    return offer_text, " | ".join(terms_parts)


class DetailResolver:
    """
    Turns the numeric ids found in a card into the right Detalle URL.
    We don't know which id is 'b' and which is 'c', so for the first cards
    we try the combinations and keep the one whose page title matches the
    business name. After that, every card reuses the same positions.
    Results are cached by URL so repeated offers cost one request.
    """

    MAX_FAILED_SEARCHES = 3

    def __init__(self, session):
        self.session = session
        self.cache = {}
        self.pick = None  # (index_of_b, index_of_c) within the ids list
        self.failed_searches = 0

    def _fetch(self, b, c, referer):
        url = DETAIL_URL_TEMPLATE.format(b=b, c=c)
        if url not in self.cache:
            soup = get_soup(self.session, url, referer=referer, delay=DETAIL_DELAY, retries=1)
            if soup is None:
                self.cache[url] = None
            else:
                parsed = parse_detail(soup)
                parsed["ids"] = f"{b}:{c}"
                self.cache[url] = parsed
        return url, self.cache[url]

    def resolve(self, ids, name, referer):
        """Returns (detail_url, parsed_detail) or (None, None)."""
        if self.pick and len(ids) > max(self.pick):
            url, parsed = self._fetch(ids[self.pick[0]], ids[self.pick[1]], referer)
            if parsed:
                if not names_match(parsed["name"], name):
                    print(f"        [?] Título del detalle ('{parsed['name']}') "
                          f"no coincide con '{name}'.")
                return url, parsed
            return None, None

        if self.pick is None and self.failed_searches < self.MAX_FAILED_SEARCHES:
            for i, j in permutations(range(len(ids)), 2):
                url, parsed = self._fetch(ids[i], ids[j], referer)
                if parsed and names_match(parsed["name"], name):
                    self.pick = (i, j)
                    print(f"        [✓] Detalle identificado: b=ids[{i}], c=ids[{j}]")
                    return url, parsed
            self.failed_searches += 1
        return None, None


# --- Main ------------------------------------------------------------------
def main():
    print(f"[*] Iniciando Web Scraper - {INSTITUTION_NAME}")

    session = requests.Session()
    session.headers.update(HEADERS)

    # FASE 1: Descubrir todas las categorías
    categories = {}
    for start_url in START_URLS:
        print(f"[*] Buscando categorías en: {start_url}")
        soup = get_soup(session, start_url)
        if soup is not None:
            categories = extract_categories(soup)
            if categories:
                break
    if not categories:
        print("[!] No se encontraron categorías. Abortando.")
        return
    print(f"[✓] {len(categories)} categorías encontradas.")

    # FASE 2: Recorrer cada categoría y extraer sus comercios
    resolver = DetailResolver(session)
    output_rows = []
    seen = set()
    failed_categories = []
    stats = {"detail_ok": 0, "detail_missing": 0}
    ids_debug_printed = False

    try:
        for position, (cat_id, (cat_name, cat_url)) in enumerate(categories.items(), 1):
            cat_name = cat_name or f"Categoría {cat_id}"
            print(f"\n[{position}/{len(categories)}] Categoría: {cat_name} -> {cat_url}")

            cat_soup = get_soup(session, cat_url)
            if cat_soup is None:
                print("   [!] Categoría omitida tras reintentos.")
                failed_categories.append(f"{cat_name} ({cat_url})")
                continue

            cards = extract_business_cards(cat_soup)
            added, duplicates = 0, []
            print(f"   [+] {len(cards)} comercios encontrados.")

            for card in cards:
                name, text = parse_card(card)
                if not name:
                    continue

                # The same business can appear several times in one category
                # with different offers (e.g. Bertoni 15% vs 20%), so the offer
                # text is part of the key; only exact repeats are dropped.
                key = (cat_id, name.lower(), text.lower())
                if key in seen:
                    duplicates.append(name)
                    continue
                seen.add(key)

                ids = collect_numeric_ids(card)
                if (DEBUG_DUMP or not ids) and not ids_debug_printed:
                    print("   [debug] HTML de la tarjeta:")
                    print(card.prettify()[:1500])
                    ids_debug_printed = True

                detail_url, parsed = (None, None)
                if ids:
                    detail_url, parsed = resolver.resolve(ids, name, cat_url)

                if parsed:
                    stats["detail_ok"] += 1
                    offer_text, terms_text = build_texts(parsed)
                    source_url, source_type = detail_url, "html"
                    source_id, status = parsed.get("ids", ""), "ok"
                else:
                    # No detail page: keep what the card itself shows
                    stats["detail_missing"] += 1
                    offer_text, terms_text = text, ""
                    source_url, source_type = cat_url, "card"
                    source_id, status = "", "no_detail (card text only)"

                output_rows.append(
                    build_row(
                        institution=INSTITUTION_NAME,
                        section=cat_name,
                        business=name,
                        source_url=source_url,
                        source_type=source_type,
                        offer_text=offer_text,
                        terms_text=terms_text,
                        source_id=source_id,
                        status=status,
                    )
                )
                added += 1
                print(f"        [✓] {name}")

            print(f"   [=] {added} filas nuevas, {len(duplicates)} duplicados exactos omitidos.")
            if duplicates:
                print(f"       Omitidos: {', '.join(duplicates)}")
    except KeyboardInterrupt:
        print("\n[!] Interrumpido por el usuario; se exportará lo obtenido hasta ahora.")

    # FASE 3: Exportación final
    if output_rows:
        print(f"\n[*] Exportando {len(output_rows)} filas a: {CSV_FILENAME}")
        write_rows(CSV_FILENAME, output_rows)
        print_summary(output_rows)
        print("[✓] Proceso finalizado exitosamente.")
    else:
        print("[!] No se encontraron promociones para exportar.")

    print(f"[i] Con detalle: {stats['detail_ok']} | Sin detalle (solo texto de la tarjeta): "
          f"{stats['detail_missing']}")
    if failed_categories:
        print("[!] Categorías que fallaron y no se exportaron:")
        for item in failed_categories:
            print(f"    - {item}")


if __name__ == "__main__":
    main()
