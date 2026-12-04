"""Dutchie product names for the items on a Metrc manifest.

Jacob's check-in sheet turns a manifest's own wording ("Infused Jeeter 1g Sugar
Plum") into the name Dutchie uses ("Jeeter | Sugar Plum | 1G Rosin Diamond
Infused Preroll"). There is no written rule for it: the names already in
Dutchie are the rulebook, so this reads them.

Every item comes back with a status, and only the first is trusted:

  exact      this exact manifest wording was approved before, or it matches a
             product already in Dutchie on brand, strain, size and kind.
  suggested  a name built from how that brand's other products are written.
             Someone has to look at it.
  none       the brand isn't recognised, so there is nothing to build from.
             Someone has to type it.

A name only becomes `exact` by being approved by a person (it is then
remembered) or by being an existing Dutchie product. Nothing the tool builds
itself is ever marked exact.
"""
import copy
import datetime
import difflib
import re
from collections import Counter, defaultdict

# Words that describe the product type or the sheet, not the strain.
_GENERIC = {
    "pre", "roll", "rolls", "preroll", "prerolls", "infused", "infusion", "sativa", "indica",
    "hybrid", "cart", "carts", "cartridge", "disposable", "stylus", "pk", "pack", "ct", "count",
    "gummies", "gummy", "chews", "chew", "bag", "bags", "pouch", "rec", "med", "id", "cones", "live", "resin", "rosin", "hash", "each", "ea", "concentrate",
    "vape", "medicated", "mylar", "case", "eighth", "baby", "tarantula", "tarantulas",
    "blunt", "switch", "edible", "edibles", "flower", "bud", "buds",
    "the", "and", "n", "of", "x", "mg", "g", "oz", "ml", "dose", "thc", "unit", "units",
}
_STRAIN_TYPES = {"sativa", "indica", "hybrid"}
_TYPE_WORDS = {"cones", "gummies", "gummy", "stylus", "cart", "disposable", "syrup", "blunt", "rosin",
               "resin", "live", "hash", "infused", "preroll", "prerolls", "diamond", "sugar", "tarantula",
               "tarantulas", "badder", "sauce", "bag", "jar", "roll", "pre", "switch", "liquid", "bubble", "glass", "cones"}
_SIZE = re.compile(r"(\d*\.?\d+)\s*(mg|g|oz|ml)\b", re.I)
_PACK = re.compile(r"(\d+)\s*(?:pk|pack|ct|count)\b", re.I)
_PACK_X = re.compile(r"\b(\d+)\s*x\s*\d*\.?\d+\s*(?:g|mg)\b", re.I)    # "0.5g x 5"
_PACK_X2 = re.compile(r"\b\d*\.?\d+\s*(?:g|mg)\s*x\s*(\d+)\b", re.I)
_SKIP_BRANDS = {"bulk", "med", "rec", "misc"}
# Short ways a manifest writes a brand, as people have reported them. Brands whose
# initials are unique in Dutchie ("Common Citizen" -> CC) are guessed without being
# listed here, and every approved name teaches the tool another (see learn_aliases).
KNOWN_ABBREVIATIONS = {"cc": "Common Citizen"}
_INITIAL_SKIP = {"and", "the", "of", "co", "inc", "llc"}


def _num(x):
    n = f"{float(x):g}"
    return n[1:] if n.startswith("0.") else n          # Dutchie writes .5G, not 0.5G


def _key(s):
    return " ".join(re.findall(r"[a-z0-9.#']+", str(s).lower().replace("&", " and ")))


def _tokens(s):
    return re.findall(r"[a-z0-9.#']+", str(s).lower().replace("&", " and "))


