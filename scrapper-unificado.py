import os
import io
import re
import csv
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, unquote
import pypdf

# Global Configuration
CSV_FILENAME = "standardized_bank_promotions.csv"
GLOBAL_REQUEST_DELAY = 2.0  # Politeness interval between network requests
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}


class BasePromoScraper:
    """
    Abstract Base Class providing a shared framework for downloading files,
    extracting text snapshots, and formatting datasets uniformly.
    """
    def __init__(self, institution_name, base_url, start_url):
        self.institution_name = institution_name
        self.base_url = base_url
        self.start_url = start_url

    def fetch_soup(self, url):
        """Safely fetches a web page and returns its BeautifulSoup DOM parsing matrix."""
        try:
            time.sleep(GLOBAL_REQUEST_DELAY)
            response = requests.get(url, headers=HEADERS, timeout=15)
            response.raise_for_status()
            return BeautifulSoup(response.text, 'html.parser')
        except Exception as e:
            print(f"     [-] Network error fetching path [{url}]: {e}")
            return None

    def extract_pdf_snippet(self, pdf_url, max_chars=1000):
        """Downloads a target PDF stream and extracts its raw character layer safely."""
        try:
            time.sleep(GLOBAL_REQUEST_DELAY)
            response = requests.get(pdf_url, headers=HEADERS, timeout=15)
            response.raise_for_status()
            
            pdf_file = io.BytesIO(response.content)
            reader = pypdf.PdfReader(pdf_file)
            full_text = ""
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    full_text += page_text + " "
                if len(full_text) >= max_chars * 2:
                    break
            cleaned_text = re.sub(r'\s+', ' ', full_text).strip()
            return cleaned_text[:max_chars] if cleaned_text else "[Scanned Image / Vector Graphics Only]"
        except Exception as e:
            return f"[Error parsing asset content: {str(e)}]"

    def scrape(self, seen_registry):
        """Must be implemented by subclasses to perform site-specific DOM parsing."""
        raise NotImplementedError("Subclasses must build an explicit custom 'scrape' execution strategy.")


# ==============================================================================
# SITE-SPECIFIC IMPLEMENTATIONS (HTML HANDLERS)
# ==============================================================================

class CoopUniversitariaScraper(BasePromoScraper):
    """HTML Handler for Cooperativa Universitaria."""
    def __init__(self):
        super().__init__(
            institution_name="Cooperativa Universitaria",
            base_url="https://www.universitaria.coop",
            start_url="https://www.universitaria.coop/promociones"
        )

    def scrape(self, seen_registry):
        print(f"\n[*] Booting Extractor Layer: {self.institution_name}")
        soup = self.fetch_soup(self.start_url)
        if not soup:
            return []

        # Isolate index links for category groups
        category_elements = soup.find_all(class_=lambda x: x and 'item-promociones' in x)
        categories = []
        
        for idx, element in enumerate(category_elements):
            link_tag = element if element.name == 'a' else element.find('a', href=True)
            if link_tag and link_tag.get('href'):
                section_name = element.get_text(strip=True) or link_tag.get('title', f"Category {idx+1}")
                categories.append({
                    'name': section_name,
                    'url': urljoin(self.base_url, link_tag['href'])
                })

        print(f"    [✓] Discovered {len(categories)} operational sub-categories.")
        scraped_records = []

        for cat in categories:
            print(f"    ---> Entering Subsection: '{cat['name']}'")
            cat_soup = self.fetch_soup(cat['url'])
            if not cat_soup:
                continue
                
            # Decompose DOM noise layouts
            for noise in ['footer', 'header', 'nav', 'aside', '.footer', '.header']:
                for match in cat_soup.select(noise):
                    match.decompose()
            
            main_area = (
                cat_soup.find('main') or cat_soup.find(id='content') or 
                cat_soup.find(class_='component-content') or cat_soup.body
            )
            
            # Isolate rows/cards inside the grid layout
            cards = main_area.find_all(class_=lambda x: x and any(t in x.lower() for t in ['card', 'promo', 'box-item', 'col-', 'grid-item']))
            if not cards:
                pdf_links = [a for a in main_area.find_all('a', href=True) if '.pdf' in a['href'].lower()]
                cards = list(filter(None, {a.find_parent(['div', 'article', 'li']) for a in pdf_links}))
                
            for card in cards:
                pdf_tag = card.find('a', href=True, string=lambda t: t and '.pdf' in t.lower()) or \
                          card.find('a', href=re.compile(r'\.pdf$', re.IGNORECASE))
                if not pdf_tag:
                    continue
                    
                pdf_url = urljoin(self.base_url, pdf_tag['href'])
                
                # Title extraction fallbacks
                heading = card.find(['h3', 'h4', 'h2', 'h5', 'strong'])
                business_name = heading.get_text(strip=True) if heading else pdf_tag.get_text(strip=True)
                
                if not business_name or any(w in business_name.lower() for w in ['ver', 'bases', 'condiciones', 'pdf', 'descargar']):
                    business_name = card.get_text(" ", strip=True).split("Ver")[0].split("Bases")[0].strip()
                if not business_name or len(business_name) < 2:
                    business_name = os.path.splitext(os.path.basename(unquote(pdf_tag['href'])))[0].replace('-', ' ').title()

                # Framework Deduplication check
                fingerprint = (self.institution_name.lower(), business_name.lower().strip(), pdf_url.lower().strip())
                if fingerprint in seen_registry:
                    continue
                seen_registry.add(fingerprint)

                print(f"         • Extracting Unique Asset: {business_name}")
                snippet = self.extract_pdf_snippet(pdf_url)

                scraped_records.append({
                    "Institution": self.institution_name,
                    "Major Section": cat['name'],
                    "Business Name": business_name,
                    "PDF URL": pdf_url,
                    "Text Snippet (First 1000 Chars)": snippet
                })
        return scraped_records


