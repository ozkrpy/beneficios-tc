import os
import io
import re
import csv
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote
from datetime import datetime
import pypdf

# Configuración
INSTITUTION_NAME = "Banco Itaú"
BASE_URL = "https://www.itau.com.py"
BENEFITS_URL = "https://www.itau.com.py/beneficios"
CSV_FILENAME = "csv-itau_promociones.csv"
REQUEST_DELAY = 10

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
}

def clean_text(text):
    """Limpia espacios en blanco redundantes y saltos de línea."""
    if not text:
        return ""
    return re.sub(r'\s+', ' ', text).strip()

def clean_business_name(raw_name):
    """Normaliza el nombre comercial del comercio o categoría."""
    if not raw_name:
        return "Promoción Itaú"
    cleaned = clean_text(raw_name)
    # Eliminar palabras como 'ver más', 'legales', etc.
    cleaned = re.sub(r'^(ver más|ver legajo|bases y condiciones|legales)\s*', '', cleaned, flags=re.I)
    return cleaned.title() if cleaned else "Promoción Itaú"

def extract_pdf_snippet(pdf_bytes, max_chars=1000):
    """Extrae texto de un archivo PDF si la condición/legal está en formato PDF."""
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
        return clean_text(full_text)[:max_chars]
    except Exception as e:
        print(f"      [!] Error leyendo PDF: {e}")
        return ""

def process_target_url(url, fallback_snippet=""):
    """
    Inspecciona la URL final del beneficio. Si es un PDF, lo procesa con PyPDF.
    Si es una página HTML interna, extrae las cláusulas legales o texto descriptivo.
    """
    try:
        response = requests.get(url, headers=HEADERS, timeout=12)
        if response.status_code != 200:
            return fallback_snippet[:1000]

        content_type = response.headers.get("Content-Type", "").lower()

        # Caso 1: El enlace apunta directamente a un documento PDF legal
        if "application/pdf" in content_type or url.lower().endswith(".pdf"):
            snippet = extract_pdf_snippet(response.content)
            return snippet if snippet else fallback_snippet[:1000]

        # Caso 2: Es una página web de detalle/legal
        soup = BeautifulSoup(response.text, 'html.parser')

        # Buscar contenedores típicos de texto legal / bases y condiciones
        legal_selectors = [
            ".legales", ".bases-condiciones", "#legales", 
            ".terms-and-conditions", ".promo-detail", ".description", "article"
        ]
        
        legal_text = ""
        for selector in legal_selectors:
            container = soup.select_one(selector)
            if container:
                legal_text = container.get_text(separator=' ')
                break

        if not legal_text:
            # Si no hay un contenedor legal específico, extraer el cuerpo del texto relevante
            legal_text = soup.get_text(separator=' ')

        cleaned_text = clean_text(legal_text)
        return cleaned_text[:1000] if len(cleaned_text) > 20 else fallback_snippet[:1000]

    except Exception as e:
        print(f"      [!] Error consultando URL {url}: {e}")
        return fallback_snippet[:1000]

