import csv
from datetime import datetime
import time
from bs4 import BeautifulSoup
import cloudscraper
import io
import re
import pypdf
from curl_cffi import requests as cffi_requests

def extract_pdf_snippet(pdf_bytes, max_chars=1000):
    """Extracts clean text from a PDF binary stream up to N characters."""
    try:
        pdf_file = io.BytesIO(pdf_bytes)
        reader = pypdf.PdfReader(pdf_file, strict=False)
        full_text = ""
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                full_text += page_text + " "
            if len(full_text) >= max_chars * 2:
                break
        cleaned_text = re.sub(r'\s+', ' ', full_text).strip()
        return cleaned_text[:max_chars] if cleaned_text else "[No Text Layer Found in PDF]"
    except Exception as e:
        return f"[Error parsing PDF text: {str(e)}]"

# Base URL for Cooperativa Universitaria
BASE_URL = "https://www.universitaria.coop"
PROMO_INDEX_URL = f"{BASE_URL}/promociones"
CSV_FILENAME = "csv-cooperativa_universitaria_promociones.csv"
INSTITUTION_NAME = "Cooperativa Universitaria"


def main():
  print("[*] Initializing secure cloudscraper session...")
  # scraper = cloudscraper.create_scraper(
  #     browser={"browser": "chrome", "platform": "windows", "desktop": True}
  # )
  scraper = cffi_requests.Session(impersonate="chrome")

  try:
    print(f"[*] Connecting to: {PROMO_INDEX_URL}")
    time.sleep(4)
    response = scraper.get(PROMO_INDEX_URL, timeout=15)
    print(response.status_code)
    print(response.headers.get("Server"), response.headers.get("cf-mitigated"))
    print(response.text[:500])
    if response.status_code != 200:
      print(
          f"[-] Failed to load main page. Status code: {response.status_code}"
      )
      return
  except Exception as e:
    print(f"[-] Connection error to root URL: {e}")
    return

  soup = BeautifulSoup(response.text, "html.parser")

  # Find major category containers identified as item-promociones
  categories = soup.find_all(
      class_=lambda x: x and "item-promociones" in str(x)
  )
  print(f"[✓] Successfully identified {len(categories)} promotion sections.")

  output_rows = []
  seen_promos = set()

  for idx, cat in enumerate(categories):
    # Extract the category/section title
    cat_title_elem = cat.find(["h2", "h3", "h4", "span", "a"])
    cat_name = (
        cat_title_elem.get_text(strip=True)
        if cat_title_elem
        else f"Category {idx+1}"
    )

    # Find the link pointing to the category sub-page
    cat_link_elem = cat.find("a", href=True)
    if not cat_link_elem:
      continue

    cat_url = cat_link_elem["href"]
    if not cat_url.startswith("http"):
      cat_url = BASE_URL + cat_url

    print(f"\n[*] Exploring Category: {cat_name} -> {cat_url}")
    time.sleep(4)  # Politeness delay

    try:
      cat_resp = scraper.get(cat_url, timeout=15)
      if cat_resp.status_code != 200:
        print(f"[-] Skipped category due to status: {cat_resp.status_code}")
        continue
    except Exception as e:
      print(f"[-] Error loading category page {cat_url}: {e}")
      continue

    cat_soup = BeautifulSoup(cat_resp.text, "html.parser")

    # Clean up layout by removing structural elements
    for element in cat_soup.find_all(["footer", "header", "nav", "aside"]):
      element.decompose()

    # Isolate individual business offer cards inside the category page
    cards = cat_soup.find_all(
        class_=lambda x: x
        and any(
            c in str(x).lower()
            for c in ["card", "promo", "item", "comercio", "box"]
        )
    )

    if not cards:
      cards = cat_soup.find_all("div", class_=True)

    print(f"    [+] Found {len(cards)} potential business elements.")

    for card in cards:
      name_elem = card.find(["h3", "h4", "strong", "span", "a"])
      if not name_elem:
        continue

      business_name = name_elem.get_text(strip=True)
      if not business_name or len(business_name) < 2:
        continue

      link_elem = card.find("a", href=True) or cat_link_elem
      promo_url = link_elem["href"] if link_elem else cat_url
      if not promo_url.startswith("http"):
        promo_url = BASE_URL + promo_url

      # Deduplication check
      fingerprint = (business_name.lower().strip(), promo_url.lower().strip())
      if fingerprint in seen_promos:
        continue
      seen_promos.add(fingerprint)

    # Fetch offer detail snippet (handling both HTML pages and direct PDFs)
      snippet = ""
      try:
        time.sleep(4)
        offer_resp = scraper.get(promo_url, timeout=10)
        if offer_resp.status_code == 200:
          # Check if the target is a PDF file based on URL or headers
          if ".pdf" in promo_url.lower() or "application/pdf" in offer_resp.headers.get("Content-Type", "").lower():
            snippet = extract_pdf_snippet(offer_resp.content, max_chars=1000)
          else:
            # Handle regular HTML pages
            offer_soup = BeautifulSoup(offer_resp.text, "html.parser")
            for script in offer_soup(["script", "style"]):
              script.decompose()
            full_text = offer_soup.get_text(separator=" ", strip=True)
            snippet = full_text[:1000]
      except Exception as e:
        snippet = f"[Error fetching detail page text: {e}]"

      current_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

      output_rows.append({
          "Institution": INSTITUTION_NAME,
          "Major Section": cat_name,
          "Business Name": business_name,
          "URL": promo_url,
          "Text Snippet (First 1000 Chars)": snippet,
          "Retrieval Date": current_date,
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