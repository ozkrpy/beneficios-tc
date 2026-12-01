import time
import cloudscraper  # Bypasses basic WAF/Cloudflare blocks automatically
from bs4 import BeautifulSoup

BASE_URL = "https://www.universitaria.coop"
PROMO_INDEX_URL = f"{BASE_URL}/promociones"

def main():
    print("[*] Initializing secure cloudscraper session...")
    # cloudscraper automatically handles anti-bot challenges that standard requests fails on
    scraper = cloudscraper.create_scraper(
        browser={
            'browser': 'chrome',
            'platform': 'windows',
            'desktop': True
        }
    )

    try:
        print(f"[*] Connecting to: {PROMO_INDEX_URL}")
        time.sleep(2)
        response = scraper.get(PROMO_INDEX_URL, timeout=15)

        if response.status_code != 200:
            print(f"[-] Failed to load main page. Status code: {response.status_code}")
            return
    except Exception as e:
        print(f"[-] Connection error: {e}")
        return

    soup = BeautifulSoup(response.text, "html.parser")
    categories = soup.find_all(class_=lambda x: x and "item-promociones" in str(x))
    print(f"[✓] Successfully bypassed WAF! Identified {len(categories)} promotion sections.")

if __name__ == "__main__":
    main()