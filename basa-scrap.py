import os
import io
import re
import csv
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote
import pypdf

# Configuration
BASE_URL = "https://www.bancobasa.com.py"
START_URL = f"{BASE_URL}/promociones-personas"
CSV_FILENAME = "basa_promotions_raw_preview.csv"
REQUEST_DELAY = 2.0  # Politeness delay between PDF downloads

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
        reader = pypdf.PdfReader(pdf_file)
        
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
    
    # MODIFICACIÓN: Se procesa la lista completa sin límites de rebanado
    active_queue = pdf_promotions
    print(
        f"[*] Unlimited run active: Processing all "
        f"{len(active_queue)} discovered targets.\n"
    )
    
    output_rows = []

    for index, promo in enumerate(active_queue, start=1):
        print(
            f"[{index}/{len(active_queue)}] Downloading & "
            f"extracting text: {promo['name']}"
        )
        
        try:
            pdf_response = requests.get(
                promo['pdf_url'], headers=HEADERS, timeout=20
            )
            pdf_response.raise_for_status()
            
            # Get the raw text snapshot block safely
            text_snippet = extract_pdf_snippet(
                pdf_response.content, max_chars=500
            )
            
        except Exception as e:
            print(f"   [-] Download error: {e}")
            text_snippet = f"[Network / Download Error: {str(e)}]"
        
        output_rows.append({
            "Promo Name": promo['name'],
            "PDF URL": promo['pdf_url'],
            "Text Snippet (First 500 Chars)": text_snippet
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
            "Promo Name", 
            "PDF URL", 
            "Text Snippet (First 500 Chars)"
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