class BancoBasaScraper(BasePromoScraper):
    """HTML Handler for Banco Basa."""
    def __init__(self):
        super().__init__(
            institution_name="Banco Basa",
            base_url="https://www.bancobasa.com.py",
            start_url="https://www.bancobasa.com.py/promociones-personas"
        )

    def scrape(self, seen_registry):
        print(f"\n[*] Booting Extractor Layer: {self.institution_name}")
        soup = self.fetch_soup(self.start_url)
        if not soup:
            return []

        # Find categorical filters if present, otherwise fallback to index root area
        category_links = soup.find_all('a', href=re.compile(r'/promociones-personas/'))
        categories = [{'name': 'General / Todos', 'url': self.start_url}]
        registered_urls = {self.start_url}

        for link in category_links:
            url = urljoin(self.base_url, link['href'])
            name = link.get_text(strip=True)
            if url not in registered_urls and name and not any(x in url for x in ['#', 'javascript']):
                categories.append({'name': name, 'url': url})
                registered_urls.add(url)

        print(f"    [✓] Discovered {len(categories)} filter tracking targets.")
        scraped_records = []

        for cat in categories:
            print(f"    ---> Entering Subsection: '{cat['name']}'")
            cat_soup = self.fetch_soup(cat['url'])
            if not cat_soup:
                continue

            for noise in ['footer', 'header', 'nav', 'aside']:
                for match in cat_soup.find_all(noise):
                    match.decompose()

            main_area = cat_soup.find('main') or cat_soup.find(id='content') or cat_soup.body
            
            # Target structural row/card blocks
            cards = main_area.find_all(class_=lambda x: x and any(t in x.lower() for t in ['card', 'promo', 'item', 'col-', 'box']))
            if not cards:
                cards = main_area.find_all('a', href=True)

            for card in cards:
                if card.name == 'a' and '.pdf' in card['href'].lower():
                    pdf_tag = card
                else:
                    pdf_tag = card.find('a', href=re.compile(r'\.pdf$', re.IGNORECASE)) or \
                              card.find('a', href=True, string=lambda t: t and '.pdf' in t.lower())

                # Secondary page evaluation if deep links are configured instead of static attachments
                if not pdf_tag and card.name != 'a':
                    sub_anchor = card.find('a', href=True)
                    if sub_anchor and '/promocion/' in sub_anchor['href'].lower():
                        deep_link = urljoin(self.base_url, sub_anchor['href'])
                        deep_soup = self.fetch_soup(deep_link)
                        if deep_soup:
                            pdf_tag = deep_soup.find('a', href=re.compile(r'\.pdf$', re.IGNORECASE))

                if not pdf_tag:
                    continue

                pdf_url = urljoin(self.base_url, pdf_tag['href'])
                
                # Resolve Merchant Title
                heading = card.find(['h3', 'h4', 'h2', 'h5', 'strong']) if card.name != 'a' else None
                business_name = heading.get_text(strip=True) if heading else card.get_text(strip=True)
                
                if not business_name or any(w in business_name.lower() for w in ['ver', 'bases', 'condiciones', 'pdf', 'descargar']):
                    business_name = pdf_tag.get_text(strip=True)
                if not business_name or len(business_name) < 2:
                    business_name = os.path.splitext(os.path.basename(unquote(pdf_url)))[0].replace('-', ' ').replace('_', ' ').title()

                business_name = re.sub(r'\s+', ' ', business_name).strip()

                # Global Deduplication Filter Match
                fingerprint = (self.institution_name.lower(), business_name.lower().strip(), pdf_url.lower().strip())
                if fingerprint in seen_registry:
                    continue
                seen_registry.add(fingerprint)

                print(f"         • Extracting Unique Asset: {business_name}")
                snippet = self.extract_pdf_snippet(pdf_url)

                scraped_records.append({
                    "Institution": self.institution_name,
                    "Major Section": cat['name'],
                    "Business Name": business_name,
                    "PDF URL": pdf_url,
                    "Text Snippet (First 1000 Chars)": snippet
                })
        return scraped_records


