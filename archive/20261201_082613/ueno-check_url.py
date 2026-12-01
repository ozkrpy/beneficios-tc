import re
import json
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader
from io import BytesIO

# Configuration (Cleanly wrapped to prevent horizontal scrolling)
TARGET_MONTH_PATH = "/beneficio-byc/jun2026/"
BASE_URL = "https://www.ueno.com.py"
HUB_URL = f"{BASE_URL}/alianzas-ueno/"

# Standard sitemap entry points for modern CMS platforms
SITEMAP_URLS = [
    f"{BASE_URL}/sitemap.xml",
    f"{BASE_URL}/page-sitemap.xml",
    f"{BASE_URL}/post-sitemap.xml",
    f"{BASE_URL}/wp-sitemap-posts-page-1.xml"
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

# Pre-seeded localized wordlist of common Paraguayan merchants 
# and typical banking promotional categories.
LOCAL_MERCHANT_SEED = [
    "power", "biggie", "superseis", "stock", "retail", "shell",
    "petrobras", "pueblo", "reala", "tigo", "personal", "claro",
    "farmacenter", "catedral", "punto", "farma", "delivery",
    "pedidosya", "monalisa", "shopping", "mariscal", "deleste",
    "combustible", "supermercados", "restaurantes", "cine",
    "entretenimiento", "colegios", "universidades", "viajes",
    "gourmet", "indumentaria", "tecnologia", "electrodomesticos"
]

def clean_to_slug(text):
    """Converts a raw string/brand name into a URL-friendly slug."""
    text = text.lower().strip()
    # Remove accents common in Spanish
    text = re.sub(r'[áäâà]', 'a', text)
    text = re.sub(r'[éëêè]', 'e', text)
    text = re.sub(r'[íïîì]', 'i', text)
    text = re.sub(r'[óöôò]', 'o', text)
    text = re.sub(r'[úüûù]', 'u', text)
    text = re.sub(r'[ñ]', 'n', text)
    # Remove any non-alphanumeric character except spaces
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    # Replace spaces with single hyphens
    text = re.sub(r'[\s-]+', '-', text)
    return text.strip('-')

def extract_urls_from_sitemaps():
    """Scans site XML sitemaps to uncover hidden directory mappings."""
    discovered = set()
    print("[*] Strategy 1: Scanning XML Sitemaps...")
    
    for sitemap_url in SITEMAP_URLS:
        try:
            resp = requests.get(sitemap_url, headers=HEADERS, timeout=10)
            if resp.status_code != 200:
                continue
                
            soup = BeautifulSoup(resp.content, "xml")
            urls = soup.find_all("loc")
            for url_tag in urls:
                url = url_tag.get_text().strip()
                if TARGET_MONTH_PATH in url:
                    discovered.add(url)
        except Exception as e:
            print(f"[-] Error reading sitemap {sitemap_url}: {e}")
            
    return discovered

def extract_slugs_from_hub_pdf():
    """
    Downloads the master alliances PDF or reads the hub page 
    to extract words that could represent active promo slugs.
    """
    discovered_slugs = set()
    print("[*] Strategy 2: Extracting tokens from the Main Hub/PDF...")
    
    try:
        resp = requests.get(HUB_URL, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return discovered_slugs
            
        pdf_url = None
        # Scenario A: The URL itself directly serves a PDF file
        if "application/pdf" in resp.headers.get("Content-Type", ""):
            pdf_bytes = resp.content
            print("[+] Hub URL is a direct PDF stream.")
        else:
            # Scenario B: The page is HTML but references a PDF file link
            soup = BeautifulSoup(resp.text, "html.parser")
            for anchor in soup.find_all("a", href=True):
                if ".pdf" in anchor["href"].lower():
                    href = anchor["href"]
                    pdf_url = (
                        href if href.startswith("http") 
                        else f"{BASE_URL}{href}"
                    )
                    break
            
            if pdf_url:
                print(f"[+] Found master PDF link: {pdf_url}")
                pdf_resp = requests.get(
                    pdf_url, headers=HEADERS, timeout=12
                )
                pdf_bytes = pdf_resp.content
            else:
                # Fallback: Parse raw HTML text if no PDF is found
                print("[-] No clear PDF found; parsing text from page.")
                words = re.findall(r'\b[a-zA-Z]{3,15}\b', soup.get_text())
                for w in words:
                    discovered_slugs.add(clean_to_slug(w))
                return discovered_slugs

        # Process the downloaded PDF binary stream data
        with BytesIO(pdf_bytes) as f:
            reader = PdfReader(f)
            for page in reader.pages:
                text = page.extract_text()
                if not text:
                    continue
                # Extract individual word groupings (3 to 20 characters)
                words = re.findall(r'\b[a-zA-Z0-9]{3,20}\b', text)
                for w in words:
                    slug = clean_to_slug(w)
                    if slug:
                        discovered_slugs.add(slug)
                        
    except Exception as e:
        print(f"[-] Error analyzing master hub content: {e}")
        
    return discovered_slugs

def verify_and_fuzz_urls(candidate_slugs):
    """
    Uses low-bandwidth HTTP HEAD requests to see if a constructed 
    URL target actually exists on the remote host server.
    """
    valid_urls = {}
    print(f"[*] Strategy 3: Verifying {len(candidate_slugs)} unique slugs...")
    
    base_promo_path = f"{BASE_URL}{TARGET_MONTH_PATH}"
    
    for slug in sorted(candidate_slugs):
        # Build the final testing destination URL
        test_url = f"{base_promo_path}{slug}/"
        try:
            # HEAD requests don't download the body, saving massive data
            res = requests.head(
                test_url, 
                headers=HEADERS, 
                allow_redirects=True, 
                timeout=5
            )
            
            # If it yields 200 OK, or redirects cleanly to an asset stream
            if res.status_code == 200:
                content_type = res.headers.get("Content-Type", "")
                print(f"[!] FOUND LIVE PROMO: {test_url} ({content_type})")
                valid_urls[test_url] = {
                    "status": "Active",
                    "content_type": content_type
                }
        except requests.RequestException:
            continue
            
    return valid_urls

def main():
    print(f"=== Starting T&C Discovery for path: {TARGET_MONTH_PATH} ===")
    
    # Execution Step 1: Query Sitemaps
    confirmed_urls = extract_urls_from_sitemaps()
    
    # Execution Step 2: Extract text components from current PDF records
    pdf_slugs = extract_slugs_from_hub_pdf()
    
    # Execution Step 3: Pool everything together with local word seeds
    all_candidate_slugs = set(LOCAL_MERCHANT_SEED)
    all_candidate_slugs.update(pdf_slugs)
    
    # Trim down elements that match standard numbers or calendar parts
    all_candidate_slugs = {
        s for s in all_candidate_slugs 
        if len(s) > 2 and s not in ["jun", "jun2026", "ueno", "bank"]
    }
    
    # Execution Step 4: Perform discovery scan against generated slugs
    fuzzed_results = verify_and_fuzz_urls(all_candidate_slugs)
    
    # Final Compilation
    output_report = {}
    # Combine structural discoveries with fuzzed occurrences
    for url in confirmed_urls:
        output_report[url] = {"status": "Discovered via Sitemap"}
    for url, data in fuzzed_results.items():
        output_report[url] = {"status": f"Found ({data['content_type']})"}
        
    print("\n=== FINAL DISCOVERY REPORT ===")
    print(json.dumps(output_report, indent=4, ensure_ascii=False))

if __name__ == "__main__":
    main()