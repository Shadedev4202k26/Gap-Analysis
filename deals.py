#!/usr/bin/env python3
"""Read the weekly deals sheet and match its deals to imported products.

The sheet is a spreadsheet export: one deal per row, repeated across a column per
store, padded with empty columns. Lines come in a handful of shapes:

    3/$55 Jungle Juice OR Zooted 2G Disposables      multi-unit
    10/$7.50 OR 70/$49 Dragonfly                     two price tiers
    $16 Packs 2g Live Resin Disposables              fixed unit price
    40% OFF Zaaz                                     percent off
    Presidential BOGO                                buy one get one
    Mitten Extracts 15/$100                          multi-unit, price last

Section headers, shelf pricing, daily deals and customer discounts are ignored —
they are not per-product and do not belong on a tag.
"""
import csv
import datetime
import io
import re
import unicodedata

# Lines that are never a product deal, however they are worded.
SKIP = re.compile(
    r"shelf|\bOZ\b|1/8|buy\s+\d+\s*g?\s+get|daily deal|monday|tuesday|wednesday"
    r"|thursday|friday|saturday|sunday|referral|birthday|vet/|senior|new customer"
    r"|free edib|happy hour|stackable|brands of the week|excludes deli", re.I)
ENDED = re.compile(r"\bended\b", re.I)

# Words that trail the brand and are not part of its name.
NOISE = re.compile(
    r"\b(disposables?|dispos|gummies|gummy|prerolls?|pre-?rolls?|carts?|cartridges?"
    r"|bags?|buckets?|live\s+resin|hash\s+rosin|rosin|resin|infused|indoor|outdoor"
    r"|flower|shake|extracts?|classics?\s+only|burst|xl|switch|lqd|only)\b", re.I)
SIZE = re.compile(r"(?<![a-z0-9.])(\d*\.?\d+)\s*(g|mg|oz|pk)\b", re.I)
PAREN = re.compile(r"\([^)]*\)")
DATES = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b")
# "Oct 1-31", "Oct 5-11", "Sept 28 - Oct 4": the 10/5 sheet dates its Brands of
# the Week lines, and left in, "Jungle Juice Oct 1-31" was read as the brand.
_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
MONTH_DATES = re.compile(rf"\b{_MON}\s*\d{{1,2}}(?:\s*[-–]\s*(?:{_MON}\s*)?\d{{1,2}})?\b", re.I)
# "(Excludes Ratio)", "(Excludes Nightime)": products the line does not cover.
EXCLUDES = re.compile(r"\(\s*excludes?\s+([^)]*)\)", re.I)
# A ratio edible carries a second cannabinoid: "200mg: 100mg CBN",
# "200MG THC:50MG CBN", "Recover + CBD".
RATIO = re.compile(r"\bratio\b|\b(?:cbn|cbd|cbg|thcv)\b|\d\s*mg\s*:|:\s*\d+\s*mg", re.I)

MULTI = re.compile(r"(\d+)\s*/\s*\$\s*(\d+(?:\.\d{1,2})?)")
FIXED = re.compile(r"^\s*\$\s*(\d+(?:\.\d{1,2})?)\b")
PCT = re.compile(r"(\d{1,2})\s*%\s*off", re.I)
BOGO = re.compile(r"\bbogo\b|buy\s+one\s+get\s+one", re.I)


class Deal:
    def __init__(self, text, kind, badge, brands, size, tiers=None, pct=None, unit=None,
                 family=None):
        self.text, self.kind, self.badge = text, kind, badge
        self.brands, self.size = brands, size
        self.section = ""          # the sheet heading it sat under, e.g. "bulk flower"
        self.tiers, self.pct, self.unit = tiers or [], pct, unit
        # Which product family the sheet listed this deal under, so a preroll
        # deal cannot land on flower that happens to share the brand.
        self.family = family
        # What the line says it does not cover, from "(Excludes …)".
        self.excludes = [t.strip() for t in re.split(r",|/|\s+or\s+|\s+and\s+",
                                                      " ".join(EXCLUDES.findall(text)),
                                                      flags=re.I) if t.strip()]

    def excluded(self, product):
        """Does this line's "(Excludes …)" rule out the product?"""
        for term in self.excludes:
            if term.lower() == "ratio":
                if RATIO.search(product):
                    return True
            else:
                # Stem on the first word: the sheet writes "Nightime" for
                # products named "Nighttime".
                stem = re.sub(r"[^a-z]", "", term.split()[0].lower())[:5]
                if len(stem) >= 4 and re.search(rf"\b{stem}", product, re.I):
                    return True
        return False

    def as_badge(self, row_price=None):
        """The deal dict `sale_badges.draw_deal` expects."""
        d = {}
        if self.tiers:
            d["tiers"] = self.tiers
        elif self.badge:
            d["badge"] = self.badge
        was = _money(row_price)
        if self.pct and was is not None:
            d["was"], d["now"] = _fmt(was), _fmt(round(was * (100 - self.pct) / 100.0, 2))
        elif self.unit is not None and was is not None and self.unit < was:
            d["was"], d["now"] = _fmt(was), _fmt(self.unit)
        return d

    def __repr__(self):
        return f"<{self.kind} {self.badge!r} brands={self.brands} size={self.size}>"


