"""
parser_dashboard.py - single replacement for parser_all_csv-v4.py and
parser_weekday.py.

1. Reads every csv-*.csv written by the normalized scrapers (28-column schema).
2. Removes exact duplicate promotions (same institution + business + offer),
   merging the categories they appear under. Different offers from the same
   business are always kept.
3. Writes master_promotions_cleaned.csv and ONE self-contained HTML dashboard
   (no external scripts or fonts, works offline) with ES/EN toggle (default: ES)
   and mobile-friendly responsive layout.

Usage:  python parser_dashboard.py
Needs promo_common.py in the same folder (it owns the column list).
"""
import csv
import glob
import json
import os
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime

from promo_common import COLUMNS, DAY_CODES, truncate

# --- Configuration -----------------------------------------------------------
SOURCE_PATTERN = "csv-*.csv"
MASTER_CSV_FILENAME = "master_promotions_cleaned.csv"
OUTPUT_HTML_FILENAME = "dashboard-promotions.html"

# What to do with the source CSVs after the outputs were written successfully:
#   "keep"    -> leave them in place
#   "archive" -> move them to archive/<timestamp>/ (recommended)
#   "delete"  -> remove them for good
SOURCE_CSV_ACTION = "archive"
ARCHIVE_DIR = "archive"

PAGE_SIZE = 48              # cards rendered at once in the dashboard
DASH_TERMS_MAX = 700        # legal text kept in the page (the master CSV keeps all of it)

REQUIRED_COLUMNS = {"Institution", "Business Name", "Day Scope", "Offer Text", "Days"}


# --- Helpers -----------------------------------------------------------------
def norm(text):
    return re.sub(r"\s+", " ", text or "").strip().lower()


def safe_url(url):
    return url if re.match(r"https?://", url or "", re.I) else ""


def split_list(value):
    return [p.strip() for p in (value or "").split(";") if p.strip()]


def day_indexes(value):
    return [DAY_CODES.index(code) for code in split_list(value) if code in DAY_CODES]


def number(value):
    try:
        n = float(value)
        return int(n) if n == int(n) else n
    except (TypeError, ValueError):
        return None


# --- Loading and deduplication -------------------------------------------------
def load_file(path):
    with open(path, mode="r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                f"old or unknown format, missing columns {sorted(missing)} "
                "(re-run the updated scraper)"
            )
        return list(reader)


def dedup_key(row):
    """
    Same promotion = same institution, same business AND same offer content.
    (Using only institution + business used to merge e.g. Shell 20% with
    Shell 25%.) Falls back to the source id/URL when there is no offer text.
    """
    return (
        norm(row.get("Institution")),
        norm(row.get("Business Name")),
        norm(row.get("Offer Text")) or norm(row.get("Source ID")) or norm(row.get("Source URL")),
    )


def consolidate(csv_files):
    records = {}
    rows_in, merged = Counter(), Counter()
    failed_files = []

    for path in csv_files:
        print(f"    -> Parsing: {path}")
        try:
            rows = load_file(path)
        except Exception as e:
            print(f"    [!] Skipping {path}: {e}")
            failed_files.append(path)
            continue

        for row in rows:
            institution = (row.get("Institution") or "Unknown").strip()
            rows_in[institution] += 1
            key = dedup_key(row)
            sections = split_list(row.get("Major Section")) or ["General"]

            existing = records.get(key)
            if existing is None:
                row["_sections"] = sections
                records[key] = row
                continue

            # Same promotion listed again (e.g. under another category)
            merged[institution] += 1
            for section in sections:
                if section not in existing["_sections"]:
                    existing["_sections"].append(section)
            if (row.get("Scraped At") or "") > (existing.get("Scraped At") or ""):
                existing["Scraped At"] = row["Scraped At"]
            for column in ("Source URL", "Valid From", "Valid Until"):
                if not existing.get(column) and row.get(column):
                    existing[column] = row[column]

    ordered = sorted(
        records.values(),
        key=lambda r: (norm(r.get("Institution")), norm(r.get("Business Name")), norm(r.get("Offer Text"))),
    )
    return ordered, rows_in, merged, failed_files


