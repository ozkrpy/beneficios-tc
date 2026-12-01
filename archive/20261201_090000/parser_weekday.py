"""
Builds a per-day-of-the-week promotions dashboard from the master CSV that
parser_all_csv-v4.py produces (master_promotions_cleaned.csv).

None of the scrapers captures "which day" as a field, so the day is INFERRED
from the offer text ("Aplica los viernes", "de lunes a jueves", "Primer
Martes", "fines de semana", "todos los días, excepto domingos"...). The text
that triggered each match is stored and shown on the card so it can be checked.

Usage:
    python weekday_dashboard.py                      # uses master_promotions_cleaned.csv
    python weekday_dashboard.py other_file.csv
"""
import csv
import html
import json
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime

# --- Configuration -----------------------------------------------------------
INPUT_CSV = "master_promotions_cleaned.csv"
OUTPUT_HTML = "dashboard-weekday-promotions.html"
PREVIEW_CHARS = 140
PAGE_SIZE = 60

# --- Text helpers ------------------------------------------------------------
def strip_accents(text):
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def truncate_text(text, max_length):
    if not text or len(text) <= max_length:
        return text or ""
    return text[:max_length].rsplit(" ", 1)[0] + "..."


def safe_url(url):
    return url if re.match(r"https?://", url or "", re.I) else ""


HIGHLIGHT_RULES = [
    ("pct", r"\d{1,3}(?:[.,]\d+)?\s?%",
     "bg-emerald-100 text-emerald-800 font-bold px-1.5 py-0.5 rounded"),
    ("cuotas", r"\d{1,2}\s+cuotas(?:\s+sin\s+intereses)?",
     "bg-teal-100 text-teal-800 font-bold px-1.5 py-0.5 rounded"),
    ("mech", r"reintegro|descuento|ahorro",
     "bg-purple-100 text-purple-800 font-bold px-1.5 py-0.5 rounded"),
]
HIGHLIGHT_RE = re.compile(
    "|".join(f"(?P<{n}>{p})" for n, p, _ in HIGHLIGHT_RULES), re.IGNORECASE
)
HIGHLIGHT_CLASSES = {n: c for n, _, c in HIGHLIGHT_RULES}


def highlight_text(escaped_text):
    return HIGHLIGHT_RE.sub(
        lambda m: f'<span class="{HIGHLIGHT_CLASSES[m.lastgroup]}">{m.group(0)}</span>',
        escaped_text,
    )


# --- Day-of-week inference ---------------------------------------------------
# Day indexes: 0 = Monday ... 6 = Sunday. All matching runs on lowercase,
# accent-free text.
DAY_IDX = {
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3,
    "viernes": 4, "sabado": 5, "sabados": 5, "domingo": 6, "domingos": 6,
}
DAY_RE = r"(lunes|martes|miercoles|jueves|viernes|sabados?|domingos?)"
RANGE_RE = re.compile(rf"\b{DAY_RE}\s+(?:a|al|hasta(?:\s+el)?)\s+(?:los\s+)?{DAY_RE}\b")
ANY_DAY_HINT_RE = re.compile(
    DAY_RE + r"|fines? de semana|\bfinde\b|dias? de semana|entre semana|dias habiles"
    r"|dias laborales?|todos los dias|diariamente|cualquier dia"
)
DAILY_RE = re.compile(r"\btodos los dias(?: de la semana)?\b|\bdiariamente\b|\bcualquier dia\b")
WEEKEND_RE = re.compile(r"\bfines? de semana\b|\bfinde\b")
WEEKDAYS_RE = re.compile(r"\bdias? de semana\b|\bentre semana\b|\bdias habiles\b|\bdias laborales?\b")
# Clauses about opening hours / contact are not offer days
NOISE_RE = re.compile(
    r"\batencion\b|\bsucursal(?:es)?\b|\bcall ?center\b|\bconsultas?\b|\breclamos?\b|\btelefon"
)
EXCLUDE_RE = re.compile(
    r"\b(?:excepto|salvo|no aplica(?:ble)?(?: para| en| los| el)?|no valido|no vigente|no incluye|menos)\b"
)


def expand_range(start, end):
    days, d = set(), start
    while True:
        days.add(d)
        if d == end:
            return days
        d = (d + 1) % 7


