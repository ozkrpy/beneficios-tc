"""
promo_common.py - shared normalization for every promotions scraper.

Every scraper hands this module the FULL (untruncated) offer text it found and
gets back a row with the same columns, oriented towards "which days of the
week does this offer apply". Fields are extracted from the full text BEFORE the
text is truncated for storage, so a day mentioned late in a long PDF is not lost.

Keep this file in the same folder as the scrapers.
"""
import csv
import re
import unicodedata
from datetime import datetime, timedelta

# --- Schema ------------------------------------------------------------------
DAY_CODES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

COLUMNS = [
    # who / where
    "Institution", "Major Section", "Business Name",
    "Source URL", "Source Type", "Source ID",
    # when (days of the week)
    "Day Scope", "Days", "Special Days", "Day Recurrence", "Day Source", "Day Evidence",
    "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun",
    # what
    "Benefit Types", "Discount Pct", "Installments Max",
    # validity
    "Valid From", "Valid Until",
    # text, split so the parser can show the offer and hide the legal text
    "Offer Text", "Terms Text",
    # bookkeeping
    "Scrape Status", "Scraped At",
]

OFFER_TEXT_MAX = 800
TERMS_TEXT_MAX = 1500
# How much raw text scrapers should hand over for analysis (PDF / OCR / HTML)
ANALYSIS_TEXT_MAX = 4000