def _money(text):
    m = re.search(r"(\d+(?:\.\d{1,2})?)", str(text or ""))
    return float(m.group(1)) if m else None


def _fmt(v):
    return f"${v:.2f}" if v % 1 else f"${int(v)}"


def _brands_and_size(rest):
    """Pull brand names and a pack size out of the text left after the price."""
    size = None
    txt = PAREN.sub(" ", rest)
    txt = MONTH_DATES.sub(" ", txt)
    txt = DATES.sub(" ", txt)
    m = SIZE.search(txt)
    if m:
        num = m.group(1).rstrip(".")
        size = f"{num}{m.group(2).upper()}"
    txt = re.sub(r"\ball\b", " ", txt, flags=re.I)
    parts = []
    for alt in re.split(r"\s+or\s+|\s*,\s*", txt, flags=re.I):
        # Each brand comes before its size and the product's description after
        # it: in "Smoorhouse 3.5G Hash & Diamond Infused", "Hash" and "Diamond"
        # were read as brands. A part that opens with its size keeps the rest.
        s = SIZE.search(alt)
        if s and re.search(r"[A-Za-z]{2}", alt[:s.start()]):
            alt = alt[:s.start()]
        parts += re.split(r"\s*&\s*", SIZE.sub(" ", alt))
    stop = {"to", "x", "non", "only", "and", "the", "get", "buy", "all", "select"}
    brands = []
    for p in parts:
        # Product words are only dropped from the end, so a brand that contains
        # one keeps it: "Shake It Off" was read as "It Off".
        while True:
            trimmed = re.sub(rf"(?:\s|-)*(?:{NOISE.pattern})\W*$", "", p, flags=re.I)
            if trimmed == p:
                break
            p = trimmed
        p = re.sub(r"[^A-Za-z0-9'’\s-]", " ", p)
        # A number after a word belongs to the brand ("Cloud 9"); a bare one
        # leading the part is a leftover count.
        words = []
        for w in p.split():
            if w.lower() in stop or (w.isdigit() and not words):
                continue
            words.append(w)
        p = " ".join(words).strip(" -")
        if len(p) >= 2:
            brands.append(p)
    return brands, size


def parse_line(line):
    """One sheet line -> Deal, or None when it is not a per-product deal."""
    text = re.sub(r"\s{2,}", " ", str(line or "")).strip()
    if len(text) < 4 or SKIP.search(text) or ENDED.search(text):
        return None

    tiers = [f"{q}/${p}" for q, p in MULTI.findall(text)]
    if tiers:
        rest = MULTI.sub(" ", text)
        rest = re.sub(r"^\s*(?:or|and)\s+|\s+(?:or|and)\s+(?=\s*$)", " ", rest, flags=re.I)
        brands, size = _brands_and_size(rest)
        return Deal(text, "multi", tiers[0], brands, size,
                    tiers=tiers if len(tiers) > 1 else None)

    m = PCT.search(text)
    if m:
        pct = int(m.group(1))
        brands, size = _brands_and_size(PCT.sub(" ", text))
        return Deal(text, "pct", f"{pct}% OFF", brands, size, pct=pct)

    if BOGO.search(text):
        brands, size = _brands_and_size(BOGO.sub(" ", text))
        return Deal(text, "bogo", "BOGO", brands, size)

    m = FIXED.match(text)
    if m:
        unit = float(m.group(1))
        brands, size = _brands_and_size(text[m.end():])
        return Deal(text, "fixed", "SALE", brands, size, unit=unit)
    return None


# ── sheet structure ─────────────────────────────────────────────────────────
# Row 0 is a header of store names, one column each, and every later row holds
# that store's wording for one deal. Section headers group the rows; the only
# one that changes how a line is read is Brands of the Week, whose percentage
# lives in the header and whose brands are listed bare underneath it.
SECTION = re.compile(
    r"^(bulk\s+flower|prepacked?\s+flower|edibles?|non[\s-]?infused\s+pre[\s-]?rolls?"
    r"|infused\s+pre[\s-]?rolls?|concentrates?|disposable\b.*carts?|510\s+carts?"
    r"|daily\s+deals?|new\s+customer|other\s+deals?|misc)\s*$", re.I)