# --- Outputs -----------------------------------------------------------------
def export_master_csv(records):
    with open(MASTER_CSV_FILENAME, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for row in records:
            out = {column: row.get(column, "") for column in COLUMNS}
            out["Major Section"] = "; ".join(row["_sections"])
            writer.writerow(out)


def dashboard_record(row):
    status = (row.get("Scrape Status") or "ok").strip()
    return {
        "i": (row.get("Institution") or "Unknown").strip(),
        "b": (row.get("Business Name") or "Unnamed").strip(),
        "s": row["_sections"],
        "u": safe_url(row.get("Source URL")),
        "sc": row.get("Day Scope") or "unspecified",
        "d": day_indexes(row.get("Days")),
        "sp": day_indexes(row.get("Special Days")),
        "rc": row.get("Day Recurrence") or "",
        "ev": row.get("Day Evidence") or "",
        "bt": split_list(row.get("Benefit Types")),
        "pc": number(row.get("Discount Pct")),
        "im": number(row.get("Installments Max")),
        "vf": row.get("Valid From") or "",
        "vu": row.get("Valid Until") or "",
        "o": row.get("Offer Text") or "",
        "t": truncate(row.get("Terms Text") or "", DASH_TERMS_MAX),
        "ss": "" if status.startswith("ok") else status,
    }


def render_dashboard(records, source_count):
    payload = json.dumps([dashboard_record(r) for r in records], ensure_ascii=False)
    payload = payload.replace("</", "<\\/")  # a snippet can never close the <script> tag

    generated_json = json.dumps(datetime.now().strftime("%Y-%m-%d %H:%M"), ensure_ascii=False)
    generated_json = generated_json.replace("</", "<\\/")

    page = HTML_TEMPLATE
    for placeholder, value in {
        "__DATA_JSON__": payload,
        "__GENERATED_JSON__": generated_json,
        "__PAGE_SIZE__": str(PAGE_SIZE),
        "__SOURCE_COUNT__": str(source_count),
    }.items():
        page = page.replace(placeholder, value)

    with open(OUTPUT_HTML_FILENAME, mode="w", encoding="utf-8") as f:
        f.write(page)


def handle_source_files(csv_files):
    if SOURCE_CSV_ACTION == "keep":
        print("\n[*] Source CSV files left untouched (SOURCE_CSV_ACTION = 'keep').")
        return
    target = None
    if SOURCE_CSV_ACTION == "archive":
        target = os.path.join(ARCHIVE_DIR, datetime.now().strftime("%Y%m%d_%H%M%S"))
        os.makedirs(target, exist_ok=True)
        print(f"\n[*] Archiving source files to: {target}")
    else:
        print("\n[*] Deleting source files...")

    for path in csv_files:
        try:
            if target:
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

    kept = Counter(r["Institution"].strip() for r in records)
    scopes = defaultdict(Counter)
    issues = Counter()
    for r in records:
        inst = r["Institution"].strip()
        scopes[inst][r.get("Day Scope") or "unspecified"] += 1
        if not (r.get("Scrape Status") or "ok").startswith("ok"):
            issues[inst] += 1

    print("\n[*] Per institution: rows read -> unique kept | duplicates merged | day scopes | scrape issues")
    for inst in sorted(rows_in):
        scope_text = ", ".join(f"{k} {v}" for k, v in sorted(scopes[inst].items()))
        print(f"    {inst}: {rows_in[inst]} -> {kept[inst]} | {merged[inst]} merged | "
              f"{scope_text} | {issues[inst]} issues")

    offers_per_business = Counter((r["Institution"], norm(r["Business Name"])) for r in records)
    multi = sum(1 for n in offers_per_business.values() if n > 1)
    print(f"[i] {multi} businesses have several distinct offers and were kept separately.")
    print(f"\n[*] Aggregation complete. {len(records)} UNIQUE promotions.")

    export_master_csv(records)
    print(f"[*] Master CSV written: {MASTER_CSV_FILENAME}")
    render_dashboard(records, len(csv_files) - len(failed_files))
    print(f"[*] Dashboard written: {OUTPUT_HTML_FILENAME}")

    # Files that failed to read are never moved or deleted
    handle_source_files([f for f in csv_files if f not in failed_files])
    if failed_files:
        print("\n[!] These files could not be read and were left in place:")
        for path in failed_files:
            print(f"    - {path}")
    print("\n[✓] Pipeline complete!")


# --- Dashboard template ------------------------------------------------------
# Plain (non f-string) template with __PLACEHOLDERS__. Self-contained: no CDN.
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title id="pageTitle">Panel de Promociones</title>
<style>
  :root {
    --bg:#f5f6f8; --card:#fff; --text:#111827; --muted:#6b7280; --line:#e5e7eb;
    --ink:#0f172a; --accent:#4f46e5; --accent-soft:#eef2ff;
    --green:#047857; --green-soft:#d1fae5; --teal:#0f766e; --teal-soft:#ccfbf1;
    --amber:#b45309; --amber-soft:#fef3c7; --red:#b91c1c; --red-soft:#fee2e2;
  }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text);
         font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
         -webkit-text-size-adjust:100%; }
  .wrap { max-width:1280px; margin:0 auto; padding:32px 20px 64px; }
  header.top { display:flex; flex-wrap:wrap; gap:16px; justify-content:space-between; align-items:flex-start; margin-bottom:20px; }
  .title-row { display:flex; align-items:center; justify-content:space-between; gap:12px; }
  .header-right { display:flex; flex-direction:column; align-items:flex-end; gap:10px; }
  .lang-switch { display:inline-flex; border:1px solid var(--line); border-radius:10px; overflow:hidden; background:var(--card); flex-shrink:0; }
  .lang-switch button { border:0; background:transparent; padding:7px 13px; font:inherit; font-size:12px; font-weight:700; cursor:pointer; color:#374151; }
  .lang-switch button + button { border-left:1px solid var(--line); }
  .lang-switch button.active { background:var(--ink); color:#fff; }
  h1 { margin:0; font-size:30px; letter-spacing:-.02em; line-height:1.15; }
  .sub { color:var(--muted); margin:4px 0 0; font-size:13px; }
  .kpis { display:flex; flex-wrap:wrap; gap:10px; }
  .kpi { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:10px 16px; min-width:120px; }
  .kpi b { display:block; font-size:22px; line-height:1.2; }
  .kpi span { font-size:12px; color:var(--muted); }
  .panel { background:var(--card); border:1px solid var(--line); border-radius:16px; padding:16px 18px; margin-bottom:16px; }
  .panel h2 { margin:0 0 10px; font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
  details.panel > summary { cursor:pointer; font-size:12px; font-weight:700; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); list-style-position:inside; }
  table.matrix { border-collapse:separate; border-spacing:4px; font-size:13px; margin-top:10px; width:100%; }
  table.matrix th { font-size:11px; text-transform:uppercase; color:var(--muted); font-weight:600; padding:2px 8px; text-align:center; }
  table.matrix th.left, table.matrix td.left { text-align:left; white-space:nowrap; font-weight:600; padding-right:12px; }
  .cell { min-width:44px; text-align:center; padding:6px 4px; border-radius:8px; cursor:pointer; font-weight:600; }
  .cell:hover { outline:2px solid var(--ink); }
  .cell.zero { color:#cbd5e1; font-weight:400; }
  .tabs { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:14px; }
  .tab { border:1px solid var(--line); background:#fff; border-radius:999px; padding:8px 14px; font:inherit; font-weight:600; color:#374151; cursor:pointer; }
  .tab:hover { background:#f9fafb; }
  .tab.active { background:var(--ink); color:#fff; border-color:var(--ink); }
  .tab .n { margin-left:6px; font-size:12px; font-weight:600; padding:1px 7px; border-radius:999px; background:#f3f4f6; color:#4b5563; }
  .tab.active .n { background:rgba(255,255,255,.2); color:#fff; }
  .tab .today { font-size:10px; text-transform:uppercase; margin-left:6px; opacity:.7; }
  .filters { display:grid; grid-template-columns:2fr 1fr 1fr 1fr; gap:10px; }
  input[type=search], select { width:100%; padding:10px 12px; border:1px solid #d1d5db; border-radius:10px; font:inherit; font-size:15px; background:#fff; color:var(--text); min-height:42px; }
  input[type=search]:focus, select:focus { outline:2px solid var(--accent); border-color:transparent; }
  .row { display:flex; flex-wrap:wrap; align-items:center; gap:10px 16px; margin-top:12px; font-size:13px; }
  .seg { display:inline-flex; border:1px solid var(--line); border-radius:10px; overflow:hidden; }
  .seg button { border:0; background:#fff; padding:8px 12px; font:inherit; font-size:13px; cursor:pointer; color:#374151; }
  .seg button + button { border-left:1px solid var(--line); }
  .seg button.active { background:var(--accent); color:#fff; font-weight:600; }
  #types { display:flex; flex-wrap:wrap; gap:6px; }
  .chip { border:1px solid var(--line); background:#fff; border-radius:999px; padding:6px 12px; font:inherit; font-size:13px; cursor:pointer; color:#374151; }
  .chip.active { background:var(--accent-soft); color:var(--accent); border-color:var(--accent); font-weight:600; }
  label.check { display:inline-flex; gap:8px; align-items:center; cursor:pointer; min-height:36px; }
  label.check input { width:16px; height:16px; }
  .count { margin-left:auto; color:var(--muted); font-size:12px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(310px,1fr)); gap:14px; margin-top:16px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:16px; padding:16px; display:flex; flex-direction:column; gap:10px;
          border-top:4px solid var(--c, var(--ink)); min-width:0; }
  .card.inactive { opacity:.6; }
  .head { display:flex; justify-content:space-between; gap:8px; align-items:center; flex-wrap:wrap; }
  .inst { font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.05em; color:var(--c, var(--ink)); }
  .flag { font-size:11px; font-weight:700; padding:2px 8px; border-radius:999px; background:var(--accent-soft); color:var(--accent); white-space:nowrap; }
  .flag.every { background:#f3f4f6; color:#4b5563; }
  .flag.none { background:#f3f4f6; color:#9ca3af; }
  .flag.dates { background:var(--amber-soft); color:var(--amber); }
  h3 { margin:0; font-size:17px; line-height:1.3; overflow-wrap:anywhere; }
  .cats { display:flex; flex-wrap:wrap; gap:4px; }
  .cat { font-size:11px; padding:1px 8px; border-radius:6px; background:#f3f4f6; color:#4b5563; }
  .bene { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
  .big { font-size:26px; font-weight:800; line-height:1; color:var(--green); }
  .big small { font-size:11px; font-weight:600; color:var(--muted); margin-left:3px; }
  .big.cuotas { color:var(--teal); font-size:20px; }
  .tag { font-size:11px; padding:2px 8px; border-radius:999px; background:#f3f4f6; color:#374151; text-transform:capitalize; }
  .days { display:flex; gap:4px; flex-wrap:wrap; }
  .dp { font-size:10px; font-weight:700; padding:2px 6px; border-radius:6px; background:#f3f4f6; color:#d1d5db; }
  .dp.soft { background:#e5e7eb; color:#4b5563; }
  .dp.on { background:var(--accent); color:#fff; }
  .dp.today { outline:2px solid var(--ink); outline-offset:1px; }
  .offer { margin:0; color:#374151; font-size:13.5px; display:-webkit-box; -webkit-line-clamp:3; -webkit-box-orient:vertical; overflow:hidden; overflow-wrap:anywhere; }
  mark { background:none; font-weight:700; padding:0 2px; border-radius:3px; }
  mark.m-pct { background:var(--green-soft); color:var(--green); }
  mark.m-cuo { background:var(--teal-soft); color:var(--teal); }
  mark.m-type { background:#ede9fe; color:#6d28d9; }
  .evidence { font-size:12px; color:var(--amber); background:var(--amber-soft); border-radius:8px; padding:4px 8px; }
  .foot { margin-top:auto; display:flex; justify-content:space-between; gap:8px; align-items:center; font-size:12px; color:var(--muted); padding-top:4px; }
  .foot .warn { color:var(--red); font-weight:700; }
  .foot .soon { color:var(--amber); font-weight:700; }
  .foot a { color:var(--accent); font-weight:700; text-decoration:none; padding:4px 0; }
  .foot a:hover { text-decoration:underline; }
  .issue { font-size:11px; color:var(--red); background:var(--red-soft); border-radius:6px; padding:2px 8px; }
  details.full summary { cursor:pointer; font-size:12px; color:var(--muted); padding:2px 0; }
  details.full p { font-size:12px; color:#4b5563; margin:6px 0 0; overflow-wrap:anywhere; }
  .more { text-align:center; margin-top:20px; }
  .more button { border:0; background:var(--ink); color:#fff; padding:12px 24px; border-radius:999px; font:inherit; font-weight:600; cursor:pointer; }
  .empty { text-align:center; padding:48px 16px; color:var(--muted); background:var(--card); border:1px dashed #d1d5db; border-radius:16px; margin-top:16px; }
  .note { margin-top:28px; font-size:12px; color:var(--muted); }

  /* Tablet */
  @media (max-width: 820px) {
    .filters { grid-template-columns: 1fr 1fr; }
    .header-right { align-items: flex-start; width: 100%; }
  }

  /* Mobile */
  @media (max-width: 640px) {
    .wrap { padding: 16px 12px 48px; }
    header.top { gap: 12px; margin-bottom: 14px; }
    .header-left { width: 100%; }
    h1 { font-size: 22px; }
    .sub { font-size: 12px; }
    .kpis { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; width: 100%; }
    .kpi { min-width: 0; padding: 9px 12px; border-radius: 10px; }
    .kpi b { font-size: 19px; }
    .kpi span { font-size: 11px; }

    .panel { padding: 12px 14px; border-radius: 14px; margin-bottom: 12px; }

    /* Sticky left column in matrix for horizontal swiping */
    table.matrix { border-spacing: 3px; font-size: 12px; }
    table.matrix th { font-size: 10px; padding: 2px 4px; }
    table.matrix th.left,
    table.matrix td.left {
      position: sticky;
      left: 0;
      background: var(--card);
      z-index: 1;
      padding-right: 8px;
      max-width: 118px;
      overflow: hidden;
      text-overflow: ellipsis;
      box-shadow: 2px 0 6px rgba(15, 23, 42, 0.05);
    }
    .cell { min-width: 34px; padding: 5px 2px; border-radius: 6px; font-size: 12px; }

    /* Swipeable horizontal day bar */
    .tabs {
      flex-wrap: nowrap;
      overflow-x: auto;
      -webkit-overflow-scrolling: touch;
      scrollbar-width: none;
      gap: 6px;
      margin-bottom: 12px;
      padding-bottom: 4px;
    }
    .tabs::-webkit-scrollbar { display: none; }
    .tab { flex: 0 0 auto; padding: 8px 13px; font-size: 13px; white-space: nowrap; }

    /* Full-width segmented mode buttons */
    .seg { display: flex; width: 100%; }
    .seg button { flex: 1 1 0; padding: 9px 6px; font-size: 12px; text-align: center; line-height: 1.25; }

    .count { margin-left: 0; width: 100%; }
    .grid { grid-template-columns: minmax(0, 1fr); gap: 12px; margin-top: 12px; }
    .card { padding: 14px; border-radius: 14px; gap: 8px; }
    .more button { width: 100%; }
  }

  @media (max-width: 520px) {
    .filters { grid-template-columns: 1fr; gap: 8px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div class="header-left">
      <div class="title-row">
        <h1 id="h1Title">Panel de Promociones</h1>
        <div class="lang-switch" role="group" aria-label="Language / Idioma">
          <button type="button" data-lang="es" class="active">ES</button>
          <button type="button" data-lang="en">EN</button>
        </div>
      </div>
      <p class="sub" id="subLine"></p>
    </div>
    <div class="header-right">
      <div class="kpis" id="kpis"></div>
    </div>
  </header>

  <details class="panel" open>
    <summary id="matrixSummary">Resumen: ofertas por institución y día</summary>
    <div style="overflow-x:auto"><table class="matrix" id="matrix"></table></div>
  </details>

  <div class="tabs" id="tabs"></div>

  <div class="panel">
    <div class="filters">
      <input type="search" id="q" placeholder="Buscar comercio, categoría o texto…">
      <select id="inst"><option value="">Todas las instituciones</option></select>
      <select id="cat"><option value="">Todas las categorías</option></select>
      <select id="sort">
        <option value="relevance">Ordenar: mejor coincidencia</option>
        <option value="discount">Mayor descuento</option>
        <option value="cuotas">Más cuotas</option>
        <option value="expiring">Termina pronto</option>
        <option value="name">Nombre A–Z</option>
      </select>
    </div>
    <div class="row">
      <span class="seg" id="mode">
        <button data-mode="0" class="active">Solo este día</button>
        <button data-mode="1">+ todos los días</button>
        <button data-mode="2">+ sin día indicado</button>
      </span>
      <span id="types"></span>
      <label class="check"><input type="checkbox" id="expired"> <span id="expiredLabel">Mostrar vencidas o futuras</span></label>
      <span class="count" id="count"></span>
    </div>
  </div>

  <div class="grid" id="cards"></div>
  <div class="empty" id="empty" hidden>No hay promociones que coincidan con estos filtros.<br>Prueba “+ todos los días” o limpia la búsqueda.</div>
  <div class="more" id="moreWrap" hidden><button id="more"></button></div>

  <p class="note" id="footerNote">Los días se infieren del texto de la oferta; la frase detectada se muestra en cada tarjeta. Las ofertas sin día indicado probablemente apliquen todos los días. Las fechas provienen del texto y pueden faltar.</p>
</div>

<script id="promo-data" type="application/json">__DATA_JSON__</script>
<script>
document.addEventListener('DOMContentLoaded', () => {
  const PAGE_SIZE = __PAGE_SIZE__;
  const SOURCE_COUNT = __SOURCE_COUNT__;
  const GENERATED = __GENERATED_JSON__;
  const DATA = JSON.parse(document.getElementById('promo-data').textContent);
  const ALL = 7;
  const PALETTE = ['#4f46e5','#0f766e','#b45309','#be123c','#0369a1','#6d28d9','#15803d','#c2410c'];

  const I18N = {
    es: {
      pageTitle: 'Panel de Promociones',
      h1: 'Panel de Promociones',
      sub: (gen, count, today) => `Generado ${gen} &middot; ${count} instituciones &middot; hoy es <b>${today}</b>`,
      days: ['Lunes','Martes','Miércoles','Jueves','Viernes','Sábado','Domingo'],
      short: ['Lun','Mar','Mié','Jue','Vie','Sáb','Dom'],
      ord: {first:'1.º', second:'2.º', third:'3.º', fourth:'4.º', last:'último'},
      locale: 'es-PY',
      matrixSummary: 'Resumen: ofertas por institución y día',
      matrixInst: 'Institución',
      matrixNoDay: 'Sin día',
      allOffers: 'Todas las ofertas',
      todayBadge: 'hoy',
      searchPlaceholder: 'Buscar comercio, categoría o texto…',
      allInsts: 'Todas las instituciones',
      allCats: 'Todas las categorías',
      sortOptions: {
        relevance: 'Ordenar: mejor coincidencia',
        discount: 'Mayor descuento',
        cuotas: 'Más cuotas',
        expiring: 'Termina pronto',
        name: 'Nombre A–Z'
      },
      modeTitles: ['Qué ofertas cuentan como disponibles en el día seleccionado', 'Incluir ofertas válidas todos los días', 'Incluir ofertas sin día indicado'],
      modes: ['Solo este día', '+ todos los días', '+ sin día indicado'],
      expiredLabel: 'Mostrar vencidas o futuras',
      emptyHtml: 'No hay promociones que coincidan con estos filtros.<br>Prueba “+ todos los días” o limpia la búsqueda.',
      note: 'Los días se infieren del texto de la oferta; la frase detectada se muestra en cada tarjeta. Las ofertas sin día indicado probablemente apliquen todos los días. Las fechas provienen del texto y pueden faltar.',
      kpis: ['ofertas activas', 'especiales hoy', 'vencen en 7 días', 'instituciones'],
      offSuffix: 'dto.',
      cuotasSuffix: 'cuotas',
      noText: 'Sin texto extraído',
      fullText: 'Texto completo',
      termsLabel: 'Términos:',
      sourceLink: 'Ver fuente →',
      textIssue: '⚠ error de texto',
      flagOnly: (list, rec) => `Solo ${list}${rec}`,
      flagExtra: (list, rec) => `Extra el ${list}${rec}`,
      flagDates: (list) => `Fechas puntuales · ${list}`,
      flagEvery: (missingList) => `Todos los días${missingList ? ' excepto ' + missingList : ''}`,
      flagNone: 'Sin día indicado',
      monthOf: 'del mes',
      expiredOn: (d) => `Venció el ${d}`,
      startsOn: (d) => `Inicia el ${d}`,
      endsIn: (n) => `Termina en ${n} ${n === 1 ? 'día' : 'días'}`,
      untilOn: (d) => `Hasta el ${d}`,
      noEndDate: 'Sin fecha de fin',
      showMore: (n, rem) => `Mostrar ${n} más (${rem} restantes)`,
      shownCount: (vis, tot) => `${vis} de ${tot} mostradas`
    },
    en: {
      pageTitle: 'Promotions Dashboard',
      h1: 'Promotions Dashboard',
      sub: (gen, count, today) => `Generated ${gen} &middot; ${count} institutions &middot; today is <b>${today}</b>`,
      days: ['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'],
      short: ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'],
      ord: {first:'1st', second:'2nd', third:'3rd', fourth:'4th', last:'last'},
      locale: 'en-GB',
      matrixSummary: 'Overview: offers per institution and day',
      matrixInst: 'Institution',
      matrixNoDay: 'No day',
      allOffers: 'All offers',
      todayBadge: 'today',
      searchPlaceholder: 'Search business, category or text…',
      allInsts: 'All institutions',
      allCats: 'All categories',
      sortOptions: {
        relevance: 'Sort: best match',
        discount: 'Highest discount',
        cuotas: 'Most installments',
        expiring: 'Ending soon',
        name: 'Name A–Z'
      },
      modeTitles: ['Which offers count as available on the selected day', 'Include offers valid every day', 'Include offers with no day stated'],
      modes: ['Only this day', '+ every-day offers', '+ no day stated'],
      expiredLabel: 'Show expired / not started',
      emptyHtml: 'No promotions match these filters.<br>Try “+ every-day offers” or clear the search.',
      note: 'Days are inferred from the offer text; the matched phrase is shown on each card. Offers with no day stated are probably valid every day. Dates come from the text and may be missing.',
      kpis: ['active offers', 'special today', 'ending within 7 days', 'institutions'],
      offSuffix: 'off',
      cuotasSuffix: 'cuotas',
      noText: 'No text extracted',
      fullText: 'Full text',
      termsLabel: 'Terms:',
      sourceLink: 'Source →',
      textIssue: '⚠ text issue',
      flagOnly: (list, rec) => `Only ${list}${rec}`,
      flagExtra: (list, rec) => `Extra on ${list}${rec}`,
      flagDates: (list) => `Specific dates · ${list}`,
      flagEvery: (missingList) => `Every day${missingList ? ' except ' + missingList : ''}`,
      flagNone: 'No day stated',
      monthOf: 'of month',
      expiredOn: (d) => `Expired ${d}`,
      startsOn: (d) => `Starts ${d}`,
      endsIn: (n) => `Ends in ${n} day${n === 1 ? '' : 's'}`,
      untilOn: (d) => `Until ${d}`,
      noEndDate: 'No end date found',
      showMore: (n, rem) => `Show ${n} more (${rem} remaining)`,
      shownCount: (vis, tot) => `${vis} of ${tot} shown`
    }
  };

  const now = new Date();
  const todayIdx = (now.getDay() + 6) % 7;
  const pad = n => String(n).padStart(2, '0');
  const todayISO = now.getFullYear() + '-' + pad(now.getMonth() + 1) + '-' + pad(now.getDate());
  const todayMs = new Date(todayISO + 'T00:00:00').getTime();
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const HL = /(\d{1,3}(?:[.,]\d+)?\s?%)|(\d{1,2}\s+(?:cuotas(?:\s+sin\s+intereses)?|installments?))|(reintegro|descuento|ahorro|cashback|discount|savings)/gi;
  const highlight = escaped => escaped.replace(HL, (m, a, b) => `<mark class="${a ? 'm-pct' : b ? 'm-cuo' : 'm-type'}">${m}</mark>`);
  const clip = (t, n) => t.length > n ? t.slice(0, n).replace(/\s+\S*$/, '') + '…' : t;

  const insts = [...new Set(DATA.map(r => r.i))].sort();
  const cats = [...new Set(DATA.flatMap(r => r.s))].sort((a, b) => a.localeCompare(b));
  const typeList = [...new Set(DATA.flatMap(r => r.bt))].sort();
  const color = Object.fromEntries(insts.map((n, k) => [n, PALETTE[k % PALETTE.length]]));

  DATA.forEach(r => {
    r._q = (r.b + ' ' + r.s.join(' ') + ' ' + r.o).toLowerCase();
    r._expired = !!r.vu && r.vu < todayISO;
    r._upcoming = !!r.vf && r.vf > todayISO;
    r._inactive = r._expired || r._upcoming;
    r._left = r.vu ? Math.round((new Date(r.vu + 'T00:00:00').getTime() - todayMs) / 86400000) : null;
  });

  const st = {lang: 'es', tab: todayIdx, mode: 0, q: '', inst: '', cat: '', types: new Set(), expired: false, sort: 'relevance', shown: PAGE_SIZE};
  const $ = id => document.getElementById(id);
  const t = () => I18N[st.lang];
  const fmtDate = iso => new Date(iso + 'T00:00:00').toLocaleDateString(t().locale, {day:'numeric', month:'short', year:'numeric'});

  insts.forEach(n => $('inst').insertAdjacentHTML('beforeend', `<option value="${esc(n)}">${esc(n)}</option>`));
  cats.forEach(n => $('cat').insertAdjacentHTML('beforeend', `<option value="${esc(n)}">${esc(n)}</option>`));
  typeList.forEach(tp => $('types').insertAdjacentHTML('beforeend', `<button type="button" class="chip" data-type="${esc(tp)}">${esc(tp)}</button>`));

  function dayClass(r, idx) {
    switch (r.sc) {
      case 'specific': case 'dates': return r.d.includes(idx) ? 'only' : null;
      case 'mixed': return r.sp.includes(idx) ? 'only' : (r.d.includes(idx) ? 'every' : null);
      case 'daily': return r.d.includes(idx) ? 'every' : null;
      default: return 'none';
    }
  }
  const RANK = {only: 0, every: 1, none: 2};
  function onDay(r, idx) { const c = dayClass(r, idx); return c !== null && RANK[c] <= st.mode; }
  const inTab = (r, idx) => idx === ALL ? true : onDay(r, idx);

  function passBase(r, ignoreInst) {
    if (!st.expired && r._inactive) return false;
    if (st.q && !r._q.includes(st.q)) return false;
    if (!ignoreInst && st.inst && r.i !== st.inst) return false;
    if (st.cat && !r.s.includes(st.cat)) return false;
    if (st.types.size && !r.bt.some(x => st.types.has(x))) return false;
    return true;
  }

  function applyStaticLang() {
    const tr = t();
    document.documentElement.lang = st.lang;
    $('pageTitle').textContent = tr.pageTitle;
    $('h1Title').textContent = tr.h1;
    $('subLine').innerHTML = tr.sub(esc(GENERATED), SOURCE_COUNT, `<b>${esc(tr.days[todayIdx])}</b>`);
    $('matrixSummary').textContent = tr.matrixSummary;
    $('q').placeholder = tr.searchPlaceholder;
    $('inst').options[0].textContent = tr.allInsts;
    $('cat').options[0].textContent = tr.allCats;
    Array.from($('sort').options).forEach(opt => {
      if (tr.sortOptions[opt.value]) opt.textContent = tr.sortOptions[opt.value];
    });
    document.querySelectorAll('#mode button').forEach((btn, idx) => {
      btn.textContent = tr.modes[idx];
      btn.title = tr.modeTitles[idx];
    });
    $('expiredLabel').textContent = tr.expiredLabel;
    $('empty').innerHTML = tr.emptyHtml;
    $('footerNote').textContent = tr.note;
    document.querySelectorAll('.lang-switch button').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.lang === st.lang);
    });
  }

  function renderKpis() {
    const tr = t();
    const active = DATA.filter(r => !r._inactive);
    const only = active.filter(r => dayClass(r, todayIdx) === 'only' && r.sc !== 'unspecified').length;
    const soon = active.filter(r => r._left !== null && r._left <= 7).length;
    const items = [[active.length, tr.kpis[0]], [only, tr.kpis[1]], [soon, tr.kpis[2]], [insts.length, tr.kpis[3]]];
    $('kpis').innerHTML = items.map(([n, l]) => `<div class="kpi"><b>${n}</b><span>${esc(l)}</span></div>`).join('');
  }

  function renderTabs(base) {
    const tr = t();
    $('tabs').innerHTML = '';
    for (let idx = 0; idx <= ALL; idx++) {
      const n = base.filter(r => inTab(r, idx)).length;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'tab' + (idx === st.tab ? ' active' : '');
      b.innerHTML = (idx === ALL ? esc(tr.allOffers) : esc(tr.days[idx])) +
        (idx === todayIdx ? `<span class="today">${esc(tr.todayBadge)}</span>` : '') +
        `<span class="n">${n}</span>`;
      b.addEventListener('click', () => { st.tab = idx; st.shown = PAGE_SIZE; renderAll(); });
      $('tabs').appendChild(b);
    }
    const activeTab = $('tabs').querySelector('.tab.active');
    if (activeTab && activeTab.scrollIntoView) {
      activeTab.scrollIntoView({behavior: 'smooth', block: 'nearest', inline: 'center'});
    }
  }

  function renderMatrix() {
    const tr = t();
    const base = DATA.filter(r => passBase(r, true));
    const names = [...new Set(base.map(r => r.i))].sort();
    let max = 1;
    const rows = names.map(i => {
      const mine = base.filter(r => r.i === i);
      const counts = [];
      for (let idx = 0; idx < 7; idx++) counts.push(mine.filter(r => onDay(r, idx)).length);
      counts.push(mine.filter(r => r.sc === 'unspecified').length);
      max = Math.max(max, ...counts.slice(0, 7));
      return {i, counts};
    });
    let h = `<thead><tr><th class="left">${esc(tr.matrixInst)}</th>` +
      tr.short.map((d, idx) => `<th${idx === todayIdx ? ' style="color:var(--ink)"' : ''}>${esc(d)}</th>`).join('') +
      `<th>${esc(tr.matrixNoDay)}</th></tr></thead><tbody>`;
    rows.forEach(({i, counts}) => {
      h += `<tr><td class="left" title="${esc(i)}">${esc(i)}</td>`;
      counts.forEach((n, idx) => {
        const bg = idx === 7 ? (n ? '#f1f5f9' : 'transparent') : `rgba(79,70,229,${(n / max * 0.55).toFixed(2)})`;
        h += `<td><div class="cell${n ? '' : ' zero'}" style="background:${bg}" data-i="${esc(i)}" data-t="${idx === 7 ? ALL : idx}">${n}</div></td>`;
      });
      h += '</tr>';
    });
    $('matrix').innerHTML = h + '</tbody>';
    $('matrix').querySelectorAll('.cell').forEach(c => c.addEventListener('click', () => {
      $('inst').value = st.inst = c.dataset.i; st.tab = Number(c.dataset.t); st.shown = PAGE_SIZE; renderAll();
    }));
  }

  function flag(r) {
    const tr = t();
    const list = a => a.map(d => tr.short[d]).join(', ');
    const rec = r.rc && r.rc !== 'every' && r.rc !== 'dates'
      ? ' · ' + r.rc.split(';').map(x => tr.ord[x] || x).join('/') + ' ' + tr.monthOf
      : '';
    switch (r.sc) {
      case 'specific': return `<span class="flag">${esc(tr.flagOnly(list(r.d), rec))}</span>`;
      case 'mixed': return `<span class="flag">${esc(tr.flagExtra(list(r.sp), rec))}</span>`;
      case 'dates': return `<span class="flag dates">${esc(tr.flagDates(list(r.d)))}</span>`;
      case 'daily': {
        const missing = [0,1,2,3,4,5,6].filter(d => !r.d.includes(d));
        return `<span class="flag every">${esc(tr.flagEvery(missing.length ? list(missing) : ''))}</span>`;
      }
      default: return `<span class="flag none">${esc(tr.flagNone)}</span>`;
    }
  }

  function dayPills(r) {
    if (r.sc === 'unspecified') return '';
    return '<div class="days">' + t().short.map((d, idx) => {
      const c = dayClass(r, idx);
      return `<span class="dp ${c === 'only' ? 'on' : c === 'every' ? 'soft' : ''}${idx === todayIdx ? ' today' : ''}">${esc(d)}</span>`;
    }).join('') + '</div>';
  }

  function validity(r) {
    const tr = t();
    if (r._expired) return `<span class="warn">${esc(tr.expiredOn(fmtDate(r.vu)))}</span>`;
    if (r._upcoming) return `<span>${esc(tr.startsOn(fmtDate(r.vf)))}</span>`;
    if (r.vu && r._left <= 7) return `<span class="soon">${esc(tr.endsIn(r._left))}</span>`;
    if (r.vu) return `<span>${esc(tr.untilOn(fmtDate(r.vu)))}</span>`;
    return `<span>${esc(tr.noEndDate)}</span>`;
  }

  function cardHtml(r) {
    const tr = t();
    const big = (r.pc ? `<span class="big">${r.pc}%<small>${esc(tr.offSuffix)}</small></span>` : '') +
                (r.im ? `<span class="big cuotas">${r.im}<small>${esc(tr.cuotasSuffix)}</small></span>` : '');
    const tags = r.bt.map(tp => `<span class="tag">${esc(tp)}</span>`).join('');
    const evidence = r.ev && r.sc !== 'daily' ? `<div class="evidence">📅 ${esc(r.ev)}</div>` : '';
    const preview = r.o
      ? `<p class="offer">${highlight(esc(clip(r.o, 260)))}</p>`
      : `<p class="offer" style="color:#9ca3af">${esc(tr.noText)}</p>`;
    const full = (r.o || r.t)
      ? `<details class="full"><summary>${esc(tr.fullText)}</summary>${r.o ? `<p>${esc(r.o)}</p>` : ''}${r.t ? `<p><b>${esc(tr.termsLabel)}</b> ${esc(r.t)}</p>` : ''}</details>`
      : '';
    const link = r.u ? `<a href="${esc(r.u)}" target="_blank" rel="noopener noreferrer">${esc(tr.sourceLink)}</a>` : '';
    const issue = r.ss ? `<span class="issue" title="${esc(r.ss)}">${esc(tr.textIssue)}</span>` : '';
    return `<article class="card${r._inactive ? ' inactive' : ''}" style="--c:${color[r.i]}">
      <div class="head"><span class="inst">${esc(r.i)}</span>${flag(r)}</div>
      <h3>${esc(r.b)}</h3>
      <div class="cats">${r.s.map(s => `<span class="cat">${esc(s)}</span>`).join('')}</div>
      ${(big || tags) ? `<div class="bene">${big}${tags}</div>` : ''}
      ${dayPills(r)}${preview}${evidence}${full}
      <div class="foot">${validity(r)}${issue}${link}</div>
    </article>`;
  }

  function sorter() {
    const name = (a, b) => a.b.localeCompare(b.b);
    const num = k => (a, b) => (b[k] || 0) - (a[k] || 0) || name(a, b);
    switch (st.sort) {
      case 'discount': return num('pc');
      case 'cuotas': return num('im');
      case 'expiring': return (a, b) => (a.vu || '9999').localeCompare(b.vu || '9999') || name(a, b);
      case 'name': return name;
      default: return st.tab === ALL ? (a, b) => (b.pc || 0) - (a.pc || 0) || (b.im || 0) - (a.im || 0) || name(a, b)
        : (a, b) => RANK[dayClass(a, st.tab)] - RANK[dayClass(b, st.tab)] || (b.pc || 0) - (a.pc || 0) || (b.im || 0) - (a.im || 0) || name(a, b);
    }
  }

  function renderCards(base) {
    const tr = t();
    const list = base.filter(r => (st.inst ? r.i === st.inst : true) && inTab(r, st.tab)).sort(sorter());
    const visible = list.slice(0, st.shown);
    $('cards').innerHTML = visible.map(cardHtml).join('');
    $('empty').hidden = list.length > 0;
    const remaining = list.length - visible.length;
    $('moreWrap').hidden = remaining <= 0;
    $('more').textContent = tr.showMore(Math.min(PAGE_SIZE, remaining), remaining);
    $('count').textContent = tr.shownCount(visible.length, list.length);
  }

  function renderAll() {
    applyStaticLang();
    renderKpis();
    const base = DATA.filter(r => passBase(r, false));
    renderTabs(base);
    renderMatrix();
    renderCards(base);
  }

  // ---- events ----
  document.querySelectorAll('.lang-switch button').forEach(btn => {
    btn.addEventListener('click', () => {
      st.lang = btn.dataset.lang;
      renderAll();
    });
  });

  let timer;
  $('q').addEventListener('input', e => { clearTimeout(timer); timer = setTimeout(() => { st.q = e.target.value.trim().toLowerCase(); st.shown = PAGE_SIZE; renderAll(); }, 150); });
  $('inst').addEventListener('change', e => { st.inst = e.target.value; st.shown = PAGE_SIZE; renderAll(); });
  $('cat').addEventListener('change', e => { st.cat = e.target.value; st.shown = PAGE_SIZE; renderAll(); });
  $('sort').addEventListener('change', e => { st.sort = e.target.value; renderAll(); });
  $('expired').addEventListener('change', e => { st.expired = e.target.checked; st.shown = PAGE_SIZE; renderAll(); });
  $('more').addEventListener('click', () => { st.shown += PAGE_SIZE; renderAll(); });
  document.querySelectorAll('#mode button').forEach(b => b.addEventListener('click', () => {
    document.querySelectorAll('#mode button').forEach(x => x.classList.remove('active'));
    b.classList.add('active'); st.mode = Number(b.dataset.mode); st.shown = PAGE_SIZE; renderAll();
  }));
  document.querySelectorAll('#types .chip').forEach(b => b.addEventListener('click', () => {
    const tp = b.dataset.type;
    st.types.has(tp) ? st.types.delete(tp) : st.types.add(tp);
    b.classList.toggle('active', st.types.has(tp)); st.shown = PAGE_SIZE; renderAll();
  }));

  renderAll();
});
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()