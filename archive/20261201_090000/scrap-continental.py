import os
import re
import csv
import time
import requests
from datetime import datetime

# =============================================================================
# CONFIGURACIÓN OPTIMIZADA (Extracción Directa desde API JSON)
# =============================================================================
INSTITUTION_NAME = "Banco Continental"
# MAIN_BENEFITS_URL = "https://www.bancontinental.com.py/personas/beneficios"
MAIN_BENEFITS_URL = "https://www.bancontinental.com.py/#/club-continental/"
API_COMERCIOS_URL = "https://www.bancontinental.com.py/api/comercios?_limit=-1"

CSV_FILENAME = "csv-continental_promociones.csv"
REQUEST_DELAY = 2.0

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
    """Limpia etiquetas HTML, excesos de espacios y saltos de línea."""
    if not raw_text:
        return ""
    # Remover etiquetas HTML remanentes del JSON si existen
    clean = re.sub(r'<[^>]+>', ' ', str(raw_text))
    # Normalizar espacios en blanco
    clean = re.sub(r'\s+', ' ', clean)
    return clean.strip()

def run_scraper():
    print(f"[*] Starting scraper module for: {INSTITUTION_NAME}")
    print(f"[*] Fetching master promotional catalog metadata from API...")
    
    try:
        response = requests.get(API_COMERCIOS_URL, headers=HEADERS, timeout=30)
        response.raise_for_status()
        comercios_data = response.json()
    except Exception as e:
        print(f"[X] Critical error connecting to Continental API: {e}")
        return

    output_rows = []
    # Usamos un set para evitar cargar comercios con nombres duplicados en la misma sección
    seen_promos = set()

    # Validar que la respuesta sea una lista de objetos
    if not isinstance(comercios_data, list):
        # Si viene envuelto en un objeto clave (ej. comercios_data.get('data')) adaptarlo aquí:
        if isinstance(comercios_data, dict) and "data" in comercios_data:
            comercios_data = comercios_data["data"]
        else:
            print("[X] Unexpected API JSON structure.")
            return

    print(f"[✓] Successfully retrieved {len(comercios_data)} raw merchant items.")

    for item in comercios_data:
        # 1. Extracción de Metadatos del Comercio
        business_name = clean_text_block(item.get("nombre", item.get("title", "Comercio Innominado")))
        
        # Intentar obtener la categoría/rubro asignada en el JSON
        category_obj = item.get("categoria") or item.get("rubro") or {}
        category_name = "Beneficios Generales"
        if isinstance(category_obj, dict) and "nombre" in category_obj:
            category_name = clean_text_block(category_obj["nombre"])
        elif isinstance(category_obj, str):
            category_name = clean_text_block(category_obj)

        # Clave única de deduplicación para este lote
        promo_key = (category_name.lower(), business_name.lower())
        if promo_key in seen_promos:
            continue

        # 2. Consolidación de información del Modal (Descripciones y Legales)
        # Extraemos todos los fragmentos textuales que se renderizarían dinámicamente en el modal
        descripcion = item.get("descripcion") or item.get("description") or ""
        legales = item.get("legales") or item.get("condiciones") or ""
        beneficio_detalle = item.get("beneficio") or item.get("descuento") or ""
        dias_vigencia = item.get("dias") or item.get("vigencia") or ""

        # Armamos un snippet explicativo robusto combinando la info disponible
        text_parts = []
        if beneficio_detalle:
            text_parts.append(f"Beneficio: {beneficio_detalle}")
        if dias_vigencia:
            text_parts.append(f"Días/Vigencia: {dias_vigencia}")
        if descripcion:
            text_parts.append(f"Descripción: {descripcion}")
        if legales:
            text_parts.append(f"Términos Legales: {legales}")

        full_snippet = clean_text_block(" | ".join(text_parts))
        
        # Truncar con seguridad para el campo de la matriz
        snippet_truncated = full_snippet[:1000] if full_snippet else "Sin descripción disponible en el catálogo digital."

        # 3. Solución a la URL en Blanco:
        # Como las promos se abren en un modal local dentro de la landing, apuntamos a la URL madre de beneficios
        reference_url = MAIN_BENEFITS_URL

        current_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        output_rows.append({
            "Institution": INSTITUTION_NAME,
            "Major Section": category_name,
            "Business Name": business_name,
            "PDF URL": reference_url,
            "Text Snippet (First 1000 Chars)": snippet_truncated,
            "Scraped Date": current_date
        })
        seen_promos.add(promo_key)

    # =========================================================================
    # FASE 3: Exportación Final al Sistema de Archivos
    # =========================================================================
    if output_rows:
        print(f"\n[*] Committing sanitized data matrix to file system: {CSV_FILENAME}")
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
            
        print(f"[✓] Scrape complete! Successfully archived {len(output_rows)} clean records without duplications.")
    else:
        print("[X] No entries compiled. Check if the structure of the API endpoint changed.")

if __name__ == "__main__":
    run_scraper()