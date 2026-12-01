import io
import logging
import os
import re
import time
from urllib.parse import unquote, urljoin

import pypdf
import requests
from bs4 import BeautifulSoup

from promo_common import (
    ANALYSIS_TEXT_MAX,
    build_row,
    print_summary,
    split_offer_terms,
    write_rows,
)

# Silence pypdf console warnings so they don't trip the orchestrator
logging.getLogger("pypdf").setLevel(logging.ERROR)

# Configuration
BASE_URL = "https://www.bancobasa.com.py"
START_URL = f"{BASE_URL}/promociones-personas"
CSV_FILENAME = "csv-basa_promociones.csv"
REQUEST_DELAY = 2.0  # Politeness delay between PDF downloads
INSTITUTION_NAME = "Banco Basa"
SECTION_NAME = "Promociones Personas"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def extract_pdf_text(pdf_bytes, max_chars=ANALYSIS_TEXT_MAX):
    """
    Extracts the text of the PDF (up to max_chars) for analysis.
    Returns (text, status). The text is NOT shortened to the stored size here:
    days, validity and benefits are read from all of it first.
    """
    try:
        # strict=False handles malformed bank PDFs gracefully
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes), strict=False)

        full_text = ""
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                full_text += page_text + " "
            if len(full_text) >= max_chars:
                break

        cleaned_text = re.sub(r"\s+", " ", full_text).strip()
        if not cleaned_text:
            return "", "empty_text (possibly a scanned image PDF)"
        return cleaned_text[:max_chars], "ok"

    except Exception as e:
        return "", f"error: parsing PDF text: {e}"


def main():
    print(f"[*] Fetching target index page: {START_URL}")
    try:
        response = requests.get(START_URL, headers=HEADERS, timeout=15)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"[-] Failed to access the website: {e}")
        return

    soup = BeautifulSoup(response.text, "html.parser")

    all_links = soup.find_all("a", href=True)
    pdf_promotions = []
    seen_urls = set()

    print("[*] Parsing HTML elements for promo metadata...")
    for link in all_links:
        href = link["href"]
        if ".pdf" not in href.lower():
            continue

        # Name inside <div class="promo-name">
        name_div = link.find("div", class_="promo-name")
        if name_div:
            promo_name = name_div.get_text(strip=True)
        else:
            parent_container = link.find_parent()
            name_div_fallback = (
                parent_container.find("div", class_="promo-name")
                if parent_container
                else None
            )
            if name_div_fallback:
                promo_name = name_div_fallback.get_text(strip=True)
            else:
                base_name = os.path.basename(unquote(href))
                promo_name = os.path.splitext(base_name)[0]

        full_pdf_url = urljoin(BASE_URL, href)

        # Avoid duplicating cards if they show up multiple times
        if full_pdf_url in seen_urls:
            continue
        seen_urls.add(full_pdf_url)
        pdf_promotions.append({"name": promo_name, "pdf_url": full_pdf_url})

    print(f"[*] Successfully identified {len(pdf_promotions)} total unique promo links.")
    print(f"[*] Unlimited run active: Processing all {len(pdf_promotions)} discovered targets.\n")

    output_rows = []

    # Persistent session to look more like a real browser
    session = requests.Session()
    session.headers.update(HEADERS)

    for index, promo in enumerate(pdf_promotions, start=1):
        print(f"[{index}/{len(pdf_promotions)}] Downloading & extracting text: {promo['name']}")

        text, status = "", "ok"
        max_retries = 3

        for attempt in range(max_retries):
            try:
                pdf_response = session.get(promo["pdf_url"], timeout=20)
                pdf_response.raise_for_status()

                content_type = pdf_response.headers.get("Content-Type", "").lower()
                if "application/pdf" not in content_type:
                    status = f"skipped: URL returned {content_type or 'unknown type'} instead of a PDF"
                else:
                    text, status = extract_pdf_text(pdf_response.content)
                break  # Success: leave the retry loop

            except requests.exceptions.ConnectionError:
                status = "error: connection closed by host after retries"
                if attempt < max_retries - 1:
                    print(f"   [-] Connection dropped. Retrying ({attempt + 1}/{max_retries}) in 10s...")
                    time.sleep(10)

            except Exception as e:
                print(f"   [-] Download error: {e}")
                status = f"error: download failed: {e}"
                break  # non-connection errors are not retried

        offer_text, terms_text = split_offer_terms(text) if text else ("", "")

        output_rows.append(
            build_row(
                institution=INSTITUTION_NAME,
                section=SECTION_NAME,
                business=promo["name"],
                source_url=promo["pdf_url"],
                source_type="pdf",
                offer_text=offer_text,
                terms_text=terms_text,
                source_id=promo["pdf_url"],
                status=status,
            )
        )

        # Rate-limiting cushion
        if index < len(pdf_promotions):
            time.sleep(REQUEST_DELAY)

    if output_rows:
        print(f"\n[*] Exporting normalized dataset to: {CSV_FILENAME}")
        write_rows(CSV_FILENAME, output_rows)
        print_summary(output_rows)
        print("[✓] Finished successfully! Output file is ready.")
    else:
        print("[-] No rows to export.")


if __name__ == "__main__":
    main()