# --- Text helpers ------------------------------------------------------------
def clean_text(text):
    """Collapses whitespace and strips markdown bold markers."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text).replace("**", " ")).strip()


def strip_accents(text):
    text = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def fold(text):
    """Lowercase + accent-free, used only for matching."""
    return strip_accents((text or "").lower())


def truncate(text, max_len):
    if not text or len(text) <= max_len:
        return text or ""
    cut = text[:max_len]
    return (cut.rsplit(" ", 1)[0] if " " in cut[max_len // 2:] else cut).rstrip() + "..."


TERMS_MARKER_RE = re.compile(
    r"\b(?:restricciones|limitaciones|exclusiones|no acumulable|no aplica|"
    r"condiciones\s*:|bases y condiciones|terminos|t\u00e9rminos)",
    re.IGNORECASE,
)


def split_offer_terms(full_text, offer_max=700):
    """
    For sources that give one block of text (PDF, OCR): returns
    (offer_text, terms_text), cutting at the first legal-looking marker
    or, failing that, at offer_max characters.
    """
    text = clean_text(full_text)
    if len(text) <= offer_max:
        return text, ""
    marker = TERMS_MARKER_RE.search(text, 120)
    if marker and marker.start() <= offer_max + 500:
        cut = marker.start()
    else:
        cut = text.rfind(" ", 0, offer_max)
        cut = cut if cut > offer_max // 2 else offer_max
    return text[:cut].strip(), text[cut:].strip()


# --- Day-of-week inference ---------------------------------------------------
# Spanish month names (used by day inference and by validity parsing)
MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}
MONTH_RE = "|".join(MONTHS)

# Day indexes: 0 = Monday ... 6 = Sunday. Matching runs on folded text.
DAY_IDX = {
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3,
    "viernes": 4, "sabado": 5, "sabados": 5, "domingo": 6, "domingos": 6,
}
DAY_RE = r"(lunes|martes|miercoles|jueves|viernes|sabados?|domingos?)"
RANGE_RE = re.compile(r"\b" + DAY_RE + r"\s+(?:a|al|hasta(?:\s+el)?)\s+(?:los\s+)?" + DAY_RE + r"\b")
ORDINAL_NAMES = {
    "primer": "first", "primero": "first", "1er": "first", "1ro": "first",
    "segundo": "second", "2do": "second",
    "tercer": "third", "tercero": "third", "3er": "third",
    "cuarto": "fourth", "4to": "fourth", "ultimo": "last",
}
ORDINAL_RE = re.compile(
    r"\b(primer|primero|1er|1ro|segundo|2do|tercer|tercero|3er|cuarto|4to|ultimo)\s+" + DAY_RE + r"\b"
)
DAILY_RE = re.compile(
    r"\btodos los d(?:ia|a|i)?s(?: de la semana)?\b|\bdiariamente\b|\bcualquier dia\b"
    r"|\btoda la semana\b|\blos (?:7|siete) dias\b"
)
WEEKEND_RE = re.compile(r"\bfines? de semana\b|\bfinde\b")
WEEKDAYS_RE = re.compile(r"\bdias? de semana\b|\bentre semana\b|\bdias habiles\b|\bdias laborales?\b")
ANY_DAY_HINT_RE = re.compile(
    DAY_RE + r"|fines? de semana|\bfinde\b|dias? de semana|entre semana|dias habiles"
    r"|dias laborales?|todos los d(?:ia|a|i)?s\b|diariamente|cualquier dia|toda la semana"
    r"|los (?:7|siete) dias"
)
# Clauses about opening hours / contact are not offer days
NOISE_RE = re.compile(
    r"\batencion\b|\bsucursal(?:es)?\b|\bcall ?center\b|\bconsultas?\b|\breclamos?\b|\btelefon"
)
EXCLUDE_RE = re.compile(
    r"\b(?:excepto|salvo|no aplica(?:ble)?(?: para| en| los| el)?|no valido|"
    r"no vigente|no incluye|menos)\b"
)


def _expand_range(start, end):
    days, d = set(), start
    while True:
        days.add(d)
        if d == end:
            return days
        d = (d + 1) % 7


def _segment_days(segment):
    """Returns (days, is_daily, ordinals) for a piece of folded text."""
    days, daily, ordinals = set(), False, set()

    for m in ORDINAL_RE.finditer(segment):
        days.add(DAY_IDX[m.group(2)])
        ordinals.add(ORDINAL_NAMES[m.group(1)])
    segment = ORDINAL_RE.sub(" ", segment)

    for m in RANGE_RE.finditer(segment):
        days |= _expand_range(DAY_IDX[m.group(1)], DAY_IDX[m.group(2)])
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
    return days, daily, ordinals


def _analyze(text):
    include, exclude, daily, ordinals, evidence = set(), set(), False, set(), []
    for clause in re.split(r"[.;|\n]+", text or ""):
        norm = fold(clause)
        if not ANY_DAY_HINT_RE.search(norm) or NOISE_RE.search(norm):
            continue
        match = EXCLUDE_RE.search(norm)
        before, after = (norm[:match.start()], norm[match.start():]) if match else (norm, "")
        inc, is_daily, ords = _segment_days(before)
        exc, _, _ = _segment_days(after)
        if not (inc or exc or is_daily):
            continue
        include |= inc
        exclude |= exc
        daily |= is_daily
        ordinals |= ords
        evidence.append(truncate(clause.strip(), 140))
    return {
        "include": include, "exclude": exclude, "daily": daily,
        "ordinals": ordinals, "evidence": evidence[:2],
    }


DATE_LIST_RE = re.compile(
    r"\b(?:el|los dias|los)\s+(\d{1,2}(?:(?:\s*,\s*|\s+y\s+|\s+e\s+)\d{1,2})*)\s+de\s+("
    + MONTH_RE + r")(?:\s+de(?:l)?\s+(\d{4}))?"
)
DATE_SPAN_RE = re.compile(
    r"\bdel\s+(\d{1,2})\s+al\s+(\d{1,2})\s+de\s+(" + MONTH_RE + r")(?:\s+de(?:l)?\s+(\d{4}))?"
)
# "hasta el 31 de diciembre" is a validity end, not a promo date
VALIDITY_WORD_BEFORE_RE = re.compile(r"(?:hasta|desde|vigencia|vigente|vence|al|del)\s*:?\s*$")


def _explicit_dates(text, ref):
    """
    Promos that only run on specific calendar dates ("El 09 y 10 de noviembre",
    "Del 26 al 28 de noviembre de 2026"). Returns (list_of_datetimes, evidence).
    Ranges of 7+ days are ignored: that is a validity period, not a day limit.
    """
    folded = fold(text)[:400]

    def make(day, month, year):
        try:
            return datetime(int(year) if year else ref.year, MONTHS[month], int(day))
        except ValueError:
            return None

    dates, evidence = [], ""
    for m in DATE_LIST_RE.finditer(folded):
        if VALIDITY_WORD_BEFORE_RE.search(folded[max(0, m.start() - 20):m.start()]):
            continue
        if re.match(r"\s*(?:al|hasta)\s+\d", folded[m.end():m.end() + 12]):
            continue  # first half of a "13 de agosto al 31 de diciembre" validity range
        for day in re.findall(r"\d{1,2}", m.group(1)):
            dt = make(day, m.group(2), m.group(3))
            if dt:
                dates.append(dt)
        evidence = evidence or m.group(0)
    for m in DATE_SPAN_RE.finditer(folded):
        start, end = make(m.group(1), m.group(3), m.group(4)), make(m.group(2), m.group(3), m.group(4))
        if start and end and 0 <= (end - start).days <= 5:
            dates += [start + timedelta(days=i) for i in range((end - start).days + 1)]
            evidence = evidence or m.group(0)
    return sorted(set(dates)), evidence


def infer_days(offer_text, terms_text="", ref_date=None):
    """
    Scope values:
      specific    -> only on the listed days
      daily       -> every day (Days lists the allowed days if some are excluded)
      mixed       -> some benefit every day, another only on Special Days
      dates       -> only on explicit calendar dates (Days = their weekdays)
      unspecified -> no day information found
    Day Source says where it was found: offer / terms / none.
    """
    result, source = _analyze(offer_text), "offer"
    if not (result["include"] or result["exclude"] or result["daily"]):
        result, source = _analyze(terms_text), "terms"

    include, exclude, daily = result["include"], result["exclude"], result["daily"]
    all_days = set(range(7))
    scope, days, special = "unspecified", set(), set()

    if include and include != all_days and not daily:
        days = include - exclude
        scope, special = ("specific", days) if days else ("unspecified", set())
    elif include and include != all_days and daily:
        days, special, scope = all_days - exclude, include - exclude, "mixed"
    elif daily or include == all_days or exclude:
        days, scope = all_days - exclude, "daily"

    dates = []
    if scope == "unspecified":
        found, date_evidence = _explicit_dates(offer_text, ref_date or datetime.now())
        if found:
            dates = [d.strftime("%Y-%m-%d") for d in found]
            days = {d.weekday() for d in found}
            special, scope, source = set(days), "dates", "offer"
            result["ordinals"] = set()
            result["evidence"] = [date_evidence]
        else:
            source = "none"
    if scope == "unspecified":
        recurrence = ""
    elif scope == "dates":
        recurrence = "dates"
    else:
        recurrence = ";".join(sorted(result["ordinals"])) if result["ordinals"] else "every"
    return {
        "scope": scope,
        "days": sorted(days),
        "special": sorted(special),
        "recurrence": recurrence,
        "source": source,
        "evidence": " | ".join(result["evidence"]) if scope != "unspecified" else "",
        "dates": dates,
    }


# --- Validity dates ----------------------------------------------------------
DATE_RE = re.compile(
    r"(?P<iso>(?P<iy>\d{4})-(?P<im>\d{2})-(?P<id>\d{2}))"
    r"|(?P<sl>(?P<d1>\d{1,2})/(?P<m1>\d{1,2})/(?P<y1>\d{4}|\d{2}))"
    r"|(?P<lg>(?P<d2>\d{1,2})\s+de\s+(?P<mon>" + MONTH_RE + r")\s+de(?:l)?\s+(?P<y2>\d{4}))"
)
RANGE_SAME_MONTH_RE = re.compile(
    r"\bdel\s+(\d{1,2})\s+al\s+(\d{1,2})\s+de\s+(" + MONTH_RE + r")\s+de(?:l)?\s+(\d{4})"
)
RANGE_NO_YEAR_RE = re.compile(
    r"\bdel\s+(\d{1,2})\s+de\s+(" + MONTH_RE + r")\s+al\s+(\d{1,2})\s+de\s+("
    + MONTH_RE + r")\s+de(?:l)?\s+(\d{4})"
)
END_CTX_RE = re.compile(r"(?:hasta|al|vence(?: el)?)\s+(?:el\s+)?(?:dia\s+)?$")
START_CTX_RE = re.compile(r"(?:desde|del|a partir d[eel]l?)\s+(?:el\s+)?$")
START_AFTER_RE = re.compile(r"\s*(?:hasta|al)\s+(?:el\s+)?\d{1,4}(?:\s+de\s+|/|-)")


def _iso(year, month, day):
    try:
        year, month, day = int(year), int(month), int(day)
        if year < 100:
            year += 2000
        if not 2020 <= year <= 2040:
            return ""
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _match_iso(m):
    if m.group("iso"):
        return _iso(m.group("iy"), m.group("im"), m.group("id"))
    if m.group("sl"):
        return _iso(m.group("y1"), m.group("m1"), m.group("d1"))
    return _iso(m.group("y2"), MONTHS[m.group("mon")], m.group("d2"))


def _validity_in(text):
    folded = fold(text)

    m = RANGE_SAME_MONTH_RE.search(folded)
    if m:
        d1, d2, mon, year = m.groups()
        return _iso(year, MONTHS[mon], d1), _iso(year, MONTHS[mon], d2)
    m = RANGE_NO_YEAR_RE.search(folded)
    if m:
        d1, mon1, d2, mon2, year = m.groups()
        start_year = int(year) if MONTHS[mon1] <= MONTHS[mon2] else int(year) - 1
        return _iso(start_year, MONTHS[mon1], d1), _iso(year, MONTHS[mon2], d2)

    starts, ends = [], []
    for m in DATE_RE.finditer(folded):
        iso = _match_iso(m)
        if not iso:
            continue
        before = folded[max(0, m.start() - 30):m.start()]
        after = folded[m.end():m.end() + 25]
        if START_CTX_RE.search(before) or START_AFTER_RE.match(after):
            starts.append(iso)
        elif END_CTX_RE.search(before):
            ends.append(iso)
    return (min(starts) if starts else ""), (max(ends) if ends else "")


def parse_validity(offer_text, terms_text=""):
    """Returns (valid_from, valid_until) as YYYY-MM-DD ('' when not found)."""
    valid_from, valid_until = _validity_in(offer_text)
    if not (valid_from or valid_until):
        valid_from, valid_until = _validity_in(terms_text)
    return valid_from, valid_until


# --- Benefits ----------------------------------------------------------------
def extract_benefits(text):
    """Returns (benefit_types, discount_pct, installments_max)."""
    folded = fold(text)
    types = []
    if re.search(r"reintegro|cashback", folded):
        types.append("reintegro")
    if re.search(r"descuento|\bdto\b|ahorro", folded):
        types.append("descuento")
    if re.search(r"\bcuotas?\b", folded):
        types.append("cuotas")
    if re.search(r"\bpuntos\b|\bmillas\b", folded):
        types.append("puntos")
    if re.search(r"\b2\s?x\s?1\b|dos por uno", folded):
        types.append("2x1")

    pcts = []
    for m in re.finditer(r"(\d{1,3}(?:[.,]\d+)?)\s?%", folded):
        value = float(m.group(1).replace(",", "."))
        if 0 < value <= 100:
            pcts.append(value)
    pct = ""
    if pcts:
        best = max(pcts)
        pct = int(best) if best == int(best) else best

    cuotas = []
    for pattern in (
        r"(\d{1,2})\s+cuotas",
        r"cuotas(?:\s+sin\s+intereses)?\s+(?:de\s+)?(?:hasta\s+)?(\d{1,2})\b(?!\s*%)",
        r"\bhasta\s+(\d{1,2})\s+(?=vigencia)",
    ):
        cuotas += [int(n) for n in re.findall(pattern, folded)]
    cuotas = [n for n in cuotas if 2 <= n <= 60]
    return ";".join(types), pct, (max(cuotas) if cuotas else "")


# --- Row building / output -----------------------------------------------------
def build_row(
    institution, section, business, source_url, source_type,
    offer_text="", terms_text="", source_id="", status="ok", scraped_at=None,
):
    """
    Builds one normalized row. offer_text / terms_text must be the FULL text:
    the fields are extracted from them first and only then is the stored text
    truncated.
    """
    offer, terms = clean_text(offer_text), clean_text(terms_text)

    day = infer_days(offer, terms)
    valid_from, valid_until = parse_validity(offer, terms)
    if day["scope"] == "dates" and set(day["dates"]) <= {valid_from, valid_until}:
        # e.g. "El 31 de diciembre de 2026" just restates the validity end
        day = {"scope": "unspecified", "days": [], "special": [], "recurrence": "",
               "source": "none", "evidence": "", "dates": []}
    if day["dates"]:
        valid_from = valid_from or day["dates"][0]
        valid_until = valid_until or day["dates"][-1]
    types, pct, cuotas = extract_benefits(offer)
    if not (types or pct or cuotas):
        types, pct, cuotas = extract_benefits(terms)

    row = {
        "Institution": institution,
        "Major Section": section,
        "Business Name": clean_text(business),
        "Source URL": source_url,
        "Source Type": source_type,
        "Source ID": source_id,
        "Day Scope": day["scope"],
        "Days": ";".join(DAY_CODES[i] for i in day["days"]),
        "Special Days": ";".join(DAY_CODES[i] for i in day["special"]),
        "Day Recurrence": day["recurrence"],
        "Day Source": day["source"],
        "Day Evidence": day["evidence"],
        "Benefit Types": types,
        "Discount Pct": pct,
        "Installments Max": cuotas,
        "Valid From": valid_from,
        "Valid Until": valid_until,
        "Offer Text": truncate(offer, OFFER_TEXT_MAX),
        "Terms Text": truncate(terms, TERMS_TEXT_MAX),
        "Scrape Status": status,
        "Scraped At": scraped_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    for index, code in enumerate(DAY_CODES):
        # blank = unknown (no day information), 1 = applies, 0 = does not apply
        row[code] = "" if day["scope"] == "unspecified" else int(index in day["days"])
    return row


def write_rows(path, rows):
    with open(path, mode="w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def print_summary(rows):
    """Quick data-quality report printed at the end of every scraper."""
    if not rows:
        return
    total = len(rows)
    scopes = {}
    for r in rows:
        scopes[r["Day Scope"]] = scopes.get(r["Day Scope"], 0) + 1
    with_validity = sum(1 for r in rows if r["Valid Until"])
    errors = sum(1 for r in rows if r["Scrape Status"] != "ok")
    print("\n[i] Data quality:")
    print("    Day scope: " + ", ".join(f"{k} {v}" for k, v in sorted(scopes.items())))
    print(f"    Valid Until found: {with_validity}/{total} | rows with scrape issues: {errors}")