def size_of(text, divide=True):
    """The size Dutchie would put first: '1G', '.7G', '200MG', or ''.

    On a manifest, a pack's grams are split per unit ("5pk 3.5g" -> .7G, "0.5g x 5"
    -> .5G); milligram packs (gummies, cones) keep the package total, as Dutchie
    writes them. `divide=False` reads a Dutchie name, whose size is already per unit."""
    t = str(text)
    sizes = [(float(n), u.lower()) for n, u in _SIZE.findall(t)]
    if not sizes:
        return ""
    if not divide:
        n, u = sizes[0]
        return f"{_num(n)}{u.upper()}"
    each = re.search(r"(\d*\.?\d+)\s*g\s*x\s*(\d+)\b", t, re.I)       # "0.5g x 5"
    if each:
        return f"{_num(float(each.group(1)))}G"
    packs = [int(p) for p in _PACK.findall(t)]
    grams = [n for n, u in sizes if u == "g"]
    if grams and packs and packs[0] > 1:
        if max(grams) <= 1.5:                 # ".7G 5 Pack": already per unit
            return f"{_num(max(grams))}G"
        return f"{_num(round(max(grams) / packs[0], 3))}G"
    n, u = max(sizes) if all(x[1] == sizes[0][1] for x in sizes) else sizes[0]
    return f"{_num(n)}{u.upper()}"


def pack_of(text):
    for rx in (_PACK, _PACK_X, _PACK_X2):
        m = rx.search(str(text))
        if m and int(m.group(1)) > 1:
            return int(m.group(1))
    return 0


def flags(text):
    """(infused, kind) read from the item or a Dutchie name's description."""
    w = set(_tokens(text)) | {t.replace("-", "") for t in _tokens(str(text).replace("-", " "))}
    t = " ".join(_tokens(str(text).replace("-", " ")))
    infused = "infused" in w
    if re.search(r"\b(cart|cartridge|disposable|stylus|vape|aio|510)\b", t):
        kind = "vape"
    elif re.search(r"\b(pre ?roll|prerolls?|blunt|tarantulas?|eclair|cone)\b", t) and "cones" not in w:
        kind = "preroll"
    elif re.search(r"\b(gummies|gummy|cones|syrup|chocolate|edible|roll on)\b", t):
        kind = "edible"
    elif re.search(r"\b(rosin|resin|badder|sugar|sauce|wax|shatter|concentrate|diamonds?)\b", t):
        kind = "concentrate"
    elif re.search(r"\b(flower|bud|buds|bag|eighth|smalls)\b", t):
        kind = "flower"
    else:
        kind = ""
    return infused, kind


def strain_tokens(text, brand="", joiners=False):
    """The words left once brand, sizes and product-type words are removed.

    `joiners` keeps "and" / "&" between words, for building a name."""
    t = str(text).replace("&", " & ")
    t = _SIZE.sub(" ", t)
    t = _PACK.sub(" ", t)
    # Product-type phrases, not part of a strain name ("Bubble Burst" is, "Bubble Hash" isn't).
    t = re.sub(r"\b(bubble hash|liquid diamond|glass tip|hash rosin|live rosin|live resin)\b", " ", t,
               flags=re.I)
    t = re.sub(r"\b\d+\s*x\b", " ", t, flags=re.I)
    t = re.sub(r"\(\s*\)", " ", t)
    b = set(_tokens(brand))
    words = re.findall(r"[A-Za-z0-9.#'&]+", t)
    out = []
    for w in words:
        lw = w.lower()
        if joiners and lw in ("and", "&", "n"):
            out.append("&")
            continue
        if joiners and lw == "x" and out:          # "Blue Dream x Blueberry Haze"
            out.append("x")
            continue
        if lw in b or lw in _GENERIC or lw in _STRAIN_TYPES or re.fullmatch(r"[\d.]+", lw) or lw == "&":
            continue
        out.append(w)
    return out


def _title(words):
    return " ".join(w if (w.isupper() and len(w) <= 4) or any(c.isupper() for c in w[1:]) else w[:1].upper() + w[1:].lower()
                    for w in words)


def _fuzzy_set_eq(a, b):
    a, b = [x.lower() for x in a], [x.lower() for x in b]
    if len(a) != len(b):
        return False
    rest = list(b)
    for x in a:
        hit = next((y for y in rest if y == x or difflib.SequenceMatcher(None, x, y).ratio() >= 0.88), None)
        if hit is None:
            return False
        rest.remove(hit)
    return True