def segment_days(segment):
    """Returns (set_of_days, is_daily) for a piece of normalized text."""
    days, daily = set(), False

    for m in RANGE_RE.finditer(segment):
        days |= expand_range(DAY_IDX[m.group(1)], DAY_IDX[m.group(2)])
    segment = RANGE_RE.sub(" ", segment)

    if DAILY_RE.search(segment):
        daily = True
        segment = DAILY_RE.sub(" ", segment)
    if WEEKEND_RE.search(segment):
        days |= {5, 6}
        segment = WEEKEND_RE.sub(" ", segment)
    if WEEKDAYS_RE.search(segment):
        days |= {0, 1, 2, 3, 4}
        segment = WEEKDAYS_RE.sub(" ", segment)

    for m in re.finditer(DAY_RE, segment):
        days.add(DAY_IDX[m.group(1)])
    return days, daily


def infer_days(text):
    """
    Returns (days, kind, evidence):
      kind 's' = limited to specific days   (days = those days)
      kind 'd' = explicitly every day / all days except some (days = allowed days)
      kind 'n' = no day information found   (days = [])
    """
    include, exclude, daily, evidence = set(), set(), False, []

    for clause in re.split(r"[.;|\n]+", text or ""):
        norm = strip_accents(clause.lower())
        if not ANY_DAY_HINT_RE.search(norm) or NOISE_RE.search(norm):
            continue

        match = EXCLUDE_RE.search(norm)
        before, after = (norm[:match.start()], norm[match.start():]) if match else (norm, "")
        inc, is_daily = segment_days(before)
        exc, _ = segment_days(after)
        if not (inc or exc or is_daily):
            continue

        include |= inc
        exclude |= exc
        daily |= is_daily
        evidence.append(truncate_text(clause.strip(), 160))

    all_days = set(range(7))
    if include and include != all_days:
        days = include - exclude
        if days:
            return sorted(days), "s", evidence[:2]
    if daily or include == all_days:
        return sorted(all_days - exclude), "d", evidence[:2]
    if exclude:
        return sorted(all_days - exclude), "d", evidence[:2]
    return [], "n", []


# --- Validity (so expired offers can be hidden) -------------------------------
MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}


def parse_valid_until(text):
    """Latest end date found in the text as YYYY-MM-DD, or '' if none."""
    norm = strip_accents((text or "").lower())
    dates = set()
    for m in re.finditer(r"hasta\s+(?:el\s+)?(\d{4})-(\d{2})-(\d{2})", norm):
        dates.add(f"{m.group(1)}-{m.group(2)}-{m.group(3)}")
    for m in re.finditer(
        r"(?:hasta|al)\s+(?:el\s+)?(\d{1,2})\s+de\s+([a-z]+)\s+de(?:l)?\s+(\d{4})", norm
    ):
        month = MONTHS.get(m.group(2))
        if month:
            dates.add(f"{m.group(3)}-{month:02d}-{int(m.group(1)):02d}")
    return max(dates) if dates else ""