def main():
    current_date_str = datetime.now().strftime("%Y-%m-%d")
    print(f"[*] Iniciando Web Scraper - {INSTITUTION_NAME}")
    print(f"[*] Conectando a: {BENEFITS_URL}")

    session = requests.Session()
    session.headers.update(HEADERS)

    try:
        res = session.get(BENEFITS_URL, timeout=15)
        if res.status_code != 200:
            print(f"[!] Error HTTP {res.status_code} al acceder a {BENEFITS_URL}")
            return
    except Exception as e:
        print(f"[!] No se pudo conectar al sitio principal: {e}")
        return

    soup = BeautifulSoup(res.text, 'html.parser')
    output_rows = {}

    # -------------------------------------------------------------------------
    # FASE 1: Extraer Beneficios Fijos (Carrusel / Categorías)
    # -------------------------------------------------------------------------
    print("\n[+] Fase 1: Escaneando Beneficios Fijos (Carrusel de Categorías)...")
    carousel_cards = soup.select('.carousel-item, .category-card, .swiper-slide, [class*="category"], [class*="carrusel"]')
    
    if not carousel_cards:
        # Búsqueda fallback por elementos interactivos del carrusel
        carousel_cards = soup.find_all(['div', 'a'], class_=re.compile(r'card|slide|item|beneficio', re.I))

    print(f"   -> Encontrados {len(carousel_cards)} nodos candidatos en el carrusel.")

    for idx, card in enumerate(carousel_cards, 1):
        anchor = card.find('a', href=True) if card.name != 'a' else card
        if not anchor or not anchor.get('href'):
            continue

        href = anchor['href'].strip()
        full_url = urljoin(BASE_URL, href)
        
        # Ignorar links de navegación principal no relacionados con promociones
        if any(ignore in full_url.lower() for ignore in ['/login', 'javascript:', '#', 'facebook', 'instagram']):
            continue

        # Extraer título / nombre del comercio
        title_elem = card.find(['h2', 'h3', 'h4', 'h5', 'p', 'strong', 'span'])
        raw_title = title_elem.get_text() if title_elem else card.get_text()
        business_name = clean_business_name(raw_title)

        if not business_name or len(business_name) < 2:
            continue

        # Extraer descripción preliminar como fallback snippet
        desc_snippet = clean_text(card.get_text())
        
        print(f"   [{idx}] Procesando Fijo: {business_name}")
        snippet = process_target_url(full_url, fallback_snippet=desc_snippet)

        output_rows[business_name.lower()] = {
            "Institution": INSTITUTION_NAME,
            "Major Section": "Beneficios Fijos (Categorías)",
            "Business Name": business_name,
            "PDF URL": full_url,
            "Text Snippet (First 1000 Chars)": snippet,
            "Scraped Date": current_date_str
        }
        time.sleep(REQUEST_DELAY)

    # -------------------------------------------------------------------------
    # FASE 2: Extraer Beneficios Temporales / Destacados (Sección Inferior)
    # -------------------------------------------------------------------------
    print("\n[+] Fase 2: Escaneando Beneficios Temporales y Destacados...")
    promo_cards = soup.select('.promo-card, .card-beneficio, .promo-item, [class*="promo"], [class*="destacado"]')
    
    if not promo_cards:
        # Fallback para capturar tarjetas y enlaces de legales directos
        promo_cards = soup.find_all('a', href=re.compile(r'/beneficios/|legales|\.pdf', re.I))

    print(f"   -> Encontrados {len(promo_cards)} nodos de promociones temporales.")

    for idx, item in enumerate(promo_cards, 1):
        anchor = item if item.name == 'a' else item.find('a', href=True)
        if not anchor or not anchor.get('href'):
            continue

        href = anchor['href'].strip()
        full_url = urljoin(BASE_URL, href)

        if any(ignore in full_url.lower() for ignore in ['/login', 'javascript:', '#', 'whatsapp']):
            continue

        title_elem = item.find(['h2', 'h3', 'h4', 'h5', 'strong', 'span'])
        raw_title = title_elem.get_text() if title_elem else anchor.get_text()
        business_name = clean_business_name(raw_title)

        if not business_name or len(business_name) < 2:
            continue

        # Evitar sobrescribir si ya lo capturamos en el carrusel fijos
        key = business_name.lower()
        if key in output_rows:
            continue

        desc_snippet = clean_text(item.get_text())
        print(f"   [{idx}] Procesando Temporal: {business_name}")
        snippet = process_target_url(full_url, fallback_snippet=desc_snippet)

        output_rows[key] = {
            "Institution": INSTITUTION_NAME,
            "Major Section": "Promociones Temporales",
            "Business Name": business_name,
            "PDF URL": full_url,
            "Text Snippet (First 1000 Chars)": snippet,
            "Scraped Date": current_date_str
        }
        time.sleep(REQUEST_DELAY)

    # -------------------------------------------------------------------------
    # FASE 3: Exportación Final a CSV
    # -------------------------------------------------------------------------
    if output_rows:
        print(f"\n[*] Exportando {len(output_rows)} filas consolidadas a: {CSV_FILENAME}")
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
            writer.writerows(output_rows.values())
            
        print("[✓] Proceso finalizado exitosamente.")
    else:
        print("[!] No se encontraron promociones para exportar.")

if __name__ == "__main__":
    main()