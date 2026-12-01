"""Layout for the 2 x 5 preroll shelf tags (3.5" and 4"), laid out from the frame.

A Burton budtender wrote in (Dec 2026): "the Sales Bubble interrupts the border
and the way that the text is displayed is a little wonky and not centered or
easy to read." What she was seeing, and what this module does instead:

* The text boxes baked into the six templates don't sit square in the printed
  frames. On hybrid art they are up to 6pt right of the frame's centre, and some
  THC and price boxes run into the frame, so the bottom row sat on the border.
  Every box is now placed from the tag's own frame (combine_tags.CELL_CACHE):
  brand and strain centred on the frame, the bottom row clear of it.
* Each box sized its own text, so one brand line was smaller than the next and a
  long strain shrank to half the size of a short one. Brand lines and the THC /
  price row now get one size per sheet. Strain names stay as big as they were
  (up to 30pt); a name may shrink a little to stay on one line, and one longer
  than that goes on two lines at full size instead of shrinking to half.
* The bubble sat in the gap between two boxes of different widths, wherever that
  fell. It is now centred on the tag, level with the THC and price. Where a
  struck-out old price leaves no room, every bubble on that sheet moves by the
  same amount, so they still line up down the page.
* "BUY 5 / 15% OFF" (the standing bulk deal, ~70% of preroll tags) was two lines
  of about 9pt. Stacked bubbles are now taller with bigger text.
* A sale price was redrawn in Helvetica, narrower than the Paralucent prices
  beside it. The new price now goes in the price box like any other price, and
  the struck-out old price sits small above it. Beside it (as before) it left
  no room to centre the bubble without shrinking every price on the sheet.
* THC reads "26%", not "26 %" (Paralucent's % is already wide).
* A bar in the strain's colour runs under the brand line, as on the hook tags.

Wording never changes: brand, strain, THC number, prices and deal text are the
same strings as before, only placed and sized differently.

Hook tags and split (two-strain) tags don't come through here.
"""
import os
import re
import subprocess

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DictionaryObject, FloatObject,
                           NameObject, NumberObject, TextStringObject)
from reportlab.pdfbase.pdfmetrics import stringWidth

import combine_tags
import preroll_tags as pt
import sale_badges as sb

FAMILY = {
    "Sativa_Prerolls.pdf": "3.5", "Hybrid_Prerolls.pdf": "3.5", "Indica_Prerolls.pdf": "3.5",
    "Sativa_Prerolls_4in.pdf": "4", "Hybrid_Prerolls_4in.pdf": "4", "Indica_Prerolls_4in.pdf": "4",
}

# From the tag cell (the outside of the printed frame) to just inside the frame,
# measured on all six templates: 6.7-9.6pt, so these clear every one of them.
FRAME_SIDE, FRAME_TOP, FRAME_BOTTOM = 9.5, 8.5, 8.5
PAD = 5.0            # text never closer than this to the inside of the frame

# Vertical bands, from the inside of the frame.
ROW_Y = 17.0         # centre of the THC / bubble / price row, above the bottom
BRAND_Y = 14.0       # centre of the brand line, below the top
ROW_TOP = 33.0       # the strain may come down to here (above the bottom) ...
BRAND_FLOOR = 31.0   # ... and up to here (below the top), clear of the brand bar

# A bar in the strain's colour under the brand line, as on the hook tags (Chad,
# Dec 2026). Full text width, at the same height on every tag of a sheet.
BAR = 4.0            # thickness
BAR_GAP = 4.0        # from the bottom of the brand line's capitals

BRAND_MAX = 22.0     # short brand lines were up to 22.6pt before
BRAND_SHARED = 15.0  # only brand lines that fit at this size set the sheet's size;
                     # a longer one shrinks on its own rather than shrinking them all
STRAIN_MAX = 30.0    # the old templates' own ceiling (0.62 x a 48.8pt box)
ONE_LINE = 0.80      # a name shrinks to 80% of that to stay on one line; past
                     # that it goes on two lines at full size
ROW_MAX = 25.4       # the old shared THC/price size (0.8 x a 31.7pt box)
ROW_MIN = 20.0       # a sheet never drops below this for one crowded tag
GAP = 6.0            # between the bubble and the THC or price
LINE_GAP = 0.30      # between two strain lines, as a share of the size

