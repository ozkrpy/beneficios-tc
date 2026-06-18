import csv
import re
import os
import glob
import html
from datetime import datetime

# Configuration
OUTPUT_HTML_FILENAME = "dashboard-master-promotions.html"
MASTER_CSV_FILENAME = "master_promotions_cleaned.csv"

def highlight_text(text):
    """
    Dynamically applies colorful badges to key text patterns inside 
    the text snippet to improve scanning speed.
    """
    if not text:
        return ""
        
    # 1. Highlight Percentages (e.g., 20%, 35%, up to 35%)
    text = re.sub(
        r'(\b\d+%\b)', 
        r'<span class="bg-emerald-100 text-emerald-800 font-bold px-2 py-0.5 rounded">\1</span>', 
        text
    )
    
    # 2. Highlight application mechanics (reintegro, descuento, caja, extracto)
    text = re.sub(
        r'(reintegro|descuento)', 
        r'<span class="bg-purple-100 text-purple-800 font-bold px-2 py-0.5 rounded">\1</span>', 
        text, flags=re.IGNORECASE
    )
    text = re.sub(
        r'(en caja|extracto)', 
        r'<span class="bg-blue-100 text-blue-800 font-medium px-2 py-0.5 rounded">\1</span>', 
        text, flags=re.IGNORECASE
    )
    
    # 3. Highlight Start and End Dates (fechas de inicio y fin)
    date_pattern = r'(desde el \d+.*?hasta el \d+ de \w+ de \d{4}|hasta el \d+ de \w+ de \d{4}|válido del \d+.*?al \d+ de \w+ de \d{4})'
    text = re.sub(
        date_pattern, 
        r'<span class="bg-amber-100 text-amber-900 font-semibold px-2 py-0.5 rounded border border-amber-200">\1</span>', 
        text, flags=re.IGNORECASE
    )
    
    # 4. Highlight Purchase Caps (e.g., Tope de compra, Gs. 1.000.000)
    text = re.sub(
        r'(tope\s+[^,.]*\b[\d.]+.-?)', 
        r'<span class="bg-rose-100 text-rose-800 font-medium px-1.5 py-0.5 rounded">\1</span>', 
        text, flags=re.IGNORECASE
    )
    
    return text

