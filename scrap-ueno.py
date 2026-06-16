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
from datetime import datetime

# Configuration
INSTITUTION_NAME = "Ueno Bank"
START_URL = "https://www.ueno.com.py/alianzas-ueno/"
BASE_URL = "https://www.ueno.com.py"
CSV_FILENAME = "csv-ueno_promociones.csv"

REQUEST_DELAY = 5.0  # Polite interval to avoid server rate-limiting
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

# Standard public sitemaps to scan for direct hidden routes
SITEMAP_URLS = [
    f"{BASE_URL}/sitemap.xml",
    f"{BASE_URL}/page-sitemap.xml",
    f"{BASE_URL}/post-sitemap.xml",
    f"{BASE_URL}/wp-sitemap-posts-page-1.xml"
]

# Seed list of localized commerce nodes & bank promotional categories
LOCAL_MERCHANT_SEED = [
    "power", "biggie", "superseis", "stock", "retail", "shell",
    "petrobras", "pueblo", "reala", "tigo", "personal", "claro",
    "farmacenter", "catedral", "punto", "farma", "delivery",
    "pedidosya", "monalisa", "shopping", "mariscal", "deleste",
    "combustible", "supermercados", "restaurantes", "cine",
    "entretenimiento", "colegios", "universidades", "viajes",
    "gourmet", "indumentaria", "tecnologia", "electrodomesticos"
]

def get_current_month_path():
    """Generates the active route context string based on current date."""
    months_es = [
        "ene", "feb", "mar", "abr", "may", "jun",
        "jul", "ago", "sep", "oct", "nov", "dic"
    ]
    now = datetime.now()
    month_str = months_es[now.month - 1]
    return f"/beneficio-byc/{month_str}{now.year}/"

def clean_to_slug(text):
    """Converts a raw token text string into a clean URL-safe slug fragment."""
    text = text.lower().strip()
    replacements = {
        r'[áäâà]': 'a', r'[éëêè]': 'e', r'[íïîì]': 'i',
        r'[óöôò]': 'o', r'[úüûù]': 'u', r'[ñ]': 'n'
    }
    for pattern, rep in replacements.items():
        text = re.sub(pattern, rep, text)
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    text = re.sub(r'[\s-]+', '-', text)
    return text.strip('-')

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
        for page in reader.pages:
            if page.annotations:
                for annot in page.annotations:
                    annot_obj = annot.get_object()
                    if annot_obj and '/A' in annot_obj:
                        action = annot_obj['/A'].get_object()
                        if '/URI' in action:
                            uri = action['/URI'].strip()
                            if uri.startswith("http"):
                                urls.append(uri)
    except Exception as e:
        print(f"   [-] Error reading PDF annotation objects: {e}")
    seen = set()
    return [x for x in urls if not (x in seen or seen.add(x))]

def clean_name_from_url(url):
    """Extracts a clean, human-readable business name from any URL."""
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

def discover_sitemap_urls(target_path):
    """Scans XML sitemaps to uncover active monthly campaign structures."""
    discovered = set()
    print("[*] Discovering URLs via XML Sitemaps...")
    for sitemap_url in SITEMAP_URLS:
        try:
            resp = requests.get(sitemap_url, headers=HEADERS, timeout=15)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.content, "xml")
                for loc in soup.find_all("loc"):
                    url = loc.get_text().strip()
                    if target_path in url:
                        discovered.add(url)
        except Exception as e:
            print(f"   [-] Error processing sitemap node {sitemap_url}: {e}")
    return discovered

def extract_tokens_from_pdf_stream(pdf_bytes):
    """Tokens text objects inside a PDF to extract candidates for slugs."""
    slugs = set()
    try:
        pdf_file = io.BytesIO(pdf_bytes)
        reader = pypdf.PdfReader(pdf_file)
        for page in reader.pages:
            text = page.extract_text()
            if text:
                words = re.findall(r'\b[a-zA-Z0-9]{3,20}\b', text)
                for w in words:
                    slug = clean_to_slug(w)
                    if slug:
                        slugs.add(slug)
    except Exception as e:
        print(f"   [-] Token extraction error on master asset stream: {e}")
    return slugs

def verify_fuzzed_targets(target_path, candidate_slugs):
    """Uses light HTTP HEAD requests to confirm the life of hidden slugs."""
    valid_urls = set()
    print(f"[*] Verifying {len(candidate_slugs)} candidates via fuzzing...")
    base_promo_route = f"{BASE_URL}{target_path}"
    
    for slug in sorted(candidate_slugs):
        test_url = f"{base_promo_route}{slug}/"
        try:
            # HEAD saves execution bandwidth by ignoring deep layouts
            res = requests.head(
                test_url, headers=HEADERS, allow_redirects=True, timeout=5
            )
            if res.status_code == 200:
                valid_urls.add(test_url)
        except requests.RequestException:
            continue
    return valid_urls

