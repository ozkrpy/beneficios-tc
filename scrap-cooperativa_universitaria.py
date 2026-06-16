import os
import io
import re
import csv
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote
import pypdf
from datetime import datetime

# Configuration
BASE_URL = "https://www.universitaria.coop"
START_URL = f"{BASE_URL}/promociones"
CSV_FILENAME = "csv-cooperativa_universitaria_promociones.csv"
INSTITUTION_NAME = "Cooperativa Universitaria"

REQUEST_DELAY = 5.0  # Politeness interval
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

def extract_pdf_snippet(pdf_bytes, max_chars=1000):
    """Extracts raw text from a PDF stream up to N characters."""
    try:
        pdf_file = io.BytesIO(pdf_bytes)
        reader = pypdf.PdfReader(pdf_file)
        full_text = ""
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                full_text += page_text + " "
            if len(full_text) >= max_chars * 2:
                break
        cleaned_text = re.sub(r'\s+', ' ', full_text).strip()
        return cleaned_text[:max_chars] if cleaned_text else "[Scanned Image/No Text Layer]"
    except Exception as e:
        return f"[Error parsing PDF text: {str(e)}]"

def main():
    print(f"[*] Connecting to index root: {START_URL}")
    try:
        response = requests.get(START_URL, headers=HEADERS, timeout=15)
        response.raise_for_status()
    except Exception as e:
        print(f"[-] Root connection failed: {e}")
        return

    soup = BeautifulSoup(response.text, 'html.parser')
    
    # Identify the major category blocks
    category_elements = soup.find_all(class_=lambda x: x and 'item-promociones' in x)
    categories = []
    
    for idx, element in enumerate(category_elements):
        link_tag = element if element.name == 'a' else element.find('a', href=True)
        if link_tag and link_tag.get('href'):
            section_name = element.get_text(strip=True) or link_tag.get('title', f"Category {idx+1}")
            categories.append({
                'name': section_name,
                'url': urljoin(BASE_URL, link_tag['href'])
            })

    print(f"[✓] Identified {len(categories)} major promotion sections.")
    output_rows = []
    
    # ==================== DEDUPLICATION REGISTRY ====================
    # Keeps track of unique assets globally to prevent nested container double-counting
    seen_promos = set()

    # Loop through each major category page
    for cat in categories:
        print(f"\n---> Entering Section: '{cat['name']}'")
        time.sleep(REQUEST_DELAY)
        
        try:
            cat_response = requests.get(cat['url'], headers=HEADERS, timeout=15)
            cat_response.raise_for_status()
        except Exception as e:
            print(f"     [-] Skipping sub-page path: {e}")
            continue
            
        cat_soup = BeautifulSoup(cat_response.text, 'html.parser')
        
        # Strip away common noise containers (Header, Footer, Sidebars)
        for noise_tag in ['footer', 'header', 'nav', 'aside', '.footer', '.header']:
            for found in cat_soup.select(noise_tag):
                found.decompose() 
        
        # Target the explicit parent grid container holding the cards
        main_content_area = (
            cat_soup.find('main') or 
            cat_soup.find(id='content') or 
            cat_soup.find(class_='component-content') or
            cat_soup.find(class_='item-page') or
            cat_soup.body
        )
        
        # Identify individual card boundaries dynamically
        cards = main_content_area.find_all(class_=lambda x: x and any(term in x.lower() for term in ['card', 'promo', 'box-item', 'col-', 'grid-item']))
        
        if not cards:
            pdf_anchors = [a for a in main_content_area.find_all('a', href=True) if '.pdf' in a['href'].lower()]
            cards = [a.find_parent(['div', 'article', 'li']) for a in pdf_anchors]
            cards = list(filter(None, set(cards))) 
            
        print(f"     Isolated {len(cards)} raw card containers. Filtering internal contents...")
        
        # Extract fields strictly *inside* each isolated card container
        for card in cards:
            pdf_link_tag = card.find('a', href=True, string=lambda text: text and '.pdf' in text.lower()) or \
                           card.find('a', href=re.compile(r'\.pdf$', re.IGNORECASE))
            
            if not pdf_link_tag:
                continue 
                
            pdf_url = urljoin(BASE_URL, pdf_link_tag['href'])
            
            # Extract business name cleanly
            heading_el = card.find(['h3', 'h4', 'h2', 'h5', 'strong'])
            if heading_el:
                business_name = heading_el.get_text(strip=True)
            else:
                business_name = pdf_link_tag.get_text(strip=True)
                
            if not business_name or any(g in business_name.lower() for g in ['ver', 'bases', 'condiciones', 'pdf', 'descargar']):
                all_card_text = card.get_text(" ", strip=True)
                business_name = all_card_text.split("Ver")[0].split("Bases")[0].strip()
            
            if not business_name or len(business_name) < 2:
                business_name = os.path.splitext(os.path.basename(unquote(pdf_link_tag['href'])))[0].replace('-', ' ').title()

            # ==================== DEDUPLICATION LAYER ====================
            # Generate a unique structural fingerprint for this specific merchant item
            promo_fingerprint = (business_name.lower().strip(), pdf_url.lower().strip())
            
            if promo_fingerprint in seen_promos:
                # Silently skip because this nested component or link was already handled
                continue
                
            # Register asset to block future duplicates
            seen_promos.add(promo_fingerprint)
            # =============================================================

            print(f"     • Processing Card Asset: {business_name}")
            
            # Download file data stream safely
            time.sleep(REQUEST_DELAY)
            try:
                pdf_res = requests.get(pdf_url, headers=HEADERS, timeout=15)
                pdf_res.raise_for_status()
                snippet = extract_pdf_snippet(pdf_res.content, max_chars=1000)
            except Exception as e:
                snippet = f"[Network error reading file: {e}]"

            current_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            output_rows.append({
                "Institution": INSTITUTION_NAME,
                "Major Section": cat['name'],
                "Business Name": business_name,
                "PDF URL": pdf_url,
                "Text Snippet (First 1000 Chars)": snippet,
                "Scraped Date": current_date
            })

    # Export unique database records to CSV file
    if output_rows:
        print(f"\n[*] Exporting aligned data to: {CSV_FILENAME}")
        fields = [
            "Institution", 
            "Major Section", 
            "Business Name", 
            "PDF URL", 
            "Text Snippet (First 1000 Chars)",
            "Scraped Date"
        ]
        with open(CSV_FILENAME, mode='w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(output_rows)
        print(f"[✓] Scraping complete! {len(output_rows)} unique cards saved cleanly.")
    else:
        print("\n[-] Extraction complete: 0 unique promotional cards resolved.")

if __name__ == "__main__":
    main()