# Bubbles (Helvetica-Bold, as before). One line keeps the approved hook size.
BADGE_H, BADGE_TEXT, BADGE_MIN_W = sb.BADGE_H, sb.BADGE_TEXT, sb.BADGE_W
TIER_H, TIER_TEXT = 28.0, 11.5
OLD_PRICE = 0.42     # struck-out old price, as a share of the price size ...
OLD_GAP = 2.0        # ... sitting this far above the top of the new price's '$'
OLD_ROOM = 7.0       # and the strain band starts this much higher on those tags

# Paralucent-Heavy, measured from pdftk's output: capitals are 0.636 of the size
# tall, and in a box at least 1.55 x the size tall the capitals' centre sits
# 0.142 x size below the box's centre. Boxes are made 1.6 x the size.
CAP = 0.636
DOLLAR = 0.74        # the top of '$', which rises above the capitals
SINK = 0.142
BOX_H = 1.6
TEXT_PAD = 2.0       # pdftk's own inset at each side of a box


def handles(template_path):
    return os.path.basename(template_path) in FAMILY


# ── geometry ─────────────────────────────────────────────────────────────────
def inner_boxes(template_path):
    """slot -> (x0, y0, x1, y1): the white inside of each printed frame."""
    cells = combine_tags.tag_cells(template_path)
    return {s: (c[0] + FRAME_SIDE, c[1] + FRAME_BOTTOM, c[2] - FRAME_SIDE, c[3] - FRAME_TOP)
            for s, c in cells.items()}


def _family_width(family):
    """The narrowest text width of any tag in a size family, so a sheet that mixes
    strain types picks the same sizes in every one of its templates."""
    ws = []
    for name, fam in FAMILY.items():
        if fam == family:
            ws += [b[2] - b[0] - 2 * PAD for b in inner_boxes(name).values()]
    return min(ws)


# ── text measuring ───────────────────────────────────────────────────────────
_FONT = {}


def _em(text, template_path):
    """Width of text in Paralucent-Heavy, in ems."""
    key = FAMILY.get(os.path.basename(template_path), "x")
    if key not in _FONT:
        _FONT[key] = pt._load_font_widths(template_path)
    return pt._text_width_units(text, _FONT[key]) / 1000.0 if text else 0.0


def thc_text(thc):
    """'26 %' -> '26%'. Only the space goes; the number is untouched."""
    return re.sub(r"\s+%", "%", str(thc or "").strip())


def _deal_lines(deal):
    if not deal:
        return []
    if deal.get("tiers"):
        return [sb.normalize(t) for t in deal["tiers"] if t]
    if deal.get("badge"):
        return [sb.normalize(deal["badge"])]
    return []


def _markdown(deal):
    if deal and deal.get("was") and deal.get("now"):
        return sb.normalize(deal["was"]), sb.normalize(deal["now"])
    return None


def _bubble(deal):
    """(lines, width, height, text size) of a row's bubble, or None."""
    lines = _deal_lines(deal)
    if not lines:
        return None
    if len(lines) > 1:
        size, h = TIER_TEXT, TIER_H
    else:
        size, h = BADGE_TEXT, BADGE_H
    w = max(BADGE_MIN_W, max(stringWidth(t, sb.FONT, size) for t in lines) + 12)
    return lines, w, h, size


def _split(strain, tpl):
    """The two-line split of a strain that makes its longer line shortest."""
    words = strain.split()
    if len(words) < 2:
        return None
    best = None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        w = max(_em(a, tpl), _em(b, tpl))
        if best is None or w < best[0]:
            best = (w, a, b)
    return best


