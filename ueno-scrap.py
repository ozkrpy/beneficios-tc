import os
import io
import re
import csv
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote, urlparse
import pypdf

# Configuration
INSTITUTION_NAME = "Ueno Bank"
START_URL = "https://www.ueno.com.py/alianzas-ueno/"
CSV_FILENAME = "ueno_promotions_clean.csv"

REQUEST_DELAY = 4.0  # Polite interval to avoid server rate-limiting
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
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
        return cleaned_text[:max_chars]
    except Exception as e:
        return f"[Error parsing PDF text: {e}]"

def extract_hyperlinks_from_pdf(pdf_bytes):
    """Inspects PDF annotations (/Annots) to find embedded action URIs."""
    urls = []
    try:
        pdf_file = io.BytesIO(pdf_bytes)
        reader = pypdf.PdfReader(pdf_file)
        
        for page_idx, page in enumerate(reader.pages):
            if page.annotations:
                for annot in page.annotations:
                    annot_obj = annot.get_object()
                    if annot_obj and '/A' in annot_obj:
                        action = annot_obj['/A'].get_object()
                        if '/URI' in action:
                            uri = action['/URI']
                            uri_clean = uri.strip()
                            if uri_clean.startswith("http"):
                                urls.append(uri_clean)
    except Exception as e:
        print(f"   [-] Error reading PDF annotation objects: {e}")
        
    seen = set()
    return [x for x in urls if not (x in seen or seen.add(x))]

def clean_name_from_url(url):
    """Extracts a clean, human-readable business name from any URL."""
    try:
        # Decodificar caracteres especiales como %20 o %C3
        decoded_url = unquote(url)
        parsed_uri = urlparse(decoded_url)
        
        # Remover las barras diagonales del inicio y del final de la ruta
        clean_path = parsed_uri.path.strip('/')
        if not clean_path:
            return "Alianza Detalle"
            
        # Aislar de forma segura el último segmento real de la ruta
        base_segment = os.path.basename(clean_path)
        
        # Reemplazar guiones, guiones bajos y números por espacios limpios
        clean_name = re.sub(r'[-_%\d]+', ' ', base_segment).strip()
        return clean_name.title() if clean_name else "Promo Link"
    except:
        return "Alianza Detalle"

def main():
    print(
        f"[*] Phase 1: Accessing Ueno Landing Portal -> "
        f"{START_URL}"
    )
    try:
        response = requests.get(START_URL, headers=HEADERS, timeout=20)
        response.raise_for_status()
    except Exception as e:
        print(f"[-] Critical Error accessing portal index: {e}")
        return

    soup = BeautifulSoup(response.text, 'html.parser')
    
    # Redirección optimizada usando expresiones regulares estrictas
    master_pdf_anchor = soup.find(
        'a', href=re.compile(r'\.pdf$', re.IGNORECASE)
    )

    if master_pdf_anchor:
        master_pdf_url = urljoin(START_URL, master_pdf_anchor['href'])
        print(f"[✓] Isolated Master PDF Target: {master_pdf_url}")
    else:
        print(
            "[-] Aborting: No Master PDF guide asset targets isolated."
        )
        return
    
    # Phase 2: Fetch and Extract URIs from Master Document
    print(
        "[*] Phase 2: Downloading master asset stream "
        "and reading embedded links..."
    )
    try:
        pdf_res = requests.get(master_pdf_url, headers=HEADERS, timeout=20)
        pdf_res.raise_for_status()
        sub_urls = extract_hyperlinks_from_pdf(pdf_res.content)
    except Exception as e:
        print(f"[-] Network connection error downloading main brochure: {e}")
        return

    print(
        f"[✓] Found {len(sub_urls)} sub-destinations "
        f"mapped inside the master PDF index."
    )
    
    output_rows = []
    
    # Phase 3: Walk down through each extracted hyperlink condition
    for idx, target_url in enumerate(sub_urls, start=1):
        print(
            f"    [{idx}/{len(sub_urls)}] Parsing conditions "
            f"target: {target_url}"
        )
        
        business_name = clean_name_from_url(target_url)
        major_section = "Alianzas ueno"
        
        time.sleep(REQUEST_DELAY)
        
        snippet = ""
        # Caso A: El enlace del documento maestro ya apunta directo a un PDF
        if target_url.lower().endswith(".pdf"):
            try:
                sub_res = requests.get(
                    target_url, headers=HEADERS, timeout=15
                )
                sub_res.raise_for_status()
                snippet = extract_pdf_snippet(
                    sub_res.content, max_chars=1000
                )
            except Exception as e:
                snippet = f"[Network error scraping target document: {e}]"
        
        # Caso B: El enlace apunta a una Landing Page HTML intermedia
        else:
            try:
                sub_res = requests.get(
                    target_url, headers=HEADERS, timeout=15
                )
                sub_res.raise_for_status()
                sub_soup = BeautifulSoup(sub_res.text, 'html.parser')
                
                # BÚSQUEDA PROFUNDA: ¿Tiene la página un PDF interno de TyC?
                nested_pdf_anchor = sub_soup.find(
                    'a', href=re.compile(r'\.pdf', re.IGNORECASE)
                )
                
                if nested_pdf_anchor:
                    nested_pdf_url = urljoin(
                        target_url, nested_pdf_anchor['href']
                    )
                    
                    # CORRECCIÓN: Variable corregida de nested_uri_log a nested_pdf_url
                    print(
                        f"        [→] Deep-linked PDF detected: "
                        f"{nested_pdf_url[:60]}..." 
                        if len(nested_pdf_url) > 60 
                        else f"        [→] Deep-linked PDF detected: "
                        f"{nested_pdf_url}"
                    )
                    
                    # Descargar y procesar el documento final indexado
                    pdf_deep_res = requests.get(
                        nested_pdf_url, headers=HEADERS, timeout=15
                    )
                    pdf_deep_res.raise_for_status()
                    snippet = extract_pdf_snippet(
                        pdf_deep_res.content, max_chars=1000
                    )
                else:
                    # Respaldo: Extraer el texto plano si no hay PDF interno
                    raw_text = sub_soup.get_text()
                    cleaned_html_text = re.sub(r'\s+', ' ', raw_text).strip()
                    snippet = cleaned_html_text[:1000]
                    
            except Exception as e:
                snippet = f"[HTML parse error reading layout node: {e}]"

        output_rows.append({
            "Institution": INSTITUTION_NAME,
            "Major Section": major_section,
            "Business Name": business_name,
            "PDF URL": target_url,
            "Text Snippet (First 1000 Chars)": snippet
        })

    # Phase 4: Output structured database array to flat file format 
    if output_rows:
        print(
            f"\n[*] Exporting aligned data matrix to file "
            f"storage: {CSV_FILENAME}"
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
            f"internal promotion conditions stored."
        )
    else:
        print(
            "[-] Zero records produced. Please inspect "
            "network pipeline parameters."
        )

if __name__ == "__main__":
    main()