# Two layouts, both seen. 9/28: "Brands of the Week 25% OFF (Excludes Deli
# Flower)" with bare brand names under it. 10/5: "Brands of the Week (Excludes
# Deli Flower)" with no percentage, and each line carrying its own — "50% OFF
# Jungle Juice Oct 1-31", "30% OFF Amnesia Oct 5-11". Brands of the Month
# (11/2) is laid out the same; read as part of the Bulk Flower section above it,
# its "50% OFF Cyborgz" only looked for Cyborgz flower and matched nothing.
BOTW = re.compile(r"brands?\s+of\s+the\s+(?:week|month)", re.I)
# Sections that never hold a tag deal: everything under them is skipped, however
# it is worded. Daily deals and happy hour are rung up at the register and must
# not print; a line here that leaves out its day name would otherwise read as a
# brand deal.
NO_TAG_SECTION = re.compile(r"^(daily\s+deals?|new\s+customer|other\s+deals?)\s*$", re.I)
BOTW_PCT = re.compile(r"(\d{1,2})\s*%\s*off", re.I)


def _is_bare_brand(text):
    """A brand name alone on a line — no price, percentage, size or quantity."""
    return 2 <= len(text) <= 40 and not re.search(r"[$%\d]", text)


def parse_column(lines):
    """Parse one store's column in order, so sectioned deals keep their context.

    Order matters for Brands of the Week: the header carries the percentage and
    the brands are listed bare beneath it, so they only mean anything read
    together. parse_line() alone sees a header it skips and a run of names with
    no price, and returns nothing for either.
    """
    deals, seen = [], set()
    in_botw, botw_pct = False, None
    family, no_tag, section = None, False, ""
    for raw in lines:
        cell = re.sub(r"\s{2,}", " ", str(raw or "")).strip()
        if not cell or cell.lower() == "nan":
            continue
        if BOTW.search(cell):
            m = BOTW_PCT.search(cell)
            in_botw, botw_pct = True, (int(m.group(1)) if m else None)
            no_tag = False
            continue
        if SECTION.match(cell):
            in_botw, botw_pct = False, None
            family = _family(SECTION_FAMILY, cell)
            no_tag = bool(NO_TAG_SECTION.match(cell))
            section = re.sub(r"\s+", " ", cell.lower())
            continue
        if no_tag:
            continue
        if in_botw:
            # Brands of the Week cover the brand's whole range, whatever section
            # the block sits in, so these carry no family.
            if botw_pct and _is_bare_brand(cell):
                if cell.lower() not in seen:
                    seen.add(cell.lower())
                    deals.append(Deal(f"{cell} {botw_pct}% OFF", "botw", f"{botw_pct}% OFF",
                                      [cell], None, pct=botw_pct))
                continue
            d = parse_line(cell)
            if d and d.kind == "pct" and d.brands:
                if cell not in seen:
                    seen.add(cell)
                    deals.append(Deal(cell, "botw", d.badge, d.brands, d.size, pct=d.pct))
                continue
        in_botw, botw_pct = False, None      # any other priced line ends the list
        if cell in seen:
            continue
        seen.add(cell)
        d = parse_line(cell)
        if d and d.brands:
            d.family, d.section = family, section
            deals.append(d)
    return deals


def week_from_name(name, today=None):
    """Week-start date out of an export filename: '9-21-26 Weekly Deals', or
    without a year, '10-26 NEW Standing Weekly Deals (updated 10-23)'.

    The first date in the name is the week; a later one is an update note.
    With no year, the year that puts the date nearest today is used, so a
    sheet for early January sent in late December lands in the new year.
    """
    import datetime
    name = str(name or "")
    m = re.search(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})(?:[-/.](\d{2,4}))?(?!\d)", name)
    if not m:
        return None
    mo, day = int(m.group(1)), int(m.group(2))
    if m.group(3):
        yr = int(m.group(3))
        yr += 2000 if yr < 100 else 0
        candidates = [yr]
    else:
        today = today or datetime.date.today()
        candidates = [today.year - 1, today.year, today.year + 1]
    dates = []
    for yr in candidates:
        try:
            dates.append(datetime.date(yr, mo, day))
        except ValueError:
            pass
    if not dates:
        return None
    if len(dates) == 1:
        return dates[0]
    return min(dates, key=lambda d: abs((d - today).days))


class Sheet:
    """One weekly deals export: the store columns, and the week it covers."""

    def __init__(self, stores, columns, week=None, name=""):
        self.stores = list(stores)
        self.columns = [list(c) for c in columns]
        self.week = week
        self.name = name

    def deals(self, store=None):
        """Deals for one store, or every store's merged when none is given."""
        if store and store in self.stores:
            return parse_column(self.columns[self.stores.index(store)])
        out, seen = [], set()
        for col in self.columns:
            for d in parse_column(col):
                if d.text not in seen:
                    seen.add(d.text)
                    out.append(d)
        return out

    def to_dict(self):
        return {"name": self.name, "stores": self.stores,
                "week": self.week.isoformat() if self.week else None,
                "columns": self.columns}

    @classmethod
    def from_dict(cls, d):
        import datetime
        wk = d.get("week")
        return cls(d.get("stores") or [], d.get("columns") or [],
                   datetime.date.fromisoformat(wk) if wk else None,
                   d.get("name") or "")


