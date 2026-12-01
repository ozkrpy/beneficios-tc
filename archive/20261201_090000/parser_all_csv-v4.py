import csv
import glob
import html
import json
import os
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime

# --- Configuration -----------------------------------------------------------
SOURCE_PATTERN = "csv-*.csv"  # scraper outputs (the master file doesn't match)
OUTPUT_HTML_FILENAME = "dashboard-master-promotions.html"
MASTER_CSV_FILENAME = "master_promotions_cleaned.csv"

# What to do with the source CSVs once the outputs were written successfully:
#   "keep"    -> leave them where they are
#   "archive" -> move them to archive/<timestamp>/ (recommended: lets you
#                re-run the parser if you ever change the dedup rules)
#   "delete"  -> remove them for good
SOURCE_CSV_ACTION = "archive"
ARCHIVE_DIR = "archive"

PREVIEW_CHARS = 100   # characters shown in the table; full text is in the tooltip
PAGE_SIZE = 100       # rows rendered at once in the dashboard

MASTER_FIELDS = [
    "Institution",
    "Major Section",
    "Business Name",
    "PDF URL",
    "Text Snippet (First 1000 Chars)",
    "Scraped Date",
]

# --- Text helpers ------------------------------------------------------------
def norm(text):
    """Lowercase + collapsed whitespace, used only for comparisons."""
    return re.sub(r"\s+", " ", text or "").strip().lower()


def first_value(row, *keys, default=""):
    """First non-empty value among several possible column names."""
    for key in keys:
        value = (row.get(key) or "").strip()
        if value:
            return value
    return default


def truncate_text(text, max_length=100):
    """Truncates to max_length keeping whole words, adding an ellipsis."""
    if not text or len(text) <= max_length:
        return text or ""
    return text[:max_length].rsplit(" ", 1)[0] + "..."


def safe_url(url):
    """Only http(s) links are allowed in the dashboard."""
    return url if re.match(r"https?://", url or "", re.I) else ""


# One combined regex (leftmost match wins) so highlights never nest inside
# each other, unlike running several substitutions one after another.
HIGHLIGHT_RULES = [
    ("pct", r"\d{1,3}(?:[.,]\d+)?\s?%",
     "bg-emerald-100 text-emerald-800 font-bold px-2 py-0.5 rounded"),
    ("cuotas", r"\d{1,2}\s+cuotas(?:\s+sin\s+intereses)?",
     "bg-teal-100 text-teal-800 font-bold px-2 py-0.5 rounded"),
    ("mech", r"reintegro|descuento|ahorro",
     "bg-purple-100 text-purple-800 font-bold px-2 py-0.5 rounded"),
    ("where", r"en caja|extracto",
     "bg-blue-100 text-blue-800 font-medium px-2 py-0.5 rounded"),
    ("date",
     r"desde el \d+.*?hasta el \d+ de \w+ de \d{4}"
     r"|hasta el \d+ de \w+ de \d{4}"
     r"|válido del \d+.*?al \d+ de \w+ de \d{4}"
     r"|\d{4}-\d{2}-\d{2}\s+hasta\s+\d{4}-\d{2}-\d{2}",
     "bg-amber-100 text-amber-900 font-semibold px-2 py-0.5 rounded border border-amber-200"),
    ("cap", r"tope\s+[^,.|]*\d[\d.]*-?",
     "bg-rose-100 text-rose-800 font-medium px-1.5 py-0.5 rounded"),
]
HIGHLIGHT_RE = re.compile(
    "|".join(f"(?P<{name}>{pattern})" for name, pattern, _ in HIGHLIGHT_RULES),
    re.IGNORECASE,
)
HIGHLIGHT_CLASSES = {name: css for name, _, css in HIGHLIGHT_RULES}


def highlight_text(escaped_text):
    """Wraps key patterns of ALREADY HTML-escaped text in colored badges."""
    return HIGHLIGHT_RE.sub(
        lambda m: f'<span class="{HIGHLIGHT_CLASSES[m.lastgroup]}">{m.group(0)}</span>',
        escaped_text,
    )


def build_preview_html(snippet):
    # Order matters: truncate the RAW text first (so an HTML entity is never
    # cut in half), then escape, then highlight.
    preview = html.escape(truncate_text(snippet, PREVIEW_CHARS))
    return highlight_text(preview)