def main():
    # Only target files starting with "csv-" to avoid deleting the master file later
    csv_files = glob.glob("csv-*.csv")
    
    if not csv_files:
        print("[-] No temporary promotion CSV files found. Run the orchestrator first.")
        return

    print(f"[*] Found {len(csv_files)} temporary CSV files. Commencing aggregation...")

    html_cards = ""
    unique_institutions = set()
    total_records = 0
    
    # --- DATA CONSOLIDATION ARRAYS ---
    seen_promos = set()
    master_csv_data = [] # Stores the clean rows for the master file

    for file in csv_files:
        print(f"    -> Parsing: {file}")
        try:
            with open(file, mode='r', encoding='utf-8-sig') as f:
                reader = csv.DictReader(f)
                
                for row in reader:
                    # Extract raw values and normalize columns
                    institution = row.get("Institution", "Unknown Bank").strip()
                    major_section = row.get("Major Section", row.get("Major Category", "General")).strip()
                    business_name = row.get("Business Name", row.get("Promo Name", "Unnamed Promo")).strip()
                    pdf_url = row.get("PDF URL", "#").strip()
                    
                    snippet_col = next((col for col in row.keys() if col and "Snippet" in col), None)
                    snippet = row.get(snippet_col, "") if snippet_col else ""
                    scrape_date = row.get("Scraped Date", row.get("Retrieval Date", "Date Unknown")).strip()

                    # --- THE DEDUPLICATION FILTER ---
                    promo_fingerprint = (institution.lower(), business_name.lower())
                    
                    if promo_fingerprint in seen_promos:
                        continue # Skip duplicate
                        
                    seen_promos.add(promo_fingerprint)
                    
                    # --- ADD TO MASTER CSV ARRAY (Raw Data, before HTML escaping) ---
                    master_csv_data.append({
                        "Institution": institution,
                        "Major Section": major_section,
                        "Business Name": business_name,
                        "PDF URL": pdf_url,
                        "Text Snippet (First 1000 Chars)": snippet,
                        "Scraped Date": scrape_date
                    })

                    # Sanitize HTML to prevent rogue strikethroughs or UI breaks
                    business_name_safe = html.escape(business_name)
                    snippet_safe = html.escape(snippet)
                    
                    if institution:
                        unique_institutions.add(institution)
                        
                    highlighted_snippet = highlight_text(snippet_safe)
                    total_records += 1
                    
                    # Build the individual HTML card
                    html_cards += f"""
                    <div class="promo-card bg-white rounded-xl shadow-sm hover:shadow-lg transition-all duration-300 border border-gray-100 p-6 flex flex-col justify-between" 
                         data-institution="{institution.lower()}" 
                         data-business="{business_name_safe.lower()}"
                         data-snippet="{snippet_safe.lower()}">
                        <div>
                            <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
                                <div class="flex gap-2">
                                    <span class="px-2.5 py-0.5 text-xs font-bold uppercase tracking-wider rounded-md bg-slate-800 text-white shadow-sm">
                                        {institution}
                                    </span>
                                    <span class="px-2.5 py-0.5 text-xs font-medium rounded-md bg-slate-100 text-slate-600 border border-slate-200">
                                        {major_section}
                                    </span>
                                </div>
                                <span class="text-[10px] text-gray-400 font-mono" title="Last Updated">
                                    ⏱ {scrape_date.split(' ')[0]}
                                </span>
                            </div>
                            
                            <h3 class="text-xl font-bold text-gray-900 mb-3 tracking-tight">{business_name_safe}</h3>
                            
                            <p class="text-gray-700 text-sm leading-relaxed mb-4 whitespace-pre-line text-justify">
                                {highlighted_snippet if highlighted_snippet else '<span class="text-gray-400 italic">No text content extracted</span>'}
                            </p>
                        </div>
                        
                        <div class="mt-4 pt-4 border-t border-gray-100 flex items-center justify-between">
                            <a href="{pdf_url}" target="_blank" class="inline-flex items-center text-sm font-bold text-blue-600 hover:text-blue-800 group transition-colors">
                                View Official Terms
                                <svg class="w-4 h-4 ml-1.5 transform group-hover:translate-x-1 transition-transform" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14 5l7 7m0 0l-7 7m7-7H3"></path>
                                </svg>
                            </a>
                        </div>
                    </div>
                    """
        except Exception as e:
            print(f"    [!] Error reading {file}: {e}")

    print(f"\n[*] Aggregation complete. Processed {total_records} UNIQUE promotions.")

    # --- 1. EXPORT MASTER CSV ---
    if master_csv_data:
        print(f"[*] Exporting unified data to: {MASTER_CSV_FILENAME}")
        fields = ["Institution", "Major Section", "Business Name", "PDF URL", "Text Snippet (First 1000 Chars)", "Scraped Date"]
        with open(MASTER_CSV_FILENAME, mode='w', newline='', encoding='utf-8-sig') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(master_csv_data)
            
    # --- 2. COMPILE HTML DASHBOARD ---
    print(f"[*] Rendering interactive dashboard...")
    institution_options = ""
    for inst in sorted(unique_institutions):
        institution_options += f'<option value="{inst.lower()}">{inst}</option>'

    # Build the Master Dashboard HTML
    html_full_page = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Master Promotions Dashboard</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <style>
        .promo-card {{ transition: opacity 0.3s ease; }}
        .filter-chip.active {{ background-color: #1e293b; color: white; border-color: #1e293b; }}
    </style>
</head>
<body class="bg-gray-50 min-h-screen py-10 px-4 sm:px-6 lg:px-8">
    <div class="max-w-7xl mx-auto">
        
        <header class="mb-8 border-b border-gray-200 pb-6">
            <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div>
                    <h1 class="text-4xl font-black text-gray-900 tracking-tight">Master Promotions Hub</h1>
                    <p class="mt-2 text-lg text-gray-500">Aggregated commercial terms from {len(csv_files)} connected financial scrapers.</p>
                </div>
                <div class="text-right">
                    <span class="inline-flex items-center px-3 py-1 rounded-full text-sm font-medium bg-green-100 text-green-800">
                        <span class="w-2 h-2 mr-2 bg-green-500 rounded-full animate-pulse"></span>
                        {total_records} Unique Promos
                    </span>
                </div>
            </div>
        </header>
        
        <div class="bg-white p-5 rounded-2xl border border-gray-200 shadow-sm mb-8 space-y-4">
            
            <div class="flex flex-col sm:flex-row gap-4">
                <div class="w-full sm:w-2/3 relative">
                    <input type="text" id="searchBar" placeholder="Search commerce name or snippet keyword..." 
                           class="w-full pl-10 pr-4 py-3 border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm transition-shadow">
                    <div class="absolute left-3 top-3.5 text-gray-400">
                        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"></path></svg>
                    </div>
                </div>
                
                <div class="w-full sm:w-1/3">
                    <select id="institutionFilter" 
                            class="w-full px-4 py-3 border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm bg-white cursor-pointer transition-shadow">
                        <option value="">🏦 All Institutions / Banks</option>
                        {institution_options}
                    </select>
                </div>
            </div>

            <div class="flex flex-wrap gap-2 pt-2 border-t border-gray-100" id="quickFilters">
                <span class="text-sm font-semibold text-gray-500 py-1.5 mr-2">Quick Filters:</span>
                <button class="filter-chip active px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 transition-colors" data-filter="">All</button>
                <button class="filter-chip px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-purple-700 bg-purple-50 hover:bg-purple-100 transition-colors" data-filter="reintegro">Reintegros</button>
                <button class="filter-chip px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-blue-700 bg-blue-50 hover:bg-blue-100 transition-colors" data-filter="descuento">Descuentos</button>
                <button class="filter-chip px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-emerald-700 bg-emerald-50 hover:bg-emerald-100 transition-colors" data-filter="%">Percentages (%)</button>
            </div>
            
        </div>

        <div id="cardsGrid" class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-6">
            {html_cards}
        </div>
        
        <div id="emptyState" class="hidden py-20 text-center">
            <svg class="mx-auto h-12 w-12 text-gray-300" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.172 16.172a4 4 0 015.656 0M9 10h.01M15 10h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
            <h3 class="mt-2 text-sm font-medium text-gray-900">No promotions match your criteria</h3>
            <p class="mt-1 text-sm text-gray-500">Try adjusting your search keywords or clearing filters.</p>
        </div>
    </div>

    <script>
    document.addEventListener('DOMContentLoaded', () => {{
        const searchInput = document.getElementById('searchBar');
        const instFilter = document.getElementById('institutionFilter');
        const chips = document.querySelectorAll('.filter-chip');
        const cards = document.querySelectorAll('.promo-card');
        const emptyState = document.getElementById('emptyState');
        
        let currentQuickFilter = "";

        searchInput.addEventListener('keyup', applyFilters);
        instFilter.addEventListener('change', applyFilters);
        
        chips.forEach(chip => {{
            chip.addEventListener('click', (e) => {{
                chips.forEach(c => c.classList.remove('active'));
                e.target.classList.add('active');
                currentQuickFilter = e.target.getAttribute('data-filter');
                applyFilters();
            }});
        }});

        function applyFilters() {{
            const query = searchInput.value.toLowerCase();
            const selectedInst = instFilter.value;
            let visibleCount = 0;
            
            cards.forEach(card => {{
                const business = card.getAttribute('data-business');
                const inst = card.getAttribute('data-institution');
                const snippet = card.getAttribute('data-snippet');
                
                const matchesSearch = business.includes(query) || snippet.includes(query);
                const matchesInst = selectedInst === "" || inst === selectedInst;
                const matchesChip = currentQuickFilter === "" || snippet.includes(currentQuickFilter);
                
                if (matchesSearch && matchesInst && matchesChip) {{
                    card.style.display = "flex";
                    visibleCount++;
                }} else {{
                    card.style.display = "none";
                }}
            }});
            
            emptyState.style.display = visibleCount === 0 ? "block" : "none";
        }}
    }});
    </script>
</body>
</html>
"""

    with open(OUTPUT_HTML_FILENAME, mode='w', encoding='utf-8') as f:
        f.write(html_full_page)

    print(f"[*] Dashboard rendered to: {OUTPUT_HTML_FILENAME}")

    # --- 3. CLEANUP ROUTINE ---
    print("\n[*] Cleaning up temporary source files...")
    for file in csv_files:
        try:
            os.remove(file)
            print(f"    [✓] Deleted: {file}")
        except Exception as e:
            print(f"    [-] Could not delete {file}: {e}")
            
    print(f"\n[✓] Pipeline complete! Your directory is clean.")

if __name__ == "__main__":
    main()