# Deals sheets come in as the .xlsx the deals team keeps, because only the
# workbook carries strikethrough (a CSV export drops it). CSV uploads end after
# CSV_LAST_DAY; tools and tests may still read CSV files directly.
CSV_LAST_DAY = datetime.date(2026, 10, 20)


def _michigan_today():
    from zoneinfo import ZoneInfo
    return datetime.datetime.now(ZoneInfo("America/Detroit")).date()


def upload_types(today=None):
    """File types the deals-sheet uploaders accept."""
    return ["xlsx", "csv"] if (today or _michigan_today()) <= CSV_LAST_DAY else ["xlsx"]


def upload_note(name, today=None):
    """("error" | "warning", message) for an uploaded deals sheet, or None."""
    if not str(name).lower().endswith(".csv"):
        return None
    if (today or _michigan_today()) > CSV_LAST_DAY:
        return ("error", "Deals sheets have to be the Excel workbook (.xlsx) now — a CSV "
                         "loses the strikethrough that takes a brand off a deal.")
    return ("warning", "CSV deals sheets stop being accepted after today. Upload the Excel "
                       "workbook (.xlsx) next time — a CSV loses the strikethrough.")


def _xlsx_rows(data):
    """Cell rows from the deals workbook's first tab, with struck-through text
    left out.

    The deals team strikes through a brand on a line ("$22 ~~Amnesia~~ 2G
    Switch OR Boutiq Disposables") or a whole line when it should not carry
    that deal — on 10-19-26 because Amnesia was on Brands of the Week instead.
    Only the first tab is read: the 10-19-26 workbook also carries an
    inventory snapshot and five working tabs, none of them deal lines.
    """
    import openpyxl
    ws = openpyxl.load_workbook(io.BytesIO(data), rich_text=True).worksheets[0]
    width = 0
    for c in next(ws.iter_rows(min_row=1, max_row=1)):
        if c.value is None or not str(c.value).strip():
            break                          # the tab pads thousands of empty columns
        width += 1
    out = []
    for row in ws.iter_rows(max_col=max(width, 1)):
        cells = []
        for c in row:
            v = c.value
            if v is None:
                cells.append("")
            elif isinstance(v, str):
                cells.append("" if (c.font and c.font.strike) else v)
            elif hasattr(v, "__iter__"):   # rich text: keep the runs not struck
                cells.append("".join(str(run) for run in v
                                     if not getattr(getattr(run, "font", None), "strike", False)))
            else:
                cells.append(str(v))
        out.append(cells)
    return out


def _rows(data):
    """Raw cell rows from a CSV or XLSX export."""
    if data[:2] == b"PK":
        return _xlsx_rows(data)
    text = data.decode("utf-8", errors="replace")
    csv.field_size_limit(10 ** 9)
    return list(csv.reader(io.StringIO(text)))


def load_sheet(file_or_bytes, name=""):
    """Read an export into a Sheet, keeping the store columns apart."""
    data = file_or_bytes.read() if hasattr(file_or_bytes, "read") else file_or_bytes
    rows = _rows(data)
    if not rows:
        return Sheet([], [], week_from_name(name), name)
    stores = []
    for cell in rows[0]:
        cell = str(cell).strip()
        if not cell or cell.lower() == "nan":
            break                       # the sheet pads thousands of empty columns
        stores.append(cell)
    if not stores:                      # no header row — treat it as one column
        stores = ["All stores"]
    columns = [[(str(r[j]).strip() if j < len(r) else "") for r in rows[1:]]
               for j in range(len(stores))]
    return Sheet(stores, columns, week_from_name(name), name)


def changed(rows, previous, current):
    """Rows whose deal differs between two weeks — new, changed or ended.

    An ended deal counts: that shelf tag is still showing a discount the store
    no longer honours, so it needs reprinting just as much as a new one does.
    """
    out = []
    for r in rows:
        was = for_row(r, previous or [])
        now = for_row(r, current or [])
        if (was.as_badge(r.get("price")) if was else None) != \
           (now.as_badge(r.get("price")) if now else None):
            out.append(r)
    return out


