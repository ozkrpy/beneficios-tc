import csv
import random
import re
import time
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup

# --- HTTP client -----------------------------------------------------------
# curl_cffi impersonates a real Chrome TLS/HTTP2 fingerprint, which is what
# most modern WAFs check. Plain `requests` is kept only as a fallback.
try:
    from curl_cffi import requests as http_client
    HAVE_CURL_CFFI = True
except ImportError:
    import requests as http_client
    HAVE_CURL_CFFI = False

# --- OCR engine ------------------------------------------------------------
try:
    import easyocr

    print(
        "[*] Initializing EasyOCR Engine...\n"
        "    (Note: It may take a moment to download the Spanish "
        "model into your .venv on the very first run)."
    )
    # Initialize once globally to save processing time.
    # gpu=False runs on standard CPUs without CUDA.
    ocr_reader = easyocr.Reader(["es"], gpu=False)
    OCR_AVAILABLE = True
except ImportError:
    OCR_AVAILABLE = False
    print("[-] EasyOCR not found. Falling back to alt text.")

# --- Configuration ---------------------------------------------------------
INSTITUTION_NAME = "Financiera Paraguayo Japonesa"
START_URL = "https://www.fpj.com.py/personas/tarjetas/beneficios"
BASE_URL = "https://www.fpj.com.py"
CSV_FILENAME = "csv-paraguayo_japonesa_promociones.csv"

# Randomized delay (seconds). The session reuses cookies/connections, so a
# short jittered delay is usually enough. Raise it if 403/429 comes back.
MIN_DELAY, MAX_DELAY = 1.5, 3.5

# If the plain session gets a 403, open a real browser once to pass the
# challenge and copy its cookies + User-Agent into the session.
# Requires: pip install playwright && playwright install chromium
USE_BROWSER_FALLBACK = True


# --- HTTP helpers ----------------------------------------------------------
def create_session():
    if HAVE_CURL_CFFI:
        print("[*] Using curl_cffi (Chrome TLS impersonation)")
        return http_client.Session(impersonate="chrome")
    print("[*] curl_cffi not installed, falling back to plain requests")
    return http_client.Session()


def polite_get(session, url, timeout=20, **kwargs):
    """GET with a randomized delay, reusing the same session/cookies."""
    time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    return session.get(url, timeout=timeout, **kwargs)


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


def get_with_clearance(session, url, **kwargs):
    """GET; on a 403, run the browser bootstrap once and retry."""
    resp = polite_get(session, url, **kwargs)
    if resp.status_code == 403 and USE_BROWSER_FALLBACK:
        if not getattr(session, "_cleared", False):
            print(f"[!] Got 403 on {url}, trying browser-based clearance...")
            session._cleared = True  # only try the browser once per run
            if bootstrap_with_browser(session, START_URL):
                resp = polite_get(session, url, **kwargs)
    return resp


# --- OCR -------------------------------------------------------------------
def extract_text_from_image(image_bytes, max_chars=1000):
    """
    Performs OCR on an image stream using EasyOCR to extract
    the embedded Terms and Conditions text.
    """
    if not OCR_AVAILABLE:
        return "[OCR Not Available - Text extraction skipped]"

    try:
        # detail=0 returns just the strings, omitting bounding box data.
        # paragraph=True groups nearby text together logically.
        extracted_list = ocr_reader.readtext(
            image_bytes, detail=0, paragraph=True
        )
        raw_text = " ".join(extracted_list)
        cleaned_text = re.sub(r"\s+", " ", raw_text).strip()

        if not cleaned_text:
            return "[No readable text found in image]"
        return cleaned_text[:max_chars]

    except Exception as e:
        return f"[Error processing image OCR: {e}]"


# --- Parsing ---------------------------------------------------------------
def build_category_map(soup):
    """Maps data-id to the human-readable category name ('11' -> 'Farmacias')."""
    category_map = {}
    print("[*] Extracting Category Mapping...")

    for item in soup.select(".item-categoria-filter"):
        cat_id = item.get("data-id")
        span = item.find("span")
        if cat_id and span:
            category_map[cat_id] = span.get_text(strip=True)

    print(f"[✓] Mapped {len(category_map)} major categories.")
    return category_map


