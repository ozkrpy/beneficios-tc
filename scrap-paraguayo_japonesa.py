import os
import io
import re
import csv
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

# Import the new pure-Python OCR engine
try:
    import easyocr
    
    print(
        "[*] Initializing EasyOCR Engine...\n"
        "    (Note: It may take a moment to download the Spanish "
        "model into your .venv on the very first run)."
    )
    # Initialize the reader once globally to save processing time.
    # gpu=False ensures it runs on standard CPUs without requiring 
    # complex NVIDIA CUDA setups.
    ocr_reader = easyocr.Reader(['es'], gpu=False)
    OCR_AVAILABLE = True
except ImportError:
    OCR_AVAILABLE = False
    print("[-] EasyOCR not found. Falling back to alt text.")

# Configuration
INSTITUTION_NAME = "Financiera Paraguayo Japonesa"
START_URL = "https://www.fpj.com.py/personas/tarjetas/beneficios"
BASE_URL = "https://www.fpj.com.py"
CSV_FILENAME = "csv-paraguayo_japonesa_promociones.csv"

REQUEST_DELAY = 2.0  # Polite interval for image downloading
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

def extract_text_from_image(image_bytes, max_chars=1000):
    """
    Performs OCR on an image stream using EasyOCR to extract
    the embedded Terms and Conditions text.
    """
    if not OCR_AVAILABLE:
        return "[OCR Not Available - Text extraction skipped]"
        
    try:
        # EasyOCR natively supports reading directly from byte streams.
        # detail=0 returns just the strings, omitting bounding box data.
        # paragraph=True groups nearby text together logically.
        extracted_list = ocr_reader.readtext(
            image_bytes, 
            detail=0, 
            paragraph=True
        )
        
        # Join the list of detected paragraphs into a single string
        raw_text = " ".join(extracted_list)
        
        # Clean up line breaks and excessive whitespace
        cleaned_text = re.sub(r'\s+', ' ', raw_text).strip()
        
        if not cleaned_text:
            return "[No readable text found in image]"
            
        return cleaned_text[:max_chars]
        
    except Exception as e:
        return f"[Error processing image OCR: {e}]"

def build_category_map(soup):
    """
    Parses the top carousel to map data-id to the human-readable 
    category name (e.g., '11' -> 'Farmacias').
    """
    category_map = {}
    print("[*] Extracting Category Mapping...")
    
    filter_items = soup.select('.item-categoria-filter')
    
    for item in filter_items:
        cat_id = item.get('data-id')
        span = item.find('span')
        
        if cat_id and span:
            cat_name = span.get_text(strip=True)
            category_map[cat_id] = cat_name
            
    print(f"[✓] Mapped {len(category_map)} major categories.")
    return category_map

def parse_modals_for_hires_images(soup):
    """
    Finds all Bootstrap modals on the page and extracts the 
    high-resolution image source meant for the T&Cs.
    """
    modal_map = {}
    modals = soup.select('.modal')
    
    for modal in modals:
        modal_id = modal.get('id')
        img_tag = modal.find('img')
        
        if modal_id and img_tag and img_tag.get('src'):
            modal_map[f"#{modal_id}"] = urljoin(
                BASE_URL, img_tag['src']
            )
            
    return modal_map

def main():
    print(f"[*] Accessing FPJ Beneficios Portal -> {START_URL}")
    
    try:
        response = requests.get(START_URL, headers=HEADERS, timeout=20)
        response.raise_for_status()
    except Exception as e:
        print(f"[-] Critical Error accessing portal: {e}")
        return

    soup = BeautifulSoup(response.text, 'html.parser')
    
    # 1. Build the lookup dictionaries based on the DOM structure
    categories = build_category_map(soup)
    high_res_modals = parse_modals_for_hires_images(soup)
    
    # 2. Locate all the individual benefit cards
    promo_cards = soup.select('.div-card-beneficios')
    print(f"[*] Found {len(promo_cards)} promotion cards. Processing...")
    
    output_rows = []
    
    for idx, card in enumerate(promo_cards, start=1):
        cat_id = card.get('data-categoria-id')
        major_section = categories.get(cat_id, "General / Sin Categoría")
        
        # FIX: The Bootstrap modal attributes are on the <img> tag directly!
        img_tag = card.find('img', attrs={'data-bs-toggle': 'modal'})
        
        if not img_tag:
            continue
            
        raw_alt_text = img_tag.get('alt', 'Promo FPJ').strip()
        business_name_words = raw_alt_text.split()[:4]
        business_name = " ".join(business_name_words).title()
        
        # Grab the target modal ID directly from the image tag
        target_modal_id = img_tag.get('data-bs-target')
        image_url = high_res_modals.get(
            target_modal_id, 
            urljoin(BASE_URL, img_tag.get('src', ''))
        )
        
        print(
            f"    [{idx}/{len(promo_cards)}] Digging: {business_name} "
            f"({major_section})"
        )
        
        snippet = ""
        # 3. Download the image and run EasyOCR to extract the text
        if image_url:
            try:
                img_res = requests.get(
                    image_url, headers=HEADERS, timeout=15
                )
                img_res.raise_for_status()
                
                if OCR_AVAILABLE:
                    snippet = extract_text_from_image(
                        img_res.content, max_chars=1000
                    )
                else:
                    snippet = f"[Fallback Description]: {raw_alt_text}"
                    
            except Exception as e:
                snippet = f"[Network error downloading image: {e}]"
                
            time.sleep(REQUEST_DELAY)
            
        output_rows.append({
            "Institution": INSTITUTION_NAME,
            "Major Section": major_section,
            "Business Name": business_name,
            "PDF URL": image_url,
            "Text Snippet (First 1000 Chars)": snippet
        })

    # 4. Export the structured matrix to CSV
    if output_rows:
        print(
            f"\n[*] Exporting aligned data matrix to: "
            f"{CSV_FILENAME}"
        )
        fields = [
            "Institution",
            "Major Section",
            "Business Name",
            "PDF URL",
            "Text Snippet (First 1000 Chars)"
        ]
        
        with open(
            CSV_FILENAME, mode='w', newline='', encoding='utf-8-sig'
        ) as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(output_rows)
            
        print(
            f"[✓] Scrape complete! {len(output_rows)} "
            f"promotions extracted and localized."
        )
    else:
        print(
            "[-] Zero records produced. Please inspect "
            "network pipeline."
        )

if __name__ == "__main__":
    main()