def load(file_or_bytes):
    """Read a deals sheet (CSV or XLSX) -> list of Deal, de-duplicated."""
    data = file_or_bytes.read() if hasattr(file_or_bytes, "read") else file_or_bytes
    lines = []
    if data[:2] == b"PK":                                    # xlsx
        import pandas as pd
        for sheet in pd.read_excel(io.BytesIO(data), sheet_name=None, header=None).values():
            for row in sheet.astype(str).values.tolist():
                lines.extend(row)
    else:
        text = data.decode("utf-8", errors="replace")
        csv.field_size_limit(10 ** 9)
        for row in csv.reader(io.StringIO(text)):
            lines.extend(row)

    deals, seen = [], set()
    for raw in lines:
        cell = str(raw).strip()
        if not cell or cell.lower() == "nan" or cell in seen:
            continue
        seen.add(cell)
        d = parse_line(cell)
        if d and d.brands:
            deals.append(d)
    return deals


# ── matching ────────────────────────────────────────────────────────────────
def _norm(s):
    # Accents fold to the plain letter first: Dutchie's "Grön" is the sheet's
    # "GRON", and dropping the ö left "gr n", which matched nothing.
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9. ]", " ", s.lower())


def _brand_hit(brand, hay, anchored=False):
    """Longest leading part of the brand that appears in the product text.

    Sheet brands often carry trailing product words ("Packs Glass Cone"), so try
    the full phrase first and drop words from the end until something matches.
    A brand of two or more words never drops to a single one: "High Neighbor"
    worn down to "high" claimed both "High Supply" and "Stay High", and "Fire
    Styxx" worn down to "fire" claimed "Michigander Fire".
    """
    words = _norm(brand).split()
    floor = 2 if len(words) > 1 else 1
    while len(words) >= floor:
        phrase = " ".join(words)
        if len(phrase) >= 3:
            # tolerate singular/plural on the last word ("Citizens" vs "Citizen")
            pat = re.escape(phrase)
            if phrase.endswith("s"):
                pat = re.escape(phrase[:-1]) + "s?"
            else:
                pat += "s?"
            if re.search(rf"{'^' if anchored else ''}\b{pat}\b", hay):
                return True
        words.pop()
    return False


# Loose flower off the deli shelf is priced by shelf, not by the product deals
# on the weekly sheet — the sheet says so itself: "Brands of the Week 25% OFF
# (Excludes Deli Flower)". It shares brand names with prepack, so without this
# a "3/$36 Goldkine 3.5G Bags" prepack sale printed on a Goldkine deli package
# whenever the package text carried no size to rule it out.
#
# What marks it in the data is the product name: every loose row in the
# 2026-09-25 export reads "BULK | <brand> | <strain>", while the packaged bags
# on the same shelf read "<brand> | <strain> | 3.5G". The tier categories
# themselves say nothing about being loose, so this matches the product, not the
# category. All 137 loose rows across the six tiers are caught.
DELI = re.compile(r"\bdeli\b|\bbulk\b", re.I)


# A sheet section, and a POS category, each belong to a product family. A deal
# only applies within its own: "3/$5.50 Primo OR Traphouse OR Glacier" sits under
# Non Infused Pre-Rolls, so it must not print on a Glacier flower bag just
# because the brand matches and the line carries no size to rule it out.
#
# Where the sheet splits a family into two sections, so does this. Brands sell
# both halves at different prices: "10/$7.50 OR 70/$49 Dragonfly" sits under
# Non Infused Pre-Rolls and is priced for their $1 prerolls, and with one
# "preroll" family it printed on every $2.25 Dragonfly infused preroll too. The
# same split exists for carts — "510 Carts" against "Disposable AND MISC Carts".
#
# Order matters: "non infused" contains "infused", "Infused PreRoll" is a
# preroll and not flower, and a 510 category is checked before the generic cart
# words that would also match it.
# Brands the sheet calls something other than Dutchie's product names do:
# sheet name -> the names on the products. Add a line when Settings › "Deals
# that match nothing in stock" shows a brand that is in stock under another
# name. Lower case.
BRAND_NICKNAMES = {
    "white boy rick": ("the 8th",),     # Dutchie: "The 8th | ..." (brand "8TH By White Boy Rick")
    "mintz": ("minntz",),               # the sheet writes Mintz; the brand is Minntz
}


def _names(brand):
    """A sheet brand and every name its products go by."""
    return [brand, *BRAND_NICKNAMES.get(_norm(brand).strip(), ())]