# ==============================================================================
# EXTENSION TEMPLATE (HOW TO ADD NEW WEBSITES)
# ==============================================================================
"""
To track an additional portal (e.g., "Banco Continental", "Itaú"), simply write a new block:

class ExampleBankScraper(BasePromoScraper):
    def __init__(self):
        super().__init__(
            institution_name="Example Bank",
            base_url="https://www.examplebank.com.py",
            start_url="https://www.examplebank.com.py/beneficios"
        )

    def scrape(self, seen_registry):
        # 1. Fetch soup: soup = self.fetch_soup(self.start_url)
        # 2. Extract layout card tags unique to this site's DOM structure
        # 3. Apply the 'seen_registry' fingerprint check to drop duplicate layers
        # 4. Use 'self.extract_pdf_snippet(pdf_url)' to query contents
        # 5. Append data to records array and return it
        return []
"""

# ==============================================================================
# MAIN COORDINATOR RUNNER
# ==============================================================================

def main():
    print("=" * 70)
    print("             FINANCIAL PORTAL MASTER AGGREGATOR APP")
    print("=" * 70)
    
    # 1. Instantiate registered scrapers sequentially
    scraper_registry = [
        CoopUniversitariaScraper(),
        BancoBasaScraper()
        # Append future expansion subclass initializations right here
    ]
    
    # Global memory register tracking cross-site layout components to secure uniqueness
    global_seen_promos = set()
    master_dataset = []

    # 2. Iterate through all targets on a single run loop
    for scraper in scraper_registry:
        try:
            site_data = scraper.scrape(global_seen_promos)
            master_dataset.extend(site_data)
        except Exception as err:
            print(f"[-] Critical execution failure on processing [{scraper.institution_name}]: {err}")

    # 3. Write flat unified data payload structure out to disk
    if master_dataset:
        print("\n" + "=" * 70)
        print(f"[*] Compiling flat aligned database records to: {CSV_FILENAME}")
        
        csv_headers = ["Institution", "Major Section", "Business Name", "PDF URL", "Text Snippet (First 1000 Chars)"]
        
        # 'utf-8-sig' prevents truncation and secures reading localized accents in Excel
        with open(CSV_FILENAME, mode='w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=csv_headers)
            writer.writeheader()
            writer.writerows(master_dataset)
            
        print(f"[✓] Automation process complete. {len(master_dataset)} unique promotions extracted cleanly.")
    else:
        print("\n[-] Pipeline completed. 0 valid campaign records resolved across all vectors.")


if __name__ == "__main__":
    main()