# ── the sheet plan ───────────────────────────────────────────────────────────
def plan(template_path, size_rows):
    """Sizes and line breaks for one sheet, from every row on it (all strain
    types). Depends only on the rows and the size family, so each template of a
    mixed sheet gets the same answer."""
    fam = FAMILY[os.path.basename(template_path)]
    W = _family_width(fam)
    rows = [r for r in size_rows if r]
    tpl = template_path

    # brand: one size, small enough for nearly every brand line on the sheet
    fits = [W / _em(r.get("brand", ""), tpl) for r in rows if r.get("brand")]
    brand = min([BRAND_MAX] + [f for f in fits if f >= BRAND_SHARED])

    # THC / price row: one size that fits THC + bubble + price on every tag
    row = ROW_MAX
    for r in rows:
        row = min(row, max(ROW_MIN, _row_fit(r, W, tpl)))

    # where the bubbles go: centred, unless an old price needs the room, in
    # which case every bubble on the sheet moves by the same amount
    lo, hi = -W, W
    for r in rows:
        iv = _bubble_room(r, row, W, tpl)
        if iv:
            lo, hi = max(lo, iv[0]), min(hi, iv[1])
    shift = 0.0 if lo <= 0 <= hi else (lo if lo > 0 else hi) if lo <= hi else None
    return {"family": fam, "brand": brand, "row": row, "shift": shift}


def _row_parts(r, s, tpl):
    """(THC width, price width) at row size s. A struck-out old price sits
    above the new one, so the new price alone is what takes room in the row."""
    thc = _em(thc_text(r.get("thc")), tpl) * s
    md = _markdown(r.get("deal"))
    price = _em(md[1] if md else r.get("price", ""), tpl) * s
    return thc, price


def _row_fit(r, W, tpl):
    """Largest row size at which this tag's THC, bubble and price all fit with
    the bubble dead centre; failing that (never at a size under ROW_MIN), the
    largest at which they fit at all, with the bubble moved off centre."""
    b = _bubble(r.get("deal"))
    thc, price = _row_parts(r, 1.0, tpl)        # widths per point of size
    if not b:
        return (W - GAP) / max(0.01, thc + price)
    centred = (W / 2 - GAP - b[1] / 2) / max(0.01, thc, price)
    if centred >= ROW_MIN:
        return centred
    return (W - b[1] - 2 * GAP) / max(0.01, thc + price)


def _bubble_room(r, s, W, tpl):
    """Where this tag's bubble centre may go, relative to the tag's centre."""
    b = _bubble(r.get("deal"))
    if not b:
        return None
    thc, price = _row_parts(r, s, tpl)
    return (-W / 2 + thc + GAP + b[1] / 2, W / 2 - price - GAP - b[1] / 2)