def process_target_url(target_url):
    """Fetches text summaries or deep PDFs from an isolated target."""
    snippet = ""
    if target_url.lower().endswith(".pdf"):
        try:
            sub_res = requests.get(target_url, headers=HEADERS, timeout=15)
            sub_res.raise_for_status()
            snippet = extract_pdf_snippet(sub_res.content, max_chars=1000)
        except Exception as e:
            snippet = f"[Network error scraping target document: {e}]"
    else:
        try:
            sub_res = requests.get(target_url, headers=HEADERS, timeout=15)
            sub_res.raise_for_status()
            sub_soup = BeautifulSoup(sub_res.text, 'html.parser')
            
            nested_pdf_anchor = sub_soup.find(
                'a', href=re.compile(r'\.pdf', re.IGNORECASE)
            )
            if nested_pdf_anchor:
                nested_pdf_url = urljoin(target_url, nested_pdf_anchor['href'])
                pdf_deep_res = requests.get(
                    nested_pdf_url, headers=HEADERS, timeout=15
                )
                pdf_deep_res.raise_for_status()
                snippet = extract_pdf_snippet(
                    pdf_deep_res.content, max_chars=1000
                )
            else:
                raw_text = sub_soup.get_text()
                cleaned_html_text = re.sub(r'\s+', ' ', raw_text).strip()
                snippet = cleaned_html_text[:1000]
        except Exception as e:
            snippet = f"[HTML parse error reading layout node: {e}]"
    return snippet

def main():
    target_month_path = get_current_month_path()
    print(f"[*] Dynamic Month Target Path Set To: {target_month_path}")
    
    # -----------------------------------------------------------------
    # PIPELINE 1: Original Extraction via Master Leaflet
    # -----------------------------------------------------------------
    print(f"[*] Phase 1: Accessing Ueno Landing Portal -> {START_URL}")
    try:
        response = requests.get(START_URL, headers=HEADERS, timeout=20)
        response.raise_for_status()
    except Exception as e:
        print(f"[-] Critical Error accessing portal index: {e}")
        return

    soup = BeautifulSoup(response.text, 'html.parser')
    master_pdf_anchor = soup.find(
        'a', href=re.compile(r'\.pdf$', re.IGNORECASE)
    )

    master_pdf_content = b""
    pipeline_1_urls = []

    if master_pdf_anchor:
        master_pdf_url = urljoin(START_URL, master_pdf_anchor['href'])
        print(f"[✓] Isolated Master PDF Target: {master_pdf_url}")
        try:
            pdf_res = requests.get(master_pdf_url, headers=HEADERS, timeout=20)
            pdf_res.raise_for_status()
            master_pdf_content = pdf_res.content
            pipeline_1_urls = extract_hyperlinks_from_pdf(master_pdf_content)
            print(f"[✓] Found {len(pipeline_1_urls)} links in Master PDF.")
        except Exception as e:
            print(f"[-] Error downloading main brochure content: {e}")
    else:
        print("[-] Warning: No Master PDF guide asset targets isolated.")

    # -----------------------------------------------------------------
    # PIPELINE 2: Dynamic & Predictive Child Route Mining
    # -----------------------------------------------------------------
    print("[*] Phase 2: Launching Dynamic Month Discovery Pipeline...")
    
    # Trackers
    sitemap_discovered = discover_sitemap_urls(target_month_path)
    
    # Build predictive candidates from seeds + master text tokens
    candidate_slugs = set(LOCAL_MERCHANT_SEED)
    if master_pdf_content:
        extracted_tokens = extract_tokens_from_pdf_stream(master_pdf_content)
        candidate_slugs.update(extracted_tokens)
    
    # Filter configuration tokens out
    banned_tokens = {"jun", "ueno", "bank", "beneficio", "byc"}
    candidate_slugs = {
        s for s in candidate_slugs 
        if len(s) > 2 and s not in banned_tokens
    }
    
    fuzzed_discovered = verify_and_fuzz_targets = verify_fuzzed_targets(
        target_month_path, candidate_slugs
    )
    
    pipeline_2_urls = list(sitemap_discovered.union(fuzzed_discovered))
    print(f"[✓] Found {len(pipeline_2_urls)} active dynamic path URLs.")

    # -----------------------------------------------------------------
    # PHASE 3: Consolidate Streams and Process Individual URLs
    # -----------------------------------------------------------------
    output_rows = []
    
    # Process Pipeline 1 entries
    for idx, target_url in enumerate(pipeline_1_urls, start=1):
        print(f"[P1] Processing [{idx}/{len(pipeline_1_urls)}]: {target_url}")
        business_name = clean_name_from_url(target_url)
        snippet = process_target_url(target_url)
        
        current_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        output_rows.append({
            "Institution": INSTITUTION_NAME,
            "Major Section": "Alianzas ueno",
            "Business Name": business_name,
            "PDF URL": target_url,
            "Text Snippet (First 1000 Chars)": snippet,
            "Scraped Date": current_date
        })
        time.sleep(REQUEST_DELAY)

    # Process Pipeline 2 entries
    for idx, target_url in enumerate(pipeline_2_urls, start=1):
        print(f"[P2] Processing [{idx}/{len(pipeline_2_urls)}]: {target_url}")
        business_name = clean_name_from_url(target_url)
        snippet = process_target_url(target_url)

        current_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        output_rows.append({
            "Institution": INSTITUTION_NAME,
            "Major Section": f"Beneficios BYC ({target_month_path.strip('/')})",
            "Business Name": business_name,
            "PDF URL": target_url,
            "Text Snippet (First 1000 Chars)": snippet,
            "Scraped Date": current_date
        })
        time.sleep(REQUEST_DELAY)

    # -----------------------------------------------------------------
    # PHASE 4: Export Unified Array Matrix to CSV
    # -----------------------------------------------------------------
    if output_rows:
        print(f"\n[*] Exporting data matrix to storage: {CSV_FILENAME}")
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
        print(f"[✓] Success! {len(output_rows)} entries written to file.")
    else:
        print("[-] Complete execution yielded zero active structural rows.")

if __name__ == "__main__":
    main()