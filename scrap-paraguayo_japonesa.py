import random
import re
import time
import warnings
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from promo_common import (
    ANALYSIS_TEXT_MAX,
    build_row,
    print_summary,
    split_offer_terms,
    write_rows,
)

# EasyOCR's PyTorch loader warns about pin_memory on CPU-only machines; harmless.
warnings.filterwarnings("ignore", message=".*pin_memory.*no accelerator.*", category=UserWarning)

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

# Words that end the business name inside the card's alt text
# ("Compasa 20% Reintegro Gasolinera" -> "Compasa")
NAME_STOP_RE = re.compile(
    r"^(?:\d+[%\w]*|reintegro|descuento|cuotas?|beneficios?|promo(?:ci[oó]n)?|todos|"
    r"lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?)$",
    re.IGNORECASE,
)
NAME_TRAILING_RE = re.compile(r"^(?:de|del|con|en|y|e|sin|la|el|los|las)$", re.IGNORECASE)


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
def extract_text_from_image(image_bytes, max_chars=ANALYSIS_TEXT_MAX):
    """
    OCR with EasyOCR. Returns (text, status). The whole text is kept (up to
    max_chars) so days / validity / benefits are read from all of it.
    """
    if not OCR_AVAILABLE:
        return "", "ocr_unavailable"
    try:
        # detail=0 returns just the strings; paragraph=True groups nearby text
        extracted_list = ocr_reader.readtext(image_bytes, detail=0, paragraph=True)
        cleaned_text = re.sub(r"\s+", " ", " ".join(extracted_list)).strip()
        if not cleaned_text:
            return "", "no_text (nothing readable in image)"
        return cleaned_text[:max_chars], "ok"
    except Exception as e:
        return "", f"error: OCR failed: {e}"


def fetch_image_text(session, image_url, cache):
    """
    Download + OCR an image once. Cards that share the same image reuse the
    cached result instead of triggering another download and OCR pass.
    Returns (text, status).
    """
    if image_url in cache:
        return cache[image_url]

    try:
        img_res = get_with_clearance(
            session, image_url, timeout=30, headers={"Referer": START_URL}
        )
        if img_res.status_code != 200:
            result = ("", f"error: HTTP {img_res.status_code} downloading image")
        else:
            result = extract_text_from_image(img_res.content)
    except Exception as e:
        result = ("", f"error: downloading image: {e}")

    cache[image_url] = result
    return result


# --- Names -----------------------------------------------------------------
def clean_business_name(raw_alt, ocr_text=""):
    """
    The alt text mixes the business with the offer ("Tayanara Boutique 20% De",
    "Malybbu Boutique Martes 20"): keep the leading words up to the first
    number / benefit word / weekday. With no alt text, guess it from the OCR.
    """
    def leading_words(text):
        kept = []
        for word in text.split()[:6]:
            if NAME_STOP_RE.match(word):
                break
            kept.append(word)
        while kept and NAME_TRAILING_RE.match(kept[-1]):
            kept.pop()
        return " ".join(kept[:4])

    name = leading_words(raw_alt or "")
    if not name and raw_alt:
        name = " ".join(raw_alt.split()[:4])
    if not name and ocr_text:
        guess = leading_words(ocr_text)
        if len(re.sub(r"[^A-Za-zÁÉÍÓÚáéíóúÑñ]", "", guess)) >= 3:
            name = guess
    return (name or "Promo FPJ").title()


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


# --- Main ------------------------------------------------------------------
def main():
    print("[*] Initializing session...")
    session = create_session()

    print(f"[*] Accessing FPJ Beneficios Portal -> {START_URL}")
    try:
        response = get_with_clearance(session, START_URL, timeout=20)
        if response.status_code != 200:
            print(f"[-] Failed to load portal. Status code: {response.status_code}")
            print(f"    Server: {response.headers.get('Server')}, "
                  f"cf-mitigated: {response.headers.get('cf-mitigated')}")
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
    image_cache = {}      # image url -> (text, status)

    for idx, card in enumerate(promo_cards, start=1):
        cat_id = card.get("data-categoria-id")
        major_section = categories.get(cat_id, "General / Sin Categoría")

        # The Bootstrap modal attributes are on the <img> tag directly
        img_tag = card.find("img", attrs={"data-bs-toggle": "modal"})
        if not img_tag:
            continue

        raw_alt_text = img_tag.get("alt", "").strip()

        # Grab the target modal ID directly from the image tag
        target_modal_id = img_tag.get("data-bs-target")
        image_url = high_res_modals.get(
            target_modal_id, urljoin(BASE_URL, img_tag.get("src", ""))
        )
        if not image_url:
            continue

        fingerprint = (raw_alt_text.lower(), image_url.lower())
        if fingerprint in seen_promos:
            continue
        seen_promos.add(fingerprint)

        cached = " (cached)" if image_url in image_cache else ""
        print(f"    [{idx}/{len(promo_cards)}] Digging: {raw_alt_text or '(no alt text)'} "
              f"({major_section}){cached}")

        # 3. Download the image and run EasyOCR to extract the text
        text, status = fetch_image_text(session, image_url, image_cache)
        if text:
            offer_text, terms_text = split_offer_terms(text)
        else:
            # No OCR text: keep the alt text so the row is not empty
            offer_text, terms_text = raw_alt_text, ""

        output_rows.append(
            build_row(
                institution=INSTITUTION_NAME,
                section=major_section,
                business=clean_business_name(raw_alt_text, text),
                source_url=image_url,
                source_type="image_ocr",
                offer_text=offer_text,
                terms_text=terms_text,
                source_id=image_url,
                status=status,
            )
        )

    # 4. Export the normalized matrix to CSV
    if output_rows:
        print(f"\n[*] Exporting normalized dataset to: {CSV_FILENAME}")
        write_rows(CSV_FILENAME, output_rows)
        print_summary(output_rows)
        print(f"[✓] Scrape complete! {len(output_rows)} promotions extracted and localized.")
    else:
        print("[-] Zero records produced. Please inspect network pipeline.")


if __name__ == "__main__":
    main()