def slot_layout(template_path, slot, row, p):
    """Everything placed for one tag: field boxes, values and the overlay."""
    box = inner_boxes(template_path)[slot]
    x0, y0, x1, y1 = box[0] + PAD, box[1], box[2] - PAD, box[3]
    W, cx = x1 - x0, (x0 + x1) / 2
    tpl = template_path
    out = {"fields": {}, "values": {}, "extra": []}

    def text_box(yc, size, xa=x0, xb=x1):
        h = BOX_H * size
        yb = yc + SINK * size
        return (xa - TEXT_PAD, yb - h / 2, xb + TEXT_PAD, yb + h / 2)

    if not row:
        return out
    brand = row.get("brand", "") or ""
    bsize = min(p["brand"], W / _em(brand, tpl)) if brand else p["brand"]
    out["fields"]["brand"] = (text_box(y1 - BRAND_Y, bsize), bsize, 1)
    out["values"]["brand"] = brand
    bar_top = y1 - BRAND_Y - CAP * p["brand"] / 2 - BAR_GAP
    out["bar"] = (x0, bar_top - BAR, x1 - x0, BAR)

    # strain, centred in the band between the brand line and the bottom row
    strain = row.get("strain", "") or ""
    zb, zt = y0 + ROW_TOP, y1 - BRAND_FLOOR
    if _markdown(row.get("deal")):
        zb += OLD_ROOM
    zc = (zb + zt) / 2
    ssize = STRAIN_MAX
    one_fit = W / _em(strain, tpl) if strain else ssize
    two = _split(strain, tpl) if strain and one_fit < ssize * ONE_LINE else None
    if two and min(W / two[0], (zt - zb) / (CAP * (2 + LINE_GAP))) > one_fit:
        size2 = min(ssize, W / two[0], (zt - zb) / (CAP * (2 + LINE_GAP)))
        step = CAP * size2 * (1 + LINE_GAP)
        out["fields"]["strain"] = (text_box(zc + step / 2, size2), size2, 1)
        out["values"]["strain"] = two[1]
        out["extra"].append(("strain2", text_box(zc - step / 2, size2), size2, 1, two[2]))
    else:
        size1 = min(ssize, one_fit)
        out["fields"]["strain"] = (text_box(zc, size1), size1, 1)
        out["values"]["strain"] = strain

    # bottom row
    rc = y0 + ROW_Y
    s = min(p["row"], max(1.0, _row_fit(row, W, tpl)))
    deal = row.get("deal")
    md = _markdown(deal)
    thc = thc_text(row.get("thc"))
    out["fields"]["thc"] = (text_box(rc, s), s, 0)
    out["values"]["thc"] = thc
    price = md[1] if md else (row.get("price", "") or "")
    out["fields"]["price"] = (text_box(rc, s), s, 2)
    out["values"]["price"] = price
    base = rc - CAP * s / 2                     # the THC and price baseline
    over = {"baseline": base, "row_c": rc, "size": s}
    if md:                                      # small, struck, right above the price
        osz = s * OLD_PRICE
        over["old"] = (md[0], x1, base + DOLLAR * s + OLD_GAP, osz)
    b = _bubble(deal)
    if b:
        lines, bw, bh, bsz = b
        lo, hi = _bubble_room(row, s, W, tpl)
        want = p["shift"] if p["shift"] is not None else 0.0
        bx = min(max(want, lo), hi) if lo <= hi else (lo + hi) / 2
        if lo > hi:                             # no room at all: narrow the bubble
            bw = max(30.0, bw - (lo - hi))
        over["bubble"] = (lines, cx + bx, rc, bw, bh, bsz)
        # same colours as sale_badges.draw_deal: shelf colour, violet for the
        # standing bulk deals, red for this week's sale
        shelf = sb.SHELF_STYLES.get(deal.get("shelf"))
        over["style"] = shelf or ((sb.BULK_FILL, sb.BULK_INK, None) if deal.get("bulk")
                                  else (sb.RED, (1, 1, 1), None))
    out["overlay"] = over
    return out


# ── filling and drawing ──────────────────────────────────────────────────────
def _set(o, rect, size, q):
    o[NameObject("/Rect")] = ArrayObject([FloatObject(round(v, 2)) for v in rect])
    o[NameObject("/DA")] = TextStringObject(f"/Paralucent-Heavy {size:.2f} Tf 0 g")
    o[NameObject("/Q")] = NumberObject(q)


