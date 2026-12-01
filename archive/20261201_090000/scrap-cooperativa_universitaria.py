import csv
import io
import random
import re
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse

import pypdf
from bs4 import BeautifulSoup

# --- HTTP client -----------------------------------------------------------
# curl_cffi impersonates a real Chrome TLS/HTTP2 fingerprint, which is what
# most modern WAFs check. cloudscraper is kept only as a fallback.
try:
    from curl_cffi import requests as http_client
    HAVE_CURL_CFFI = True
except ImportError:
    import cloudscraper
    HAVE_CURL_CFFI = False

BASE_URL = "https://www.universitaria.coop"
PROMO_INDEX_URL = f"{BASE_URL}/promociones"
CSV_FILENAME = "csv-cooperativa_universitaria_promociones.csv"
INSTITUTION_NAME = "Cooperativa Universitaria"

# Randomized delay (seconds). Because the session reuses cookies/connection,
# a shorter, jittered delay is usually fine and looks less robotic than a
# fixed 4s. Raise it if you start getting 403/429 again.
MIN_DELAY, MAX_DELAY = 2.0, 4.0

# If the plain session gets a 403, open a real browser once to pass the
# challenge and copy its cookies + User-Agent into the session.
# Requires: pip install playwright && playwright install chromium
USE_BROWSER_FALLBACK = True

SKIP_HREF_PREFIXES = ("#", "javascript:", "mailto:", "tel:", "whatsapp:")
CARD_CLASS_HINTS = ("card", "promo", "item", "comercio", "box")


# --- Helpers ---------------------------------------------------------------
def create_session():
    if HAVE_CURL_CFFI:
        print("[*] Using curl_cffi (Chrome TLS impersonation)")
        return http_client.Session(impersonate="chrome")
    print("[*] curl_cffi not installed, falling back to cloudscraper")
    return cloudscraper.create_scraper(
        browser={"browser": "chrome", "platform": "windows", "desktop": True}
    )


def polite_get(session, url, timeout=15):
    """GET with a randomized delay, reusing the same session/cookies."""
    time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    return session.get(url, timeout=timeout)