# --- Loading and deduplication ----------------------------------------------
def read_rows(path):
    with open(path, mode="r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            snippet_col = next((c for c in row if c and "Snippet" in c), None)
            yield {
                "institution": first_value(row, "Institution", default="Unknown Bank"),
                "section": first_value(row, "Major Section", "Major Category", default="General"),
                "business": first_value(row, "Business Name", "Promo Name", default="Unnamed Promo"),
                "url": first_value(row, "PDF URL", "URL", default=""),
                "snippet": (row.get(snippet_col) or "").strip() if snippet_col else "",
                "date": first_value(row, "Scraped Date", "Retrieval Date", default="Date Unknown"),
            }


def dedup_key(item):
    """
    Two rows are the same promotion only if the institution, the business AND
    the offer content match. Using just (institution, business) wrongly merged
    different offers of the same business (e.g. Shell 25% under 'Itaú
    Personal Bank' vs Shell 20% under 'Varios', or Bertoni 15% vs 20%).
    When there is no text, the URL is the tie-breaker.
    """
    return (
        norm(item["institution"]),
        norm(item["business"]),
        norm(item["snippet"]) or norm(item["url"]),
    )


def consolidate(csv_files):
    records = {}                       # dedup key -> record (insertion ordered)
    rows_in = Counter()                # rows read per institution
    merged = Counter()                 # exact duplicates merged per institution
    failed_files = []

    for path in csv_files:
        print(f"    -> Parsing: {path}")
        try:
            for item in read_rows(path):
                rows_in[item["institution"]] += 1
                key = dedup_key(item)
                record = records.get(key)
                if record is None:
                    item["sections"] = [item["section"]]
                    records[key] = item
                    continue
                # Same promotion listed again (e.g. under another category):
                # keep one row, but remember every category it appears in.
                merged[item["institution"]] += 1
                if item["section"] not in record["sections"]:
                    record["sections"].append(item["section"])
                if item["date"] > record["date"]:
                    record["date"] = item["date"]
                if not record["url"] and item["url"]:
                    record["url"] = item["url"]
        except Exception as e:
            print(f"    [!] Error reading {path}: {e}")
            failed_files.append(path)

    ordered = sorted(
        records.values(),
        key=lambda r: (norm(r["institution"]), norm(r["business"]), norm(r["snippet"])),
    )
    return ordered, rows_in, merged, failed_files


# --- Outputs -----------------------------------------------------------------
def export_master_csv(records):
    with open(MASTER_CSV_FILENAME, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=MASTER_FIELDS)
        writer.writeheader()
        for r in records:
            writer.writerow({
                "Institution": r["institution"],
                "Major Section": "; ".join(r["sections"]),
                "Business Name": r["business"],
                "PDF URL": r["url"],
                "Text Snippet (First 1000 Chars)": r["snippet"],
                "Scraped Date": r["date"],
            })


def build_dashboard_payload(records):
    """One compact JSON array; the browser builds the rows from it."""
    return [
        {
            "i": r["institution"],
            "d": r["date"].split(" ")[0],
            "b": r["business"],
            "s": r["sections"],
            "u": safe_url(r["url"]),
            "t": r["snippet"],
            "h": build_preview_html(r["snippet"]),  # pre-escaped + highlighted
        }
        for r in records
    ]


def render_dashboard(records, source_count):
    institutions = sorted({r["institution"] for r in records})
    options = "".join(
        f'<option value="{html.escape(i, quote=True)}">{html.escape(i)}</option>'
        for i in institutions
    )
    # "</" is escaped so a snippet can never close the <script> tag early
    data_json = json.dumps(build_dashboard_payload(records), ensure_ascii=False)
    data_json = data_json.replace("</", "<\\/")

    page = HTML_TEMPLATE
    for placeholder, value in {
        "__DATA_JSON__": data_json,
        "__INSTITUTION_OPTIONS__": options,
        "__TOTAL__": str(len(records)),
        "__SOURCE_COUNT__": str(source_count),
        "__GENERATED__": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "__PAGE_SIZE__": str(PAGE_SIZE),
    }.items():
        page = page.replace(placeholder, value)

    with open(OUTPUT_HTML_FILENAME, mode="w", encoding="utf-8") as f:
        f.write(page)


def handle_source_files(csv_files):
    if SOURCE_CSV_ACTION == "keep":
        print("\n[*] Source CSV files left untouched (SOURCE_CSV_ACTION = 'keep').")
        return
    if SOURCE_CSV_ACTION == "archive":
        target = os.path.join(ARCHIVE_DIR, datetime.now().strftime("%Y%m%d_%H%M%S"))
        os.makedirs(target, exist_ok=True)
        print(f"\n[*] Archiving source files to: {target}")
    else:
        print("\n[*] Deleting source files...")

    for path in csv_files:
        try:
            if SOURCE_CSV_ACTION == "archive":
                shutil.move(path, os.path.join(target, os.path.basename(path)))
                print(f"    [✓] Archived: {path}")
            else:
                os.remove(path)
                print(f"    [✓] Deleted: {path}")
        except Exception as e:
            print(f"    [-] Could not process {path}: {e}")


# --- Main --------------------------------------------------------------------
def main():
    csv_files = sorted(glob.glob(SOURCE_PATTERN))
    if not csv_files:
        print("[-] No promotion CSV files found. Run the scrapers first.")
        return

    print(f"[*] Found {len(csv_files)} CSV files. Commencing aggregation...")
    records, rows_in, merged, failed_files = consolidate(csv_files)

    if not records:
        print("[-] No rows could be read; nothing was written and no file was touched.")
        return

    # --- Report: makes over-aggressive deduplication visible ---
    kept = Counter(r["institution"] for r in records)
    print("\n[*] Rows per institution (read -> unique kept | exact duplicates merged):")
    for inst in sorted(rows_in):
        print(f"    {inst}: {rows_in[inst]} -> {kept[inst]} | {merged[inst]} merged")

    offers_per_business = defaultdict(int)
    for r in records:
        offers_per_business[(r["institution"], norm(r["business"]))] += 1
    multi = sum(1 for n in offers_per_business.values() if n > 1)
    print(f"[i] {multi} businesses have several distinct offers and were kept separately.")
    print(f"\n[*] Aggregation complete. {len(records)} UNIQUE promotions.")

    export_master_csv(records)
    print(f"[*] Master CSV written: {MASTER_CSV_FILENAME}")
    render_dashboard(records, len(csv_files))
    print(f"[*] Dashboard written: {OUTPUT_HTML_FILENAME}")

    # Files that failed to read are never moved or deleted
    handle_source_files([f for f in csv_files if f not in failed_files])
    if failed_files:
        print("\n[!] These files could not be read and were left in place:")
        for path in failed_files:
            print(f"    - {path}")

    print("\n[✓] Pipeline complete!")


# --- Dashboard template ------------------------------------------------------
# Plain (non f-string) template with __PLACEHOLDERS__, so JS/CSS braces don't
# need escaping. Rows are built in the browser from the embedded JSON and shown
# PAGE_SIZE at a time, which keeps the page light with thousands of promos.
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Master Promotions Dashboard</title>
    <script src="https://cdn.tailwindcss.com/3.4.17"></script>
    <style>
        .filter-chip.active { background-color: #1e293b; color: white; border-color: #1e293b; }
        .table-container::-webkit-scrollbar { width: 8px; height: 8px; }
        .table-container::-webkit-scrollbar-track { background: #f1f1f1; border-radius: 4px; }
        .table-container::-webkit-scrollbar-thumb { background: #cbd5e1; border-radius: 4px; }
        .table-container::-webkit-scrollbar-thumb:hover { background: #94a3b8; }
    </style>
</head>
<body class="bg-gray-50 min-h-screen py-10 px-4 sm:px-6 lg:px-8">
    <div class="max-w-7xl mx-auto">

        <header class="mb-8 border-b border-gray-200 pb-6">
            <div class="flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div>
                    <h1 class="text-4xl font-black text-gray-900 tracking-tight">Master Promotions Hub</h1>
                    <p class="mt-2 text-lg text-gray-500">Aggregated commercial terms from __SOURCE_COUNT__ connected financial scrapers.</p>
                    <p class="mt-1 text-xs text-gray-400 font-mono">Generated __GENERATED__</p>
                </div>
                <div class="text-right">
                    <span class="inline-flex items-center px-3 py-1 rounded-full text-sm font-medium bg-green-100 text-green-800 shadow-sm border border-green-200">
                        <span class="w-2 h-2 mr-2 bg-green-500 rounded-full animate-pulse"></span>
                        __TOTAL__ Unique Promos
                    </span>
                </div>
            </div>
        </header>

        <div class="bg-white p-5 rounded-t-2xl border border-gray-200 shadow-sm space-y-4">
            <div class="flex flex-col sm:flex-row gap-4">
                <div class="w-full sm:w-2/3 relative">
                    <input type="text" id="searchBar" placeholder="Search commerce name, category or snippet keyword..."
                           class="w-full pl-10 pr-4 py-3 border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm transition-shadow">
                    <div class="absolute left-3 top-3.5 text-gray-400">
                        <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"></path></svg>
                    </div>
                </div>
                <div class="w-full sm:w-1/3">
                    <select id="institutionFilter"
                            class="w-full px-4 py-3 border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm bg-white cursor-pointer transition-shadow">
                        <option value="">🏦 All Institutions / Banks</option>
                        __INSTITUTION_OPTIONS__
                    </select>
                </div>
            </div>

            <div class="flex flex-wrap items-center gap-2 pt-2 border-t border-gray-100" id="quickFilters">
                <span class="text-sm font-semibold text-gray-500 py-1.5 mr-2">Quick Filters:</span>
                <button class="filter-chip active px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 transition-colors" data-filter="">All</button>
                <button class="filter-chip px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-purple-700 bg-purple-50 hover:bg-purple-100 transition-colors" data-filter="reintegro">Reintegros</button>
                <button class="filter-chip px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-blue-700 bg-blue-50 hover:bg-blue-100 transition-colors" data-filter="descuento">Descuentos</button>
                <button class="filter-chip px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-teal-700 bg-teal-50 hover:bg-teal-100 transition-colors" data-filter="cuotas">Cuotas</button>
                <button class="filter-chip px-4 py-1.5 rounded-full border border-gray-300 text-sm font-medium text-emerald-700 bg-emerald-50 hover:bg-emerald-100 transition-colors" data-filter="%">Percentages (%)</button>
                <span id="resultCount" class="ml-auto text-xs text-gray-400 font-mono"></span>
            </div>
        </div>

        <div id="tableWrapper" class="bg-white shadow-sm border border-t-0 border-gray-200 rounded-b-2xl overflow-hidden mb-8">
            <div class="overflow-x-auto table-container">
                <table class="min-w-full text-left border-collapse">
                    <thead class="bg-gray-50 border-b border-gray-200">
                        <tr>
                            <th class="py-4 px-4 uppercase font-semibold text-xs tracking-wider text-gray-600">Institution</th>
                            <th class="py-4 px-4 uppercase font-semibold text-xs tracking-wider text-gray-600">Business / Category</th>
                            <th class="py-4 px-4 uppercase font-semibold text-xs tracking-wider text-gray-600">Promotion Details <span class="normal-case font-normal text-[10px] text-gray-400 ml-1">(Hover for full text)</span></th>
                        </tr>
                    </thead>
                    <tbody id="promo-container"></tbody>
                </table>
            </div>
            <div id="moreWrapper" class="hidden p-4 text-center border-t border-gray-100">
                <button id="moreBtn" class="px-5 py-2 rounded-full bg-slate-800 text-white text-sm font-semibold hover:bg-slate-700 transition-colors"></button>
            </div>
        </div>

        <div id="emptyState" class="hidden py-20 text-center bg-white rounded-2xl border border-gray-200 shadow-sm">
            <svg class="mx-auto h-12 w-12 text-gray-300" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.172 16.172a4 4 0 015.656 0M9 10h.01M15 10h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
            <h3 class="mt-2 text-sm font-medium text-gray-900">No promotions match your criteria</h3>
            <p class="mt-1 text-sm text-gray-500">Try adjusting your search keywords or clearing filters.</p>
        </div>
    </div>

    <script id="promo-data" type="application/json">__DATA_JSON__</script>
    <script>
    document.addEventListener('DOMContentLoaded', () => {
        const PAGE_SIZE = __PAGE_SIZE__;
        const DATA = JSON.parse(document.getElementById('promo-data').textContent);

        // Precompute lowercase search text once instead of on every keystroke
        DATA.forEach(r => {
            r._t = r.t.toLowerCase();
            r._q = (r.b + ' ' + r.s.join(' ') + ' ' + r.t).toLowerCase();
            r._i = r.i.toLowerCase();
        });

        const searchInput = document.getElementById('searchBar');
        const instFilter = document.getElementById('institutionFilter');
        const chips = document.querySelectorAll('.filter-chip');
        const tbody = document.getElementById('promo-container');
        const tableWrapper = document.getElementById('tableWrapper');
        const emptyState = document.getElementById('emptyState');
        const moreWrapper = document.getElementById('moreWrapper');
        const moreBtn = document.getElementById('moreBtn');
        const resultCount = document.getElementById('resultCount');

        let quickFilter = '';
        let filtered = DATA;
        let shown = PAGE_SIZE;

        const esc = s => String(s).replace(/[&<>"']/g, c => (
            {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]
        ));

        function rowHtml(r) {
            const sections = r.s.map(s =>
                `<span class="px-2 py-0.5 text-[10px] font-medium rounded text-slate-600 border border-slate-200 bg-slate-50 inline-block mr-1 mb-1">${esc(s)}</span>`
            ).join('');
            const link = r.u
                ? `<div class="mt-2"><a href="${esc(r.u)}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center text-xs font-bold text-blue-600 hover:text-blue-800 group transition-colors">View Terms
                       <svg class="w-3 h-3 ml-1 transform group-hover:translate-x-1 transition-transform" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14 5l7 7m0 0l-7 7m7-7H3"></path></svg>
                   </a></div>`
                : '';
            const preview = r.h || '<span class="text-gray-400 italic">No text content extracted</span>';
            return `<tr class="border-b border-gray-100 hover:bg-gray-50 transition-colors">
                <td class="py-4 px-4 align-top w-1/5">
                    <span class="px-2.5 py-1 text-xs font-bold uppercase tracking-wider rounded-md bg-slate-800 text-white shadow-sm inline-block mb-2">${esc(r.i)}</span>
                    <div class="text-[10px] text-gray-400 font-mono" title="Last Updated">⏱ ${esc(r.d)}</div>
                </td>
                <td class="py-4 px-4 align-top w-1/4">
                    <h3 class="text-sm font-bold text-gray-900 mb-1">${esc(r.b)}</h3>
                    ${sections}
                </td>
                <td class="py-4 px-4 align-top text-sm text-gray-700 leading-relaxed cursor-help" title="${esc(r.t)}">
                    ${preview}
                    ${link}
                </td>
            </tr>`;
        }

        function render() {
            const visible = filtered.slice(0, shown);
            tbody.innerHTML = visible.map(rowHtml).join('');

            const hasResults = filtered.length > 0;
            tableWrapper.style.display = hasResults ? 'block' : 'none';
            emptyState.style.display = hasResults ? 'none' : 'block';

            const remaining = filtered.length - visible.length;
            moreWrapper.classList.toggle('hidden', remaining <= 0);
            moreBtn.textContent = `Show ${Math.min(PAGE_SIZE, remaining)} more (${remaining} remaining)`;
            resultCount.textContent = `${visible.length} of ${filtered.length} shown`;
        }

        function applyFilters() {
            const query = searchInput.value.trim().toLowerCase();
            const inst = instFilter.value.toLowerCase();
            filtered = DATA.filter(r =>
                (!query || r._q.includes(query)) &&
                (!inst || r._i === inst) &&
                (!quickFilter || r._t.includes(quickFilter))
            );
            shown = PAGE_SIZE;
            render();
        }

        let timer;
        searchInput.addEventListener('input', () => {
            clearTimeout(timer);
            timer = setTimeout(applyFilters, 150);
        });
        instFilter.addEventListener('change', applyFilters);
        moreBtn.addEventListener('click', () => { shown += PAGE_SIZE; render(); });
        chips.forEach(chip => {
            chip.addEventListener('click', () => {
                chips.forEach(c => c.classList.remove('active'));
                chip.classList.add('active');
                quickFilter = chip.getAttribute('data-filter');
                applyFilters();
            });
        });

        render();
    });
    </script>
</body>
</html>
"""


if __name__ == "__main__":
    main()