class Catalog:
    """The Dutchie names a store can see, indexed by brand."""

    def __init__(self, names, aliases=None):
        self.by_brand = defaultdict(list)       # key(brand) -> [parsed names]
        self.brand_label = {}
        seen = set()
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            parts = [p.strip() for p in str(name).split(" | ")]
            if len(parts) != 3 or parts[0].lower() in _SKIP_BRANDS:
                continue
            brand, strain, tail = parts
            k = _key(brand)
            self.brand_label.setdefault(k, brand)
            self.by_brand[k].append({
                "name": name, "brand": brand, "strain": strain, "tail": tail,
                "size": size_of(tail, divide=False), "pack": pack_of(tail), "flags": flags(tail)})
        # Longest brand first, so "Jungle Juice" is found before "Juice".
        self._brands = sorted((k for k in self.by_brand if len(k) > 2), key=len, reverse=True)
        self.strains = Counter(p["strain"] for ps in self.by_brand.values() for p in ps)
        self._set_aliases(aliases)

    def _set_aliases(self, aliases):
        """self.alias: {abbreviation (as _key): brand label}. Initials that belong to one
        brand only are guessed ("Common Citizen" -> cc); listed and learned ones win."""
        initials = defaultdict(set)
        for k, label in self.brand_label.items():
            words = [w for w in _tokens(label) if w not in _INITIAL_SKIP]
            if len(words) >= 2:
                initials["".join(w[0] for w in words)].add(label)
        self.alias = {a: next(iter(b)) for a, b in initials.items()
                      if len(b) == 1 and a not in self.by_brand}
        for a, brand in {**KNOWN_ABBREVIATIONS, **(aliases or {})}.items():
            label = self.brand_label.get(_key(brand))
            if label and _key(a) and _key(a) not in self.by_brand:
                self.alias[_key(a)] = label

    def with_aliases(self, aliases):
        """A copy that also knows these abbreviations. The catalog itself is shared
        between visitors, so what one transfer has learned is not written into it."""
        other = copy.copy(self)
        other._set_aliases(aliases)
        return other

    def brand_match(self, item):
        """(brand, abbreviation used): the brand named in the item, the one that appears
        first, then the longest. The abbreviation is '' when the full brand name was there."""
        t = " " + _key(item.replace("-", " ")) + " "
        hits = [(t.index(f" {k} "), -len(k), k, "") for k in self._brands if f" {k} " in t]
        hits += [(t.index(f" {a} "), -len(a), self.alias[a], a) for a in self.alias if f" {a} " in t]
        if not hits:
            return "", ""
        _, _, ref, used = min(hits)
        return (ref if used else self.brand_label[ref]), used

    def brand_in(self, item):
        return self.brand_match(item)[0]

    def _spell(self, words, brand):
        """Strain words as Dutchie already spells them, when a close one exists."""
        if not words:
            return ""
        raw = _title(words)
        pool = [p["strain"] for p in self.by_brand.get(_key(brand), [])] or []
        pool = pool + [s for s in self.strains if abs(len(s) - len(raw)) <= 3]
        best = max(pool, key=lambda s: difflib.SequenceMatcher(None, s.lower(), raw.lower()).ratio(),
                   default=None)
        if best and difflib.SequenceMatcher(None, best.lower(), raw.lower()).ratio() >= 0.92:
            return best
        return raw

    def find(self, item):
        """(brand, [existing products that fit], abbreviation used) for an item."""
        brand, short = self.brand_match(item)
        if not brand:
            return "", [], ""
        size, pack, fl = size_of(item), pack_of(item), flags(item)
        st = strain_tokens(item, f"{brand} {short}")
        fits = []
        words = set(_tokens(str(item).replace("-", " ")))
        for p in self.by_brand[_key(brand)]:
            # A milligram pack ("200mg 10 pk") is the same product whether or not
            # Dutchie's name counts the pieces; a gram pack is not (1G vs 14PK).
            pack_ok = p["pack"] == pack or (p["pack"] == 0 and size.endswith("MG"))
            if p["size"] != size or not pack_ok:
                continue
            # Edibles: a manifest says "Cones", Dutchie says "Infused Sugar Cones".
            # Treat infused as agreeing only when both name the same edible type.
            shares = bool(words & set(_tokens(p["tail"])) & {"cones", "gummies", "gummy", "syrup"})
            if fl[0] != p["flags"][0] and not (fl[1] == "edible" and p["flags"][1] == "edible" and shares):
                continue
            if fl[1] and p["flags"][1] and fl[1] != p["flags"][1]:
                continue
            if _fuzzy_set_eq(st, strain_tokens(p["strain"], brand)):
                fits.append(p)
        # "Blue Razz Dream (11 ct Bags)": Dutchie may hold the plain product and an
        # "11pc" one. If the manifest counts pieces and such a variant exists, both fit.
        if pack:
            for p in self.by_brand[_key(brand)]:
                if p in fits or p["size"] != size:
                    continue
                toks = strain_tokens(p["strain"], brand)
                bare = [t for t in toks if not re.fullmatch(rf"{pack}\s*(pc|pcs|ct|pk|pack)", t.lower())]
                if len(bare) < len(toks) and _fuzzy_set_eq(st, bare):
                    fits.append(p)
        return brand, fits, short

    def descriptor(self, brand, size, pack, fl, item=""):
        """How this brand writes what comes after the size, or ''."""
        pool = self.by_brand.get(_key(brand), [])
        stem = lambda w: w[:-1] if len(w) > 3 and w.endswith("s") else w      # prerolls = preroll
        item_words = {stem(w) for w in _tokens(str(item).replace("-", " "))}
        type_words = {stem(w) for w in _TYPE_WORDS}
        ranked = []
        for p in pool:
            shared = len(item_words & {stem(w) for w in _tokens(p["tail"])} & type_words)
            # A manifest that doesn't say what the product is ("Gas Face 3.5g") fits any
            # kind, so the brand's most common wording decides, not a stray bare "3.5G".
            if fl[1] and p["flags"][1] and fl[1] != p["flags"][1]:
                continue
            kind_known = bool(fl[1]) and bool(p["flags"][1])
            kind_ok = (not kind_known) or fl[1] == p["flags"][1]
            score = (p["size"] == size) * 4 + (kind_known and p["flags"] == fl) * 3 \
                + (p["flags"][0] == fl[0]) + (p["pack"] == pack) * 2 + kind_ok * 2 + shared * 5
            if score >= 5:
                rest = re.sub(r"^\s*\.?\d[\d.]*\s*(?:mg|g|oz|ml)\b\s*", "", p["tail"], flags=re.I)
                ranked.append((score, rest))
        if not ranked:
            return ""
        top = max(s for s, _ in ranked)
        return Counter(r for s, r in ranked if s == top).most_common(1)[0][0]

    def draft(self, item, unit=""):
        """A built name for an item with no existing product, and the closest names."""
        brand, short = self.brand_match(item)
        if not brand:
            return "", []
        size, pack, fl = size_of(item), pack_of(item), flags(item)
        words = strain_tokens(item, f"{brand} {short}", joiners=True)
        while words and words[0] in ("&", "x"):
            words = words[1:]
        while words and words[-1] in ("&", "x"):
            words = words[:-1]
        strain = self._spell(words, brand)
        # Loose flower comes in by weight (453 g, 2 lb), not by the piece, and is entered
        # as BULK | Brand | Strain.
        if str(unit).lower() in ("g", "lb", "lbs", "oz", "kg") and not size \
                and (fl[1] in ("flower", "") or "flower" in str(item).lower()):
            return f"BULK | {brand} | {strain}", []
        desc = self.descriptor(brand, size, pack, fl, item)
        if not desc:
            base = {"preroll": "Preroll", "vape": "Cart", "edible": "Edible", "concentrate": "", "flower": "Bag"}.get(fl[1], "")
            if fl[0] and fl[1] == "preroll":
                base = "Infused Preroll"
            desc = base + (f" {pack}PK" if pack and fl[1] == "preroll" and pack > 5 else "")
        has_size = bool(size) and re.search(r"(?<![\d.])" + re.escape(size) + r"\b", desc, re.I)
        tail = desc if has_size else (size + " " + desc).strip()
        name = f"{brand} | {strain} | {tail}".replace("  ", " ")
        # Same brand, same strain: the products people will recognise.
        near = [p["name"] for p in self.by_brand[_key(brand)]
                if strain and _fuzzy_set_eq(strain_tokens(strain, brand), strain_tokens(p["strain"], brand))][:3]
        return name, near