def bootstrap_with_browser(session, url):
    """Pass the bot challenge in a real browser and copy cookies/UA to session."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("[-] Playwright not installed; skipping browser fallback.")
        return False

    print("[*] Opening a real browser to obtain clearance cookies...")
    with sync_playwright() as p:
        # headless=False is much less likely to be flagged than headless mode
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)

        # Wait for a possible "Just a moment..." challenge to finish
        for _ in range(30):
            if "just a moment" not in page.title().lower():
                break
            page.wait_for_timeout(1000)
        page.wait_for_timeout(2000)

        user_agent = page.evaluate("navigator.userAgent")
        cookies = context.cookies()
        browser.close()

    # The UA must match the browser that earned the cookies
    session.headers["User-Agent"] = user_agent
    for c in cookies:
        session.cookies.set(c["name"], c["value"], domain=c["domain"])
    print(f"[✓] Copied {len(cookies)} cookies from the browser session.")
    return True


def extract_pdf_snippet(pdf_bytes, max_chars=1000):
    """Extracts clean text from a PDF binary stream up to N characters."""
    try:
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes), strict=False)
        full_text = ""
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                full_text += page_text + " "
            if len(full_text) >= max_chars * 2:
                break
        cleaned = re.sub(r"\s+", " ", full_text).strip()
        return cleaned[:max_chars] if cleaned else "[No Text Layer Found in PDF]"
    except Exception as e:
        return f"[Error parsing PDF text: {e}]"


def is_valid_href(href):
    return bool(href) and not href.strip().lower().startswith(SKIP_HREF_PREFIXES)


def has_card_class(tag):
    classes = " ".join(tag.get("class", [])).lower()
    return any(hint in classes for hint in CARD_CLASS_HINTS)


def find_cards(soup):
    """
    Return only the innermost card-like elements that wrap a usable link.
    This avoids matching a container AND every nested wrapper inside it,
    which previously produced many redundant detail-page requests.
    """
    candidates = [
        tag
        for tag in soup.find_all(["div", "li", "article", "section", "a"])
        if has_card_class(tag)
        and any(is_valid_href(a["href"]) for a in tag.find_all("a", href=True))
    ]
    candidate_ids = {id(c) for c in candidates}

    innermost = []
    for tag in candidates:
        has_candidate_descendant = any(
            id(d) in candidate_ids for d in tag.find_all(True)
        )
        if not has_candidate_descendant:
            innermost.append(tag)
    return innermost


def fetch_detail_snippet(session, promo_url, cache, max_chars=1000):
    """Fetch a detail page/PDF once; later calls for the same URL hit the cache."""
    if promo_url in cache:
        return cache[promo_url]

    snippet = ""
    try:
        resp = polite_get(session, promo_url, timeout=15)
        if resp.status_code == 200:
            content_type = resp.headers.get("Content-Type", "").lower()
            if ".pdf" in promo_url.lower() or "application/pdf" in content_type:
                snippet = extract_pdf_snippet(resp.content, max_chars=max_chars)
            else:
                detail_soup = BeautifulSoup(resp.text, "html.parser")
                for tag in detail_soup(["script", "style", "noscript"]):
                    tag.decompose()
                text = detail_soup.get_text(separator=" ", strip=True)
                snippet = re.sub(r"\s+", " ", text)[:max_chars]
        else:
            snippet = f"[HTTP {resp.status_code} fetching detail page]"
    except Exception as e:
        snippet = f"[Error fetching detail page text: {e}]"

    cache[promo_url] = snippet
    return snippet


# --- Main ------------------------------------------------------------------
def main():
    print("[*] Initializing session...")
    session = create_session()

    try:
        print(f"[*] Connecting to: {PROMO_INDEX_URL}")
        response = polite_get(session, PROMO_INDEX_URL)

        if response.status_code == 403 and USE_BROWSER_FALLBACK:
            print("[!] Got 403, trying browser-based clearance...")
            if bootstrap_with_browser(session, PROMO_INDEX_URL):
                response = polite_get(session, PROMO_INDEX_URL)

        if response.status_code != 200:
            print(f"[-] Failed to load main page. Status code: {response.status_code}")
            print(f"    Server: {response.headers.get('Server')}, "
                  f"cf-mitigated: {response.headers.get('cf-mitigated')}")
            print(f"    Body start: {response.text[:300]!r}")
            return
    except Exception as e:
        print(f"[-] Connection error to root URL: {e}")
        return

    soup = BeautifulSoup(response.text, "html.parser")

    categories = soup.find_all(class_=lambda x: x and "item-promociones" in str(x))
    print(f"[✓] Successfully identified {len(categories)} promotion sections.")

    output_rows = []
    seen_promos = set()      # (business name, url) fingerprints
    detail_cache = {}        # url -> snippet, so each URL is fetched only once
    visited_categories = set()

    for idx, cat in enumerate(categories):
        cat_title_elem = cat.find(["h2", "h3", "h4", "span", "a"])
        cat_name = (
            cat_title_elem.get_text(strip=True)
            if cat_title_elem
            else f"Category {idx + 1}"
        )

        cat_link_elem = cat.find("a", href=True)
        if not cat_link_elem or not is_valid_href(cat_link_elem["href"]):
            continue

        cat_url = urljoin(BASE_URL, cat_link_elem["href"])
        if cat_url in visited_categories:
            continue
        visited_categories.add(cat_url)

        print(f"\n[*] Exploring Category: {cat_name} -> {cat_url}")

        try:
            cat_resp = polite_get(session, cat_url)
            if cat_resp.status_code != 200:
                print(f"[-] Skipped category due to status: {cat_resp.status_code}")
                continue
        except Exception as e:
            print(f"[-] Error loading category page {cat_url}: {e}")
            continue

        cat_soup = BeautifulSoup(cat_resp.text, "html.parser")

        # Remove structural elements so nav/footer links aren't treated as offers
        for element in cat_soup.find_all(["footer", "header", "nav", "aside"]):
            element.decompose()

        cards = find_cards(cat_soup)
        print(f"    [+] Found {len(cards)} business elements.")

        for card in cards:
            name_elem = (
                card.find(["h2", "h3", "h4", "strong"])
                or card.find(["span", "a"])
            )
            if not name_elem:
                continue

            business_name = name_elem.get_text(strip=True)
            if not business_name or len(business_name) < 2:
                continue

            link_elem = next(
                (a for a in card.find_all("a", href=True) if is_valid_href(a["href"])),
                None,
            )
            if not link_elem:
                continue
            promo_url = urljoin(cat_url, link_elem["href"])

            # Never re-scrape the category page itself as if it were an offer
            if promo_url.rstrip("/") == cat_url.rstrip("/"):
                continue

            fingerprint = (business_name.lower().strip(), promo_url.lower().strip())
            if fingerprint in seen_promos:
                continue
            seen_promos.add(fingerprint)

            # Fetch offer detail snippet (HTML pages and direct PDFs).
            # Cached by URL, so several cards pointing to the same page
            # cost only one request.
            snippet = fetch_detail_snippet(session, promo_url, detail_cache)

            output_rows.append({
                "Institution": INSTITUTION_NAME,
                "Major Section": cat_name,
                "Business Name": business_name,
                "URL": promo_url,
                "Text Snippet (First 1000 Chars)": snippet,
                "Retrieval Date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            print(f"        [✓] Scraped: {business_name}")

    # Export results to CSV
    if output_rows:
        print(f"\n[*] Exporting dataset to: {CSV_FILENAME}")
        fields = [
            "Institution",
            "Major Section",
            "Business Name",
            "URL",
            "Text Snippet (First 1000 Chars)",
            "Retrieval Date",
        ]
        with open(CSV_FILENAME, mode="w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(output_rows)
        print(f"[✓] Scraping complete! {len(output_rows)} unique promotions saved.")
    else:
        print("\n[-] Extraction complete: 0 promotional cards resolved.")


if __name__ == "__main__":
    main()