SECTION_FAMILY = [
    (re.compile(r"non[\s-]?infused", re.I), "preroll"),
    (re.compile(r"infused.*pre[\s-]?roll", re.I), "infused preroll"),
    (re.compile(r"pre[\s-]?roll", re.I), "preroll"),
    (re.compile(r"edible", re.I), "edible"),
    (re.compile(r"concentrate", re.I), "concentrate"),
    (re.compile(r"510", re.I), "510 cart"),
    (re.compile(r"cart|disposable", re.I), "disposable cart"),
    (re.compile(r"flower", re.I), "flower"),
]
# Checked against every category in the 2026-09-29 to 10-02 exports: PreRoll and
# Multi Pack PreRolls are preroll; Infused PreRoll and Multipack Infused
# PreRolls are infused preroll; Vape Cart 510 Distillate is 510 cart; Vape Carts
# Disposable Distillate and Vape Carts (MISC) are disposable cart.
CATEGORY_FAMILY = [
    (re.compile(r"infused.*pre[\s-]?roll|pre[\s-]?roll.*infused", re.I), "infused preroll"),
    (re.compile(r"pre[\s-]?roll", re.I), "preroll"),
    (re.compile(r"edible|gumm|chocolate|baked|beverage", re.I), "edible"),
    (re.compile(r"concentrate|rosin|resin|badder|shatter|\bwax\b", re.I), "concentrate"),
    (re.compile(r"510", re.I), "510 cart"),
    (re.compile(r"cart|disposable|vape", re.I), "disposable cart"),
    (re.compile(r"flower|tier|stash|shake", re.I), "flower"),
]


def _family(table, text):
    for pattern, name in table:
        if pattern.search(text or ""):
            return name
    return None


# "Vape Carts (MISC)" is the one category that does not say what is in it. In
# the 2026-09-15 to 10-02 exports it holds 137 disposables, 52 carts, 32
# all-in-ones, 19 pods and a few rosin vapes and styluses — and the sheet uses
# both cart sections for its carts: "3/$16 Amnesia OR Platinum Vape 1G" (510
# Carts) is for Platinum's MISC "1G FS Live Resin Cart", while "50% OFF ALL
# Church" (Disposable AND MISC Carts) is for Church's MISC "1G Liquid Diamond
# Cart". So a cart filed under MISC may take either cart section's deals, and
# anything else there — disposable, pod, all-in-one — only the disposable
# section's. That is what keeps "5/$25 Superfire or No Bad Days 1G", a 510
# deal, off No Bad Days' MISC "1G Live Resin Disposable Vape". The other two
# vape categories match their contents exactly and stay category-only.
MISC_VAPE = re.compile(r"\bmisc\b", re.I)
NOT_510 = re.compile(r"dispos|\bpods?\b|all[\s-]?in[\s-]?one|\baio\b|stylus", re.I)
IS_510 = re.compile(r"\bcarts?\b|\bcartridges?\b", re.I)


PREROLLS = {"preroll", "infused preroll"}


def row_families(row):
    """The families whose deals may apply to a product row. Empty when nothing
    says what the product is.

    Imported rows answer from their POS category. Custom tags have none — only
    what was typed — so they answer from the page they were made on
    (`family_hint`, e.g. every tag on the Preroll page is a preroll), narrowed
    by a product word typed on the brand line ("1.2G Infused Preroll", "Cart").
    Never the strain line: strains are called "Orange Gummi".
    """
    cat = row.get("category", "")
    fam = _family(CATEGORY_FAMILY, cat)
    if fam == "disposable cart" and MISC_VAPE.search(cat):
        form = str(row.get("product", "")).split("|")[-1]    # "1G FS Live Resin Cart"
        if IS_510.search(form) and not NOT_510.search(form):
            return {"510 cart", "disposable cart"}
    if fam:
        return {fam}
    hint = set(row.get("family_hint") or ())
    brand = row.get("brand", "")
    typed = _family(CATEGORY_FAMILY, brand)
    if typed == "disposable cart" and not NOT_510.search(brand):
        typed = {"510 cart", "disposable cart"}               # a bare "Cart" is either
    elif typed:
        typed = {typed}
    if typed and (not hint or typed & hint):
        return typed & hint if hint else typed
    return hint


def is_deli(row):
    """Is this row deli/bulk flower rather than a packaged product?

    The shelf decides it, not the packaging. A pre-weighed bag on a tier shelf
    is still deli flower and still priced by that shelf, so it takes no deal
    either — which is why this asks the category first and treats the
    "BULK | ..." product prefix as only a second signal, for anything sitting
    outside a named tier.
    """
    if shelf_of(row):
        return True
    return bool(DELI.search(f"{row.get('category', '')} {row.get('product', '')} "
                            f"{row.get('brand', '')}"))


# Deli flower is priced by the shelf it sits on, and the POS names that shelf in
# the product's category. Verified against the 2026-09-25 export, where the real
# categories are "-BLUE TIER", "-RED TIER", "-WHITE TIER", "-Secret Stash",
# "-Secret Stash Infused Flower" and "Outdoor Flower". Matching on the word
# rather than the exact string, so a renamed tier still lands.
#
# Ordered: "Secret Stash" would otherwise be missed by a bare colour match, and
# "-Secret Stash Infused Flower" would come out as a colour it is not. A row
# whose category names no shelf gets no badge — a wrong shelf colour on a shelf
# tag is worse than a blank one.
SHELVES = [
    (re.compile(r"secret\s*stash|\bstash\b", re.I), "STASH", "stash"),
    (re.compile(r"\bblue\b", re.I), "BLUE", "blue"),
    (re.compile(r"\bwhite\b", re.I), "WHITE", "white"),
    (re.compile(r"\bred\b", re.I), "RED", "red"),
    (re.compile(r"\boutdoor\b|\bgreen\b", re.I), "OUTDOOR", "outdoor"),
]