def _short(a):
    return a.upper() if len(a) <= 3 else a.title()


def suggest(item, catalog, memory=None, unit=""):
    """{'name', 'status', 'note', 'near'} for one manifest item.

    `memory` maps key(item) -> the Dutchie name somebody approved for that exact
    wording. A brand read from an abbreviation ("CC") is never trusted as exact:
    the name comes back as a suggestion with the brand spelled out."""
    mem = (memory or {}).get(_key(item))
    if mem:
        return {"name": mem, "status": "exact", "note": "Approved before", "near": []}
    brand, fits, short = catalog.find(item)
    read = f"{_short(short)} read as {brand}. " if short else ""
    if len(fits) == 1 and not short:
        return {"name": fits[0]["name"], "status": "exact", "note": "Already in Dutchie", "near": []}
    if fits:
        note = ("More than one Dutchie product fits. Pick the right one." if len(fits) > 1
                else "Already in Dutchie. Check the brand is the right one.")
        return {"name": fits[0]["name"], "status": "suggested", "near": [p["name"] for p in fits[:3]],
                "note": read + note}
    name, near = catalog.draft(item, unit)
    if name:
        return {"name": name, "status": "suggested", "near": near,
                "note": read + "Built from how this brand's other products are named. Check it."}
    return {"name": "", "status": "none", "near": [],
            "note": "Brand not recognised. Type the Dutchie name."}


