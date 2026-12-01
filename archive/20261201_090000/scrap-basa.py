import os
import io
import re
import csv
import time
import logging
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote
import pypdf
from datetime import datetime

# Silence pypdf console warnings so they don't trip the orchestrator
logging.getLogger("pypdf").setLevel(logging.ERROR) 

# Configuration
BASE_URL = "https://www.bancobasa.com.py"
START_URL = f"{BASE_URL}/promociones-personas"
CSV_FILENAME = "csv-basa_promociones.csv"
REQUEST_DELAY = 2.0  # Politeness delay between PDF downloads
INSTITUTION_NAME = "Banco Basa"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

def extract_pdf_snippet(pdf_bytes, max_chars=500):
    """Extracts raw text from the PDF and returns a clean snippet."""
    try:
        pdf_file = io.BytesIO(pdf_bytes)
        # Added strict=False to handle malformed bank PDFs gracefully
        reader = pypdf.PdfReader(pdf_file, strict=False)
        
        full_text = ""
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                full_text += page_text + " "
            # Stop early if we already have plenty of text to save memory
            if len(full_text) >= max_chars * 2:
                break
                
        # Clean up text formatting: replace whitespace with a single space
        cleaned_text = re.sub(r'\s+', ' ', full_text).strip()
        
        if not cleaned_text:
            return "[Empty text layer - This might be a scanned image PDF]"
            
        return cleaned_text[:max_chars]

    except Exception as e:
        return f"[Error parsing PDF text: {str(e)}]"

def main():
    print(f"[*] Fetching target index page: {START_URL}")
    try:
        response = requests.get(START_URL, headers=HEADERS, timeout=15)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"[-] Failed to access the website: {e}")
        return

    soup = BeautifulSoup(response.text, 'html.parser')
    
    # Locate all structural link containers across the layout
    all_links = soup.find_all('a', href=True)
    pdf_promotions = []

    print("[*] Parsing HTML elements for promo metadata...")
    for link in all_links:
        href = link['href']
        if '.pdf' in href.lower():
            # Extract name specifically inside <div class="promo-name">
            name_div = link.find('div', class_='promo-name')
            
            if name_div:
                promo_name = name_div.get_text(strip=True)
            else:
                # Fallback to structural sibling elements if container is missing
                parent_container = link.find_parent()
                name_div_fallback = (
                    parent_container.find('div', class_='promo-name') 
                    if parent_container else None
                )
                if name_div_fallback:
                    promo_name = name_div_fallback.get_text(strip=True)
                else:
                    base_name = os.path.basename(unquote(href))
                    promo_name = os.path.splitext(base_name)[0]

            full_pdf_url = urljoin(BASE_URL, href)
            
            # Avoid duplicating cards if they show up multiple times
            if not any(item['pdf_url'] == full_pdf_url for item in pdf_promotions):
                pdf_promotions.append({
                    'name': promo_name,
                    'pdf_url': full_pdf_url
                })

    total_found = len(pdf_promotions)
    print(
        f"[*] Successfully identified {total_found} "
        f"total unique promo links."
    )
    
    active_queue = pdf_promotions
    print(
        f"[*] Unlimited run active: Processing all "
        f"{len(active_queue)} discovered targets.\n"
    )
    
    output_rows = []
    
    # Initialize a persistent session to look more like a real browser
    session = requests.Session()
    session.headers.update(HEADERS)

    for index, promo in enumerate(active_queue, start=1):
        print(
            f"[{index}/{len(active_queue)}] Downloading & "
            f"extracting text: {promo['name']}"
        )
        
        text_snippet = ""
        max_retries = 3
        
        for attempt in range(max_retries):
            try:
                # Use session.get instead of requests.get
                pdf_response = session.get(
                    promo['pdf_url'], timeout=20
                )
                pdf_response.raise_for_status()
                
                content_type = pdf_response.headers.get('Content-Type', '').lower()
                
                if 'application/pdf' not in content_type:
                    text_snippet = f"[Skipped: URL returned {content_type} instead of a PDF]"
                else:
                    # Get the raw text snapshot block safely
                    text_snippet = extract_pdf_snippet(
                        pdf_response.content, max_chars=500
                    )
                
                break # Success! Break out of the retry loop.
                
            except requests.exceptions.ConnectionError:
                print(f"   [-] Connection dropped. Retrying ({attempt + 1}/{max_retries}) in 10s...")
                time.sleep(10) # Wait 10 seconds before knocking on the door again
                if attempt == max_retries - 1:
                    text_snippet = "[Network Error: Connection forcibly closed by host after retries]"
                    
            except Exception as e:
                print(f"   [-] Download error: {e}")
                text_snippet = f"[Download Error: {str(e)}]"
                break # Break on other non-connection errors
        
        current_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        output_rows.append({
            "Institution": INSTITUTION_NAME,
            "Major Section": "Promociones Personas",
            "Promo Name": promo['name'],
            "PDF URL": promo['pdf_url'],
            "Text Snippet (First 500 Chars)": text_snippet,
            "Scraped Date": current_date
        })
        
        # Rate-limiting cushion
        if index < len(active_queue):
            time.sleep(REQUEST_DELAY)

    # Output to clean simplified spreadsheet
    if output_rows:
        print(
            f"\n[*] Exporting flat dataset array to: "
            f"{CSV_FILENAME}"
        )
        fields = [
            "Institution", 
            "Major Section", 
            "Promo Name", 
            "PDF URL", 
            "Text Snippet (First 500 Chars)",
            "Scraped Date"
        ]
        
        with open(
            CSV_FILENAME, mode='w', newline='', encoding='utf-8-sig'
        ) as output_file:
            writer = csv.DictWriter(output_file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(output_rows)
            
        print("[✓] Finished successfully! Output file is ready.")

if __name__ == "__main__":
    main()