def shelf_of(row):
    """(label, key) of the deli shelf this row's category names, or None.

    Read from the CATEGORY alone, which is authoritative: every deli/bulk
    product is filed under one of the six tiers.

    Do not be tempted to read the product text as well. In the 2026-09-25
    export 535 rows that are not deli carry one of these words in their name —
    376 "blue" alone, mostly Blue Dream — so matching there would turn every
    Blue Dream preroll into deli flower and strip its deals. Restricting it to
    a whole trailing segment is no better: that catches nine rows and all nine
    are batteries and accessories whose colour is the product's own.
    """
    cat = row.get("category", "")
    for pattern, label, key in SHELVES:
        if pattern.search(cat):
            return label, key
    return None


def shelf_for(row):
    """Shelf badge for a deli row, or None when it is not deli / not on a shelf."""
    found = shelf_of(row)
    if not found:
        return None
    label, key = found
    return {"badge": label, "shelf": key}


def attach_shelf(rows):
    """Give deli rows their shelf badge. Returns how many got one."""
    n = 0
    for r in rows:
        if r.get("deal"):
            continue
        s = shelf_for(r)
        if s:
            r["deal"] = s
            r["deals_on"] = True
            n += 1
    return n


def matches(deal, row):
    """Does this deal apply to this product row?"""
    if is_deli(row):
        return False
    # A deal stays inside the family the sheet listed it under. Either side
    # unknown means no opinion, so nothing is lost where the sheet or the POS
    # uses wording we do not recognise.
    fams = row_families(row)
    if deal.family and fams and deal.family not in fams:
        return False
    if deal.excludes and deal.excluded(f"{row.get('product', '')} {row.get('brand', '')} "
                                       f"{row.get('strain', '')}"):
        return False
    text = _norm(f"{row.get('product','')} {row.get('brand','')}")
    # Brands are matched against the brand field only, never the whole product
    # name. Several real brands double as ordinary product words, and _brand_hit
    # drops trailing words until something sticks, so matching the full name put
    # other brands' deals on the wrong tags: "Packs" hit every "28 x 1G Preroll
    # Pack", and "Fire Styxx" degraded to "fire". Custom tags carry no brand, so
    # those still fall back to the whole line.
    brand_text = _norm(row.get("brand", "")) or text
    # A one-word brand must open a part of the brand line: "Packs" is not "Mad
    # Packs", "Fat Pack" or "Pressure Pack" (all three took the 11/2 "50% OFF
    # PACKS"), but "Cyborgz" is in "HY-R | CYBORGZ", its maker's line. Longer
    # brands can sit anywhere in it.
    parts = [re.sub(r"^the\s+", "", _norm(p).strip())   # the sheet drops it: "The Limit"
             for p in str(row.get("brand", "")).split("|")]
    parts = [p for p in parts if p] or [text]
    if not any(_brand_hit(n, brand_text) if len(_norm(n).split()) > 1
               else any(_brand_hit(n, p, anchored=True) for p in parts)
               for b in deal.brands for n in _names(b)):
        return False
    if deal.size:
        # Sizes are written into the product name, so this still reads it all.
        size = _norm(deal.size).replace(" ", "")
        sizes = {s.replace(" ", "") for s in re.findall(r"\d*\.?\d+\s*(?:g|mg|oz|pk)", text)}
        if sizes and size not in sizes:
            return False
    return True


def for_row(row, deals):
    """Best deal for a row.

    Brand of the Week outranks everything. Those brands are the week's headline
    and the 25% comes off a single unit, so it beats a multi-buy that happens to
    name the same brand: a Society C 3.5G matches both "Brands of the Week 25%
    OFF" and "3/$60 Giving Tree OR Society C 3.5G Bags", and the shopper should
    see the 25%.

    Below that it is the most specific match — brand + size beats brand alone.
    """
    hits = [d for d in deals if matches(d, row)]
    if not hits:
        return None
    # Nothing on the tag says what it is — a custom tag with no category, typed
    # on a page that takes any product, with no product word on it. A custom
    # "MAGIC" tag matched both "10/$15 Magic 1.2G" (their infused prerolls) and
    # "5/$22 Mr Vapor OR Magic 1G" (their carts) and the longer brand list won;
    # at a store without the preroll line it took the cart deal unopposed. Only
    # a deal whose size is also on the tag is safe to print then, and Brands of
    # the Week, which cover every section. No bubble beats a guessed one.
    if not row_families(row):
        on_tag = {s.replace(" ", "") for s in re.findall(
            r"\d*\.?\d+\s*(?:g|mg|oz|pk)",
            _norm(f"{row.get('product', '')} {row.get('brand', '')} {row.get('strain', '')}"))}
        hits = [d for d in hits if d.kind == "botw"
                or (d.size and _norm(d.size).replace(" ", "") in on_tag)]
        if not hits:
            return None
    hits.sort(key=lambda d: (d.kind == "botw", d.size is not None,
                             len(" ".join(d.brands))), reverse=True)
    return hits[0]