def parse_modals_for_hires_images(soup):
    """Maps each Bootstrap modal id to its high-resolution T&C image URL."""
    modal_map = {}
    for modal in soup.select(".modal"):
        modal_id = modal.get("id")
        img_tag = modal.find("img")
        if modal_id and img_tag and img_tag.get("src"):
            modal_map[f"#{modal_id}"] = urljoin(BASE_URL, img_tag["src"])
    return modal_map


def fetch_image_snippet(session, image_url, cache, fallback_text, max_chars=1000):
    """
    Download + OCR an image once. Cards that share the same image reuse the
    cached text instead of triggering another download and OCR pass.
    """
    if image_url in cache:
        return cache[image_url]

    try:
        img_res = get_with_clearance(
            session,
            image_url,
            timeout=30,
            headers={"Referer": START_URL},
        )
        if img_res.status_code != 200:
            snippet = f"[HTTP {img_res.status_code} downloading image]"
        elif OCR_AVAILABLE:
            snippet = extract_text_from_image(img_res.content, max_chars=max_chars)
        else:
            snippet = f"[Fallback Description]: {fallback_text}"
    except Exception as e:
        snippet = f"[Network error downloading image: {e}]"

    cache[image_url] = snippet
    return snippet


# --- Main ------------------------------------------------------------------
def main():
    print("[*] Initializing session...")
    session = create_session()

    print(f"[*] Accessing FPJ Beneficios Portal -> {START_URL}")
    try:
        response = get_with_clearance(session, START_URL, timeout=20)
        if response.status_code != 200:
            print(f"[-] Failed to load portal. Status code: {response.status_code}")
            print(
                f"    Server: {response.headers.get('Server')}, "
                f"cf-mitigated: {response.headers.get('cf-mitigated')}"
            )
            print(f"    Body start: {response.text[:300]!r}")
            return
    except Exception as e:
        print(f"[-] Critical Error accessing portal: {e}")
        return

    soup = BeautifulSoup(response.text, "html.parser")

    # 1. Build the lookup dictionaries based on the DOM structure
    categories = build_category_map(soup)
    high_res_modals = parse_modals_for_hires_images(soup)

    # 2. Locate all the individual benefit cards
    promo_cards = soup.select(".div-card-beneficios")
    print(f"[*] Found {len(promo_cards)} promotion cards. Processing...")

    output_rows = []
    seen_promos = set()   # (business name, image url) fingerprints
    image_cache = {}      # image url -> OCR snippet

    for idx, card in enumerate(promo_cards, start=1):
        cat_id = card.get("data-categoria-id")
        major_section = categories.get(cat_id, "General / Sin Categoría")

        # The Bootstrap modal attributes are on the <img> tag directly
        img_tag = card.find("img", attrs={"data-bs-toggle": "modal"})
        if not img_tag:
            continue

        raw_alt_text = img_tag.get("alt", "Promo FPJ").strip()
        business_name = " ".join(raw_alt_text.split()[:4]).title()

        # Grab the target modal ID directly from the image tag
        target_modal_id = img_tag.get("data-bs-target")
        image_url = high_res_modals.get(
            target_modal_id, urljoin(BASE_URL, img_tag.get("src", ""))
        )
        if not image_url:
            continue

        fingerprint = (business_name.lower(), image_url.lower())
        if fingerprint in seen_promos:
            continue
        seen_promos.add(fingerprint)

        cached = " (cached)" if image_url in image_cache else ""
        print(
            f"    [{idx}/{len(promo_cards)}] Digging: {business_name} "
            f"({major_section}){cached}"
        )

        # 3. Download the image and run EasyOCR to extract the text
        snippet = fetch_image_snippet(
            session, image_url, image_cache, raw_alt_text
        )

        output_rows.append({
            "Institution": INSTITUTION_NAME,
            "Major Section": major_section,
            "Business Name": business_name,
            "PDF URL": image_url,
            "Text Snippet (First 1000 Chars)": snippet,
            "Retrieval Date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })

    # 4. Export the structured matrix to CSV
    if output_rows:
        print(f"\n[*] Exporting aligned data matrix to: {CSV_FILENAME}")
        fields = [
            "Institution",
            "Major Section",
            "Business Name",
            "PDF URL",
            "Text Snippet (First 1000 Chars)",
            "Retrieval Date",
        ]
        with open(CSV_FILENAME, mode="w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(output_rows)

        print(
            f"[✓] Scrape complete! {len(output_rows)} "
            f"promotions extracted and localized."
        )
    else:
        print("[-] Zero records produced. Please inspect network pipeline.")


if __name__ == "__main__":
    main()