def learn_aliases(memory):
    """{abbreviation: brand} read from approved names: "cc gelato 1g preroll" approved as
    "Common Citizen | Gelato | 1G Preroll" teaches that CC is Common Citizen. Only the
    one or two letters-only words ahead of the strain count, and only when the item
    doesn't already spell the brand out."""
    votes = defaultdict(Counter)
    for item_key, name in (memory or {}).items():
        parts = [p.strip() for p in str(name).split(" | ")]
        if len(parts) != 3 or parts[0].lower() in _SKIP_BRANDS:
            continue
        brand, strain = parts[0], _tokens(parts[1])
        words = _tokens(item_key)
        if not strain or strain[0] not in words or f" {_key(brand)} " in f" {' '.join(words)} ":
            continue
        short = [w for w in words[:words.index(strain[0])] if w.isalpha() and w not in _GENERIC]
        if 1 <= len(short) <= 2 and len(" ".join(short)) >= 2:
            votes[" ".join(short)][brand] += 1
    return {a: c.most_common(1)[0][0] for a, c in votes.items()}


# ── what people approved, kept so the same wording is exact next time ─────────
TABLE = "transfer_names"


def memory_load(db):
    """({key(item): Dutchie name}, error or None). The error is shown, never fatal."""
    if db is None:
        return {}, "no Supabase connection"
    try:
        data = db.table(TABLE).select("item_key,name").limit(5000).execute().data or []
    except Exception as e:                                   # noqa: BLE001
        return {}, str(e)
    return {r["item_key"]: r["name"] for r in data}, None


def memory_save(db, entries):
    """Remember approved names. entries: [(manifest item, Dutchie name, sender)]."""
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    rows = [{"item_key": _key(i), "item": i[:300], "name": n[:200], "sender": (s or "")[:120],
             "updated_at": now} for i, n, s in entries if _key(i) and n]
    if rows:
        db.table(TABLE).upsert(rows, on_conflict="item_key").execute()
