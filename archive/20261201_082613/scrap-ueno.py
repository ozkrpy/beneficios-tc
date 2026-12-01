import os
import io
import re
import csv
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote, urlparse
from datetime import datetime
import pypdf

# Configuración
INSTITUTION_NAME = "Ueno Bank"
LEGAL_URL = "https://www.ueno.com.py/informacion-legal/"
CSV_FILENAME = "csv-ueno_promociones.csv"
REQUEST_DELAY = 2

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

def extract_pdf_snippet(pdf_bytes, max_chars=1000):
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
        return re.sub(r'\s+', ' ', full_text).strip()[:max_chars]
    except Exception as e:
        return f"[Error parsing PDF text: {e}]"

def clean_name_from_url(url):
    try:
        decoded_url = unquote(url)
        parsed_uri = urlparse(decoded_url)
        clean_path = parsed_uri.path.strip('/')
        if not clean_path:
            return "Alianza Detalle"
        base_segment = os.path.basename(clean_path)
        clean_name = re.sub(r'[-_%\d]+', ' ', base_segment).strip()
        return clean_name.title() if clean_name else "Promo Link"
    except:
        return "Alianza Detalle"

def process_target_url(target_url):
    """Descarga el contenido de la promoción o extrae el texto del PDF embebido."""
    snippet = ""
    try:
        res = requests.get(target_url, headers=HEADERS, timeout=15)
        res.raise_for_status()
        
        # Si apunta directamente a un PDF
        if target_url.lower().endswith(".pdf") or "application/pdf" in res.headers.get("Content-Type", "").lower():
            return extract_pdf_snippet(res.content)
        
        # Si es una página intermedia, buscamos el PDF que está adentro
        soup = BeautifulSoup(res.text, 'html.parser')
        pdf_anchor = soup.find('a', href=re.compile(r'\.pdf', re.IGNORECASE))
        if pdf_anchor:
            pdf_url = urljoin(target_url, pdf_anchor['href'])
            pdf_res = requests.get(pdf_url, headers=HEADERS, timeout=15)
            pdf_res.raise_for_status()
            snippet = extract_pdf_snippet(pdf_res.content)
        else:
            snippet = re.sub(r'\s+', ' ', soup.get_text()).strip()[:1000]
    except Exception as e:
        snippet = f"[Error recuperando información: {e}]"
    return snippet

def main():
    print(f"[*] Conectando al repositorio de Información Legal: {LEGAL_URL}")
    try:
        res = requests.get(LEGAL_URL, headers=HEADERS, timeout=20)
        res.raise_for_status()
    except Exception as e:
        print(f"[-] Error crítico al acceder a la URL principal: {e}")
        return

    soup = BeautifulSoup(res.text, 'html.parser')
    
    # Buscamos todos los enlaces que contengan la estructura 'beneficio-byc'
    promo_anchors = soup.find_all('a', href=re.compile(r'/beneficio-byc/'))
    print(f"[✓] Se detectaron {len(promo_anchors)} promociones indexadas en la matriz legal.")

    output_rows = {}
    current_date_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for idx, anchor in enumerate(promo_anchors, start=1):
        href = anchor.get_attribute_list('href')[0]
        full_url = urljoin(LEGAL_URL, href)
        
        # Evitar procesar páginas duplicadas en el bucle
        if full_url in output_rows:
            continue
            
        print(f"   [{idx}/{len(promo_anchors)}] Analizando nodo activo: {full_url}")
        
        business_name = clean_name_from_url(full_url)
        snippet = process_target_url(full_url)
        
        # Guardamos usando el nombre comercial como clave única (Deduplicación automática)
        output_rows[business_name.lower()] = {
            "Institution": INSTITUTION_NAME,
            "Major Section": "Información Legal / Beneficios",
            "Business Name": business_name,
            "PDF URL": full_url,
            "Text Snippet (First 1000 Chars)": snippet,
            "Scraped Date": current_date_str
        }
        time.sleep(REQUEST_DELAY)

    if output_rows:
        print(f"\n[*] Exportando {len(output_rows)} filas consolidadas a: {CSV_FILENAME}")
        fields = ["Institution", "Major Section", "Business Name", "PDF URL", "Text Snippet (First 1000 Chars)", "Scraped Date"]
        with open(CSV_FILENAME, mode='w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(output_rows.values())
        print("[✓] ¡Proceso completado exitosamente!")
    else:
        print("[-] No se pudieron extraer filas válidas de la estructura web.")

if __name__ == "__main__":
    main()