# --- Loading -----------------------------------------------------------------
def load_records(path):
    records = []
    with open(path, mode="r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            snippet = (row.get("Text Snippet (First 1000 Chars)") or "").strip()
            days, kind, evidence = infer_days(snippet)
            sections = [
                s.strip() for s in (row.get("Major Section") or "").split(";") if s.strip()
            ]
            records.append({
                "i": (row.get("Institution") or "Unknown").strip(),
                "b": (row.get("Business Name") or "Unnamed").strip(),
                "s": sections,
                "u": safe_url((row.get("PDF URL") or "").strip()),
                "t": snippet,
                "h": highlight_text(html.escape(truncate_text(snippet, PREVIEW_CHARS))),
                "d": days,
                "k": kind,
                "e": evidence,
                "vu": parse_valid_until(snippet),
                "dt": (row.get("Scraped Date") or "").split(" ")[0],
            })
    return records


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else INPUT_CSV
    try:
        records = load_records(path)
    except FileNotFoundError:
        print(f"[-] {path} not found. Run parser_all_csv-v4.py first.")
        return
    if not records:
        print("[-] The CSV has no rows.")
        return

    kinds = Counter(r["k"] for r in records)
    per_day = Counter(d for r in records if r["k"] == "s" for d in r["d"])
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    print(f"[*] {len(records)} promotions read from {path}")
    print(f"    Limited to specific days: {kinds['s']} | every day: {kinds['d']} | "
          f"no day found: {kinds['n']}")
    print("    Per day (specific only): " + ", ".join(f"{names[i]} {per_day[i]}" for i in range(7)))

    institutions = sorted({r["i"] for r in records})
    options = "".join(
        f'<option value="{html.escape(i, quote=True)}">{html.escape(i)}</option>'
        for i in institutions
    )
    data_json = json.dumps(records, ensure_ascii=False).replace("</", "<\\/")

    page = HTML_TEMPLATE
    for placeholder, value in {
        "__DATA_JSON__": data_json,
        "__INSTITUTION_OPTIONS__": options,
        "__TOTAL__": str(len(records)),
        "__GENERATED__": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "__PAGE_SIZE__": str(PAGE_SIZE),
    }.items():
        page = page.replace(placeholder, value)

    with open(OUTPUT_HTML, mode="w", encoding="utf-8") as f:
        f.write(page)
    print(f"[✓] Dashboard written: {OUTPUT_HTML}")


# --- Dashboard template ------------------------------------------------------
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Promotions by Day of the Week</title>
    <script src="https://cdn.tailwindcss.com/3.4.17"></script>
    <style>
        .day-tab.active { background-color: #1e293b; color: #fff; border-color: #1e293b; }
        .day-tab.active .tab-count { background: rgba(255,255,255,.2); color: #fff; }
        .matrix-cell { cursor: pointer; transition: outline .1s; }
        .matrix-cell:hover { outline: 2px solid #1e293b; }
    </style>
</head>
<body class="bg-gray-50 min-h-screen py-10 px-4 sm:px-6 lg:px-8">
<div class="max-w-7xl mx-auto">

    <header class="mb-6 flex flex-col md:flex-row md:items-end justify-between gap-3">
        <div>
            <h1 class="text-4xl font-black text-gray-900 tracking-tight">Promotions by Day</h1>
            <p class="mt-2 text-gray-500">What is on offer each day of the week, across all scraped institutions.</p>
            <p class="mt-1 text-xs text-gray-400 font-mono">Generated __GENERATED__ &middot; __TOTAL__ promotions</p>
        </div>
        <p class="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 max-w-md">
            Days are <b>inferred from the offer text</b> (only the first 1000 characters were scraped).
            The matched text is shown on each card so you can verify it.
        </p>
    </header>

    <div class="bg-white rounded-2xl border border-gray-200 shadow-sm p-5 mb-6 overflow-x-auto">
        <h2 class="text-sm font-bold text-gray-700 mb-3 uppercase tracking-wider">Overview: institution &times; day <span class="normal-case font-normal text-gray-400">(click a cell to open it)</span></h2>
        <table class="min-w-full text-sm" id="matrix"></table>
    </div>

    <div class="bg-white p-5 rounded-t-2xl border border-gray-200 shadow-sm space-y-4">
        <div class="flex flex-wrap gap-2" id="dayTabs"></div>
        <div class="flex flex-col lg:flex-row gap-3 lg:items-center">
            <input type="text" id="searchBar" placeholder="Search business, category or text..."
                   class="flex-1 px-4 py-2.5 border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500 text-sm">
            <select id="institutionFilter" class="px-4 py-2.5 border border-gray-300 rounded-xl text-sm bg-white">
                <option value="">🏦 All institutions</option>
                __INSTITUTION_OPTIONS__
            </select>
        </div>
        <div class="flex flex-wrap gap-x-6 gap-y-2 text-sm text-gray-700">
            <label class="inline-flex items-center gap-2 cursor-pointer"><input type="checkbox" id="includeFree" class="rounded">
                Also show offers with no day restriction on each day</label>
            <label class="inline-flex items-center gap-2 cursor-pointer"><input type="checkbox" id="showExpired" class="rounded">
                Show expired offers</label>
            <span id="resultCount" class="ml-auto text-xs text-gray-400 font-mono"></span>
        </div>
    </div>

    <div id="cards" class="grid gap-4 md:grid-cols-2 xl:grid-cols-3 mt-6"></div>

    <div id="moreWrapper" class="hidden text-center mt-6">
        <button id="moreBtn" class="px-5 py-2 rounded-full bg-slate-800 text-white text-sm font-semibold hover:bg-slate-700"></button>
    </div>

    <div id="emptyState" class="hidden py-20 text-center bg-white rounded-2xl border border-gray-200 shadow-sm mt-6">
        <h3 class="text-sm font-medium text-gray-900">No promotions match your criteria</h3>
        <p class="mt-1 text-sm text-gray-500">Try another day, or turn on "Also show offers with no day restriction".</p>
    </div>
</div>

<script id="promo-data" type="application/json">__DATA_JSON__</script>
<script>
document.addEventListener('DOMContentLoaded', () => {
    const PAGE_SIZE = __PAGE_SIZE__;
    const DATA = JSON.parse(document.getElementById('promo-data').textContent);
    const DAYS = ['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
    const SHORT = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
    const FREE_TAB = 7;  // "No specific day" tab

    const now = new Date();
    const TODAY_IDX = (now.getDay() + 6) % 7;  // JS: Sunday=0 -> our Monday=0
    const TODAY_ISO = now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0')
                    + '-' + String(now.getDate()).padStart(2, '0');

    DATA.forEach(r => {
        r._q = (r.b + ' ' + r.s.join(' ') + ' ' + r.t).toLowerCase();
        r._expired = !!r.vu && r.vu < TODAY_ISO;
    });

    const els = {
        tabs: document.getElementById('dayTabs'),
        search: document.getElementById('searchBar'),
        inst: document.getElementById('institutionFilter'),
        free: document.getElementById('includeFree'),
        expired: document.getElementById('showExpired'),
        cards: document.getElementById('cards'),
        more: document.getElementById('moreWrapper'),
        moreBtn: document.getElementById('moreBtn'),
        empty: document.getElementById('emptyState'),
        count: document.getElementById('resultCount'),
        matrix: document.getElementById('matrix'),
    };

    let tab = TODAY_IDX, shown = PAGE_SIZE;

    const esc = s => String(s).replace(/[&<>"']/g, c => (
        {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

    // Is the offer available on this tab?
    function inTab(r, t) {
        if (t === FREE_TAB) return r.k !== 's';
        if (r.k === 's') return r.d.includes(t);
        if (!els.free.checked) return false;
        return r.k === 'n' || r.d.includes(t);
    }

    function baseMatch(r, ignoreInst) {
        if (!els.expired.checked && r._expired) return false;
        const q = els.search.value.trim().toLowerCase();
        if (q && !r._q.includes(q)) return false;
        const inst = els.inst.value;
        if (!ignoreInst && inst && r.i !== inst) return false;
        return true;
    }

    function renderTabs() {
        const base = DATA.filter(r => baseMatch(r, false));
        els.tabs.innerHTML = '';
        for (let t = 0; t <= FREE_TAB; t++) {
            const n = base.filter(r => inTab(r, t)).length;
            const btn = document.createElement('button');
            const label = t === FREE_TAB ? 'No specific day' : DAYS[t];
            btn.className = 'day-tab px-4 py-2 rounded-full border border-gray-300 text-sm font-semibold text-gray-700 bg-white hover:bg-gray-50 transition-colors'
                          + (t === tab ? ' active' : '');
            btn.innerHTML = esc(label) + (t === TODAY_IDX ? ' <span class="text-[10px] font-bold uppercase opacity-70">today</span>' : '')
                          + ` <span class="tab-count ml-1 px-1.5 py-0.5 rounded-full bg-gray-100 text-xs">${n}</span>`;
            btn.addEventListener('click', () => { tab = t; shown = PAGE_SIZE; renderAll(); });
            els.tabs.appendChild(btn);
        }
    }

    function renderMatrix() {
        const base = DATA.filter(r => baseMatch(r, true));
        const insts = [...new Set(base.map(r => r.i))].sort();
        let max = 1;
        const rows = insts.map(i => {
            const mine = base.filter(r => r.i === i);
            const counts = [];
            for (let t = 0; t <= FREE_TAB; t++) counts.push(mine.filter(r => inTab(r, t)).length);
            max = Math.max(max, ...counts.slice(0, 7));
            return {i, counts};
        });
        let html = '<thead><tr><th class="text-left pr-4 pb-2 text-xs uppercase text-gray-500">Institution</th>'
                 + SHORT.map((d, t) => `<th class="px-3 pb-2 text-xs uppercase ${t === TODAY_IDX ? 'text-slate-900' : 'text-gray-500'}">${d}</th>`).join('')
                 + '<th class="px-3 pb-2 text-xs uppercase text-gray-500">No day</th></tr></thead><tbody>';
        rows.forEach(({i, counts}) => {
            html += `<tr><td class="pr-4 py-1 font-semibold text-gray-800 whitespace-nowrap">${esc(i)}</td>`;
            counts.forEach((n, t) => {
                const alpha = t === FREE_TAB ? 0 : (n / max) * 0.65;
                html += `<td class="p-1"><div class="matrix-cell rounded-md text-center py-1.5 min-w-[3rem] ${n ? 'font-bold text-gray-900' : 'text-gray-300'}"
                          style="background: rgba(16,185,129,${alpha.toFixed(2)}); ${t === FREE_TAB && n ? 'background:#f1f5f9' : ''}"
                          data-inst="${esc(i)}" data-tab="${t}">${n}</div></td>`;
            });
            html += '</tr>';
        });
        els.matrix.innerHTML = html + '</tbody>';
        els.matrix.querySelectorAll('.matrix-cell').forEach(cell => {
            cell.addEventListener('click', () => {
                els.inst.value = cell.dataset.inst;
                tab = Number(cell.dataset.tab);
                shown = PAGE_SIZE;
                renderAll();
                window.scrollTo({top: els.tabs.offsetTop - 20, behavior: 'smooth'});
            });
        });
    }

    function cardHtml(r) {
        const dayPills = SHORT.map((d, t) => {
            const on = r.k !== 'n' && r.d.includes(t);
            const cls = on ? (r.k === 's' ? 'bg-slate-800 text-white' : 'bg-emerald-100 text-emerald-800')
                           : 'bg-gray-100 text-gray-300';
            return `<span class="px-1.5 py-0.5 rounded text-[10px] font-bold ${cls}">${d}</span>`;
        }).join(' ');
        const kindNote = r.k === 's' ? '' : (r.k === 'd' ? 'Every day' : 'No day stated');
        const sections = r.s.map(s => `<span class="px-2 py-0.5 text-[10px] font-medium rounded text-slate-600 border border-slate-200 bg-slate-50 inline-block mr-1 mb-1">${esc(s)}</span>`).join('');
        const evidence = r.e.length
            ? `<p class="mt-2 text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded px-2 py-1">📅 ${r.e.map(esc).join(' · ')}</p>` : '';
        const validity = r.vu ? `<span class="${r._expired ? 'text-rose-600 font-bold' : 'text-gray-400'}">${r._expired ? 'Expired' : 'Valid until'} ${esc(r.vu)}</span>` : '';
        const link = r.u ? `<a href="${esc(r.u)}" target="_blank" rel="noopener noreferrer" class="text-xs font-bold text-blue-600 hover:text-blue-800">View terms →</a>` : '';
        const full = r.t ? `<details class="mt-2"><summary class="text-xs text-gray-400 cursor-pointer">Full text</summary><p class="mt-1 text-xs text-gray-600 leading-relaxed">${esc(r.t)}</p></details>` : '';
        return `<article class="bg-white rounded-2xl border border-gray-200 shadow-sm p-4 flex flex-col">
            <div class="flex items-start justify-between gap-2 mb-2">
                <span class="px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider rounded bg-slate-800 text-white">${esc(r.i)}</span>
                <span class="text-[10px] text-gray-400 font-mono">${esc(kindNote)}</span>
            </div>
            <h3 class="text-sm font-bold text-gray-900">${esc(r.b)}</h3>
            <div class="mt-1">${sections}</div>
            <div class="flex flex-wrap gap-1 my-2">${dayPills}</div>
            <p class="text-sm text-gray-700 leading-relaxed">${r.h || '<span class="text-gray-400 italic">No text content extracted</span>'}</p>
            ${evidence}${full}
            <div class="mt-auto pt-3 flex items-center justify-between text-[11px]">${validity}${link}</div>
        </article>`;
    }

    function renderCards() {
        const list = DATA.filter(r => baseMatch(r, false) && inTab(r, tab))
            // day-specific offers first, then by institution / name
            .sort((a, b) => (a.k === 's' ? 0 : 1) - (b.k === 's' ? 0 : 1)
                         || a.i.localeCompare(b.i) || a.b.localeCompare(b.b));
        const visible = list.slice(0, shown);
        els.cards.innerHTML = visible.map(cardHtml).join('');
        els.empty.classList.toggle('hidden', list.length > 0);
        const remaining = list.length - visible.length;
        els.more.classList.toggle('hidden', remaining <= 0);
        els.moreBtn.textContent = `Show ${Math.min(PAGE_SIZE, remaining)} more (${remaining} remaining)`;
        els.count.textContent = `${visible.length} of ${list.length} shown`;
    }

    function renderAll() { renderTabs(); renderMatrix(); renderCards(); }

    let timer;
    els.search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { shown = PAGE_SIZE; renderAll(); }, 150); });
    [els.inst, els.free, els.expired].forEach(el => el.addEventListener('change', () => { shown = PAGE_SIZE; renderAll(); }));
    els.moreBtn.addEventListener('click', () => { shown += PAGE_SIZE; renderCards(); });

    renderAll();
});
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()