def attach(rows, deals):
    """Set row['deal'] for every row that a deal applies to. Returns match count."""
    n = 0
    for r in rows:
        d = for_row(r, deals)
        r["deal"] = d.as_badge(r.get("price")) if d else None
        r["deal_text"] = d.text if d else ""
        # Marks the whole run as deal-mode, so tags WITHOUT a deal still get the
        # Smilez logo cleared and the sheet reads consistently.
        r["deals_on"] = True
        if d:
            n += 1
    return n


# ── standing bulk deals ─────────────────────────────────────────────────────
# Category-wide offers that run every week, unlike the weekly sheet. They fill
# the badge space on tags that have no sale of their own, and render pale green
# rather than red so this week's real discounts still stand out.
#
# Matched on the POS category by keyword, because the exports spell them several
# ways ("Prepacked Flower Brands", "Multi Pack PreRolls"). First match wins, so
# the more specific patterns come first.
BULK_DEALS = [
    (re.compile(r"edible|gumm|chocolate", re.I),            ("BUY 10", "15% OFF")),
    (re.compile(r"concentrate|rosin|resin|badder|shatter|wax", re.I),
                                                            ("BUY 10G", "15% OFF")),
    (re.compile(r"cart|disposable|vape|510", re.I),         ("BUY 10G", "15% OFF")),
    (re.compile(r"pre.?roll", re.I),                        ("BUY 5", "15% OFF")),
    (re.compile(r"prepack|flower", re.I),                   ("BUY 5", "15% OFF")),
]


# The same offers by product family, for typed tags (see _typed_offer).
TYPED_BULK = {
    "preroll": ("BUY 5", "15% OFF"), "infused preroll": ("BUY 5", "15% OFF"),
    "flower": ("BUY 5", "15% OFF"), "edible": ("BUY 10", "15% OFF"),
    "concentrate": ("BUY 10G", "15% OFF"), "510 cart": ("BUY 10G", "15% OFF"),
    "disposable cart": ("BUY 10G", "15% OFF"),
}


# A pack size the buy-5 offer cannot apply to: only two may go in one
# transaction, so the tag must not advertise five.
TOO_BIG = re.compile(r"\b28\s*g\b|\b1\s*oz\b|\bounce\b", re.I)


def _typed_offer(row):
    """The bulk offer's lines for a typed Custom tag, which has no category: the
    preroll size it was typed on, or a product word on its brand line, says what
    it is. None when nothing says, or when the two disagree (a "Cart" typed on a
    preroll size)."""
    brand = row.get("brand", "")
    if re.search(r"shake", brand, re.I):
        return None
    word = _family(CATEGORY_FAMILY, brand)
    fams = set(row.get("family_hint") or ())
    if word:
        said = {"510 cart", "disposable cart"} if word == "disposable cart" else {word}
        if fams and not said & fams:
            return None
        fams = fams or said
    offers = {TYPED_BULK[f] for f in fams}
    return offers.pop() if len(offers) == 1 else None


def bulk_for(row):
    """Standing bulk deal for a row, as a badge dict, or None.

    Read from the CATEGORY alone. Matching the product text as well put the
    wrong offer on 565 rows of the 2026-09-25 export: 316 infused prerolls
    advertised the concentrate deal because their name says "Live Resin", 39
    vape batteries did the same, and 18 flower bags advertised the edibles deal
    because a strain is called "Orange Gummi". What a thing IS is its category;
    its name is just words.
    """
    if is_deli(row):
        return None
    if TOO_BIG.search(f"{row.get('product', '')} {row.get('brand', '')}"):
        return None
    cat = row.get("category", "")
    if row.get("typed"):
        lines = _typed_offer(row)
        return {"tiers": list(lines), "bulk": True} if lines else None
    for pattern, lines in BULK_DEALS:
        if pattern.search(cat):
            return {"tiers": list(lines), "bulk": True}
    return None


def attach_bulk(rows):
    """Give every row without a sale deal its category's bulk deal. Returns n."""
    n = 0
    for r in rows:
        if r.get("deal"):
            continue
        b = bulk_for(r)
        if b:
            r["deal"] = b
            r["deals_on"] = True
            n += 1
    return n
