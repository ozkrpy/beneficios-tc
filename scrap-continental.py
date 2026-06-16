import os
import re
import csv
import time
import requests
from datetime import datetime

# =============================================================================
# CONFIGURACIÓN OPTIMIZADA (Una sola petición global al catálogo)
# =============================================================================
INSTITUTION_NAME = "Banco Continental"

# RECOMENDACIÓN: Reemplaza esta URL por la dirección exacta que copiaste 
# desde la pestaña Network (Fetch/XHR) al recargar con F5.
API_COMERCIOS_URL = (
    "https://www.bancontinental.com.py/api/comercios?_limit=-1"
)

CSV_FILENAME = "csv-continental_promociones.csv"
REQUEST_DELAY = 5.0  # Prácticamente inmediato ya que no requiere sub-páginas

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.bancontinental.com.py/"
}

def clean_text_block(raw_text):
    """Limpia el exceso de espacios, tabulaciones y saltos de línea."""
    if not raw_text:
        return ""
    cleaned = re.sub(r'\s+', ' ', raw_text).strip()
    return cleaned[:1000]

def main():
    print(f"[*] Starting optimized pipeline for: {INSTITUTION_NAME}")
    output_rows = []
    seen_promos = set()  # Set de control para evitar duplicados estrictos
    
    # -------------------------------------------------------------------------
    # FASE 1: Descarga del Payload Único de Comercios
    # -------------------------------------------------------------------------
    print(f"[*] Fetching master catalogue from API: {API_COMERCIOS_URL}")
    try:
        response = requests.get(API_COMERCIOS_URL, headers=HEADERS, timeout=20)
        response.raise_for_status()
        comercios_data = response.json()
    except Exception as e:
        print(f"[-] Critical Error fetching master data stream: {e}")
        return

    # Normalización adaptativa de la estructura JSON de Strapi/Angular
    if isinstance(comercios_data, dict):
        # Strapi v4 envuelve las listas bajo la propiedad raíz 'data'
        comercios_list = comercios_data.get('data', [])
    else:
        comercios_list = comercios_data

    if not comercios_list:
        print("[-] Aborting: No business entries detected in the response body.")
        return

    print(f"[✓] Successfully downloaded {len(comercios_list)} total objects.")
    print("[*] Processing elements and resolving relational attributes...\n")

    # -------------------------------------------------------------------------
    # FASE 2: Iteración y mapeo directo sobre el set de datos plano
    # -------------------------------------------------------------------------
    for idx, item in enumerate(comercios_list, start=1):
        # Inicialización de variables de extracción por registro
        business_name = "Promo General"
        raw_conditions = ""
        category_name = "Alianzas Continental"  # Categoría de respaldo
        promo_id = str(idx)

        if isinstance(item, dict):
            promo_id = str(item.get('id', promo_id))
            
            # Condicional de desestructuración para esquemas Strapi v4 (attributes)
            if 'attributes' in item:
                attrs = item.get('attributes', {})
                business_name = attrs.get('nombre', attrs.get('title', 'Promo'))
                raw_conditions = attrs.get('descripcion', attrs.get('texto', ''))
                
                # Intentar extraer el rubro dinámico si viene como relación
                rubro_obj = attrs.get('rubro', attrs.get('categoria', {}))
                if isinstance(rubro_obj, dict):
                    r_data = rubro_obj.get('data', {})
                    if isinstance(r_data, dict):
                        r_attrs = r_data.get('attributes', {})
                        category_name = r_attrs.get('nombre', category_name)
                    else:
                        category_name = rubro_obj.get('nombre', category_name)
            else:
                # Esquema de API plana estándar (Strapi v3 o desarrollos propios)
                business_name = item.get('nombre', item.get('comercio', 'Promo'))
                raw_conditions = item.get('descripcion', item.get('texto', ''))
                
                # Extracción del rubro en raíces de primer nivel
                rubro_node = item.get('rubro', item.get('categoria', {}))
                if isinstance(rubro_node, dict):
                    category_name = rubro_node.get('nombre', category_name)
                elif isinstance(rubro_node, str):
                    category_name = rubro_node

        # Control de Duplicados: Si ya procesamos este ID exacto, lo omitimos
        if promo_id in seen_promos:
            continue
        seen_promos.add(promo_id)

        # Limpieza de textos para la persistencia de datos en columnas
        snippet = clean_text_block(raw_conditions)
        
        # Como los datos se abren en un modal interactivo usando JS, 
        # guardamos una URL de referencia semántica limpia para el analista.
        reference_url = (
            f"https://www.bancontinental.com.py/club-descuentos"
            f"#modal-{promo_id}"
        )

        print(
            f"    [{len(seen_promos)}] Mapping Entity: {business_name[:40]} "
            f"-> Category: {category_name}"
        )

        current_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        output_rows.append({
            "Institution": INSTITUTION_NAME,
            "Major Section": category_name,
            "Business Name": business_name,
            "PDF URL": reference_url,
            "Text Snippet (First 1000 Chars)": snippet,
            "Scraped Date": current_date
        })

    # -------------------------------------------------------------------------
    # FASE 3: Exportación final al archivo unificado CSV
    # -------------------------------------------------------------------------
    if output_rows:
        print(
            f"\n[*] Committing sanitized data matrix to file "
            f"system: {CSV_FILENAME}"
        )
        fields = [
            "Institution", 
            "Major Section", 
            "Business Name", 
            "PDF URL", 
            "Text Snippet (First 1000 Chars)",
            "Scraped Date"
        ]
        
        with open(
            CSV_FILENAME, mode='w', newline='', encoding='utf-8-sig'
        ) as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(output_rows)
            
        print(
            f"[✓] Scrape complete! Successfully archived "
            f"{len(output_rows)} clean records without duplications."
        )
    else:
        print("\n[-] Pipeline closed. Zero entries saved.")

if __name__ == "__main__":
    main()
    