def fill(template_path, page_rows, tmpdir, tag, size_rows=None, guides=True):
    """Fill one sheet of a preroll template. Returns the finished page's path."""
    sm = pt.build_slot_map(template_path)
    n = max(sm) if sm else 0
    p = plan(template_path, size_rows if size_rows is not None else page_rows)
    layouts = {s: slot_layout(template_path, s,
                              page_rows[s - 1] if s - 1 < len(page_rows) else None, p)
               for s in range(1, n + 1)}

    writer = PdfWriter()
    writer.append(PdfReader(template_path))
    page = writer.pages[0]
    by_name = {}
    for a in page.get("/Annots", []):
        o = a.get_object()
        if o.get("/T"):
            by_name[str(o["/T"])] = o
    values = {}
    for s in range(1, n + 1):
        lay = layouts[s]
        for key in ("brand", "strain", "thc", "price"):
            fn = sm.get(s, {}).get(key)
            if not fn:
                continue
            values[fn] = lay["values"].get(key, "")
            if key in lay["fields"] and fn in by_name:
                _set(by_name[fn], *lay["fields"][key])
        for name, rect, size, q, text in lay["extra"]:
            fn = f"zl{s}_{name}"
            ref = _new_field(writer, page, fn, rect, size, q)
            page["/Annots"].append(ref)
            writer._root_object["/AcroForm"]["/Fields"].append(ref)
            values[fn] = text
    sized = os.path.join(tmpdir, f"tmpl_{tag}.pdf")
    with open(sized, "wb") as f:
        writer.write(f)

    fdf = os.path.join(tmpdir, f"{tag}.fdf")
    entries = [f"<</T ({pt._esc(k)})/V ({pt._esc(v)})>>" for k, v in values.items()]
    with open(fdf, "w", encoding="latin-1") as f:
        f.write("%FDF-1.2\n1 0 obj\n<< /FDF << /Fields [\n" + "\n".join(entries)
                + "\n] >> >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n")
    out = os.path.join(tmpdir, f"{tag}.pdf")
    r = subprocess.run([pt.PDFTK, sized, "fill_form", fdf, "output", out, "flatten"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"pdftk fill failed: {r.stderr.strip()}")
    pt._strip_markup(out)
    return _finish(template_path, out, layouts, tmpdir, tag, guides)


def _new_field(writer, page, name, rect, size, q):
    d = DictionaryObject({
        NameObject("/FT"): NameObject("/Tx"),
        NameObject("/Subtype"): NameObject("/Widget"),
        NameObject("/T"): TextStringObject(name),
        NameObject("/V"): TextStringObject(""),
        NameObject("/F"): NumberObject(4),
        NameObject("/P"): page.indirect_reference,
    })
    _set(d, rect, size, q)
    return writer._add_object(d)


def _finish(template_path, filled, layouts, tmpdir, tag, guides=True):
    """Cut guides, brand bars, bubbles and struck-out old prices over the filled
    sheet."""
    import io

    from reportlab.pdfgen import canvas

    from build_dual import TYPE_COLOR          # the split tags' strain colours

    # one template per strain type, so its name says the colour
    bar_colour = TYPE_COLOR[os.path.basename(template_path).split("_")[0].lower()]
    reader = PdfReader(filled)
    pg = reader.pages[0]
    pw, ph = float(pg.mediabox[2]), float(pg.mediabox[3])
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(pw, ph))
    if guides:
        sb.draw_cut_guides(c, combine_tags.tag_cells(template_path), pw, ph)
    for s, lay in layouts.items():
        if "bar" in lay:
            bx, by, bw, bh = lay["bar"]
            c.setFillColorRGB(*bar_colour)
            c.roundRect(bx, by, bw, bh, bh / 2, fill=1, stroke=0)
        over = lay.get("overlay") or {}
        if "old" in over:
            was, right, base, osz = over["old"]
            w = stringWidth(was, sb.FONT, osz)
            c.setFillColorRGB(*sb.GREY)
            c.setFont(sb.FONT, osz)
            c.drawRightString(right, base, was)
            c.setStrokeColorRGB(*sb.RED)
            c.setLineWidth(1.0)
            ly = base + osz * 0.33
            c.line(right - w - 1, ly, right + 1, ly)
        if "bubble" in over:
            lines, bx, by, bw, bh, bsz = over["bubble"]
            _draw_bubble(c, lines, bx, by, bw, bh, bsz, over.get("style"))
    c.save()
    buf.seek(0)
    writer = PdfWriter()
    writer.append(reader)
    writer.pages[0].merge_page(PdfReader(buf).pages[0])
    out = os.path.join(tmpdir, f"{tag}_deals.pdf")
    with open(out, "wb") as f:
        writer.write(f)
    return out


def _draw_bubble(c, lines, cx, cy, w, h, size, style):
    fill, ink, outline = style or (sb.RED, (1, 1, 1), None)
    c.setFillColorRGB(*fill)
    if outline:
        c.setStrokeColorRGB(*outline)
        c.setLineWidth(0.9)
    c.roundRect(cx - w / 2, cy - h / 2, w, h, 4, fill=1, stroke=1 if outline else 0)
    c.setFillColorRGB(*ink)
    size = min(min(size, _fit(t, w - 8, size)) for t in lines)
    c.setFont(sb.FONT, size)
    if len(lines) == 1:
        c.drawCentredString(cx, cy - size * 0.36, lines[0])
        return
    step = size * 1.15
    top = cy + step * (len(lines) - 1) / 2
    for i, t in enumerate(lines):
        c.drawCentredString(cx, top - i * step - size * 0.36, t)


def _fit(text, max_w, size, min_size=6.0):
    while size > min_size and stringWidth(text, sb.FONT, size) > max_w:
        size -= 0.25
    return size
