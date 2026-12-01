import re

import requests

from promo_common import build_row, clean_text, fold, print_summary, write_rows

# =============================================================================
# CONFIGURACIÓN (Extracción directa desde API JSON)
# =============================================================================
INSTITUTION_NAME = "Banco Continental"
MAIN_BENEFITS_URL = "https://www.bancontinental.com.py/#/club-continental/"
API_COMERCIOS_URL = "https://www.bancontinental.com.py/api/comercios?_limit=-1"

CSV_FILENAME = "csv-continental_promociones.csv"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.bancontinental.com.py/",
}


def clean_text_block(raw_text):
    """Quita etiquetas HTML remanentes del JSON y normaliza espacios."""
    if not raw_text:
        return ""
    return clean_text(re.sub(r"<[^>]+>", " ", str(raw_text)))


def run_scraper():
    print(f"[*] Starting scraper module for: {INSTITUTION_NAME}")
    print("[*] Fetching master promotional catalog metadata from API...")

    try:
        response = requests.get(API_COMERCIOS_URL, headers=HEADERS, timeout=30)
        response.raise_for_status()
        comercios_data = response.json()
    except Exception as e:
        print(f"[X] Critical error connecting to Continental API: {e}")
        return

    # Validar que la respuesta sea una lista de objetos
    if not isinstance(comercios_data, list):
        if isinstance(comercios_data, dict) and "data" in comercios_data:
            comercios_data = comercios_data["data"]
        else:
            print("[X] Unexpected API JSON structure.")
            return

    print(f"[✓] Successfully retrieved {len(comercios_data)} raw merchant items.")
    if comercios_data and isinstance(comercios_data[0], dict):
        # Handy to discover whether the API exposes a structured day field
        print(f"[i] API item keys: {sorted(comercios_data[0].keys())}")

    output_rows = []
    seen_promos = set()

    for item in comercios_data:
        if not isinstance(item, dict):
            continue

        # 1. Metadatos del comercio
        business_name = clean_text_block(
            item.get("nombre", item.get("title", "Comercio Innominado"))
        )

        category_obj = item.get("categoria") or item.get("rubro") or {}
        category_name = "Beneficios Generales"
        if isinstance(category_obj, dict) and "nombre" in category_obj:
            category_name = clean_text_block(category_obj["nombre"])
        elif isinstance(category_obj, str):
            category_name = clean_text_block(category_obj)

        # 2. Texto de la promoción (lo que se mostraría en el modal)
        descripcion = clean_text_block(item.get("descripcion") or item.get("description") or "")
        legales = clean_text_block(item.get("legales") or item.get("condiciones") or "")
        beneficio = clean_text_block(item.get("beneficio") or item.get("descuento") or "")
        dias = clean_text_block(item.get("dias") or item.get("vigencia") or "")

        offer_parts = []
        if beneficio:
            offer_parts.append(f"Beneficio: {beneficio}")
        if dias:
            offer_parts.append(f"Días/Vigencia: {dias}")
        if descripcion:
            offer_parts.append(f"Descripción: {descripcion}")
        offer_text = " | ".join(offer_parts)

        # 3. Deduplicación. The same business can have several offers in the
        # same category (e.g. "Los jueves" vs "Todos los días"), so the key must
        # include the offer itself and not only (category, name).
        source_id = str(item.get("id") or item.get("_id") or "")
        if source_id:
            promo_key = ("id", source_id, category_name.lower())
        else:
            promo_key = (category_name.lower(), business_name.lower(), fold(offer_text + legales))
        if promo_key in seen_promos:
            continue
        seen_promos.add(promo_key)

        status = "ok" if (offer_text or legales) else "empty_text"

        # Las promos se abren en un modal dentro de la landing: la URL madre es la referencia
        output_rows.append(
            build_row(
                institution=INSTITUTION_NAME,
                section=category_name,
                business=business_name,
                source_url=MAIN_BENEFITS_URL,
                source_type="api",
                offer_text=offer_text,
                terms_text=legales,
                source_id=source_id,
                status=status,
            )
        )

    # =========================================================================
    # Exportación final
    # =========================================================================
    if output_rows:
        print(f"\n[*] Committing normalized data matrix to file system: {CSV_FILENAME}")
        write_rows(CSV_FILENAME, output_rows)
        print_summary(output_rows)
        print(f"[✓] Scrape complete! {len(output_rows)} records archived.")
    else:
        print("[X] No entries compiled. Check if the structure of the API endpoint changed.")


if __name__ == "__main__":
    run_scraper()
