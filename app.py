import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import os, json, requests, re, subprocess, tempfile, shutil, random, hashlib
from urllib.parse import quote_plus
from datetime import date, datetime, timezone
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from io import BytesIO
from collections import defaultdict

try:
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject
    PYPDF_AVAILABLE = True
except ImportError:
    PYPDF_AVAILABLE = False

try:
    from supabase import create_client
    SUPABASE_AVAILABLE = True
except ImportError:
    SUPABASE_AVAILABLE = False

try:
    from crossword_data import get_flat_word_list
    from crossword_gen import generate_crossword
    CROSSWORD_AVAILABLE = True
except ImportError:
    CROSSWORD_AVAILABLE = False

try:
    from hangman_data import get_hangman_entries
    HANGMAN_AVAILABLE = True
except ImportError:
    HANGMAN_AVAILABLE = False

try:
    import preroll_tags
    PREROLL_AVAILABLE = True
except ImportError:
    PREROLL_AVAILABLE = False

try:
    import combine_tags
    COMBINE_AVAILABLE = True
except ImportError:
    COMBINE_AVAILABLE = False

try:
    import build_dual
    DUAL_AVAILABLE = True
except ImportError:
    DUAL_AVAILABLE = False

import aging
import balance_report
import break_store
import shell
import studio
import live_stock
import stock_filter
import strain_cache
from types import SimpleNamespace
import support
import transfer_names
import transfer_scan
import usage
import ziggy
import terp_match

try:
    import deal_store
    DEAL_STORE_AVAILABLE = True
except ImportError:
    DEAL_STORE_AVAILABLE = False

try:
    import deals as deals_mod
    DEALS_AVAILABLE = True
except ImportError:
    DEALS_AVAILABLE = False


def _fresh_local_modules():
    """Reload this repo's own modules when their file is newer than the copy
    in memory.

    Streamlit Cloud pulls a merge and re-runs app.py, but the process can keep
    the modules it imported before. On 2026-10-21 that left the new app.py
    calling deals.upload_types() on the old deals.py, and every tag page failed
    with AttributeError until the app was rebooted. The first run in a process
    reloads each module once, since it cannot tell how old its copy is; after
    that only a changed file is reloaded. Leaf modules come first, so a module
    is never reloaded on top of a stale one it imports.
    """
    import importlib
    import sys
    for name in ("live_stock", "stock_filter", "aging", "deals", "deal_store", "sale_badges", "preroll_layout", "preroll_tags", "combine_tags",
                 "build_dual", "build_split", "break_store", "naming", "manifest_store", "scan_store", "strain_cache", "transfer_names", "transfer_scan", "support", "shell", "ziggy", "whats_new", "usage", "studio",
                 "terp_match", "crossword_data", "crossword_gen", "hangman_data"):
        mod = sys.modules.get(name)
        path = getattr(mod, "__file__", None)
        if not path:
            continue
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if getattr(mod, "_zb_mtime", None) != mtime:   # changed, or first look
            importlib.reload(mod)                       # reload keeps _zb_mtime
            mod._zb_mtime = mtime


_fresh_local_modules()

# The sidebar is the navigation now, so it has to start open — the app
# defaulted to collapsed back when everything lived in tabs.
st.set_page_config(page_title="ZiggyBot", page_icon="⚡", layout="wide",
                   initial_sidebar_state="expanded")

# ── Supabase client ───────────────────────────────────────────────────────────
def supabase_creds():
    """(url, key) from the secrets, cleaned up, or (None, None)."""
    try:
        url = st.secrets["SUPABASE_URL"]
        key = st.secrets["SUPABASE_KEY"]
    except (KeyError, FileNotFoundError):
        return None, None
    # Normalise the URL: the client appends /rest/v1/... itself, so the secret
    # must be the bare project origin. Strip whitespace, trailing slashes, and any
    # accidentally-included path (e.g. a pasted /rest/v1) that would corrupt the
    # request path and trigger PostgREST PGRST125 "Invalid path" errors.
    url = (url or "").strip()
    for suffix in ("/rest/v1", "/rest"):
        if url.rstrip("/").endswith(suffix):
            url = url.rstrip("/")[: -len(suffix)]
    url = url.rstrip("/")
    key = (key or "").strip()
    return (url, key) if url and key else (None, None)


@st.cache_resource
def init_supabase():
    if not SUPABASE_AVAILABLE:
        return None
    url, key = supabase_creds()
    if not url:
        return None
    try:
        return create_client(url, key)
    except Exception:
        return None

# ── AI helpers ────────────────────────────────────────────────────────────────
# Groq retired its Llama models (Nov 2026); gpt-oss-120b is the strongest it still offers.
GROQ_MODEL = "openai/gpt-oss-120b"


def _plain(data):
    """Profile values as plain text: the model sometimes answers a field with a
    list or a dict, which would print on the card with brackets."""
    def one(v):
        if isinstance(v, list):
            return ", ".join(one(x) for x in v)
        if isinstance(v, dict):
            return "; ".join(f"{k}: {one(x)}" for k, x in v.items())
        return str(v)
    return {k: (v if k.startswith("_") else one(v)) for k, v in data.items()}


def generate_strain_profile(groq_key, strain_name, brand=""):
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"}
    system = ("You are a highly accurate cannabis strain database for a retail dispensary. "
              "Provide the most widely accepted genetic lineage, terpenes, flavor, and effects. "
              "Different brands sometimes sell different genetics under the same strain name, so "
              "when a brand is given, prioritize that brand's specific product. "
              "If unrecognizable, output 'Unknown strain, please check Google' for lineage. "
              "Output clean JSON. Keys: classification, lineage, terpenes, flavor, effects, cannabinoids.")
    target = f'Target Strain: {strain_name}' + (f'\nBrand: {brand}' if brand else "")
    payload = {"model": GROQ_MODEL,
               "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": target}],
               "temperature": 0.1}
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=12)
        if r.status_code == 200:
            c = r.json()['choices'][0]['message']['content'].strip()
            if "{" in c and "}" in c:
                c = c[c.find("{"):c.rfind("}") + 1]
            return _plain(json.loads(c))
    except Exception as e:
        return {"error": str(e)}
    return {"classification": "HYBRID", "lineage": "N/A", "terpenes": "N/A",
            "flavor": "N/A", "effects": "N/A", "cannabinoids": "N/A"}

def generate_strain_profile_grounded(gemini_key, strain_name, model=None, use_search=True, brand=""):
    """Pull a strain profile from Gemini. With use_search=True it grounds the
    answer in live Google Search (paid feature); with use_search=False it uses
    the model alone (free tier). An optional brand narrows the search, since
    different brands sell different genetics under the same strain name. Returns
    the Groq-style JSON shape, plus an optional '_sources' list when grounded.
    On failure returns {'error': ...}."""
    model = model or "gemini-2.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": (gemini_key or "").strip(), "Content-Type": "application/json"}
    who = f' sold by the Michigan cannabis brand "{brand}"' if brand else ""
    if brand:
        searches = (f'Run several searches, for example: "{brand} {strain_name}", '
                    f'"{brand} {strain_name} strain", "{brand} {strain_name} dutchie" and '
                    f'"{brand} {strain_name} lineage". Prefer the brand\'s own site and its '
                    f'dispensary menu listings (Dutchie, Weedmaps, Leafly, Jane), then reviews. '
                    f'Different brands sell different genetics under the same name, and a short '
                    f'name like "{strain_name}" can also be a nickname or number in the brand\'s '
                    f'lineup (for example "#2" of a named line): use only sources about the '
                    f'"{brand}" product and ignore other products with the same name.')
    else:
        searches = (f'Run several searches, for example: "{strain_name} strain", '
                    f'"{strain_name} strain lineage" and "{strain_name} strain terpenes". Prefer '
                    f'Leafly, Weedmaps, breeder sites and dispensary menus.')
    prompt = (
        f'Use Google Search to find an accurate profile of the cannabis strain '
        f'"{strain_name}"{who}. {searches} '
        f'Return ONLY a compact JSON object (no markdown, no commentary) with exactly these keys: '
        f'"classification" (Sativa, Indica, or Hybrid, noting dominance if applicable), '
        f'"lineage" (parent strains / cross; if sources only say what it is related to or '
        f'part of, say that instead), '
        f'"terpenes" (dominant terpenes), '
        f'"flavor" (taste & aroma), '
        f'"cannabinoids" (typical THC range across the listings found, not one batch), '
        f'"effects" (commonly reported effects, one short sentence), '
        f'"common_type" (Indica, Sativa or Hybrid: what most strain databases such as Leafly say)'
        + (f', "brand_type" (Indica, Sativa or Hybrid exactly as "{brand}" itself labels THIS '
           f'product on its own website, its packaging photos or its own menu listings; write '
           f'"Not listed" if no page from or about the brand says, and never fill it in from '
           f'general strain databases), "brand_type_source" (the website or page where that label '
           f'was found, or "")' if brand else "")
        + '. Write "Not listed" for a field no source covers. Set "lineage" to "Unknown strain" '
        'only if nothing at all can be found about this strain.'
    )
    payload = {"contents": [{"parts": [{"text": prompt}]}],
               "generationConfig": {"temperature": 0.1}}
    if use_search:
        payload["tools"] = [{"google_search": {}}]
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=45)
        if r.status_code != 200:
            detail = ""
            try:
                detail = (r.json().get("error", {}) or {}).get("message", "")
            except Exception:
                detail = r.text[:300]
            return {"error": f"HTTP {r.status_code} ({model}): {detail or r.reason}"}
        cand = (r.json().get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", [])).strip()
        if not text:
            fr = cand.get("finishReason", "no text returned")
            return {"error": f"Empty response (finishReason={fr})"}
        raw = text
        if "{" in text and "}" in text:
            text = text[text.find("{"):text.rfind("}") + 1]
        try:
            data = json.loads(text)
        except Exception:
            return {"error": f"Could not parse JSON from model. Got: {raw[:200]}"}
        sources = []
        for ch in (cand.get("groundingMetadata", {}).get("groundingChunks", []) or []):
            w = ch.get("web", {}) or {}
            if w.get("uri"):
                sources.append({"title": str(w.get("title", "") or "")[:80], "uri": w["uri"]})
        data = _plain(data)
        seen = set()
        sources = [x for x in sources if not (x["title"] in seen or seen.add(x["title"]))]
        if sources:
            data["_sources"] = sources[:4]
        return data
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


# The second model tried for a live Google lookup when the first fails (its
# monthly search quota ran out, or it timed out).
GEMINI_BACKUP = "gemini-2.5-flash"


@st.cache_resource
def _models_spent():
    """{model: day} for each Gemini model whose free daily allowance came back
    exhausted (429): it is not asked again that day, since every refused call
    still counts against the project."""
    return {}


@st.cache_resource
def _strain_memory():
    """Good live lookups, shared by every store for a week: the same strain is
    looked up again and again, and each search uses up Google's quota."""
    return {}


def lookup_strain(strain, brand, gem_key, gmodel, groq_key):
    """(profile, mode, problem). Tries live Google Search on the set model, then
    on GEMINI_BACKUP, then Gemini without search, then Groq, so a lookup never
    comes back empty. mode: grounded, gemini or groq."""
    import time
    key = (strain.strip().lower(), (brand or "").strip().lower(), "types-v2")
    mem = _strain_memory()
    hit = mem.get(key)
    if hit and time.time() - hit[0] < 7 * 86400:
        return hit[1], "grounded", ""
    saved = strain_cache.load(init_supabase(), strain, brand)     # survives restarts, all stores
    if saved:
        mem[key] = (time.time(), saved)
        return saved, "grounded", ""
    problems = []
    if gem_key:
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo("America/Los_Angeles")).date()   # Google resets at midnight Pacific
        spent = _models_spent()
        # gemini-2.5-flash first: it is the one model that still has a free allowance.
        for m in dict.fromkeys([GEMINI_BACKUP, gmodel or GEMINI_BACKUP]):
            if spent.get(m) == today:
                problems.append(f"{m}: skipped, its free quota ran out earlier today (429)")
                continue
            g = generate_strain_profile_grounded(gem_key, strain, m, use_search=True, brand=brand)
            if "error" not in g:
                mem[key] = (time.time(), g)
                strain_cache.save(init_supabase(), strain, brand, g)
                return g, "grounded", ""
            if "HTTP 429" in g["error"]:
                spent[m] = today
            problems.append(g["error"])
        if spent.get(GEMINI_BACKUP) != today:        # same allowance: don't spend a refused call
            g = generate_strain_profile_grounded(gem_key, strain, GEMINI_BACKUP, use_search=False, brand=brand)
            if "error" not in g:
                return g, "gemini", "\n".join(problems)
            if "HTTP 429" in g["error"]:
                spent[GEMINI_BACKUP] = today
            problems.append(g["error"])
    return generate_strain_profile(groq_key, strain, brand), "groq", "\n".join(problems)


def _in_store(strain, brand):
    """This store's own Dutchie listings for the strain (and brand): [(product,
    type, THC)]. Dutchie's numbers are the ones on the package, so they come
    before anything found online."""
    import re
    store = studio.context().get("store")
    got = live_stock.pin(init_supabase(), store, "strain_live_pin") if store else None
    if not got:
        return store, []
    df = got[0]
    want = re.compile(r"(?<![a-z0-9])" + re.escape(strain.strip().lower()) + r"(?![a-z0-9])")
    out = {}
    for _, r in df.iterrows():
        name = str(r.get("Product", ""))
        parts = [x.strip().lower() for x in name.split("|")]
        if not any(want.search(x) for x in (parts[1:] or parts)):
            continue
        if brand and brand.strip().lower() not in name.lower():
            continue
        out.setdefault(name, (name, str(r.get("Strain", "") or ""), str(r.get("THC", "") or "")))
    return store, list(out.values())[:8]


def get_compound_profile(api_key, compound_name):
    """A short profile of a cannabinoid for the Cannabinoid Encyclopedia."""
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    system = "You are an advanced cannabinoid science database. Output JSON. Keys: status, primary_effects, medical_benefits, customer_pitch."
    payload = {"model": GROQ_MODEL,
               "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": f"Profile for: {compound_name}"}],
               "temperature": 0.1}
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=10)
        if r.status_code == 200:
            c = r.json()['choices'][0]['message']['content'].strip()
            if "{" in c and "}" in c:
                c = c[c.find("{"):c.rfind("}") + 1]
            return _plain(json.loads(c))
        return {"error": f"Status {r.status_code}"}
    except Exception as e:
        return {"error": str(e)}

def build_aging_pdf(groups, summary, today_date):
    """Print-ready aging-stock watch list: one line per aged Metrc package,
    grouped by category, oldest first. `groups` is aging.watch_list()."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter,
                            rightMargin=30, leftMargin=30, topMargin=40, bottomMargin=40)
    styles = getSampleStyleSheet()
    ts = ParagraphStyle('T', parent=styles['Heading1'], fontSize=22,
                        textColor=colors.HexColor('#0F172A'), spaceAfter=4)
    ss = ParagraphStyle('S', parent=styles['Normal'], fontSize=11,
                        textColor=colors.HexColor('#4B5563'), fontName='Helvetica-Bold', spaceAfter=14)
    note = ParagraphStyle('N', parent=styles['Normal'], fontSize=8,
                          textColor=colors.HexColor('#6B7280'), spaceAfter=18, leading=11)
    cs = ParagraphStyle('C', parent=styles['Normal'], fontSize=8.5, textColor=colors.HexColor('#374151'), leading=10.5)
    cs_b = ParagraphStyle('CB', parent=cs, fontName='Helvetica-Bold')
    tag_s = ParagraphStyle('TG', parent=cs, fontName='Courier', fontSize=6.6, leading=9)
    sub_s = ParagraphStyle('SB', parent=cs, fontSize=7, textColor=colors.HexColor('#6B7280'), leading=9)
    hs = ParagraphStyle('H', parent=styles['Normal'], fontSize=8.5,
                        fontName='Helvetica-Bold', textColor=colors.HexColor('#FFFFFF'))
    cat_style = ParagraphStyle('Cat', parent=styles['Normal'], fontSize=11,
                               fontName='Helvetica-Bold', textColor=colors.HexColor('#5B21B6'),
                               spaceBefore=14, spaceAfter=6)

    def sev_color(age):
        if age >= 90: return colors.HexColor('#DC2626')   # red
        if age >= 60: return colors.HexColor('#D97706')   # amber
        return colors.HexColor('#2563EB')                 # blue

    def esc(t):
        return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    story = [Paragraph("Ziggyz Aging Stock Watch List", ts),
             Paragraph(f"METRC PACKAGES RECEIVED {summary['days']}+ DAYS AGO &nbsp;·&nbsp; GENERATED "
                       f"{today_date:%B} {today_date.day}, {today_date.year}", ss)]

    md = [[Paragraph(f"<b>Aged packages:</b> {summary['packages']}", cs),
           Paragraph(f"<b>Units in them:</b> {summary['units']:,}"
                     + (f" + {summary['grams']:,.0f} g bulk" if summary.get('grams') else ""), cs),
           Paragraph(f"<b>Expiring &lt;{aging.EXP_SOON_DAYS}d:</b> {summary['expiring']}", cs),
           Paragraph(f"<b>Packages in export:</b> {summary['total']}", cs)]]
    mt = Table(md, colWidths=[132, 132, 132, 156])
    mt.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),colors.HexColor('#F8FAFC')),
                             ('BOX',(0,0),(-1,-1),1,colors.HexColor('#E5E7EB')),
                             ('INNERGRID',(0,0),(-1,-1),0.5,colors.HexColor('#E5E7EB')),
                             ('PADDING',(0,0),(-1,-1),10),('ALIGN',(0,0),(-1,-1),'CENTER')]))
    story.append(mt)
    story.append(Paragraph(
        "One line per Metrc package. Age counts from the day the store received the package "
        "(Dutchie's Inventory date). A package split across rooms is one line with its units "
        "added up. \"Newer\" is how many units of the same product are in packages under "
        f"{summary['days']} days old. Age is a reason to look, not proof it isn't selling — "
        "review each package before discounting or pulling it.", note))

    for cat, items in groups:
        story.append(Paragraph(f"{esc(cat)} &nbsp;—&nbsp; {len(items)} package(s), oldest {items[0]['age']}d",
                               cat_style))
        tdata = [[Paragraph(h, hs) for h in
                  ("Received", "Age", "Metrc tag", "Product", "Vendor", "Units", "Rooms", "Flags")]]
        row_colors = []
        for v in items:
            flags = []
            if v["days_to_exp"] is not None and v["days_to_exp"] < aging.EXP_SOON_DAYS:
                flags.append("EXPIRED" if v["days_to_exp"] < 0 else f"EXP {v['days_to_exp']}d")
            if v["on_sale"]:
                flags.append("ON SALE")
            got = v["received"]
            when = f"{got.month}/{got.day}/{got.year}" + ("" if v["dated_by"] == "Received" else "<br/>(packaged)")
            product = Paragraph(esc(v["product"]) + (
                f'<br/><font size="7" color="#6B7280">{v["newer_units"]:,.0f} newer units on hand</font>'
                if v["newer_units"] else ""), cs)
            tdata.append([
                Paragraph(when, cs),
                Paragraph(f'<b>{v["age"]}d</b>', cs_b),
                Paragraph(esc(v["tag"]) or "—", tag_s),
                product,
                Paragraph(esc(v["vendor"]) or "—", sub_s),
                Paragraph(aging.qty_text(v), cs),
                Paragraph(esc(", ".join(sorted(v["rooms"]))) or "—", cs),
                Paragraph(", ".join(flags) if flags else "—", cs),
            ])
            row_colors.append(sev_color(v["age"]))

        # Sized so a date, an age, a whole Metrc tag and a gram weight each fit on one line.
        tbl = Table(tdata, colWidths=[56, 34, 112, 136, 58, 46, 62, 48], repeatRows=1)
        style = [('BACKGROUND',(0,0),(-1,0),colors.HexColor('#1E293B')),
                 ('GRID',(0,0),(-1,-1),0.5,colors.HexColor('#E5E7EB')),
                 ('VALIGN',(0,0),(-1,-1),'MIDDLE'),
                 ('PADDING',(0,0),(-1,-1),4),
                 ('LEFTPADDING',(2,0),(2,-1),2),('RIGHTPADDING',(2,0),(2,-1),2),
                 ('ALIGN',(1,0),(1,-1),'CENTER'),
                 ('ALIGN',(5,0),(5,-1),'CENTER')]
        for i, c in enumerate(row_colors, start=1):
            style.append(('TEXTCOLOR',(1,i),(1,i),c))
            style.append(('LINEBEFORE',(0,i),(0,i),3,c))
        tbl.setStyle(TableStyle(style))
        story.append(tbl)

    doc.build(story)
    buffer.seek(0)
    return buffer.getvalue()

def fmt_ts(ts_str):
    """Format Supabase ISO timestamp → friendly local-ish time string."""
    try:
        dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        return f"{dt.hour % 12 or 12}:{dt:%M %p} · {dt:%b} {dt.day}"
    except Exception:
        return ts_str or ""

# ── CSS ───────────────────────────────────────────────────────────────────────
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Syne:wght@400;700;800&family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;700&family=Space+Mono:wght@400;700&display=swap');
:root {
    --bg:#080B16; --s1:#0A0E1C; --s2:#0E1424; --s3:#141B2E;
    --purple:#8B5CF6; --purple-l:#A78BFA; --purple-d:rgba(139,92,246,.12);
    --cyan:#22D3EE; --cyan-l:#67E8F9; --cyan-d:rgba(34,211,238,.08);
    --green:#34D399; --green-l:#6EE7B7; --green-d:rgba(52,211,153,.08);
    --amber:#F59E0B; --blue:#60A5FA;
    --text:#EAF0FB; --muted:#5D6B9C; --dim:#9FB0CF;
    --border:rgba(139,92,246,.16);
    --b-purple:rgba(139,92,246,.3); --b-cyan:rgba(34,211,238,.35);
    --grid:rgba(139,92,246,.05);
    --shadow:0 8px 32px rgba(0,0,0,.5);
    --gp:0 0 28px rgba(139,92,246,.28); --gc:0 0 22px rgba(34,211,238,.18); --gg:0 0 20px rgba(52,211,153,.28);
    --r:8px; --rs:6px; --t:.22s cubic-bezier(.4,0,.2,1);
}
@keyframes pulse-dot {0%,100%{opacity:1;transform:scale(1)}50%{opacity:.7;transform:scale(.85)}}
@keyframes gb {0%,100%{background-position:0% 50%}50%{background-position:100% 50%}}
@keyframes fade-up {from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:translateY(0)}}
@keyframes shimmer {from{transform:translateX(-120%) skewX(-20deg)}to{transform:translateX(400%) skewX(-20deg)}}

.stApp{background:var(--bg)!important;color:var(--text)!important;font-family:'Inter',sans-serif!important}
.stApp::before{content:'';position:fixed;inset:-20%;z-index:0;pointer-events:none;
  background:radial-gradient(32% 34% at 22% 14%,rgba(139,92,246,.30),transparent 60%),
             radial-gradient(28% 30% at 84% 22%,rgba(34,211,238,.20),transparent 60%),
             radial-gradient(36% 34% at 64% 90%,rgba(52,211,153,.16),transparent 62%);
  filter:blur(60px) saturate(1.1);animation:aurora-drift 26s ease-in-out infinite alternate}
.stApp::after{content:'';position:fixed;inset:0;z-index:0;pointer-events:none;
  background-image:linear-gradient(var(--grid) 1px,transparent 1px),linear-gradient(90deg,var(--grid) 1px,transparent 1px);
  background-size:34px 34px}
.block-container{position:relative;z-index:1}
@keyframes aurora-drift{0%{transform:translate3d(-2%,-1%,0) scale(1.05)}100%{transform:translate3d(3%,2%,0) scale(1.18)}}
@media (prefers-reduced-motion:reduce){.stApp::before{animation:none}}
h1,h2,h3,h4{font-family:'Syne',sans-serif!important;color:var(--text)!important}
h3{font-size:17px!important;font-weight:800!important}
p{color:var(--dim)!important}
hr{border:none!important;height:1px!important;background:var(--border)!important;margin:22px 0!important}

/* TABS */
.stTabs [data-baseweb='tab-list']{background:rgba(10,14,28,.7)!important;backdrop-filter:blur(20px)!important;border:1px solid var(--b-purple)!important;border-radius:var(--r)!important;padding:5px!important;gap:3px!important;box-shadow:inset 0 0 26px rgba(139,92,246,.06)!important;margin-bottom:24px!important}
.stTabs [data-baseweb='tab']{background:transparent!important;border:1px solid transparent!important;border-radius:var(--rs)!important;color:var(--muted)!important;font-family:'JetBrains Mono',monospace!important;font-weight:700!important;font-size:11px!important;letter-spacing:1px!important;text-transform:uppercase!important;padding:9px 16px!important;transition:all var(--t)!important}
.stTabs [data-baseweb='tab']:hover{color:var(--cyan-l)!important;background:rgba(34,211,238,.06)!important}
.stTabs [aria-selected='true']{background:rgba(34,211,238,.08)!important;color:var(--cyan-l)!important;border:1px solid var(--b-cyan)!important;box-shadow:0 0 16px rgba(34,211,238,.2),inset 0 0 12px rgba(34,211,238,.05)!important}
.stTabs [data-baseweb='tab-highlight'],.stTabs [data-baseweb='tab-border']{display:none!important}

/* BUTTONS */
.stButton>button{background:linear-gradient(135deg,#8B5CF6,#5B21B6)!important;color:#fff!important;border:none!important;border-radius:var(--rs)!important;font-family:'Inter',sans-serif!important;font-weight:700!important;font-size:11px!important;letter-spacing:1.5px!important;text-transform:uppercase!important;padding:13px 30px!important;box-shadow:var(--gp)!important;transition:all var(--t)!important;position:relative!important;overflow:hidden!important;width:100%!important}
.stButton>button::after{content:'';position:absolute;top:0;left:-100%;width:55%;height:100%;background:linear-gradient(90deg,transparent,rgba(255,255,255,.14),transparent);animation:shimmer 2.8s ease infinite}
.stButton>button:hover{transform:translateY(-2px)!important;box-shadow:0 0 40px rgba(139,92,246,.55),0 8px 28px rgba(0,0,0,.4)!important;background:linear-gradient(135deg,#A78BFA,#7C3AED)!important}
.stButton>button:active{transform:translateY(0)!important}
.stDownloadButton>button{background:linear-gradient(135deg,#10B981,#065F46)!important;color:#fff!important;border:none!important;border-radius:var(--rs)!important;font-family:'Inter',sans-serif!important;font-weight:700!important;font-size:11px!important;letter-spacing:1.5px!important;text-transform:uppercase!important;padding:13px 30px!important;box-shadow:var(--gg)!important;transition:all var(--t)!important;width:100%!important}
.stDownloadButton>button:hover{transform:translateY(-2px)!important;box-shadow:0 0 40px rgba(52,211,153,.5),0 8px 28px rgba(0,0,0,.4)!important}

/* INPUTS */
.stTextInput input,.stTextArea textarea{background:var(--s2)!important;border:1px solid var(--b-purple)!important;border-radius:var(--rs)!important;color:var(--text)!important;font-family:'Inter',sans-serif!important;font-size:14px!important;transition:all var(--t)!important}
.stTextInput input:focus,.stTextArea textarea:focus{border-color:var(--purple)!important;box-shadow:0 0 0 3px rgba(139,92,246,.18),var(--gp)!important;outline:none!important}
.stTextInput input::placeholder{color:var(--muted)!important}
.stTextInput label,.stSelectbox label,.stFileUploader label,.stSlider label{color:var(--dim)!important;font-size:11px!important;font-weight:700!important;letter-spacing:1.2px!important;text-transform:uppercase!important;font-family:'Inter',sans-serif!important}
.stSelectbox>div>div{background:var(--s2)!important;border:1px solid var(--b-purple)!important;border-radius:var(--rs)!important;color:var(--text)!important}
.stTextArea textarea{resize:vertical!important}

/* FILE UPLOADER */
[data-testid="stFileUploaderDropzone"]{background:rgba(22,27,42,.55)!important;border:2px dashed var(--b-purple)!important;border-radius:var(--r)!important;transition:all var(--t)!important}
[data-testid="stFileUploaderDropzone"]:hover{border-color:var(--purple)!important;background:rgba(139,92,246,.05)!important;box-shadow:var(--gp)!important}

/* ALERTS */
[data-testid="stAlert"]{border-radius:var(--rs)!important;animation:fade-up .3s ease!important;font-family:'Inter',sans-serif!important;font-size:13px!important}
.stSuccess{background:rgba(52,211,153,.07)!important;border:1px solid rgba(52,211,153,.22)!important;border-left:3px solid var(--green)!important;color:#6EE7B7!important;border-radius:var(--rs)!important}
.stError{background:rgba(239,68,68,.07)!important;border:1px solid rgba(239,68,68,.22)!important;border-left:3px solid #EF4444!important;color:#FCA5A5!important;border-radius:var(--rs)!important}
.stInfo{background:rgba(34,211,238,.06)!important;border:1px solid rgba(34,211,238,.18)!important;border-left:3px solid var(--cyan)!important;color:#A5F3FC!important;border-radius:var(--rs)!important}
.stWarning{background:rgba(245,158,11,.06)!important;border:1px solid rgba(245,158,11,.18)!important;border-left:3px solid var(--amber)!important;border-radius:var(--rs)!important}

/* DATAFRAME */
[data-testid="stDataFrame"]{border:1px solid var(--b-purple)!important;border-radius:var(--r)!important;overflow:hidden!important;box-shadow:var(--shadow)!important}

/* SCROLLBAR */
::-webkit-scrollbar{width:4px;height:4px}
::-webkit-scrollbar-track{background:var(--s1)}
::-webkit-scrollbar-thumb{background:var(--purple);border-radius:4px}

/* HEADER — Aurora Blueprint title block */
.hub-wrap{position:relative;border:1px solid var(--b-purple);border-radius:var(--r);padding:24px 28px;overflow:hidden;background:linear-gradient(160deg,rgba(14,20,36,.92),rgba(8,11,22,.92));box-shadow:var(--gc)}
.hub-wrap::after{content:'';position:absolute;inset:0;pointer-events:none;z-index:0;background-image:linear-gradient(var(--grid) 1px,transparent 1px),linear-gradient(90deg,var(--grid) 1px,transparent 1px);background-size:28px 28px}
.hub-inner{position:relative;z-index:2}
.hub-tick{position:absolute;width:13px;height:13px;border:1.5px solid var(--cyan);opacity:.6;z-index:3}
.hub-tick.tl{top:9px;left:9px;border-right:none;border-bottom:none}
.hub-tick.tr{top:9px;right:9px;border-left:none;border-bottom:none}
.hub-tick.bl{bottom:9px;left:9px;border-right:none;border-top:none}
.hub-tick.br{bottom:9px;right:9px;border-left:none;border-top:none}
.hub-scan{position:absolute;left:0;right:0;height:2px;z-index:1;background:linear-gradient(90deg,transparent,rgba(34,211,238,.5),transparent);animation:hub-scan-move 7s linear infinite}
@keyframes hub-scan-move{0%{top:0}100%{top:100%}}
@media (prefers-reduced-motion:reduce){.hub-scan{display:none}}
.hub-status-row{display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;gap:10px;flex-wrap:wrap}
.hub-live{display:flex;align-items:center;gap:8px;background:rgba(52,211,153,.1);border:1px solid rgba(52,211,153,.3);border-radius:5px;padding:5px 12px 5px 10px;font-family:'Space Mono',monospace;font-size:10px;font-weight:700;color:var(--green-l);letter-spacing:1.4px;text-transform:uppercase}
.status-dot{width:7px;height:7px;background:var(--green);border-radius:50%;animation:pulse-dot 2.2s ease infinite;box-shadow:0 0 8px var(--green)}
.hub-build{font-family:'Space Mono',monospace;font-size:9.5px;color:var(--muted);letter-spacing:1px;text-transform:uppercase}
.hub-coord{font-family:'Space Mono',monospace;font-size:9px;letter-spacing:1.2px;text-transform:uppercase;color:#46508a;margin-bottom:10px}
.hub-coord b{color:var(--purple-l)}
.hub-title{font-family:'Syne',sans-serif!important;font-weight:800!important;font-size:42px!important;letter-spacing:-1.6px!important;line-height:.9!important;margin:0!important;background:linear-gradient(120deg,#fff 8%,var(--purple-l) 52%,var(--cyan-l))!important;-webkit-background-clip:text!important;background-clip:text!important;color:transparent!important;filter:drop-shadow(0 0 22px rgba(139,92,246,.3))}
.hub-title em{font-style:normal}
/* Smilez wordmark — sits in the status row, in place of the old status pill */
.zb-mark{height:26px;width:auto;display:block;flex:0 0 auto;filter:drop-shadow(0 0 16px rgba(96,192,240,.22))}
.zb-mark[alt]{font-family:'Syne',sans-serif;font-weight:800;font-size:19px;color:#FAFAFA}
.hub-sub{font-family:'Space Mono',monospace;font-size:10px;font-weight:400;color:var(--muted);letter-spacing:2.4px;text-transform:uppercase;margin-top:9px}
.hub-pills{display:flex;gap:7px;flex-wrap:wrap;margin-top:16px}
.hpill{font-family:'Space Mono',monospace;font-size:9.5px;font-weight:700;padding:5px 11px;border-radius:5px;letter-spacing:.5px}
.hp-p{background:rgba(139,92,246,.13);border:1px solid rgba(139,92,246,.32);color:var(--purple-l)}
.hp-c{background:rgba(34,211,238,.09);border:1px solid rgba(34,211,238,.28);color:var(--cyan)}
.hp-g{background:rgba(52,211,153,.09);border:1px solid rgba(52,211,153,.28);color:var(--green)}
.hp-a{background:rgba(245,158,11,.09);border:1px solid rgba(245,158,11,.28);color:var(--amber)}
.hp-b{background:rgba(96,165,250,.09);border:1px solid rgba(96,165,250,.28);color:var(--blue)}
.hp-r{background:rgba(239,68,68,.09);border:1px solid rgba(239,68,68,.28);color:#FCA5A5}

.hub-quote{background:rgba(10,14,28,.6);border:1px dashed var(--b-purple);border-radius:var(--r);padding:15px 18px;margin-top:12px;position:relative}
.hub-quote::before{content:'\\25E2 NOTE';position:absolute;top:-8px;left:14px;background:var(--bg);padding:0 8px;font-family:'Space Mono',monospace;font-size:8.5px;letter-spacing:2px;color:var(--purple-l)}
.hub-quote p{font-family:'Inter',sans-serif!important;font-size:13px!important;font-style:italic!important;color:var(--dim)!important;margin:0!important;line-height:1.7!important}
.hub-quote em{color:var(--purple-l);font-style:normal;font-weight:700}

/* SECTION HEADING */
.sec-head{display:flex;align-items:center;gap:12px;margin:26px 0 18px 0;animation:fade-up .4s ease}
.sec-head-line{flex:1;height:1px;background:linear-gradient(90deg,var(--b-purple),transparent)}
.sec-head-text{font-family:'Syne',sans-serif;font-size:14px;font-weight:800;color:var(--text);letter-spacing:.3px;white-space:nowrap}

/* STRAIN CARD — Aurora Blueprint */
.sc{position:relative;background:linear-gradient(155deg,rgba(14,20,36,.6),rgba(8,11,22,.55));border:1px solid var(--b-cyan);border-radius:var(--r);padding:26px 28px;margin-top:14px;box-shadow:0 0 22px rgba(34,211,238,.08),inset 0 0 36px rgba(139,92,246,.04);animation:fade-up .4s ease;overflow:hidden}
.sc::before{content:'\\25E2 STRAIN.PROFILE';position:absolute;top:0;right:14px;font-family:'Space Mono',monospace;font-size:9px;letter-spacing:2px;color:var(--cyan);background:var(--bg);padding:3px 8px}
.sc-name{font-family:'Syne',sans-serif;font-size:30px;font-weight:800;letter-spacing:-.6px;line-height:1;background:linear-gradient(120deg,#fff,var(--purple-l) 60%,var(--cyan-l));-webkit-background-clip:text;background-clip:text;color:transparent}
.sc-header-row{display:flex;align-items:center;gap:10px;margin-bottom:18px;flex-wrap:wrap}
.sc-badge{font-family:'Space Mono',monospace;font-size:9px;font-weight:700;padding:5px 13px;border-radius:5px;letter-spacing:2px;text-transform:uppercase}
.sb-sativa{background:rgba(52,211,153,.12);border:1px solid rgba(52,211,153,.4);color:var(--green-l)}
.sb-indica{background:rgba(96,165,250,.12);border:1px solid rgba(96,165,250,.4);color:#93C5FD}
.sb-hybrid{background:rgba(139,92,246,.12);border:1px solid rgba(139,92,246,.45);color:var(--purple-l)}
.sc-div{height:1px;background:repeating-linear-gradient(90deg,var(--b-purple) 0 6px,transparent 6px 12px);margin-bottom:20px}
.sc-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px 20px}
.sc-attr{display:flex;flex-direction:column;gap:5px}
.sc-attr-full{grid-column:1 / -1}
.attr-label{font-family:'Space Mono',monospace;font-size:9px;font-weight:700;color:var(--cyan-l);letter-spacing:1.6px;text-transform:uppercase;display:flex;align-items:center;gap:6px}
.attr-val{font-family:'Inter',sans-serif;font-size:13px;color:var(--dim);line-height:1.55}
.attr-val-hi{color:var(--cyan-l)!important}

/* COMPOUND CARD */
.cc{background:linear-gradient(150deg,#0E1628,#0F172A);border:1px solid var(--b-cyan);border-top:2px solid var(--cyan);border-radius:var(--r);padding:26px 28px;margin-top:14px;box-shadow:var(--shadow);animation:fade-up .4s ease}
.cc-name{font-family:'Syne',sans-serif;font-size:26px;font-weight:800;color:var(--cyan);letter-spacing:-.5px;margin-bottom:16px}
.cc-div{height:1px;background:linear-gradient(90deg,var(--b-cyan),transparent);margin-bottom:18px}

/* METRIC TILES */
.metric-row{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:20px}
.m-tile{background:var(--s2);border:1px solid var(--border);border-radius:var(--rs);padding:16px 18px;text-align:center;position:relative;overflow:hidden}
.m-tile::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;background:linear-gradient(90deg,var(--purple),var(--cyan))}
.m-num{font-family:'JetBrains Mono',monospace;font-size:30px;font-weight:700;color:#fff;line-height:1}
.m-lbl{font-family:'Inter',sans-serif;font-size:10px;font-weight:700;color:var(--muted);letter-spacing:1.5px;text-transform:uppercase;margin-top:5px}

/* STEP CARDS */
.step-card{background:var(--s2);border:1px solid var(--b-purple);border-radius:var(--r);padding:20px 24px;margin-bottom:12px;animation:fade-up .4s ease}
.step-header{display:flex;align-items:center;gap:14px}
.step-num{width:30px;height:30px;border-radius:50%;flex-shrink:0;background:linear-gradient(135deg,#8B5CF6,#5B21B6);display:flex;align-items:center;justify-content:center;font-family:'JetBrains Mono',monospace;font-size:12px;font-weight:700;color:#fff;box-shadow:var(--gp)}
.step-ttl{font-family:'Syne',sans-serif;font-size:14px;font-weight:800;color:var(--text)}
.step-dsc{font-family:'Inter',sans-serif;font-size:12px;color:var(--muted);margin-top:2px}

/* INSTRUCTION CARD */
.instr-card{background:rgba(22,27,42,.7);border:1px solid var(--b-purple);border-left:3px solid var(--purple);border-radius:var(--r);padding:16px 20px;margin-bottom:14px;animation:fade-up .4s ease}
.instr-title{font-family:'Syne',sans-serif;font-size:13px;font-weight:800;color:var(--purple-l);letter-spacing:.3px;margin-bottom:12px;text-transform:uppercase}
.instr-steps{display:flex;flex-direction:column;gap:9px}
.instr-step{display:flex;align-items:flex-start;gap:12px;font-family:'Inter',sans-serif;font-size:13px;color:var(--dim);line-height:1.5}
.instr-step strong{color:var(--text)}
.instr-icon{flex-shrink:0;width:22px;height:22px;background:var(--purple-d);border:1px solid var(--b-purple);border-radius:50%;display:flex;align-items:center;justify-content:center;font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:700;color:var(--purple-l);margin-top:1px}
.instr-icon.fire{background:rgba(245,158,11,.1);border-color:rgba(245,158,11,.3);color:var(--amber);font-size:12px}

/* GOOGLE BTN */
.g-btn{display:inline-flex;align-items:center;gap:6px;background:linear-gradient(135deg,#8B5CF6,#5B21B6);color:#fff!important;text-decoration:none!important;padding:9px 18px;border-radius:var(--rs);font-family:'Inter',sans-serif;font-size:11px;font-weight:700;letter-spacing:1px;text-transform:uppercase;box-shadow:var(--gp);transition:all var(--t);margin-bottom:14px}
.g-btn:hover{transform:translateY(-2px);box-shadow:0 0 36px rgba(139,92,246,.5)}

/* ═══════════════════════════════════════════════════
   CHECKLIST STYLES
═══════════════════════════════════════════════════ */
.shift-hdr{border-radius:var(--rs);padding:14px 18px;margin:22px 0 4px 0;display:flex;align-items:center;justify-content:space-between}
.shift-hdr-morning{background:rgba(52,211,153,.07);border-left:4px solid var(--green)}
.shift-hdr-handover{background:rgba(245,158,11,.07);border-left:4px solid var(--amber)}
.shift-hdr-afternoon{background:rgba(96,165,250,.07);border-left:4px solid var(--blue)}
.shift-ttl{font-family:'Syne',sans-serif;font-size:14px;font-weight:800;color:var(--text)}
.shift-meta{font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--muted);margin-top:3px;letter-spacing:.5px}
.shift-badge{font-family:'JetBrains Mono',monospace;font-size:13px;font-weight:700;padding:6px 16px;border-radius:50px;background:var(--s3);color:var(--text)}
.cat-hdr{font-family:'Inter',sans-serif;font-size:10px;font-weight:700;color:var(--muted);letter-spacing:1.8px;text-transform:uppercase;padding:12px 0 5px 0;border-bottom:1px solid var(--border);margin-bottom:4px}
.task-lbl{font-family:'Inter',sans-serif;font-size:13px;font-weight:600;color:var(--text);line-height:1.4}
.task-lbl-done{font-family:'Inter',sans-serif;font-size:13px;font-weight:600;color:var(--muted);text-decoration:line-through;line-height:1.4}
.task-sign{font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--green);margin-top:3px;letter-spacing:.3px}
.task-desc{font-family:'Inter',sans-serif;font-size:11px;color:var(--muted);margin-top:3px;line-height:1.5}
.checklist-summary{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:20px}
.cs-tile{background:var(--s2);border:1px solid var(--border);border-radius:var(--rs);padding:14px 16px;text-align:center;position:relative;overflow:hidden}
.cs-tile-morning::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;background:var(--green)}
.cs-tile-handover::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;background:var(--amber)}
.cs-tile-afternoon::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;background:var(--blue)}
.cs-tile-total::before{content:'';position:absolute;top:0;left:0;right:0;height:2px;background:linear-gradient(90deg,var(--purple),var(--cyan))}
.cs-num{font-family:'JetBrains Mono',monospace;font-size:26px;font-weight:700;color:#fff;line-height:1}
.cs-lbl{font-family:'Inter',sans-serif;font-size:10px;font-weight:700;color:var(--muted);letter-spacing:1.5px;text-transform:uppercase;margin-top:4px}

/* ═══════════════════════════════════════════════════
   COMMS BOARD STYLES
═══════════════════════════════════════════════════ */
.msg-card{background:var(--s2);border:1px solid var(--border);border-radius:var(--r);padding:18px 22px;margin-bottom:10px;animation:fade-up .3s ease;position:relative}
.msg-pinned{border-left:3px solid var(--purple-l);background:rgba(139,92,246,.05)}
.msg-urgent{border-left:3px solid #EF4444;background:rgba(239,68,68,.05)}
.msg-flags{display:flex;gap:6px;margin-bottom:8px}
.msg-flag{font-size:10px;font-weight:700;padding:3px 10px;border-radius:50px;font-family:'JetBrains Mono',monospace;letter-spacing:1px}
.mf-pin{background:rgba(139,92,246,.15);color:var(--purple-l);border:1px solid var(--b-purple)}
.mf-urg{background:rgba(239,68,68,.15);color:#FCA5A5;border:1px solid rgba(239,68,68,.3)}
.msg-body{font-family:'Inter',sans-serif;font-size:14px;color:var(--text);line-height:1.6;margin-bottom:12px;white-space:pre-wrap}
.msg-meta{display:flex;align-items:center;gap:12px;font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--muted)}
.msg-author{color:var(--purple-l)}
.post-card{background:var(--s2);border:1px solid var(--b-purple);border-radius:var(--r);padding:22px 26px;margin-bottom:22px}
.post-title{font-family:'Syne',sans-serif;font-size:14px;font-weight:800;color:var(--text);margin-bottom:16px}
.stCheckbox label{color:var(--dim)!important;font-size:13px!important;font-family:'Inter',sans-serif!important}

/* ═══════════════════════════════════════════════════
   DEAD STOCK STYLES
═══════════════════════════════════════════════════ */
.ds-row{display:grid;grid-template-columns:auto 1fr auto;gap:14px;align-items:center;background:var(--s2);border:1px solid var(--border);border-radius:var(--rs);padding:14px 18px;margin-bottom:8px;animation:fade-up .3s ease}
.ds-row-critical{border-left:3px solid #EF4444}
.ds-row-high{border-left:3px solid var(--amber)}
.ds-row-watch{border-left:3px solid var(--blue)}
.ds-age{font-family:'JetBrains Mono',monospace;font-weight:700;font-size:22px;line-height:1;text-align:center;min-width:52px}
.ds-age-num-critical{color:#FCA5A5}
.ds-age-num-high{color:var(--amber)}
.ds-age-num-watch{color:var(--blue)}
.ds-age-unit{font-family:'Inter',sans-serif;font-size:9px;font-weight:700;color:var(--muted);letter-spacing:1px;text-transform:uppercase;margin-top:3px}
.ds-name{font-family:'Inter',sans-serif;font-size:14px;font-weight:600;color:var(--text);line-height:1.3}
.ds-meta{font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--muted);margin-top:4px;letter-spacing:.3px}
.ds-flags{display:flex;gap:5px;flex-wrap:wrap;margin-top:6px}
.ds-flag{font-family:'JetBrains Mono',monospace;font-size:9px;font-weight:700;padding:2px 8px;border-radius:50px;letter-spacing:.5px}
.dsf-exp{background:rgba(239,68,68,.13);color:#FCA5A5;border:1px solid rgba(239,68,68,.3)}
.dsf-sale{background:rgba(245,158,11,.13);color:var(--amber);border:1px solid rgba(245,158,11,.3)}
.ds-qty{text-align:right}
.ds-qty-num{font-family:'JetBrains Mono',monospace;font-size:20px;font-weight:700;color:var(--text);line-height:1}
.ds-qty-lbl{font-family:'Inter',sans-serif;font-size:9px;font-weight:700;color:var(--muted);letter-spacing:1px;text-transform:uppercase;margin-top:2px}
.ds-group-hdr{font-family:'Syne',sans-serif;font-size:13px;font-weight:800;color:var(--purple-l);letter-spacing:.3px;margin:22px 0 10px 0;padding-bottom:6px;border-bottom:1px solid var(--b-purple);display:flex;justify-content:space-between;align-items:center}
.ds-group-count{font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--muted);font-weight:400}
</style>
""", unsafe_allow_html=True)


# ── Smilez wordmark ───────────────────────────────────────────────────────────
def _smilez_mark():
    """Return an <img> for the Smilez wordmark.

    Prefers a file committed next to app.py and embeds it, so the header never
    depends on the branding site being reachable. Falls back to the hosted asset,
    then to plain text.
    """
    import base64 as _b64
    for fn, mime in (("smilez-wordmark-white.png", "image/png"),
                     ("smilez-wordmark-white.webp", "image/webp"),
                     ("smilez-wordmark.svg", "image/svg+xml")):
        try:
            with open(fn, "rb") as fh:
                b = _b64.b64encode(fh.read()).decode()
            return f'<img class="zb-mark" src="data:{mime};base64,{b}" alt="Smilez">'
        except OSError:
            continue
    return ('<img class="zb-mark" alt="Smilez" '
            'src="https://smilezdeli.netlify.app/brand/smilez-wordmark-white.webp?v=1">')

# ── TOP BAR ── is drawn by studio.context_bar(), at the bottom with the pages.

# Pages are wired up at the bottom of this file.

# ════════════════════════════════════════════════════════════════════════════════
# TAB 1 — STRAIN SNIFFER
# ════════════════════════════════════════════════════════════════════════════════
def _kind(text):
    t = str(text or "").lower()
    found = [k for k in ("indica", "sativa", "hybrid") if k in t]
    return found[0] if len(found) == 1 else ("hybrid" if "hybrid" in found else None)


def _type_check(strain, brand, data, mode):
    """Strain type, from every source side by side, for the catalog manager:
    what the brand itself says (with where), strain databases, and how we list
    it in Dutchie brand by brand. Ends with what to enter, or what to check."""
    def e(t):
        return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    ctx = studio.context()
    ours = terp_match.brand_types(tuple(ctx["stores"])).get(terp_match._norm_strain(strain), {})
    common = _kind(data.get("common_type")) or _kind(data.get("classification"))
    bt = _kind(data.get("brand_type")) if brand and mode == "grounded" else None
    src = str(data.get("brand_type_source") or "").strip()
    mine = {b: t for b, t in ours.items() if brand and brand.lower() in b.lower()}
    mine_types = sorted({t for ts in mine.values() for t in ts})
    rows = []
    if brand:
        if src.startswith("http"):
            from urllib.parse import urlparse
            host = urlparse(src).netloc.replace("www.", "")
            label = "Google result" if "vertexaisearch" in host or not host else host
            src_html = f' · <a href="{e(src)}" target="_blank" style="color:#22D3EE">{e(label)}</a>'
        else:
            src_html = f" · from {e(src)}" if src else ""
        rows.append(("🏷️ " + e(brand) + "'s type<br><span style='font-size:11px'>its site, or menus listing it</span>",
                     f"<b>{bt.title()}</b>" + src_html if bt else
                     "Not found on the brand's own pages" if mode == "grounded" else
                     "Not checked (Google search unavailable)"))
    rows.append(("📚 Strain databases", common.title() if common else "Not listed"))
    if ours:
        listed = " · ".join(f"{e(b)}: " + "/".join(t.title() for t in sorted(ts))
                            for b, ts in sorted(ours.items(), key=lambda kv: kv[0].lower())[:8])
        more = f" (+{len(ours) - 8} more brands)" if len(ours) > 8 else ""
        rows.append(("🧾 Our Dutchie listings", listed + more))
    kinds = {t for ts in ours.values() for t in ts}
    if brand and bt:
        verdict = f"✅ For the catalog, use <b>{e(brand)}'s own type: {bt.title()}</b>."
        if mine_types and mine_types != [bt]:
            verdict += (f" ⚠ We list {e(brand)}'s {e(strain.title())} as "
                        f"{'/'.join(t.title() for t in mine_types)} in Dutchie: fix it there.")
        elif common and common != bt:
            verdict += f" It differs from the usual {common.title()}, so expect questions."
    elif brand:
        verdict = (f"⚠ {e(brand)}'s own type wasn't found. Check the package or COA before entering; "
                   + (f"strain databases say {common.title()}." if common else "no source agrees yet."))
    else:
        verdict = ("ℹ️ The type depends on the brand. Add the brand above to check its own listing"
                   + (f"; brands we carry list it as {', '.join(sorted(t.title() for t in kinds))}."
                      if len(kinds) > 1 else "."))
    body = "".join(f'<div style="display:flex;gap:14px;padding:5px 0;border-top:1px solid rgba(255,255,255,.06)">'
                   f'<span style="min-width:190px;color:#9CA3AF">{k}</span><span>{v}</span></div>'
                   for k, v in rows)
    st.markdown(f'<div class="sc tm" style="padding:14px 18px"><div class="attr-label">🧬 Strain type check</div>'
                f'<div class="attr-val" style="margin-top:6px">{body}</div>'
                f'<div style="margin-top:8px;font-weight:600">{verdict}</div></div>'
                '<style>.sc.tm::before{display:none}</style>', unsafe_allow_html=True)


def _brand_check(strain, brand):
    """One product's brand-site check for Settings' Type check list."""
    data, mode, _ = lookup_strain(strain, brand, st.secrets.get("GEMINI_API_KEY", ""),
                                  st.secrets.get("GEMINI_MODEL"), st.secrets.get("GROQ_API_KEY", ""))
    if "error" in data or mode != "grounded":
        return None, "", ""
    return _kind(data.get("brand_type")), str(data.get("brand_type_source") or ""), \
        _kind(data.get("common_type")) or _kind(data.get("classification"))


def _shelf_matches(strain, terps_text, classification="", brand="", brand_type=None):
    """'Closest on our shelves' under a strain profile."""
    ctx = studio.context()
    target, src, typ = terp_match.strain_target(strain, terps_text, ctx["stores"], classification, brand)
    typ = brand_type or typ          # a brand's own type beats how the strain usually runs
    if not target:
        return
    note = (f"from our lab tests of {brand}'s own {strain.title()}" if src == "brand lab"
            else "from our own lab tests of its flower, pre-rolls and live concentrates"
                 + (f" (none are {brand}'s, so other brands' versions)" if brand else "") if src == "lab"
            else "from its online profile (none of our packages of it have terpene lab results), "
                 "so matches can only be rough")
    st.markdown(f'<div class="sec-head"><div class="sec-head-text">🎯 Closest to {strain.title()} '
                f'on our shelves</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)
    st.caption(f"Matched on {strain.title()}'s terpene mix, {note}."
               + (f" {typ.title()}s rank a little higher." if typ else ""))
    st.markdown(terp_match._bars(target), unsafe_allow_html=True)
    same = terp_match._norm_strain(strain)
    terp_match.results(target, "tm_strain", like=strain.title(), stores=ctx["stores"],
                       store=ctx["store"], exclude=lambda p: p["skey"] == same, ttype=typ,
                       shelf_from={"brand": brand, "strain": strain},
                       # An online profile is a guess, and another brand's test only a pointer.
                       best=terp_match.BEST_BAND["estimated"] if src == "profile"
                       else terp_match.BEST_BAND["strain lab"] if brand and src == "lab" else 4,
                       ref=f"the strain {strain.title()}" + (f" ({typ})" if typ else ""))


def render_strain_ai():
    """Strain Sniffer: three ways to find what's on this store's shelves for a
    customer. Home's hero opens it on a mode by setting sniff_mode first."""
    ctx = studio.context()
    st.markdown('<div class="sec-head"><div class="sec-head-text">👃 Strain Sniffer</div>'
                '<div class="sec-head-line"></div></div>', unsafe_allow_html=True)
    st.caption(f"Find what's on **{ctx['store']}**'s shelves for a customer, matched on real lab "
               f"terpenes. Look up any strain, or match from something we sell or a feel.")
    _strain_form()
    # Set through session state only (Home and the search box set it too): a
    # default as well would make Streamlit warn.
    if st.session_state.get("sniff_mode") not in terp_match.MODES:
        st.session_state.sniff_mode = terp_match.MODES[0]
    mode = st.segmented_control("Show", terp_match.MODES, key="sniff_mode",
                                label_visibility="collapsed")
    if mode in terp_match.MODES[1:]:
        terp_match.match_section(ctx["store"], ctx["stores"], mode)
    else:
        _strain_result()
    st.markdown('<hr>', unsafe_allow_html=True)
    with st.expander("🧪 Cannabinoid encyclopedia"):
        _cannabinoids()


def _strain_form():
    """The strain search, at the top in every mode. A search shows its result
    under "Look up a strain", whichever mode was open."""
    with st.form("strain_form", clear_on_submit=True):
        c_strain, c_brand, c_go = st.columns([3, 1.4, 1], vertical_alignment="bottom")
        user_input = c_strain.text_input(
            "Look up a strain", placeholder="Any strain, even one we don't carry, e.g. Gary Payton")
        brand_input = c_brand.text_input("Brand (optional)", placeholder="e.g. FAVRD")
        submitted = c_go.form_submit_button("🔍  Look it up", use_container_width=True)
    if submitted and user_input:
        usage.log("used", "Strain Sniffer", f"Searched {user_input.strip()[:60]}")
        st.session_state.last_strain = user_input
        st.session_state.last_brand = (brand_input or "").strip()
        st.session_state.sniff_mode = terp_match.MODES[0]
        st.rerun()


def _strain_result():
    if not (st.session_state.get("last_strain") or st.session_state.get("strain_result")):
        st.caption("Type a strain in the box above to see its profile and what's closest to it "
                   "on our shelves.")
        return
    gem_key = st.secrets.get("GEMINI_API_KEY", "")
    if st.session_state.get("last_strain"):
        strain = st.session_state.last_strain
        brand = st.session_state.get("last_brand", "")
        label = f"{strain} ({brand})" if brand else strain
        with st.spinner(f"Searching Google for {label}… this can take up to a minute"):
            data, mode, gerr = lookup_strain(strain, brand, gem_key, st.secrets.get("GEMINI_MODEL"),
                                             st.secrets.get("GROQ_API_KEY", ""))
        # Kept, so the match filters below can be changed without searching again.
        st.session_state.strain_result = (strain, brand, data, mode, gerr)
        st.session_state.last_strain = None
    if st.session_state.get("strain_result"):
        strain, brand, data, mode, gerr = st.session_state.strain_result
        label = f"{strain} ({brand})" if brand else strain
        here, ours = _in_store(strain, brand)
        if ours:
            def _e(t):
                return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            rows = "".join(
                f'<div style="display:flex;gap:12px;justify-content:space-between;padding:4px 0;'
                f'border-top:1px solid rgba(255,255,255,.06)"><span>{_e(n)}</span>'
                f'<span style="white-space:nowrap;color:#22D3EE;font-weight:600">'
                f'{_e(t) or "—"} · THC {_e(c) or "—"}</span></div>' for n, t, c in ours)
            st.markdown(
                f'<div class="sc" style="padding:14px 18px"><div class="attr-label">'
                f'🏷️ In stock at {_e(here)}: from Dutchie, use these numbers</div>'
                f'<div class="attr-val" style="margin-top:6px">{rows}</div></div>',
                unsafe_allow_html=True)
        quota = "429" in (gerr or "") or "quota" in (gerr or "").lower()
        # The offline guess for a strain it has never heard of reads "Unknown strain, please
        # check Google" over made-up terpenes: worse than nothing, so it is not shown.
        guess_unknown = (mode == "groq" and "error" not in data and (
            "unknown strain" in str(data.get("lineage", "")).lower()
            or not str(data.get("classification", "")).strip()))
        if "error" in data or guess_unknown:
            why = ("Google's search allowance for Ziggy is used up for now (it refills daily), so "
                   if quota else "Ziggy couldn't reach Google just now, so ")
            st.warning(f"{why}it can't look up **{label}** right now. "
                       + ("The Dutchie numbers above are the ones to use. " if ours else "")
                       + "Try again later.")
            if gerr or "error" in data:
                with st.expander("What went wrong?"):
                    st.code(((gerr or "") + "\n" + str(data.get("error", ""))).strip())
        else:
            clf  = str(data.get('classification', 'HYBRID')).upper()
            if len(clf) > 26:            # a sentence: the badge keeps just the type
                clf = next((w for w in ("HYBRID", "INDICA", "SATIVA") if w in clf), "HYBRID")
            bcls = "sb-sativa" if "SATIVA" in clf else ("sb-indica" if "INDICA" in clf else "sb-hybrid")
            if brand:
                bsearch = "https://www.google.com/search?q=" + quote_plus(f"{brand} cannabis brand official website")
                brand_html = (f' · <a href="{bsearch}" target="_blank" title="Find official website" '
                              f'style="font-size:13px;color:#22D3EE;font-weight:600;letter-spacing:.5px;'
                              f'text-decoration:none">{brand.upper()} 🔎</a>')
            else:
                brand_html = ""
            st.markdown(f"""
            <div class="sc"><div class="sc-header-row">
              <div class="sc-name">{strain.upper()}{brand_html}</div>
              <span class="sc-badge {bcls}">{clf}</span>
            </div><div class="sc-div"></div>
            <div class="sc-grid">
              <div class="sc-attr sc-attr-full"><div class="attr-label">🌿 Lineage</div><div class="attr-val">{data.get('lineage','—')}</div></div>
              <div class="sc-attr"><div class="attr-label">🧪 Terpenes</div><div class="attr-val">{data.get('terpenes','—')}</div></div>
              <div class="sc-attr"><div class="attr-label">🍋 Flavor</div><div class="attr-val">{data.get('flavor','—')}</div></div>
              <div class="sc-attr"><div class="attr-label">⚡ Cannabinoids</div><div class="attr-val attr-val-hi">{data.get('cannabinoids','—')}</div></div>
              <div class="sc-attr"><div class="attr-label">🧠 Effects</div><div class="attr-val">{data.get('effects','—')}</div></div>
            </div></div>""", unsafe_allow_html=True)
            _type_check(strain, brand, data, mode)
            if mode == "grounded":
                src = data.get("_sources", [])
                note = "🔎 Pulled live from Google Search"
                if src:
                    links = " · ".join(
                        f'<a href="{s["uri"]}" target="_blank" style="color:#22D3EE;text-decoration:none">'
                        f'{(s["title"] or "source").replace("<"," ").replace(">"," ")}</a>'
                        for s in src)
                    note += " — " + links
                st.markdown(
                    f'<div style="font-size:11px;color:#6B7280;margin:-6px 2px 10px;'
                    f'font-family:\'Inter\',sans-serif">{note}</div>', unsafe_allow_html=True)
            elif mode == "gemini":
                st.caption("⚠️ Google Search was unavailable, so this is the AI's own knowledge, "
                           "without live sources. Check it before relying on it.")
                if gerr:
                    with st.expander("Why no live Google sources?"):
                        st.code(gerr)
            elif not gem_key:
                st.caption("⚠️ Showing the offline AI profile. Add a `GEMINI_API_KEY` in app secrets "
                           "to pull live Google Search results instead.")
            else:
                st.caption("⚠️ Gemini was unavailable — showing the offline AI profile.")
                if gerr:
                    with st.expander("What went wrong?"):
                        st.code(gerr)
            _shelf_matches(strain, data.get("terpenes", ""), data.get("classification", ""), brand,
                           _kind(data.get("brand_type")) if brand and mode == "grounded" else None)


def _cannabinoids():
    col_sel, col_cust = st.columns([2, 2])
    with col_sel:
        selected_chem = st.selectbox("Quick-select compound", ["— Choose —", "THC", "THCV", "THCP", "CBD", "CBG", "CBN", "Delta-8 THC"])
    with col_cust:
        custom_chem = st.text_input("Or enter a variant", placeholder="e.g., THCO, CBDA…").strip()
    target_chem = custom_chem if custom_chem else (None if selected_chem == "— Choose —" else selected_chem)
    if target_chem:
        chem_data = get_compound_profile(st.secrets["GROQ_API_KEY"], target_chem)
        if "error" not in chem_data:
            st.markdown(f"""
            <div class="cc"><div class="cc-name">🔬 {target_chem.upper()}</div><div class="cc-div"></div>
            <div class="sc-grid">
              <div class="sc-attr"><div class="attr-label">🧠 Primary Effects</div><div class="attr-val">{chem_data.get('primary_effects','—')}</div></div>
              <div class="sc-attr"><div class="attr-label">🩺 Medical Benefits</div><div class="attr-val">{chem_data.get('medical_benefits','—')}</div></div>
              <div class="sc-attr sc-attr-full"><div class="attr-label">🎯 Budtender Pitch</div><div class="attr-val attr-val-hi" style="font-style:italic;">"{chem_data.get('customer_pitch','—')}"</div></div>
            </div></div>""", unsafe_allow_html=True)
        else:
            st.warning(f"Couldn't look up {target_chem} right now. Try again in a minute.")
            with st.expander("What went wrong?"):
                st.code(chem_data["error"])

# ════════════════════════════════════════════════════════════════════════════════
# TAB 2 — INVENTORY INTEL
# ════════════════════════════════════════════════════════════════════════════════
def _live_or_upload(page, upload_key, count_job=False, howto=""):
    """The store's live stock from Dutchie, with a switch to upload a CSV
    instead; without a live copy, just the uploader. Returns (table, None) for
    live stock, (None, file) for an upload, or (None, None) until there's one.
    count_job: reading the stock is the page's whole job (no download to count).
    howto: the export instructions, shown only when uploading."""
    store = studio.context()["store"]
    got = live_stock.pin(init_supabase(), store, f"{page}_live_pin")
    if got:
        df, at = got
        a, b = st.columns([5, 1], vertical_alignment="center")
        use = a.toggle(
            f"Live stock for **{store}** · updated {live_stock.when(at)}"
            + (" · :orange[older than usual]" if live_stock.is_old(at) else ""),
            value=True, key=f"{page}_use_live",
            help="Straight from Dutchie, sent every 15 minutes during store hours: Sales Floor, "
                 "Curbside Room, Vault and Upstairs Vault. Switch off to upload an export instead.")
        if use:
            if b.button("Refresh", icon=":material/refresh:", key=f"{page}_live_refresh"):
                live_stock.pin(init_supabase(), store, f"{page}_live_pin", refresh=True)
                st.rerun()
            if count_job:
                usage.loaded(page, SimpleNamespace(name=f"live stock {at:%m-%d %H:%M}"))
            return df.copy(), None
    if howto:
        st.markdown(howto, unsafe_allow_html=True)
    up = st.file_uploader(" ", type="csv", key=upload_key, label_visibility="collapsed")
    return None, up


def render_inventory():
    """Missing stock check: products with nothing in a selling room (Sales
    Floor; Wayne's Curbside Room too) while the vault has some. Only zeros:
    the old room-mix balancing made lists too long to work in a shift."""
    st.markdown('<div class="sec-head"><div class="sec-head-text">📊 Missing Stock Check</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="instr-card"><div class="instr-title">✅ How to work this list</div>'
        '<div class="instr-steps">'
        + "".join(f'<div class="instr-step"><span class="instr-icon">{i}</span><span>{s}</span></div>'
                  for i, s in enumerate(
                      ["<b>Download the list</b> at the bottom and print it."]
                      + balance_report.STEPS
                      + ["Fixed items drop off this list within about 15 minutes."], 1))
        + '</div></div>', unsafe_allow_html=True)
    howto = ("""
    <div class="instr-card"><div class="instr-title">📋 Uploading an export instead</div>
    <div class="instr-steps">
      <div class="instr-step"><span class="instr-icon">1</span><span>In Dutchie Backoffice Inventory, pick your rooms and <strong>all categories</strong></span></div>
      <div class="instr-step"><span class="instr-icon">2</span><span>Export with <strong>Product</strong>, <strong>Room</strong>, <strong>Available</strong> and <strong>Category</strong></span></div>
    </div></div>""")
    live, uploaded_file = _live_or_upload("Inventory balance", "restock_csv", count_job=True,
                                          howto=howto)
    if live is None and not uploaded_file:
        return
    df = live if live is not None else pd.read_csv(uploaded_file)
    df.columns = [str(col).strip('="').strip() for col in df.columns]
    # "Available" is sellable stock; "Quantity" also counts allocated units.
    qty_col = next((c for c in df.columns if c.strip().lower() == "available"), None) \
        or next((c for c in df.columns if "available" in c.lower()), None) \
        or next((c for c in df.columns if "quantity" in c.lower() or c.strip().lower() == "qty"), None)
    if qty_col is None or "Product" not in df.columns or "Room" not in df.columns:
        st.error("The export needs **Product**, **Room** and **Available** columns. "
                 "Export again with those columns.")
        st.stop()
    df["Product"] = df["Product"].apply(lambda x: str(x).strip('="').strip())
    df["Room"] = df["Room"].apply(lambda x: str(x).strip('="').strip())
    df["Qty"] = pd.to_numeric(df[qty_col].apply(lambda x: str(x).strip('="').strip()),
                              errors="coerce").fillna(0)
    if live is None:
        usage.loaded("Inventory balance", uploaded_file)
    # Every room the store has, taken before the filters below: a category with
    # nothing in the vault (Three Rivers' 510 carts) used to drop the Vault.
    all_rooms = sorted(df["Room"].dropna().unique().tolist())
    store = studio.context().get("store") or ""

    # Search, Category and Brand: the same bar as Shelf tags and Aging stock.
    keep = stock_filter.bar(
        "balance", df["Product"].tolist(),
        df["Category"].astype(str).tolist() if "Category" in df.columns else None)
    df = df[keep]

    # Categories to leave out, so all categories can be run in one go. Bulk
    # flower isn't a Dutchie category, so it is offered in the same box as one.
    cats = (sorted(c for c in df["Category"].astype(str).unique() if c.strip())
            if "Category" in df.columns else [])
    has_bulk = df["Product"].map(aging.is_bulk).any()
    options = ([balance_report.BULK_OPTION] if has_bulk else []) + cats
    if options:
        skip = st.multiselect(
            "Leave out these categories", options,
            default=balance_report.default_skip(options),
            key="balance_skip_cats", placeholder="No categories left out",
            help="Products in these categories are not checked or listed. "
                 "Bulk, tiered and shake flower, accessories, apparel, batteries and promo items "
                 "are left out to start.")
        df = balance_report.leave_out(df, skip)

    # Rooms: set per store (Wayne adds Curbside and Upstairs Vault), with a
    # way to change them tucked away for the odd export.
    rooms = balance_report.rooms_for(store, all_rooms)
    with st.expander(f"Rooms compared: {', '.join(rooms)}"):
        rooms = st.multiselect("Rooms to compare", all_rooms, default=rooms,
                               key=f"balance_rooms_{store}")
        store_rooms = st.multiselect(
            "Storage rooms (a zero here is normal, so it isn't listed)", rooms,
            default=balance_report.storage_rooms(rooms), key=f"balance_storage_{store}")
    if len(rooms) < 2:
        st.info("Pick at least two rooms to compare.")
        return
    selling = [r for r in rooms if r not in store_rooms]
    if not selling:
        st.info("Every room picked is a storage room. Pick a selling room, like Sales Floor.")
        return

    min_total = st.slider(
        "Skip products with fewer than this many in stock (all rooms together)",
        0, 50, balance_report.min_stock(store), step=1, key=f"balance_min_{store}",
        help="Too few to be worth moving. Wayne starts at 20; the other stores at 0 "
             "(everything is checked).")
    rows, checked = balance_report.zero_rows(df, rooms, store_rooms, min_total)
    st.markdown(f"""
    <div class="metric-row">
      <div class="m-tile"><div class="m-num">{len(rows):,}</div><div class="m-lbl">⚠️ To check</div></div>
      <div class="m-tile"><div class="m-num">{checked:,}</div><div class="m-lbl">Products compared</div></div>
    </div>""", unsafe_allow_html=True)
    if rows.empty:
        st.success(f"✅ Nothing missing: every product is in {' and '.join(selling)}.")
        return
    st.caption(f"Each line has **nothing in {' or '.join(selling)}** while another room has some.")
    st.dataframe(rows, use_container_width=True, hide_index=True,
                 column_config={"Missing in": None} if len(selling) < 2 else None)
    from zoneinfo import ZoneInfo
    stamp = datetime.now(ZoneInfo(STORE_TZ)).strftime("printed %a %m/%d %I:%M %p")
    st.download_button(
        "📥  Download the check list (PDF)",
        balance_report.build_pdf(rows, rooms, store_rooms, store, stamp),
        f"Missing_Stock_{store.replace(' ', '_') or 'Store'}.pdf", "application/pdf",
        type="primary")

# ════════════════════════════════════════════════════════════════════════════════
# TAB 3 — HOOK TAG GENERATOR
# ════════════════════════════════════════════════════════════════════════════════
def build_tag_rows(df):
    """Parse a Dutchie inventory dataframe into deduped tag rows, shared by the
    preroll and hook-tag generators.

    Product format is `Brand | [Sub-brand…] | Strain | Description(size/form)`.
    The strain is the section immediately before the size/form description;
    everything before it (brand + any sub-brands) plus the weight/pack becomes
    the brand line. The CSV's `Strain` column holds the strain TYPE
    (sativa/hybrid/indica), which is used for colour routing.
    """
    price_col = "Current price" if "Current price" in df.columns else "Price"
    # Descriptors that get appended to the brand line when present in a product.
    # Add new ones here (lowercase) and they'll flow to every tag automatically.
    BRAND_DESCRIPTORS = ["single", "hashbone", "tarantula", "moonrocks", "snowballs",
                         "live resin", "melted diamonds"]
    def _desc_pat(kw):
        # match a descriptor whether the product spells it singular or plural,
        # and allow any spacing/hyphen between words ("live resin", "Live-Resin")
        base = kw[:-1] if kw.lower().endswith("s") else kw
        return r"[\s\-]+".join(re.escape(w) for w in base.split()) + r"s?"
    SIZE_RE = re.compile(r'(?<![A-Za-z])\d*\.?\d+\s*(?:g|mg)\b', re.IGNORECASE)
    _forms = [r'pre-?rolls?', r'blunts?', r'gummies?', r'gummy', r'chocolates?', r'bites?',
              r'cart(?:ridge)?s?', r'disposables?', r'vapes?', r'flower', r'eighths?',
              r'quarters?', r'infused', r'rosin', r'resin', r'live', r'pack', r'pcs?',
              r'nights?', r'bars?',
              # grow type / grade — these trail the strain, they are not the strain
              r'outdoor', r'indoor', r'greenhouse', r'green\s*house', r'sun\s*-?grown',
              r'sungrown', r'light\s*dep(?:rivation)?s?', r'deps?', r'mixed\s*light',
              r'smalls?', r'popcorn', r'shake', r'trim', r'bulk',
              ] + [_desc_pat(d) for d in BRAND_DESCRIPTORS]
    FORM_RE = re.compile(r'\b(?:' + "|".join(_forms) + r')\b', re.IGNORECASE)

    def is_desc(s):
        return bool(SIZE_RE.search(s) or FORM_RE.search(s))

    raw = []
    for _, row in df.iterrows():
        product = str(row.get("Product", "")).strip('="').strip()
        if not product or product.lower() == "nan":
            continue
        parts = [p.strip() for p in product.split("|") if p.strip()]
        # Peel every trailing description chunk (size, form, grow type) so the
        # strain is the last real name — e.g. Brand | Strain | 28G | Outdoor.
        core = list(parts)
        # Peel trailing description chunks, but never so far that the BRAND gets
        # pulled onto the strain line: a product with 3+ sections always keeps at
        # least brand + strain.
        floor = 2 if len(parts) >= 3 else 1
        while len(core) > floor and is_desc(core[-1]):
            core.pop()
        if len(core) >= 2:
            strain, brand_parts = core[-1], core[:-1]
        elif core:
            # Only one real name (e.g. "Trap House | 28G") — it is the brand, so
            # show it on the brand line rather than mislabelling it as a strain.
            strain, brand_parts = "", core
        else:
            strain, brand_parts = product, []
        strain = strain.upper()

        bits = [p.upper() for p in brand_parts]              # brand + sub-brand(s)
        for kw in BRAND_DESCRIPTORS:                          # e.g. SINGLE, HASHBONE, MOONROCKS
            up = kw.upper()
            if up not in bits and re.search(rf'\b{_desc_pat(kw)}\b', product, re.IGNORECASE):
                bits.append(up)
        wt = re.search(r'(\d*\.?\d+)\s*g\b', product, re.IGNORECASE)
        if wt:
            v = wt.group(1)
            if v.endswith(".0"): v = v[:-2]
            if f"{v}G" not in bits:
                bits.append(f"{v}G")
        pack = None
        mx = re.search(r'\b(\d+)\s*[xX]\s*[\d.]', product)
        if mx:
            pack = f"{int(mx.group(1))}PK"
        else:
            mc = re.search(r'(\d+)\s*(?:ct|pk|pks|pcs?|count|counts|pack|packs|pieces?|cnt)\b',
                           product, re.IGNORECASE)
            if mc:
                pack = f"{int(mc.group(1))}PK"
        if pack and pack not in bits:
            bits.append(pack)
        brand = " | ".join(b for b in bits if b)

        mg = re.search(r'(\d+(?:\.\d+)?)\s*mg\b', product, re.IGNORECASE)
        if mg:
            mv = mg.group(1)
            if mv.endswith(".0"): mv = mv[:-2]
            thc = f"{mv}MG"
        else:
            thc_raw = str(row.get("THC", "")).strip('="').strip()
            tm = re.search(r'(\d+)(?:\.\d+)?', thc_raw)
            thc = (f"{tm.group(1)} %" if "%" in thc_raw else tm.group(1)) if tm else thc_raw

        rp  = str(row.get(price_col, "0")).replace("$", "").strip('="').strip()
        pdg = "".join(c for c in rp if c.isdigit() or c == ".")
        try:
            pv = float(pdg) if pdg else 0.0
            price = f"${int(pv)}" if pv == int(pv) else f"${pv:.2f}"
        except ValueError:
            price = "$0"

        # The type column. Some Dutchie exports wrap every value as ="Sativa"
        # (an Excel guard), which is not a type until the wrapper is stripped:
        # unstripped, every tag fell through to hybrid.
        scol = str(row.get("Strain", "")).strip('="').strip().lower()
        stype = scol if scol in ("sativa", "hybrid", "indica") else preroll_tags.classify_type(strain)

        raw.append({"brand": brand, "strain": strain, "thc": thc,
                    "price": price, "type": stype, "product": product,
                    # deals.bulk_for reads this to pick the standing category deal
                    "category": str(row.get("Category", "")).strip('="').strip()})

    seen, rows = set(), []
    for r in raw:
        key = (r["product"].strip().lower(), r["thc"].strip().lower())
        if key not in seen:
            seen.add(key); rows.append(r)
    return rows


# Outdoor flower sells at a fixed price the backoffice does not hold — its
# "Current price" is wrong and must never reach a tag. Keyed by the size in the
# product name. An outdoor product of any other size gets a blank price: a wrong
# price on a shelf tag is worse than none. (BULK outdoor is sold from jars with
# their own labels and never goes on a hook tag.)
OUTDOOR_PRICES = {"3.5G": "$4", "28G": "$17.50"}
_OUTDOOR_SIZE = re.compile(r'(?<![\d.])(\d*\.?\d+)\s*g\b', re.IGNORECASE)


def fix_outdoor_prices(rows):
    """Replace the price on every outdoor row with its fixed price. Returns n."""
    n = 0
    for r in rows:
        if "outdoor" not in str(r.get("category", "")).lower():
            continue
        m = _OUTDOOR_SIZE.search(r.get("product", ""))
        r["price"] = OUTDOOR_PRICES.get(f"{m.group(1)}G" if m else "", "")
        n += 1
    return n


# ── Hand tags between the Preroll and Hook tag builders ──────────────────────
HANDOFF_LABEL = {"hook": "Small Hook Tags", "preroll": "Preroll Tags"}


def send_tags_to(chosen, target, key):
    """Offer to push the current tag rows over to the other tag builder."""
    if not chosen:
        return
    if st.button(f"📤  Send these {len(chosen)} to {HANDOFF_LABEL[target]}",
                 key=f"{key}_send",
                 help="Reuse this exact list in the other tag builder — no re-import needed."):
        st.session_state[f"handoff_{target}"] = [dict(r) for r in chosen]
        st.session_state[f"handoff_{target}_from"] = HANDOFF_LABEL[
            "preroll" if target == "hook" else "hook"]
        st.success(f"Sent {len(chosen)} tags to **{HANDOFF_LABEL[target]}** — "
                   f"open that tab and choose “📥 Sent from …”.")


def take_handoff(target):
    """Rows waiting for this builder, if any."""
    return st.session_state.get(f"handoff_{target}") or []


def handoff_source_options(target, base_options):
    """Add the '📥 Sent from …' source option when rows are waiting."""
    rows = take_handoff(target)
    if not rows:
        return base_options, None
    src = st.session_state.get(f"handoff_{target}_from", "the other tool")
    label = f"📥  Sent from {src} ({len(rows)})"
    return base_options + [label], label


def render_handoff_rows(target):
    """Show the received rows and let them be cleared. Returns the rows."""
    rows = take_handoff(target)
    src = st.session_state.get(f"handoff_{target}_from", "the other tool")
    c1, c2 = st.columns([3, 1])
    c1.caption(f"**{len(rows)}** tags received from **{src}**. "
               f"Edit any line below, then generate.")
    if c2.button("✕  Clear received", key=f"{target}_handoff_clear"):
        st.session_state.pop(f"handoff_{target}", None)
        st.session_state.pop(f"handoff_{target}_from", None)
        st.rerun()
    return [dict(r) for r in rows]


def deal_controls(key):
    """Pick the week, the store, and what to print. Returns a context dict.

    The sheet is uploaded once and kept in Supabase, so whoever opens the app
    next just picks a week instead of hunting for the export again. Two weeks
    are held: the one being printed and the one before it, which is what makes
    "only what changed" answerable.

    Returns {"deals", "prev", "store", "week", "updates_only"} or None.
    """
    if not DEALS_AVAILABLE:
        return None

    db = init_supabase() if DEAL_STORE_AVAILABLE else None
    stored, why = [], None
    if not DEAL_STORE_AVAILABLE:
        why = "`deal_store.py` is missing from the repo root."
    elif not SUPABASE_AVAILABLE:
        why = "the `supabase` library is not installed — add it to requirements.txt."
    elif db is None:
        why = ("no Supabase connection. Check **SUPABASE_URL** and **SUPABASE_KEY** in "
               "the app's secrets — on Streamlit Cloud that is ⋮ → Settings → Secrets.")
    else:
        try:
            stored = deal_store.weeks(db)
        except deal_store.StoreError as e:
            # Say what Supabase actually objected to. "Saving is off" with no
            # reason sends people hunting through the app for a button that was
            # never going to be there.
            why = (f"Supabase refused the request — `{e}`. If that mentions "
                   "`deal_sheets` the table has not been created yet; see "
                   "**Weekly deals storage** in the README.")
            db = None

    header = "🏷️  Weekly deals"
    if stored:
        live = next((w for w in stored if deal_store.is_current(w["week"])), stored[0])
        header += f" — {deal_store.week_label(live['week'])} loaded"
    else:
        header += " — drop this week's sheet here"
    with st.expander(header, expanded=not stored):
        if db is None:
            st.warning(f"**Deals are not being saved between visits** — {why}\n\n"
                       "A sheet uploaded now lasts for this browser session only, and "
                       "no week can be stored or compared until this is fixed.")
        sheet = _deal_week_picker(key, db, stored)
        if sheet is None:
            st.caption("No sheet loaded — tags print without sale bubbles.")
            return None

        store = None
        if sheet.stores and len(sheet.stores) > 1:
            # Some deals differ by location; tags use the sidebar store's column.
            store = studio.context()["store"]
            if store not in sheet.stores:
                store = sheet.stores[0]
            st.caption(f"Deals for **{store}** — change the store at the top of the sidebar.")
        current = sheet.deals(store)
        if not current:
            st.warning("No product deals found in that sheet. Check it is the weekly "
                       "deals export and not an inventory file.")
            return None

        # The other stored week, for the diff.
        prev = None
        others = [w for w in stored if sheet.week and w["week"] != sheet.week]
        if db is not None and others:
            other = deal_store.get(db, others[0]["week"])
            prev = other.deals(store) if other else None

        updates_only = False
        if prev:
            updates_only = st.toggle(
                "This Week's Price Changes",
                value=False, key=f"{key}_dealdiff",
                help="Print only the tags whose deal is new, different, or has "
                     "ended since that week — the ones on the shelf that are now "
                     "wrong. Everything else keeps the tag it already has.")
        on = st.toggle("Add sale bubbles to matching tags", value=True,
                       key=f"{key}_dealon",
                       help="Off prints the tags with no bubble at all: no weekly "
                            "sale, no standing BUY 5 / BUY 10G deal, no deli shelf.")
        bits = f"**{len(current)}** deals"
        if store:
            bits += f" for **{store}**"
        st.caption(bits + ".")
        if not on:
            return {"off": True}
        return {"deals": current, "prev": prev, "store": store,
                "week": sheet.week, "updates_only": updates_only}


def _deal_week_picker(key, db, stored):
    """Week selector plus the uploader. Returns the chosen deals_mod.Sheet."""
    chosen = None
    if stored:
        labels = {}
        for w in stored:
            mark = "" if deal_store.is_current(w["week"]) else "  ⚠️ not this week"
            labels[f"{deal_store.week_label(w['week'])}{mark}"] = w["week"]
        # Start on the week that covers today. Stored weeks come back newest
        # first, so the default would otherwise be whichever was uploaded last —
        # next week's sheet, once someone loads it early, on every tag printed
        # for the rest of this week.
        names = list(labels)
        start = next((i for i, n in enumerate(names)
                      if deal_store.is_current(labels[n])), 0)
        pick = st.radio("Week", names, index=start, horizontal=True,
                        key=f"{key}_dealweek")
        week = labels[pick]
        if not deal_store.is_current(week):
            live = next((w["week"] for w in stored if deal_store.is_current(w["week"])), None)
            st.warning(
                f"**{deal_store.week_label(week)} is not the current week.** "
                + (f"Today falls in {deal_store.week_label(live)} — switch above "
                   "before printing shelf tags."
                   if live else
                   "No loaded week covers today; upload this week's sheet below."))
        try:
            chosen = deal_store.get(db, week)
        except deal_store.StoreError as e:
            st.error(f"Could not read that week back: {e}")

    # Once a week is stored the uploader is a rare errand, so it folds away.
    if stored:
        box = st.expander("Upload a different week", expanded=False)
    else:
        box = st.container()
        box.caption("Drag in the deals sheet — the Excel workbook (.xlsx)")
    with box:
        up = st.file_uploader(" ", type=deals_mod.upload_types(), key=f"{key}_dealfile",
                              label_visibility="collapsed")
        if up is not None:
            note = deals_mod.upload_note(up.name)
            if note and note[0] == "error":
                st.error(note[1])
                return chosen
            if note:
                st.warning(note[1])
            try:
                sheet = deals_mod.load_sheet(up.getvalue(), up.name)
            except Exception as e:                            # noqa: BLE001
                st.error(f"Could not read that deals sheet: {e}")
                return chosen
            if not sheet.week:
                st.error(f"`{up.name}` has no date in its name, so there is no week "
                         "to file it under. Rename it like `9-28-26 Weekly Deals.xlsx`.")
                return chosen
            if db is None:
                return sheet                                  # session-only fallback
            if st.button(f"💾  Save {deal_store.week_label(sheet.week)}",
                         type="primary", key=f"{key}_dealsave"):
                try:
                    dropped = deal_store.save(db, sheet)
                except deal_store.StoreError as e:
                    st.error(f"Could not save that week: {e}")
                    return sheet
                st.success(f"Saved {deal_store.week_label(sheet.week)}."
                           + (f" Dropped {dropped} older week(s)." if dropped else ""))
                st.rerun()
            st.caption(f"Ready to save: **{deal_store.week_label(sheet.week)}** "
                       f"from `{up.name}`.")
            return sheet
    return chosen


def apply_deals(rows, ctx, key):
    """Attach this week's deals, then fill the rest with the standing bulk ones.

    `ctx` is what deal_controls() returned. The bulk deals run every week
    whatever the sheet says, so they go on with or without one loaded — they
    fill the badge space on every tag the weekly sale missed, in violet rather
    than red so the real discounts still stand out.

    With "only what changed" on, the rows are cut down to those whose deal is
    new, different or ended since the other stored week, before any badge is
    attached — those are the tags on the shelf that are now wrong.
    """
    if not rows or not DEALS_AVAILABLE:
        return rows
    ctx = {"deals": ctx} if isinstance(ctx, list) else (ctx or {})
    # Switched off means off: not the weekly sale, and not the standing bulk
    # deal or shelf badge either. Those used to go on regardless, so on CSV tags
    # (which have a category for them to match) the switch looked broken.
    if ctx.get("off"):
        return rows
    parsed = ctx.get("deals")
    if key.startswith("preroll"):
        # Custom tags carry no category; on this page every tag is a preroll.
        for r in rows:
            r.setdefault("family_hint", sorted(deals_mod.PREROLLS))

    if ctx.get("updates_only") and parsed:
        before = len(rows)
        rows = deals_mod.changed(rows, ctx.get("prev") or [], parsed)
        if not rows:
            st.info(f"Nothing changed for these {before} items since "
                    "the other stored week — no tags need reprinting.")
            return rows
        st.info(f"🔁 {len(rows)} of {before} tags changed since the other stored "
                "week. The rest keep the tag already on the shelf.")

    n = deals_mod.attach(rows, parsed) if parsed else 0
    b = deals_mod.attach_bulk(rows)
    # Deli flower takes neither, so it gets the shelf it sits on instead.
    s = deals_mod.attach_shelf(rows)
    if parsed:
        if n:
            st.success(f"🏷️ {n} of {len(rows)} tags matched a deal.")
            with st.expander("Which tags got a deal?", expanded=False):
                for r in rows:
                    if r.get("deal_text"):
                        st.caption(f"**{r.get('strain') or r.get('brand')}** — {r['deal_text']}")
        else:
            st.info("No tags matched a deal in that sheet.")
    if b:
        st.caption(f"🟣 {b} tag(s) carry their category's standing bulk deal.")
    if s:
        st.caption(f"🗄️ {s} deli tag(s) show their shelf instead of a deal.")
    return rows


def edit_tag_lines(chosen, key):
    """Editable table for the final tag text, pre-seeded with the imported data.
    Every line can be corrected, and each tag can be printed multiple times.
    Returns the expanded (possibly edited) rows."""
    if not chosen:
        return chosen
    edit_on = st.toggle("✏️  Edit tag text", value=False, key=f"{key}_edit",
                        help="Fine-tune the exact wording on each tag — brand line, "
                             "strain, THC and price — and set how many copies to print. "
                             "Blank a cell to leave that line off the tag.")
    if not edit_on:
        return chosen

    TYPES = ["sativa", "hybrid", "indica"]
    src = pd.DataFrame([{"Copies": int(r.get("copies", 1) or 1),
                         "Brand line": str(r.get("brand", "") or ""),
                         "Strain": str(r.get("strain", "") or ""),
                         "THC": str(r.get("thc", "") or ""),
                         "Price": str(r.get("price", "") or ""),
                         "Type": r.get("type", "hybrid")} for r in chosen])

    # The editor caches its first render against its key, so tie the key to the
    # current selection — otherwise picking different products leaves stale or
    # blank cells behind instead of re-seeding with the imported data.
    sig = hashlib.md5(
        "|".join(f'{r.get("brand","")}~{r.get("strain","")}~{r.get("thc","")}~'
                 f'{r.get("price","")}~{r.get("type","")}' for r in chosen)
        .encode("utf-8")).hexdigest()[:10]

    st.caption("Pre-filled from your import — change only what you need. "
               "**Copies** prints that tag more than once.")
    edited = st.data_editor(
        src, use_container_width=True, hide_index=True, num_rows="fixed",
        key=f"{key}_editor_{sig}",
        column_config={
            "Copies": st.column_config.NumberColumn(min_value=0, max_value=60, step=1,
                                                    width="small", help="How many of this tag to print"),
            "Brand line": st.column_config.TextColumn(width="medium"),
            "Strain": st.column_config.TextColumn(width="medium"),
            "THC": st.column_config.TextColumn(width="small"),
            "Price": st.column_config.TextColumn(width="small"),
            "Type": st.column_config.SelectboxColumn(options=TYPES, width="small"),
        })

    out = []
    for i, r in enumerate(chosen):
        try:
            row = edited.iloc[i]
        except Exception:
            out.append(dict(r))
            continue
        n = dict(r)
        n["brand"] = str(row["Brand line"] if pd.notna(row["Brand line"]) else "").strip()
        n["strain"] = str(row["Strain"] if pd.notna(row["Strain"]) else "").strip()
        n["thc"] = str(row["THC"] if pd.notna(row["THC"]) else "").strip()
        n["price"] = str(row["Price"] if pd.notna(row["Price"]) else "").strip()
        t = str(row["Type"] if pd.notna(row["Type"]) else "").strip().lower()
        n["type"] = t if t in TYPES else r.get("type", "hybrid")
        try:
            copies = int(row["Copies"]) if pd.notna(row["Copies"]) else 1
        except (TypeError, ValueError):
            copies = 1
        n.pop("copies", None)
        for _ in range(max(0, copies)):
            out.append(dict(n))

    total = len(out)
    if total != len(chosen):
        st.caption(f"➡️  **{total}** tags will print "
                   f"(from {len(chosen)} row{'s' if len(chosen) != 1 else ''}).")
    return out


def render_hook_tags():
    st.markdown('<div class="sec-head"><div class="sec-head-text">🏷️ Small Hook Tags</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)
    if not PREROLL_AVAILABLE:
        st.error("Hook tag engine missing — commit `preroll_tags.py` to your repo root.")
        return

    HOOK_TEMPLATES = {
        "sativa": "Sativa_Hook.pdf",
        "hybrid": "Hybrid_Hook.pdf",
        "indica": "Indica_Hook.pdf",
    }
    missing = [f for f in HOOK_TEMPLATES.values() if not os.path.exists(f)]
    if missing:
        st.error("Missing hook template file(s) in repo root: " + ", ".join(missing))
        return

    st.markdown("""
    <div class="instr-card"><div class="instr-title">📋 How it Works</div>
    <div class="instr-steps">
      <div class="instr-step"><span class="instr-icon">1</span><span>Export a category with <strong>Product, THC, Current price</strong> — 24 tags per sheet</span></div>
      <div class="instr-step"><span class="instr-icon">🔴</span><span><strong>Sativa</strong> → orange stripe &nbsp;·&nbsp; <span style="color:#A78BFA"><strong>Indica</strong></span> → purple &nbsp;·&nbsp; <span style="color:#34D399"><strong>Hybrid / No&nbsp;Strain</strong></span> → teal</span></div>
      <div class="instr-step"><span class="instr-icon fire">🔥</span><span>Pick a product for each tag and fix its type if needed; tags are color-coded by strain type</span></div>
    </div></div>""", unsafe_allow_html=True)

    o1, o2 = st.columns([2, 2])
    _opts, _recv = handoff_source_options("hook", ["📄  Import CSV", "✏️  Custom tags"])
    src_mode = o1.radio("Source", _opts,
                        horizontal=True, label_visibility="collapsed", key="hook_src")
    combine_pages = o2.toggle(
        "📄  Mix types on one page", value=False, key="hook_mix",
        help="Save paper: put sativa, hybrid and indica tags on the SAME sheet instead of "
             "a separate page per type. Each tag keeps its own colored stripe.")
    if combine_pages and not COMBINE_AVAILABLE:
        st.warning("`combine_tags.py` not found in the repo root — falling back to "
                   "a separate page per strain type.")
        combine_pages = False
    elif combine_pages:
        o2.caption(f"mixing engine v{getattr(combine_tags, '__version__', '1.x — update combine_tags.py')}")

    # Picked once for the whole tab, above every source branch. Nested inside a
    # branch it only appeared after a CSV was imported AND tags were selected,
    # so on a freshly opened tab there was no deals uploader on the page at all.
    tab_deals = deal_controls("hook")

    # ── 📥 Rows handed over from the Preroll builder ──────────────────────────
    if _recv and src_mode == _recv:
        received = render_handoff_rows("hook")
        fix_outdoor_prices(received)
        received = edit_tag_lines(received, "hook_recv")
        received = apply_deals(received, tab_deals, "hook_recv")
        if not received:
            st.info("No tags left — clear the received batch or send a new one.")
            return
        from collections import Counter
        rc = Counter(r.get("type", "hybrid") for r in received)
        st.caption(f"**{len(received)}** tags  ·  {rc.get('sativa',0)} sativa · "
                   f"{rc.get('hybrid',0)} hybrid · {rc.get('indica',0)} indica")
        if st.button("🖨️  GENERATE HOOK TAGS", type="primary", key="hookr_go"):
            grouped = {}
            for r in received:
                grouped.setdefault(r.get("type", "hybrid"), []).append(r)
            with st.spinner(f"Building {len(received)} hook tags…"):
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        if combine_pages:
                            pdf_bytes = combine_tags.build_combined(HOOK_TEMPLATES, received, tmp)
                        else:
                            pdf_bytes = preroll_tags.build_separate(HOOK_TEMPLATES, grouped, tmp)
                except FileNotFoundError as e:
                    miss = getattr(e, "filename", "") or str(e)
                    if "pdftoppm" in str(miss):
                        st.error("`pdftoppm` not found — add **poppler-utils** to packages.txt "
                                 "(needed for mixing types on one page).")
                    elif "pdftk" in str(miss):
                        st.error("pdftk not found — add `pdftk` to packages.txt.")
                    else:
                        st.error(f"Missing file: {miss}")
                    return
                except Exception as e:
                    st.error(f"Error building tags: {e}")
                    return
            st.success(f"✅ {len(received)} hook tags")
            st.download_button("📥  DOWNLOAD HOOK TAGS PDF", pdf_bytes,
                               "HookTags_Ready.pdf", "application/pdf", key="hookr_dl")
        send_tags_to(received, "preroll", "hookr")
        return

    # ── ✏️ Custom tags: type anything into the fields ─────────────────────────
    if src_mode == "✏️  Custom tags":
        st.caption("Type anything into each field — text prints exactly as entered "
                   "(blank fields stay blank). Pick a color for each tag.")
        n_cust = int(st.number_input("How many tags?", 1, 96, 6, 1, key="hookc_n"))
        TYPES = ["sativa", "hybrid", "indica"]
        TLAB = {"sativa": "🔴 Sativa", "hybrid": "🟢 Hybrid", "indica": "🟣 Indica"}
        hdr = st.columns([3, 3, 2, 2, 2])
        for c, t in zip(hdr, ["Brand line", "Strain / main line", "THC", "Price", "Color"]):
            c.markdown(f"<div style='font-size:11px;font-weight:700;text-transform:uppercase;"
                       f"letter-spacing:.06em;color:#6B7280'>{t}</div>", unsafe_allow_html=True)
        custom = []
        for i in range(n_cust):
            c1, c2, c3, c4, c5 = st.columns([3, 3, 2, 2, 2])
            b  = c1.text_input("Brand",  key=f"hookc_b_{i}", label_visibility="collapsed",
                               placeholder="PACKS | HEAVIES | 1G")
            s_ = c2.text_input("Strain", key=f"hookc_s_{i}", label_visibility="collapsed",
                               placeholder="BLUE ZUSHI")
            t_ = c3.text_input("THC",    key=f"hookc_t_{i}", label_visibility="collapsed",
                               placeholder="24 %")
            p  = c4.text_input("Price",  key=f"hookc_p_{i}", label_visibility="collapsed",
                               placeholder="$45")
            ty = c5.selectbox("Color",  TYPES, index=1, key=f"hookc_y_{i}",
                              format_func=lambda x: TLAB[x], label_visibility="collapsed")
            if any(x.strip() for x in (b, s_, t_, p)):
                custom.append({"brand": b.strip(), "strain": s_.strip(),
                               "thc": t_.strip(), "price": p.strip(), "type": ty})
        if not custom:
            st.info("Fill in at least one tag above.")
            return
        custom = apply_deals(custom, tab_deals, "hook_custom")
        from collections import Counter
        ccounts = Counter(r["type"] for r in custom)
        st.caption(f"**{len(custom)}** tags  ·  {ccounts.get('sativa',0)} sativa · "
                   f"{ccounts.get('hybrid',0)} hybrid · {ccounts.get('indica',0)} indica")
        if st.button("🖨️  GENERATE CUSTOM HOOK TAGS", type="primary", key="hookc_go"):
            grouped = {}
            for r in custom:
                grouped.setdefault(r["type"], []).append(r)
            with st.spinner(f"Building {len(custom)} custom hook tags…"):
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        if combine_pages:
                            pdf_bytes = combine_tags.build_combined(HOOK_TEMPLATES, custom, tmp)
                        else:
                            pdf_bytes = preroll_tags.build_separate(HOOK_TEMPLATES, grouped, tmp)
                except FileNotFoundError as e:
                    miss = getattr(e, "filename", "") or str(e)
                    if "pdftoppm" in str(miss):
                        st.error("`pdftoppm` not found — add **poppler-utils** to packages.txt "
                                 "(needed for mixing types on one page).")
                    elif "pdftk" in str(miss):
                        st.error("pdftk not found — add `pdftk` to packages.txt.")
                    else:
                        st.error(f"Missing file: {miss}")
                    return
                except Exception as e:
                    st.error(f"Error building tags: {e}")
                    return
            st.success(f"✅ {len(custom)} custom hook tags")
            st.download_button("📥  DOWNLOAD HOOK TAGS PDF", pdf_bytes,
                               "HookTags_Custom.pdf", "application/pdf", key="hookc_dl")
        send_tags_to(custom, "preroll", "hookc")
        return

    hook_file = st.file_uploader(" ", type=["csv"], key="hook_csv", label_visibility="collapsed")
    if hook_file is None:
        return

    df = pd.read_csv(hook_file)
    df.columns = [str(c).strip('="').strip() for c in df.columns]
    if "Product" not in df.columns:
        st.error("CSV must include a `Product` column.")
        return
    rows = build_tag_rows(df)
    if not rows:
        st.error("No valid product rows found in the CSV.")
        return
    n_outdoor = fix_outdoor_prices(rows)
    if n_outdoor:
        st.caption(f"🌤️ {n_outdoor} outdoor item(s) use the fixed outdoor price "
                   "(3.5G $4 · 28G $17.50), not the backoffice price.")

    from collections import Counter
    counts = Counter(r["type"] for r in rows)
    st.markdown(f"""
    <div class="metric-row">
      <div class="m-tile"><div class="m-num">{counts.get('sativa',0)}</div><div class="m-lbl">🔴 Sativa</div></div>
      <div class="m-tile"><div class="m-num">{counts.get('hybrid',0)}</div><div class="m-lbl">🟢 Hybrid</div></div>
      <div class="m-tile"><div class="m-num">{counts.get('indica',0)}</div><div class="m-lbl">🟣 Indica</div></div>
    </div>""", unsafe_allow_html=True)

    preview = pd.DataFrame(rows)[["brand", "strain", "thc", "price", "type"]]
    preview.columns = ["Brand", "Strain", "THC", "Price", "Type"]
    st.dataframe(preview, use_container_width=True, hide_index=True)

    # ── Choose what goes on the tags ──────────────────────────────────────────
    st.markdown('<div class="sec-head"><div class="sec-head-text">🎯 Choose items for the tags</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)
    mode_pick = st.radio("Selection mode", ["Pick items per tag", "Tag every imported item"],
                         horizontal=True, label_visibility="collapsed", key="hook_mode")

    def _opt_label(r):
        extra = " · ".join(x for x in [r.get("brand", ""), r.get("thc", ""), r.get("price", "")] if x)
        return f'{r["strain"]}  —  {extra}' if extra else r["strain"]

    labels, lab2row, _seen = [], {}, {}
    for r in rows:
        base = _opt_label(r)
        if base in _seen:
            _seen[base] += 1; lab = f"{base}  (#{_seen[base]})"
        else:
            _seen[base] = 1; lab = base
        labels.append(lab); lab2row[lab] = r
    TYPES = ["sativa", "hybrid", "indica"]
    TLAB = {"sativa": "🔴 Sativa", "hybrid": "🟢 Hybrid", "indica": "🟣 Indica"}

    if mode_pick == "Tag every imported item":
        chosen = rows
    else:
        cap = max(1, len(rows))
        n_tags = int(st.number_input("How many tags?", 1, 96, min(24, cap), 1, key="hook_n"))
        st.caption("Click a tag's box and just start typing to search. Fix its **type** if the "
                   "import mis-classified it — unclassified items default to 🟢 Hybrid.")
        b1, b2, _ = st.columns([1, 1, 3])
        if b1.button("↧  Auto-fill in order", key="hook_af"):
            for i in range(n_tags):
                st.session_state[f"hk_{i}"] = labels[i] if i < len(labels) else None
        if b2.button("✕  Clear all", key="hook_clr"):
            for i in range(n_tags):
                st.session_state[f"hk_{i}"] = None

        def render_slot(i):
            pk, tk, lk = f"hk_{i}", f"hkt_{i}", f"hkl_{i}"
            if st.session_state.get(pk) not in labels:
                st.session_state[pk] = None
            pc, tc = st.columns([5, 2])
            sel = pc.selectbox(f"Tag {i+1}", labels, key=pk, index=None,
                               placeholder="Type to search…")
            if sel is None:
                tc.selectbox("Type", TYPES, key=tk, format_func=lambda x: TLAB[x],
                            label_visibility="hidden", disabled=True)
                return None
            item = dict(lab2row[sel])
            auto = item.get("type", "hybrid")
            if st.session_state.get(lk) != sel:
                st.session_state[tk] = auto
                st.session_state[lk] = sel
            if st.session_state.get(tk) not in TYPES:
                st.session_state[tk] = auto
            item["type"] = tc.selectbox("Type", TYPES, key=tk,
                              format_func=lambda x: TLAB[x], label_visibility="hidden")
            return item

        chosen = []
        for t in range(n_tags):
            item = render_slot(t)
            if item:
                chosen.append(item)

    if not chosen:
        st.info("Pick at least one item above to place on a tag.")
        return

    chosen = edit_tag_lines(chosen, "hook")
    chosen = apply_deals(chosen, tab_deals, "hook")

    sel_counts = Counter(r["type"] for r in chosen)
    st.caption(f"Selected **{len(chosen)}** tags  ·  "
               f"{sel_counts.get('sativa',0)} sativa · {sel_counts.get('hybrid',0)} hybrid · {sel_counts.get('indica',0)} indica")

    if st.button("🖨️  GENERATE HOOK TAGS", type="primary"):
        grouped = {}
        for r in chosen:
            grouped.setdefault(r["type"], []).append(r)
        with st.spinner(f"Building {len(chosen)} hook tags…"):
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    if combine_pages:
                        pdf_bytes = combine_tags.build_combined(HOOK_TEMPLATES, chosen, tmp)
                    else:
                        pdf_bytes = preroll_tags.build_separate(HOOK_TEMPLATES, grouped, tmp)
            except FileNotFoundError as e:
                miss = getattr(e, "filename", "") or str(e)
                if "pdftoppm" in str(miss):
                    st.error("`pdftoppm` not found — add **poppler-utils** to packages.txt "
                             "(needed for mixing types on one page).")
                elif "pdftk" in str(miss):
                    st.error("pdftk not found — add `pdftk` to packages.txt.")
                else:
                    st.error(f"Missing file: {miss}")
                return
            except Exception as e:
                st.error(f"Error building tags: {e}")
                return
        st.success(f"✅ {len(chosen)} hook tags "
                   f"({sel_counts.get('sativa',0)} sativa · {sel_counts.get('hybrid',0)} hybrid · {sel_counts.get('indica',0)} indica)")
        st.download_button("📥  DOWNLOAD HOOK TAGS PDF", pdf_bytes,
                           "HookTags_Ready.pdf", "application/pdf")
    send_tags_to(chosen, "preroll", "hook")




# ════════════════════════════════════════════════════════════════════════════════
# TAB 6 — DEAD STOCK / AGING WATCH LIST
# ════════════════════════════════════════════════════════════════════════════════
def render_dead_stock():
    st.markdown('<div class="sec-head"><div class="sec-head-text">⏳ Aging Stock Watch List</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)

    howto = ("""
    <div class="instr-card"><div class="instr-title">📋 How to Export from Dutchie</div>
    <div class="instr-steps">
      <div class="instr-step"><span class="instr-icon">1</span><span>In Dutchie Backend, export your <strong>full inventory</strong> (any rooms/categories)</span></div>
      <div class="instr-step"><span class="instr-icon fire">🔥</span><span>Include at minimum: <strong>Package ID, Product, Available, Inventory date, Room</strong> (Expiration date and Vendor help too)</span></div>
      <div class="instr-step"><span class="instr-icon">i</span><span>This is a <strong>watch list to investigate</strong>, not a sales report — it flags old stock by age, not proven non-sales</span></div>
    </div></div>""")

    live, ds_file = _live_or_upload("Aging stock", "deadstock_csv", howto=howto)
    if live is None and ds_file is None:
        return
    try:
        df = live if live is not None else pd.read_csv(ds_file, dtype=str)
    except Exception as e:
        st.error(f"Could not read CSV: {e}")
        return

    # Search, Category and Brand: the same bar as Shelf tags and Inventory balance.
    if "Product" in df.columns:
        cat_col = next((c for c in df.columns if c.strip().lower() == "category"), None)
        keep = stock_filter.bar(
            "aging", df["Product"].astype(str).str.strip('="').tolist(),
            df[cat_col].astype(str).tolist() if cat_col else None, multi_cats=True)
        df = df[keep]

    # Only packages at least this old are listed: a couple of months on the shelf
    # is normal for plenty of products, so it starts at 90 days.
    days = st.slider("Show packages received at least this many days ago",
                     aging.WATCH_DAYS, 360, aging.PAGE_DAYS, step=15, format="%d days",
                     key="aging_min_days",
                     help="Slide right to see only the oldest stock, left to look further back.")

    today = date.today()
    pkgs, err = aging.packages(df, today, watch=days)
    if err:
        st.error(err)
        return
    groups = aging.watch_list(pkgs, watch=days)
    aged = [p for _, ps in groups for p in ps]
    expiring = [p for p in aged if p["days_to_exp"] is not None and p["days_to_exp"] < aging.EXP_SOON_DAYS]
    units, grams = aging.totals(aged)

    st.markdown(f"""
    <div class="checklist-summary">
      <div class="cs-tile cs-tile-total"><div class="cs-num">{len(pkgs)}</div><div class="cs-lbl">Packages</div></div>
      <div class="cs-tile cs-tile-afternoon"><div class="cs-num">{len(aged)}</div><div class="cs-lbl">⏳ Aged {days}+d</div></div>
      <div class="cs-tile cs-tile-handover"><div class="cs-num">{units:,}</div><div class="cs-lbl">Units in them{f" + {grams:,.0f} g bulk" if grams else ""}</div></div>
      <div class="cs-tile cs-tile-morning" style="border:none"><div class="cs-num" style="color:#FCA5A5">{len(expiring)}</div><div class="cs-lbl">🔴 Exp &lt;{aging.EXP_SOON_DAYS}d</div></div>
    </div>""", unsafe_allow_html=True)
    st.caption(f"One line per Metrc package, aged from the day the store received it (the export's "
               f"Inventory date). A package split across rooms is one line. \"Newer\" counts units of "
               f"the same product in packages under {days} days old.")

    if not aged:
        st.success(f"✅ No packages received {days}+ days ago. Inventory is fresh!")
        return

    def severity(age):
        if age >= 90:  return "critical"
        if age >= 60:  return "high"
        return "watch"

    def esc(t):
        return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def render_row(v):
        sev = severity(v["age"])
        flags = ""
        if v["days_to_exp"] is not None and v["days_to_exp"] < aging.EXP_SOON_DAYS:
            flags += ('<span class="ds-flag dsf-exp">⚠️ EXPIRED</span>' if v["days_to_exp"] < 0
                      else f'<span class="ds-flag dsf-exp">⏰ EXP {v["days_to_exp"]}d</span>')
        if v["on_sale"]:
            flags += '<span class="ds-flag dsf-sale">🏷️ ON SALE</span>'
        flags_html = f'<div class="ds-flags">{flags}</div>' if flags else ''
        got = v["received"]
        when = f'{v["dated_by"]} {got.month}/{got.day}/{got.year}'
        tag = (f'<b>Metrc {esc(aging.short_tag(v["tag"]))}</b> <span style="opacity:.6">{esc(v["tag"])}</span>'
               if v["tag"] else "No Metrc tag in export")
        bits = [when, ", ".join(sorted(v["rooms"])) or "—"]
        if v["vendor"]:
            bits.append(esc(v["vendor"]))
        if v["price"]:
            try:
                bits.append(f'${float(v["price"].lstrip("$")):,.2f}')
            except ValueError:
                bits.append(esc(v["price"]))
        if v["newer_units"]:
            bits.append(f'{v["newer_units"]:,.0f} newer units on hand')
        st.markdown(f"""
        <div class="ds-row ds-row-{sev}">
          <div class="ds-age">
            <div class="ds-age-num-{sev}">{v["age"]}</div>
            <div class="ds-age-unit">Days</div>
          </div>
          <div>
            <div class="ds-name">{esc(v["product"])}</div>
            <div class="ds-meta">{tag}</div>
            <div class="ds-meta">{" · ".join(bits)}</div>
            {flags_html}
          </div>
          <div class="ds-qty">
            <div class="ds-qty-num">{aging.qty_text(v).replace(" g", "")}</div>
            <div class="ds-qty-lbl">{"Grams" if v["unit"] == "g" else "Units"}</div>
          </div>
        </div>""", unsafe_allow_html=True)

    for cat, items in groups:
        st.markdown(f"""
        <div class="ds-group-hdr">
          <span>{esc(cat)}</span>
          <span class="ds-group-count">{len(items)} package(s) · oldest {items[0]["age"]}d</span>
        </div>""", unsafe_allow_html=True)
        for v in items:
            render_row(v)

    st.markdown("<br>", unsafe_allow_html=True)
    summary = {"packages": len(aged), "units": units, "grams": grams, "expiring": len(expiring),
               "total": len(pkgs), "days": days}
    st.download_button(
        "📥  DOWNLOAD AGING STOCK PDF",
        build_aging_pdf(groups, summary, today),
        f"AgingStock_Watchlist_{today.isoformat()}.pdf",
        "application/pdf",
    )




# ════════════════════════════════════════════════════════════════════════════════
# TAB 7 — CROSSWORD
# ════════════════════════════════════════════════════════════════════════════════
def _crossword_html(puzzle):
    """Build the interactive crossword as a self-contained HTML/JS component."""
    data_json = json.dumps(puzzle)
    # Approx component height: grid + clue panel. Grid drawn with CSS, scrollable.
    return """
<div id="xw-root">
  <style>
    #xw-root { font-family: 'Inter', -apple-system, sans-serif; color: #E2E8F0; }
    .xw-wrap { display: flex; flex-wrap: wrap; gap: 20px; align-items: flex-start; }
    .xw-grid-panel { flex: 1 1 420px; min-width: 300px; }
    .xw-clue-panel { flex: 1 1 320px; min-width: 260px; max-height: 620px; overflow-y: auto; }
    .xw-grid-scroll { overflow: auto; max-width: 100%; border-radius: 10px;
                      background: #0D1117; padding: 10px; border: 1px solid rgba(139,92,246,.25); }
    table.xw { border-collapse: collapse; margin: 0 auto; }
    table.xw td { width: 26px; height: 26px; padding: 0; position: relative;
                  border: 1px solid #2A3344; text-align: center; vertical-align: middle; }
    td.blk { background: #0D1117; border-color: #0D1117; }
    td.cell { background: #F8FAFC; cursor: pointer; }
    td.cell input { width: 100%; height: 100%; border: none; background: transparent;
                    text-align: center; font-size: 15px; font-weight: 700; color: #0F172A;
                    text-transform: uppercase; padding: 0; margin: 0; outline: none;
                    caret-color: transparent; cursor: pointer; }
    td.cell.hl input { background: rgba(167,139,250,.35); }
    td.cell.active input { background: rgba(245,200,66,.75); }
    td.cell.correct input { color: #059669; }
    td.cell.wrong input { color: #DC2626; }
    .xw-num { position: absolute; top: 0px; left: 1px; font-size: 7px;
              font-weight: 700; color: #475569; line-height: 1; pointer-events: none; }
    .xw-bar { display: flex; gap: 6px; flex-wrap: wrap; margin: 0 0 12px 0; }
    .xw-btn { background: linear-gradient(135deg,#8B5CF6,#5B21B6); color: #fff; border: none;
              border-radius: 8px; font-weight: 700; font-size: 10px; letter-spacing: .8px;
              text-transform: uppercase; padding: 9px 13px; cursor: pointer;
              font-family: inherit; transition: transform .15s; }
    .xw-btn:hover { transform: translateY(-1px); }
    .xw-btn.alt { background: #1E293B; border: 1px solid rgba(139,92,246,.3); }
    .xw-active-clue { background: #161B2A; border-left: 3px solid #A78BFA; border-radius: 8px;
                      padding: 12px 14px; margin-bottom: 12px; font-size: 14px; min-height: 20px;
                      color: #E2E8F0; }
    .xw-active-clue b { color: #A78BFA; }
    .xw-clue-head { font-family: 'Syne', sans-serif; font-size: 13px; font-weight: 800;
                    color: #A78BFA; letter-spacing: .5px; text-transform: uppercase;
                    margin: 14px 0 8px 0; border-bottom: 1px solid rgba(139,92,246,.2);
                    padding-bottom: 5px; }
    .xw-clue { font-size: 12.5px; color: #94A3B8; padding: 5px 8px; border-radius: 6px;
               cursor: pointer; line-height: 1.4; display: flex; gap: 7px; }
    .xw-clue:hover { background: rgba(139,92,246,.1); color: #E2E8F0; }
    .xw-clue.sel { background: rgba(167,139,250,.18); color: #fff; }
    .xw-clue .cn { font-weight: 700; color: #64748B; min-width: 20px; }
    .xw-clue.done .cn { color: #34D399; }
    .xw-win { background: rgba(52,211,153,.12); border: 1px solid rgba(52,211,153,.4);
              color: #6EE7B7; border-radius: 10px; padding: 14px; margin-bottom: 12px;
              font-weight: 700; text-align: center; display: none; }
  </style>

  <div class="xw-win" id="xw-win">🎉 Solved it! Nice work.</div>
  <div class="xw-bar">
    <button class="xw-btn" onclick="xwCheck()">✓ Check</button>
    <button class="xw-btn alt" onclick="xwRevealLetter()">Reveal Letter</button>
    <button class="xw-btn alt" onclick="xwRevealWord()">Reveal Word</button>
    <button class="xw-btn alt" onclick="xwClear()">Clear</button>
  </div>

  <div class="xw-wrap">
    <div class="xw-grid-panel">
      <div class="xw-active-clue" id="xw-active-clue">Click a square to begin.</div>
      <div class="xw-grid-scroll"><table class="xw" id="xw-table"></table></div>
    </div>
    <div class="xw-clue-panel">
      <div class="xw-clue-head">Across</div>
      <div id="xw-across"></div>
      <div class="xw-clue-head">Down</div>
      <div id="xw-down"></div>
    </div>
  </div>
</div>

<script>
const PUZ = __DATA__;
const H = PUZ.height, W = PUZ.width, SOL = PUZ.solution, NUMS = PUZ.numbers;
const ACROSS = PUZ.across, DOWN = PUZ.down;

let dir = "across";      // current direction
let cur = null;          // {r,c}
const inputs = {};       // "r,c" -> input element

function key(r,c){ return r+","+c; }
function isCell(r,c){ return r>=0 && r<H && c>=0 && c<W && SOL[r][c] !== null; }

// Build grid
const tbl = document.getElementById("xw-table");
for (let r=0; r<H; r++){
  const tr = document.createElement("tr");
  for (let c=0; c<W; c++){
    const td = document.createElement("td");
    if (SOL[r][c] === null){ td.className = "blk"; }
    else {
      td.className = "cell";
      const n = NUMS[key(r,c)];
      if (n){ const s=document.createElement("span"); s.className="xw-num"; s.textContent=n; td.appendChild(s); }
      const inp = document.createElement("input");
      inp.maxLength = 1;
      inp.dataset.r = r; inp.dataset.c = c;
      inp.addEventListener("focus", ()=>onFocus(r,c));
      inp.addEventListener("mousedown", (e)=>{ if (cur && cur.r===r && cur.c===c){ toggleDir(); }});
      inp.addEventListener("keydown", (e)=>onKey(e,r,c));
      inp.addEventListener("input", (e)=>onInput(e,r,c));
      td.appendChild(inp);
      inputs[key(r,c)] = inp;
    }
    tr.appendChild(td);
  }
  tbl.appendChild(tr);
}

function clearHL(){ document.querySelectorAll("td.cell").forEach(td=>td.classList.remove("hl","active")); }

function wordCells(r,c,d){
  const cells = [];
  let sr=r, sc=c;
  const dr = d==="down"?1:0, dc = d==="across"?1:0;
  while (isCell(sr-dr, sc-dc)){ sr-=dr; sc-=dc; }
  while (isCell(sr,sc)){ cells.push({r:sr,c:sc}); sr+=dr; sc+=dc; }
  return cells;
}

function findEntry(r,c,d){
  const cells = wordCells(r,c,d);
  if (cells.length<2) return null;
  const start = cells[0];
  const list = d==="across"?ACROSS:DOWN;
  return list.find(e=>e.row===start.r && e.col===start.c) || null;
}

function onFocus(r,c){
  cur = {r,c};
  // if current dir not valid here, switch
  if (wordCells(r,c,dir).length<2) dir = (dir==="across")?"down":"across";
  highlight();
}
function toggleDir(){
  const other = dir==="across"?"down":"across";
  if (cur && wordCells(cur.r,cur.c,other).length>=2){ dir=other; highlight(); }
}

function highlight(){
  clearHL();
  if (!cur) return;
  const cells = wordCells(cur.r,cur.c,dir);
  cells.forEach(({r,c})=>{ const td=inputs[key(r,c)].parentElement; td.classList.add("hl"); });
  const td = inputs[key(cur.r,cur.c)].parentElement; td.classList.add("active");
  const e = findEntry(cur.r,cur.c,dir);
  const box = document.getElementById("xw-active-clue");
  if (e){ box.innerHTML = "<b>"+e.num+" "+dir.toUpperCase()+"</b> &nbsp; "+e.clue+" &nbsp;("+e.len+")"; }
  // select in clue list
  document.querySelectorAll(".xw-clue").forEach(el=>el.classList.remove("sel"));
  if (e){ const el=document.getElementById("clue-"+dir+"-"+e.num); if(el) el.classList.add("sel"); }
}

function step(r,c,fwd=true){
  const dr = dir==="down"?1:0, dc = dir==="across"?1:0;
  let nr=r+(fwd?dr:-dr), nc=c+(fwd?dc:-dc);
  if (isCell(nr,nc)){ inputs[key(nr,nc)].focus(); }
}

function onInput(e,r,c){
  const v = e.target.value.toUpperCase().replace(/[^A-Z]/g,"");
  e.target.value = v;
  e.target.parentElement.classList.remove("correct","wrong");
  if (v){ step(r,c,true); }
  checkWin();
}
function onKey(e,r,c){
  const k = e.key;
  if (k==="Backspace"){
    if (!e.target.value){ e.preventDefault(); step(r,c,false);
      const dr=dir==="down"?1:0,dc=dir==="across"?1:0;
      const pr=r-dr,pc=c-dc; if(isCell(pr,pc)){inputs[key(pr,pc)].value="";}
    } else { e.target.parentElement.classList.remove("correct","wrong"); }
  } else if (k==="ArrowRight"){ e.preventDefault(); dir="across"; if(isCell(r,c+1))inputs[key(r,c+1)].focus(); else highlight(); }
  else if (k==="ArrowLeft"){ e.preventDefault(); dir="across"; if(isCell(r,c-1))inputs[key(r,c-1)].focus(); else highlight(); }
  else if (k==="ArrowDown"){ e.preventDefault(); dir="down"; if(isCell(r+1,c))inputs[key(r+1,c)].focus(); else highlight(); }
  else if (k==="ArrowUp"){ e.preventDefault(); dir="down"; if(isCell(r-1,c))inputs[key(r-1,c)].focus(); else highlight(); }
  else if (k===" "){ e.preventDefault(); toggleDir(); }
}

// Clue lists
function buildClues(list, dirName, container){
  list.forEach(e=>{
    const div = document.createElement("div");
    div.className = "xw-clue";
    div.id = "clue-"+dirName+"-"+e.num;
    div.innerHTML = "<span class='cn'>"+e.num+"</span><span>"+e.clue+"</span>";
    div.addEventListener("click", ()=>{ dir=dirName; inputs[key(e.row,e.col)].focus(); });
    container.appendChild(div);
  });
}
buildClues(ACROSS,"across",document.getElementById("xw-across"));
buildClues(DOWN,"down",document.getElementById("xw-down"));

function xwCheck(){
  for (let r=0;r<H;r++) for(let c=0;c<W;c++){
    if (SOL[r][c]===null) continue;
    const inp=inputs[key(r,c)]; const td=inp.parentElement;
    td.classList.remove("correct","wrong");
    if (inp.value){ td.classList.add(inp.value===SOL[r][c]?"correct":"wrong"); }
  }
}
function xwRevealLetter(){
  if(!cur) return;
  const inp=inputs[key(cur.r,cur.c)];
  inp.value=SOL[cur.r][cur.c];
  inp.parentElement.classList.add("correct");
  checkWin();
}
function xwRevealWord(){
  if(!cur) return;
  wordCells(cur.r,cur.c,dir).forEach(({r,c})=>{
    const inp=inputs[key(r,c)]; inp.value=SOL[r][c]; inp.parentElement.classList.add("correct");
  });
  checkWin();
}
function xwClear(){
  for(let r=0;r<H;r++)for(let c=0;c<W;c++){
    if(SOL[r][c]===null)continue;
    const inp=inputs[key(r,c)]; inp.value=""; inp.parentElement.classList.remove("correct","wrong");
  }
  document.getElementById("xw-win").style.display="none";
  markDoneClues();
}
function isEntryDone(e){
  const dr=e.dir==="down"?1:0,dc=e.dir==="across"?1:0;
  for(let i=0;i<e.len;i++){ const inp=inputs[key(e.row+dr*i,e.col+dc*i)]; if(!inp||inp.value!==SOL[e.row+dr*i][e.col+dc*i])return false; }
  return true;
}
function markDoneClues(){
  [["across",ACROSS],["down",DOWN]].forEach(([dn,list])=>{
    list.forEach(e=>{ const el=document.getElementById("clue-"+dn+"-"+e.num);
      if(el){ el.classList.toggle("done", isEntryDone(e)); } });
  });
}
function checkWin(){
  markDoneClues();
  for(let r=0;r<H;r++)for(let c=0;c<W;c++){
    if(SOL[r][c]===null)continue;
    if(inputs[key(r,c)].value!==SOL[r][c])return;
  }
  document.getElementById("xw-win").style.display="block";
}
</script>
""".replace("__DATA__", data_json)


def render_crossword():
    st.markdown('<div class="sec-head"><div class="sec-head-text">🧩 Daily Crossword</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)

    if not CROSSWORD_AVAILABLE:
        st.error("Crossword engine files missing — make sure `crossword_data.py` and `crossword_gen.py` are committed to your repo root.")
        return

    st.markdown("""
    <div class="instr-card"><div class="instr-title">🧩 How to Play</div>
    <div class="instr-steps">
      <div class="instr-step"><span class="instr-icon">1</span><span>Click a square and type. <strong>Click again</strong> (or press Space) to switch Across/Down</span></div>
      <div class="instr-step"><span class="instr-icon">2</span><span>Click any clue to jump to it. Arrow keys move around the grid</span></div>
      <div class="instr-step"><span class="instr-icon fire">🔥</span><span>50 words, fresh topics every puzzle — hit <strong>New Puzzle</strong> for a new board</span></div>
    </div></div>""", unsafe_allow_html=True)

    # Generate + cache the puzzle in session state
    if "xw_puzzle" not in st.session_state:
        with st.spinner("Building a fresh 50-word puzzle…"):
            st.session_state.xw_puzzle = generate_crossword(get_flat_word_list(), target=50)

    col_new, col_info = st.columns([1, 3])
    with col_new:
        if st.button("🔀  NEW PUZZLE", type="primary"):
            with st.spinner("Building a fresh puzzle…"):
                st.session_state.xw_puzzle = generate_crossword(
                    get_flat_word_list(), target=50, seed=random.randint(1, 10_000_000))
            st.rerun()

    puzzle = st.session_state.xw_puzzle
    with col_info:
        st.markdown(
            f'<div style="padding-top:10px;font-family:JetBrains Mono,monospace;font-size:12px;color:#94A3B8;">'
            f'{puzzle["word_count"]} words · {len(puzzle["across"])} across · {len(puzzle["down"])} down · '
            f'{puzzle["height"]}×{puzzle["width"]} grid</div>',
            unsafe_allow_html=True)

    # Estimate height: grid pixels + clue panel; allow generous space.
    grid_px = puzzle["height"] * 27 + 220
    components.html(_crossword_html(puzzle), height=max(640, grid_px), scrolling=True)


# DISABLED: with tab7:
#     render_crossword()


# ════════════════════════════════════════════════════════════════════════════════
# TAB 8 — BURN DOWN (cannabis hangman)
# ════════════════════════════════════════════════════════════════════════════════
def _hangman_html(entries):
    """Self-contained HTML/JS hangman with a burning-joint graphic."""
    data_json = json.dumps(entries)
    return r"""
<div id="hm-root">
  <style>
    #hm-root { font-family: 'Inter', -apple-system, sans-serif; color: #E2E8F0;
               max-width: 720px; margin: 0 auto; }
    .hm-stage { background: #0D1117; border: 1px solid rgba(245,158,11,.25);
                border-radius: 14px; padding: 10px; margin-bottom: 14px; text-align: center; }
    .hm-score { display: flex; justify-content: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
    .hm-pill { font-family: 'JetBrains Mono', monospace; font-size: 11px; font-weight: 700;
               padding: 6px 14px; border-radius: 50px; letter-spacing: .5px; }
    .hm-pill.cat { background: rgba(139,92,246,.13); border: 1px solid rgba(139,92,246,.3); color: #A78BFA; }
    .hm-pill.win { background: rgba(52,211,153,.13); border: 1px solid rgba(52,211,153,.3); color: #34D399; }
    .hm-pill.loss { background: rgba(239,68,68,.13); border: 1px solid rgba(239,68,68,.3); color: #FCA5A5; }
    .hm-pill.left { background: rgba(245,158,11,.13); border: 1px solid rgba(245,158,11,.3); color: #F59E0B; }
    .hm-word { text-align: center; font-family: 'JetBrains Mono', monospace; font-weight: 700;
               font-size: 26px; letter-spacing: 6px; color: #fff; margin: 6px 0 4px 0;
               line-height: 1.5; word-break: break-word; }
    .hm-word .sp { display: inline-block; width: 18px; }
    .hm-msg { text-align: center; min-height: 22px; font-size: 14px; font-weight: 600; margin-bottom: 12px; }
    .hm-msg.good { color: #34D399; } .hm-msg.bad { color: #FCA5A5; }
    .hm-keys { display: grid; grid-template-columns: repeat(9, 1fr); gap: 6px; max-width: 560px; margin: 0 auto 14px; }
    .hm-key { aspect-ratio: 1/1; border: none; border-radius: 8px; background: #1E293B;
              color: #E2E8F0; font-family: inherit; font-weight: 700; font-size: 15px;
              cursor: pointer; transition: transform .12s, background .12s; }
    .hm-key:hover:not(:disabled) { transform: translateY(-2px); background: #2A3344; }
    .hm-key.hit { background: linear-gradient(135deg,#10B981,#065F46); color: #fff; }
    .hm-key.miss { background: linear-gradient(135deg,#7F1D1D,#450a0a); color: #FCA5A5; }
    .hm-key:disabled { cursor: default; }
    .hm-bar { display: flex; gap: 8px; justify-content: center; flex-wrap: wrap; }
    .hm-btn { background: linear-gradient(135deg,#8B5CF6,#5B21B6); color: #fff; border: none;
              border-radius: 8px; font-weight: 700; font-size: 11px; letter-spacing: .8px;
              text-transform: uppercase; padding: 11px 22px; cursor: pointer; font-family: inherit;
              transition: transform .15s; }
    .hm-btn:hover { transform: translateY(-1px); }
    .hm-btn.alt { background: #1E293B; border: 1px solid rgba(139,92,246,.3); }
    @media (max-width: 480px){ .hm-keys{ grid-template-columns: repeat(7,1fr);} .hm-word{font-size:21px;letter-spacing:4px;} }
  </style>

  <div class="hm-score">
    <span class="hm-pill cat" id="hm-cat">—</span>
    <span class="hm-pill left" id="hm-left">6 puffs left</span>
    <span class="hm-pill win" id="hm-wins">Wins 0</span>
    <span class="hm-pill loss" id="hm-losses">Cashed 0</span>
  </div>

  <div class="hm-stage"><div id="hm-svg"></div></div>

  <div class="hm-word" id="hm-word"></div>
  <div class="hm-msg" id="hm-msg"></div>
  <div class="hm-keys" id="hm-keys"></div>

  <div class="hm-bar">
    <button class="hm-btn alt" id="hm-hint" onclick="hmHint()">💡 Hint</button>
    <button class="hm-btn" onclick="hmNew()">🔀 New Word</button>
  </div>
</div>

<script>
const BANK = __DATA__;
const MAXW = 6;
let answer = "", category = "", hint = "";
let guessed = new Set(), wrong = 0, over = false, wins = 0, losses = 0, hintUsed = false;

function pick(){
  const e = BANK[Math.floor(Math.random()*BANK.length)];
  answer = e[0]; category = e[1]; hint = e[2];
}

// ── Burning joint SVG ───────────────────────────────────────────────────────
function jointSVG(w){
  const frac = w / MAXW;
  const fullLeft = 70, filterX = 290, bodyLen = filterX - fullLeft;
  const burnX = fullLeft + bodyLen * frac;
  const cy = 110, th = 22, top = cy - th/2, bot = cy + th/2;
  let s = '<svg viewBox="0 0 360 200" width="100%" style="max-width:420px">';
  // filter
  s += `<rect x="${filterX}" y="${top}" width="26" height="${th}" rx="5" fill="#C49A6C"/>`;
  if (w < MAXW){
    // paper body
    s += `<rect x="${burnX}" y="${top}" width="${filterX-burnX+2}" height="${th}" rx="6" fill="#F5F3EB"/>`;
    s += `<line x1="${burnX+6}" y1="${cy}" x2="${filterX}" y2="${cy}" stroke="#DCD8CD" stroke-width="1"/>`;
    if (w > 0){
      // ember (layered glow)
      s += `<circle cx="${burnX}" cy="${cy}" r="15" fill="#4a1c00"/>`;
      s += `<circle cx="${burnX}" cy="${cy}" r="11" fill="#b43c0a"/>`;
      s += `<circle cx="${burnX}" cy="${cy}" r="7" fill="#ff8c1e"/>`;
      s += `<circle cx="${burnX}" cy="${cy}" r="3.5" fill="#ffdc78"/>`;
      // ash bits
      for (let i=0;i<w;i++){
        const ax = burnX - 14 - i*9, ay = cy + 6 + (i%2)*6;
        s += `<ellipse cx="${ax}" cy="${ay}" rx="3" ry="2" fill="#6e6e6e"/>`;
      }
      // smoke
      for (let i=0;i<3;i++){
        let path = `M ${burnX+i*3} ${cy-14}`;
        for (let t=1;t<6;t++){ path += ` Q ${burnX+i*3+(t%2?9:-9)} ${cy-14-t*9+4} ${burnX+i*3} ${cy-14-t*9}`; }
        s += `<path d="${path}" fill="none" stroke="#8a8a8a" stroke-width="2" stroke-linecap="round" opacity="${0.5 - i*0.12}"/>`;
      }
    }
  } else {
    // cashed: ash pile + filter only
    for (let i=0;i<8;i++){
      const ax = filterX - 12 - i*12, ay = cy + 8, r = 4 + (i%3);
      s += `<ellipse cx="${ax}" cy="${ay}" rx="${r}" ry="${r/2+1}" fill="#${(90+i*4).toString(16)}${(90+i*4).toString(16)}60"/>`;
    }
  }
  s += '</svg>';
  return s;
}

function renderWord(){
  const html = answer.split("").map(ch=>{
    if (ch === " ") return '<span class="sp"></span>';
    const show = guessed.has(ch) || over;
    return show ? ch : "_";
  }).join("");
  document.getElementById("hm-word").innerHTML = html;
}

function renderKeys(){
  const box = document.getElementById("hm-keys");
  box.innerHTML = "";
  for (let i=65;i<=90;i++){
    const ch = String.fromCharCode(i);
    const b = document.createElement("button");
    b.className = "hm-key"; b.textContent = ch;
    if (guessed.has(ch)){
      b.disabled = true;
      b.classList.add(answer.includes(ch) ? "hit" : "miss");
    }
    if (over) b.disabled = true;
    b.onclick = ()=>guess(ch);
    box.appendChild(b);
  }
}

function refresh(){
  document.getElementById("hm-svg").innerHTML = jointSVG(wrong);
  document.getElementById("hm-cat").textContent = category;
  document.getElementById("hm-left").textContent = (MAXW-wrong)+" puff"+((MAXW-wrong)===1?"":"s")+" left";
  document.getElementById("hm-wins").textContent = "Wins "+wins;
  document.getElementById("hm-losses").textContent = "Cashed "+losses;
  renderWord(); renderKeys();
}

function guess(ch){
  if (over || guessed.has(ch)) return;
  guessed.add(ch);
  const msg = document.getElementById("hm-msg");
  if (answer.includes(ch)){
    msg.className = "hm-msg good"; msg.textContent = "Nice — keep going!";
    // win?
    const done = answer.split("").every(c=>c===" "||guessed.has(c));
    if (done){ over=true; wins++; msg.textContent = "🎉 Solved it! Well played."; }
  } else {
    wrong++;
    if (wrong >= MAXW){ over=true; losses++;
      msg.className="hm-msg bad"; msg.innerHTML = "🔥 Cashed! It was <b>"+answer+"</b>"; }
    else { msg.className="hm-msg bad"; msg.textContent = "Puff burned — "+(MAXW-wrong)+" left."; }
  }
  refresh();
}

function hmHint(){
  if (over || hintUsed) return;
  hintUsed = true;
  const msg = document.getElementById("hm-msg");
  msg.className = "hm-msg"; msg.style.color = "#A78BFA";
  msg.textContent = "💡 " + hint;
  document.getElementById("hm-hint").disabled = true;
}

function hmNew(){
  pick(); guessed = new Set(); wrong = 0; over = false; hintUsed = false;
  const msg = document.getElementById("hm-msg"); msg.className="hm-msg"; msg.textContent="";
  document.getElementById("hm-hint").disabled = false;
  refresh();
}

document.addEventListener("keydown", (e)=>{
  const k = e.key.toUpperCase();
  if (k.length===1 && k>="A" && k<="Z") guess(k);
});

hmNew();
</script>
""".replace("__DATA__", data_json)


def render_hangman():
    st.markdown('<div class="sec-head"><div class="sec-head-text">🔥 Burn Down</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)

    if not HANGMAN_AVAILABLE:
        st.error("Game word bank missing — make sure `hangman_data.py` is committed to your repo root.")
        return

    st.markdown("""
    <div class="instr-card"><div class="instr-title">🔥 How to Play</div>
    <div class="instr-steps">
      <div class="instr-step"><span class="instr-icon">1</span><span>Guess the hidden word or phrase one letter at a time — tap a key or use your keyboard</span></div>
      <div class="instr-step"><span class="instr-icon fire">🔥</span><span>Every wrong letter <strong>burns the joint down</strong>. Six misses and it's <strong>Cashed</strong></span></div>
      <div class="instr-step"><span class="instr-icon">💡</span><span>Stuck? The category is always shown, and you get one <strong>Hint</strong> per word</span></div>
    </div></div>""", unsafe_allow_html=True)

    entries = get_hangman_entries()
    components.html(_hangman_html(entries), height=560, scrolling=True)


# DISABLED: with tab8:
#     render_hangman()


# ════════════════════════════════════════════════════════════════════════════════
# TAB 9 — PREROLL TAGS (color-coded by strain type)
# ════════════════════════════════════════════════════════════════════════════════
def render_preroll_tags():
    st.markdown('<div class="sec-head"><div class="sec-head-text">🌿 Preroll Hook Tags</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)

    if not PREROLL_AVAILABLE:
        st.error("Preroll engine missing — commit `preroll_tags.py` to your repo root.")
        return

    TEMPLATES = {
        "sativa": "Sativa_Prerolls.pdf",
        "hybrid": "Hybrid_Prerolls.pdf",
        "indica": "Indica_Prerolls.pdf",
    }
    SPLIT_TEMPLATES = {
        "sativa": "sativa_split_template.pdf",
        "hybrid": "hybrid_split_template.pdf",
        "indica": "indica_split_template.pdf",
    }
    WIDE_TEMPLATES = {
        "sativa": "Sativa_Prerolls_4in.pdf",
        "hybrid": "Hybrid_Prerolls_4in.pdf",
        "indica": "Indica_Prerolls_4in.pdf",
    }
    WIDE_SPLIT_TEMPLATES = {
        "sativa": "Sativa_Split_4in.pdf",
        "hybrid": "Hybrid_Split_4in.pdf",
        "indica": "Indica_Split_4in.pdf",
    }
    st.markdown("""
    <div class="instr-card"><div class="instr-title">📋 How it Works</div>
    <div class="instr-steps">
      <div class="instr-step"><span class="instr-icon">1</span><span>Export prerolls with <strong>Product, Strain, THC, Current price</strong></span></div>
      <div class="instr-step"><span class="instr-icon">🔴</span><span><strong>Sativa</strong> → red/orange border &nbsp;·&nbsp; <span style="color:#A78BFA"><strong>Indica</strong></span> → purple &nbsp;·&nbsp; <span style="color:#34D399"><strong>Hybrid / No&nbsp;Strain</strong></span> → blue/green</span></div>
      <div class="instr-step"><span class="instr-icon fire">🔥</span><span>Tags are grouped into <strong>color-coded pages by strain type</strong> in one PDF</span></div>
    </div></div>""", unsafe_allow_html=True)

    o1, o2, o3, o4 = st.columns([1.7, 1.3, 1.2, 1.5])
    _optsP, _recvP = handoff_source_options("preroll", ["📄  Import CSV", "✏️  Custom tags"])
    src_mode = o1.radio("Source", _optsP,
                        horizontal=True, label_visibility="collapsed", key="preroll_src")
    size_mode = o2.radio("Tag size", ["3.5 in", "4 in"], horizontal=True, key="preroll_size")
    wide = (size_mode == "4 in")
    split_mode = o3.toggle(
        "🔀  Split tags", value=False, key="preroll_split",
        help="2 strains per tag, side-by-side (20 per sheet). Each half gets its own "
             "strain-type colour frame, so a sativa can share a tag with an indica.")
    # Split tags always use the dual-colour design: each half carries its own
    # strain-type frame, so every two-item bin looks the same. The old static
    # split templates are retired and only used if build_dual.py is missing.
    dual_mode = bool(split_mode and DUAL_AVAILABLE)
    if split_mode:
        if dual_mode:
            o3.caption("each half gets its own strain color")
        else:
            st.warning("`build_dual.py` not found in the repo root — falling back to "
                       "the retired single-colour split templates.")
    combine_pages = o4.toggle(
        "📄  Mix types on one page", value=False, key="preroll_mix",
        help="Save paper: put sativa, hybrid and indica tags on the SAME sheet instead of "
             "a separate page per type. Each tag keeps its own colored border.")

    if wide:
        active_templates = WIDE_SPLIT_TEMPLATES if split_mode else WIDE_TEMPLATES
    else:
        active_templates = SPLIT_TEMPLATES if split_mode else TEMPLATES
    # Dual split builds its sheet from the single-strain base art, so that is what
    # has to be present — the retired split templates are not needed.
    need = (WIDE_TEMPLATES if wide else TEMPLATES) if dual_mode else active_templates
    missing = [f for f in need.values() if not os.path.exists(f)]
    if missing:
        st.error(("Missing 4 in template file(s) in repo root: " if wide else
                  "Missing split template file(s) in repo root: " if split_mode
                  else "Missing template file(s) in repo root: ") + ", ".join(missing))
        return
    if combine_pages and not COMBINE_AVAILABLE:
        st.warning("`combine_tags.py` not found in the repo root — falling back to "
                   "a separate page per strain type.")
        combine_pages = False
    elif combine_pages:
        o4.caption(f"mixing engine v{getattr(combine_tags, '__version__', '1.x — update combine_tags.py')}")

    # Picked once for the whole tab, above every source branch — see the note on
    # the same call in render_hook_tags().
    tab_deals = deal_controls("preroll")

    # ── 📥 Rows handed over from the Hook tag builder ─────────────────────────
    if _recvP and src_mode == _recvP:
        received = render_handoff_rows("preroll")
        received = edit_tag_lines(received, "preroll_recv")
        received = apply_deals(received, tab_deals, "preroll_recv")
        if not received:
            st.info("No tags left — clear the received batch or send a new one.")
            return
        from collections import Counter
        rc = Counter(r.get("type", "hybrid") for r in received)
        st.caption(f"**{len(received)}** tags  ·  {rc.get('sativa',0)} sativa · "
                   f"{rc.get('hybrid',0)} hybrid · {rc.get('indica',0)} indica")
        if st.button("🖨️  GENERATE PREROLL TAGS", type="primary", key="prr_go"):
            grouped = {}
            for r in received:
                grouped.setdefault(r.get("type", "hybrid"), []).append(r)
            with st.spinner(f"Building {len(received)} preroll tags…"):
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        if dual_mode:
                            pdf_bytes = build_dual.build_sheet(
                                received, tmp, size=("4" if wide else "3.5"))
                        elif combine_pages:
                            pdf_bytes = combine_tags.build_combined(
                                active_templates, received, tmp,
                                pair=2 if split_mode else 1)
                        else:
                            pdf_bytes = preroll_tags.build_separate(active_templates, grouped, tmp)
                except FileNotFoundError as e:
                    miss = getattr(e, "filename", "") or str(e)
                    if "pdftoppm" in str(miss):
                        st.error("`pdftoppm` not found — add **poppler-utils** to packages.txt "
                                 "(needed for mixing types on one page).")
                    elif "pdftk" in str(miss):
                        st.error("pdftk not found — add `pdftk` to packages.txt.")
                    else:
                        st.error(f"Missing file: {miss}")
                    return
                except Exception as e:
                    st.error(f"Error building tags: {e}")
                    return
            st.success(f"✅ {len(received)} preroll tags")
            st.download_button("📥  DOWNLOAD PREROLL TAGS PDF", pdf_bytes,
                               "Preroll_Tags.pdf", "application/pdf", key="prr_dl")
        send_tags_to(received, "hook", "prr")
        return

    # ── ✏️ Custom tags: type anything into the fields ─────────────────────────
    if src_mode == "✏️  Custom tags":
        if split_mode:
            st.caption("Split mode: **each row below is one half of a tag** — two rows of the "
                       "same color pair up side-by-side on one tag. Text prints exactly as entered.")
        else:
            st.caption("Type anything into each field — text prints exactly as entered "
                       "(blank fields stay blank). Pick a color for each tag.")
        row_word = "half-tags" if split_mode else "tags"
        n_cust = int(st.number_input(f"How many {row_word}?", 1, 60,
                                     10 if not split_mode else 12, 1, key="prc_n"))
        TYPES = ["sativa", "hybrid", "indica"]
        TLAB = {"sativa": "🔴 Sativa", "hybrid": "🟢 Hybrid", "indica": "🟣 Indica"}
        hdr = st.columns([3, 3, 2, 2, 2])
        for c, t in zip(hdr, ["Brand line", "Strain / main line", "THC", "Price", "Color"]):
            c.markdown(f"<div style='font-size:11px;font-weight:700;text-transform:uppercase;"
                       f"letter-spacing:.06em;color:#6B7280'>{t}</div>", unsafe_allow_html=True)
        custom = []
        for i in range(n_cust):
            c1, c2, c3, c4, c5 = st.columns([3, 3, 2, 2, 2])
            b  = c1.text_input("Brand",  key=f"prc_b_{i}", label_visibility="collapsed",
                               placeholder="PACKS | HEAVIES | 1G")
            s_ = c2.text_input("Strain", key=f"prc_s_{i}", label_visibility="collapsed",
                               placeholder="BLUE ZUSHI")
            t_ = c3.text_input("THC",    key=f"prc_t_{i}", label_visibility="collapsed",
                               placeholder="24 %")
            p  = c4.text_input("Price",  key=f"prc_p_{i}", label_visibility="collapsed",
                               placeholder="$45")
            ty = c5.selectbox("Color",  TYPES, index=1, key=f"prc_y_{i}",
                              format_func=lambda x: TLAB[x], label_visibility="collapsed")
            if any(x.strip() for x in (b, s_, t_, p)):
                custom.append({"brand": b.strip(), "strain": s_.strip(),
                               "thc": t_.strip(), "price": p.strip(), "type": ty})
        if not custom:
            st.info("Fill in at least one tag above.")
            return
        custom = apply_deals(custom, tab_deals, "preroll_custom")
        from collections import Counter
        ccounts = Counter(r["type"] for r in custom)
        st.caption(f"**{len(custom)}** {row_word}  ·  {ccounts.get('sativa',0)} sativa · "
                   f"{ccounts.get('hybrid',0)} hybrid · {ccounts.get('indica',0)} indica")
        if st.button("🖨️  GENERATE CUSTOM PREROLL TAGS", type="primary", key="prc_go"):
            grouped = {}
            for r in custom:
                grouped.setdefault(r["type"], []).append(r)
            with st.spinner(f"Building {len(custom)} custom preroll tags…"):
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        if dual_mode:
                            pdf_bytes = build_dual.build_sheet(custom, tmp, size=('4' if wide else '3.5'))
                        elif combine_pages:
                            pdf_bytes = combine_tags.build_combined(active_templates, custom, tmp,
                                                                      pair=2 if split_mode else 1)
                        else:
                            pdf_bytes = preroll_tags.build_separate(active_templates, grouped, tmp)
                except FileNotFoundError as e:
                    miss = getattr(e, "filename", "") or str(e)
                    if "pdftoppm" in str(miss):
                        st.error("`pdftoppm` not found — add **poppler-utils** to packages.txt "
                                 "(needed for mixing types on one page).")
                    elif "pdftk" in str(miss):
                        st.error("pdftk not found — add `pdftk` to packages.txt.")
                    else:
                        st.error(f"Missing file: {miss}")
                    return
                except Exception as e:
                    st.error(f"Error building tags: {e}")
                    return
            st.success(f"✅ {len(custom)} custom preroll {row_word}")
            st.download_button("📥  DOWNLOAD PREROLL TAGS PDF", pdf_bytes,
                               ("Preroll_Dual_Custom.pdf" if dual_mode else
                                "Preroll_Split_4in_Custom.pdf" if (split_mode and wide) else
                                "Preroll_Split_Custom.pdf" if split_mode else
                                "Preroll_4in_Custom.pdf" if wide else "Preroll_Custom.pdf"),
                               "application/pdf", key="prc_dl")
        send_tags_to(custom, "hook", "prc")
        return

    pr_file = st.file_uploader(" ", type=["csv"], key="preroll_csv", label_visibility="collapsed")
    if pr_file is None:
        return

    df = pd.read_csv(pr_file)
    df.columns = [str(c).strip('="').strip() for c in df.columns]
    if "Product" not in df.columns or "Strain" not in df.columns:
        st.error("CSV must include at least `Product` and `Strain` columns.")
        return
    price_col = "Current price" if "Current price" in df.columns else "Price"

    rows = build_tag_rows(df)
    if not rows:
        st.error("No valid product rows found in the CSV.")
        return

    from collections import Counter
    counts = Counter(r["type"] for r in rows)
    st.markdown(f"""
    <div class="metric-row">
      <div class="m-tile"><div class="m-num">{counts.get('sativa',0)}</div><div class="m-lbl">🔴 Sativa</div></div>
      <div class="m-tile"><div class="m-num">{counts.get('hybrid',0)}</div><div class="m-lbl">🟢 Hybrid</div></div>
      <div class="m-tile"><div class="m-num">{counts.get('indica',0)}</div><div class="m-lbl">🟣 Indica</div></div>
    </div>""", unsafe_allow_html=True)

    preview = pd.DataFrame(rows)[["brand", "strain", "thc", "price", "type"]]
    preview.columns = ["Brand", "Strain", "THC", "Price", "Type"]
    st.dataframe(preview, use_container_width=True, hide_index=True)

    # ── Choose what goes on the tags ──────────────────────────────────────────
    st.markdown('<div class="sec-head"><div class="sec-head-text">🎯 Choose items for the tags</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)
    mode_pick = st.radio("Selection mode",
                         ["Pick items per tag", "Tag every imported item"],
                         horizontal=True, label_visibility="collapsed")

    def _opt_label(r):
        extra = " · ".join(x for x in [r.get("brand", ""), r.get("thc", ""), r.get("price", "")] if x)
        return f'{r["strain"]}  —  {extra}' if extra else r["strain"]

    labels, lab2row, _seen = [], {}, {}
    for r in rows:
        base = _opt_label(r)
        if base in _seen:
            _seen[base] += 1; lab = f"{base}  (#{_seen[base]})"
        else:
            _seen[base] = 1; lab = base
        labels.append(lab); lab2row[lab] = r

    TYPES = ["sativa", "hybrid", "indica"]
    TLAB = {"sativa": "🔴 Sativa", "hybrid": "🟢 Hybrid", "indica": "🟣 Indica"}

    if mode_pick == "Tag every imported item":
        chosen = rows
    else:
        per_tag = 2 if split_mode else 1
        cap = max(1, (len(rows) + per_tag - 1) // per_tag)
        n_tags = int(st.number_input("How many tags?", 1, 60, min(10, cap), 1))
        st.caption("Click a slot's box and just start typing to search. Fix its **type** if the "
                   "import mis-classified it — unclassified items default to 🟢 Hybrid."
                   + ("  For split tags, pair two same-type strains." if split_mode else ""))
        b1, b2, _ = st.columns([1, 1, 3])
        if b1.button("↧  Auto-fill in order"):
            for i in range(n_tags * per_tag):
                st.session_state[f"pk_{i}"] = labels[i] if i < len(labels) else None
        if b2.button("✕  Clear all"):
            for i in range(n_tags * per_tag):
                st.session_state[f"pk_{i}"] = None

        def render_slot(i, label, prod_col, type_col):
            pk, tk, lk = f"pk_{i}", f"tp_{i}", f"lp_{i}"
            if st.session_state.get(pk) not in labels:
                st.session_state[pk] = None
            sel = prod_col.selectbox(label, labels, key=pk, index=None,
                                     placeholder="Type to search…")
            if sel is None:
                type_col.selectbox("Type", TYPES, key=tk, format_func=lambda x: TLAB[x],
                                   label_visibility="hidden", disabled=True)
                return None
            item = dict(lab2row[sel])
            auto = item.get("type", "hybrid")
            if st.session_state.get(lk) != sel:                 # product changed -> reset type to auto
                st.session_state[tk] = auto
                st.session_state[lk] = sel
            if st.session_state.get(tk) not in TYPES:
                st.session_state[tk] = auto
            item["type"] = type_col.selectbox("Type", TYPES, key=tk,
                              format_func=lambda x: TLAB[x], label_visibility="hidden")
            return item

        chosen = []
        for t in range(n_tags):
            if split_mode:
                st.markdown(f"**Tag {t+1}**")
                c = st.columns([3, 1, 3, 1])
                li = render_slot(t*2,     "Left",  c[0], c[1])
                ri = render_slot(t*2 + 1, "Right", c[2], c[3])
                chosen += [x for x in (li, ri) if x]
            else:
                pc, tc = st.columns([5, 2])
                item = render_slot(t, f"Tag {t+1}", pc, tc)
                if item:
                    chosen.append(item)

    if not chosen:
        st.info("Pick at least one item above to place on a tag.")
        return

    chosen = edit_tag_lines(chosen, "preroll")
    chosen = apply_deals(chosen, tab_deals, "preroll")

    sel_counts = Counter(r["type"] for r in chosen)
    n_out = (len(chosen) + 1) // 2 if split_mode else len(chosen)
    st.caption(f"Selected **{len(chosen)}** items → **{n_out}** {'split ' if split_mode else ''}tags  ·  "
               f"{sel_counts.get('sativa',0)} sativa · {sel_counts.get('hybrid',0)} hybrid · {sel_counts.get('indica',0)} indica")

    if st.button("🖨️  GENERATE PREROLL TAGS", type="primary"):
        grouped = {}
        for r in chosen:
            grouped.setdefault(r["type"], []).append(r)
        with st.spinner(f"Building {n_out} tags…"):
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    if dual_mode:
                        pdf_bytes = build_dual.build_sheet(chosen, tmp, size=('4' if wide else '3.5'))
                    elif combine_pages:
                        pdf_bytes = combine_tags.build_combined(active_templates, chosen, tmp,
                                                                  pair=2 if split_mode else 1)
                    else:
                        pdf_bytes = preroll_tags.build_separate(active_templates, grouped, tmp)
            except FileNotFoundError as e:
                miss = getattr(e, "filename", "") or str(e)
                if "pdftoppm" in str(miss):
                    st.error("`pdftoppm` not found — add **poppler-utils** to packages.txt "
                             "(needed for mixing types on one page).")
                elif "pdftk" in str(miss):
                    st.error("pdftk not found — add `pdftk` to packages.txt.")
                else:
                    st.error(f"Missing file: {miss}")
                return
            except Exception as e:
                st.error(f"Error building tags: {e}")
                return
        st.success(f"✅ {len(chosen)} prerolls → {n_out} {'split ' if split_mode else ''}tags "
                   f"({sel_counts.get('sativa',0)} sativa · {sel_counts.get('hybrid',0)} hybrid · {sel_counts.get('indica',0)} indica)")
        st.download_button("📥  DOWNLOAD PREROLL TAGS PDF", pdf_bytes,
                           ("Preroll_Dual_Tags.pdf" if dual_mode else
                            "Preroll_Split_4in_Tags.pdf" if (split_mode and wide) else
                            "Preroll_Split_Tags.pdf" if split_mode else
                            "Preroll_4in_Tags.pdf" if wide else "Preroll_Tags.pdf"),
                           "application/pdf")
    send_tags_to(chosen, "hook", "preroll")




# ════════════════════════════════════════════════════════════════════════════════
# TAB 5 — STORE TOOLS  (self-contained HTML mini-apps run + download)
# ════════════════════════════════════════════════════════════════════════════════
def render_store_tools():
    st.markdown('<div class="sec-head"><div class="sec-head-text">🧰 Store Tools</div><div class="sec-head-line"></div></div>', unsafe_allow_html=True)
    st.markdown("""
    <div class="instr-card"><div class="instr-title">📋 How it Works</div>
    <div class="instr-steps">
      <div class="instr-step"><span class="instr-icon">1</span><span>Pick a tool below — it runs right here in the app</span></div>
      <div class="instr-step"><span class="instr-icon">💾</span><span>Data is saved in <strong>this browser on this device</strong> — nothing is uploaded</span></div>
      <div class="instr-step"><span class="instr-icon fire">⬇️</span><span>Use <strong>Download</strong> to run a standalone copy (best for a tablet at the door)</span></div>
    </div></div>""", unsafe_allow_html=True)

    TOOLS = {
        "🚗  Curbside Arrivals":    ("curbside-tracker.html",    900),
        "☕  Break & Lunch Tracker": ("break-lunch-tracker.html", 940),
    }
    choice = st.radio("Tool", list(TOOLS.keys()), horizontal=True,
                      label_visibility="collapsed", key="store_tool_pick")
    fname, height = TOOLS[choice]

    try:
        html = open(fname, encoding="utf-8").read()
    except FileNotFoundError:
        st.error(f"`{fname}` isn't in the repo yet — commit it to your repo root next to app.py.")
        return

    if fname == "break-lunch-tracker.html":
        html, store = _connect_break_tracker(html)
        if store:
            st.caption(f"Managers sign in from the **{store}** list, adding their own name "
                       "the first time; every Admin change is "
                       "recorded under **Settings → Break & lunch tracker**. Switch store "
                       "at the top of the sidebar.")
            fname = f"break-lunch-tracker-{re.sub(r'[^a-z0-9]+', '-', store.lower())}.html"

    components.html(html, height=height, scrolling=True)

    st.download_button(f"⬇️  Download {choice.strip()} (standalone)", data=html,
                       file_name=fname, mime="text/html", key=f"dl_{fname}")
    st.caption("Tip: the embedded view and a downloaded copy keep their data separately. "
               "On an iPad/tablet, download the file and open it (or host it on a static site) "
               "so saved entries persist reliably.")


def _connect_break_tracker(html):
    """Give the tracker the store and the Supabase connection it signs managers
    in with and records Admin changes to. Returns (html, store or None).

    The key ends up in the page, which is why the break tables only let it add
    history rows and never change or delete them — see README.
    """
    url, key = supabase_creds()
    store = studio.context()["store"]
    if not url:
        st.warning("Managers can't sign in to Admin here: there is no Supabase "
                   "connection in the app's secrets.")
        return html, None
    cfg = json.dumps({"url": url, "key": key, "store": store}).replace("</", "<\\/")
    marker = "const CONFIG = null; // ZB_CONFIG"
    if marker not in html:
        st.error("break-lunch-tracker.html has lost its `ZB_CONFIG` line, so it can't be "
                 "connected.")
        return html, None
    return html.replace(marker, f"const CONFIG = {cfg}; // ZB_CONFIG"), store




# ════════════════════════════════════════════════════════════════════════════════
# TAB 7 — SETTINGS
# ════════════════════════════════════════════════════════════════════════════════
def _settings_usage():
    usage.settings_view(STORE_TZ, studio.KNOWN_STORES,
                        [pg.title for pages in _SECTIONS.values() for pg in pages])
    terp_match.demand_view(studio.KNOWN_STORES, STORE_TZ)


# Settings used to be seven tools stacked on one long page. Now it is a row of sections
# and only the chosen one is drawn (so the page is short, and quicker to open). The
# choice rides in the address (?section=usage), so each section can be bookmarked.
# Feedback is first and is what Settings opens on.
def _settings_sections():
    """{key: (label, draw)}, in the order they show. Built when Settings opens, because the
    sections are defined further down this file."""
    return {
        "feedback": ("📬 Feedback", lambda: support.settings_inbox(STORE_TZ)),
        "deals":    ("🏷️ Weekly deals", _settings_deals),
        "usage":    ("📊 Usage & demand", _settings_usage),
        "types":    ("🧬 Strain types",
                     lambda: terp_match.type_check_view(studio.KNOWN_STORES, _brand_check)),
        "breaks":   ("☕ Break & lunch", _settings_break),
        "links":    ("🔗 Store links",
                     lambda: usage.store_links(studio.KNOWN_STORES, "https://ziggyz.streamlit.app")),
    }


def _feedback_open():
    """Open feedback and support requests, for the Settings link and the Feedback tab."""
    try:
        return support.open_count(init_supabase())
    except Exception:                                        # noqa: BLE001
        return None


def render_settings():
    st.markdown('<div class="sec-head"><div class="sec-head-text">⚙️ Settings</div>'
                '<div class="sec-head-line"></div></div>', unsafe_allow_html=True)
    sections = _settings_sections()
    keys = list(sections)
    want = st.query_params.get("section", "feedback")
    if want not in keys:
        want = "feedback"
    waiting = _feedback_open()

    def label(k):
        name = sections[k][0]
        return f"{name} ({waiting})" if k == "feedback" and waiting else name

    pick = st.segmented_control("Settings section", keys, default=want, format_func=label,
                                key="set_section", label_visibility="collapsed") or want
    if st.query_params.get("section") != pick:
        st.query_params["section"] = pick
    st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
    sections[pick][1]()


STORE_TZ = "America/Detroit"   # every store is in Michigan; history shows their local time


def _settings_break():
    """Who can sign in to the break tracker's Admin tab, and what they changed."""
    from zoneinfo import ZoneInfo
    from datetime import timedelta

    st.markdown('<div class="cat-hdr">☕ Break & lunch tracker</div>', unsafe_allow_html=True)
    db = init_supabase()
    if db is None:
        st.warning("No Supabase connection — managers and the edit history live there.")
        return
    try:
        everyone = break_store.managers(db, include_inactive=True)
    except break_store.StoreError as e:
        st.error("The break tracker tables aren't set up in Supabase yet — run the SQL in "
                 f"README → **Break & lunch tracker**. (`{e}`)")
        return

    ctx_store = studio.context()["store"]
    stores = sorted(set(studio.context()["stores"]) | {m["store"] for m in everyone})

    # ── Managers ──
    st.markdown("**Managers** — the names on each store's sign-in list. Managers add "
                "their own name the first time they open Admin, so this is mostly for "
                "tidying up: removing a typo or someone who has left takes them off the "
                "list, and what they changed stays in the history.")
    if not stores:
        st.info("No stores known yet. Save a weekly deals sheet so the store list is available.")
        return
    store = st.selectbox("Store", stores, key="brk_mgr_store",
                         index=stores.index(ctx_store) if ctx_store in stores else 0)
    active = [m for m in everyone if m["store"] == store and m["active"]]
    if not active:
        st.caption(f"Nobody has signed in at {store} yet.")
    for m in active:
        c1, c2 = st.columns([5, 1.2])
        c1.markdown(m["name"])
        if c2.button("Remove", key=f"brk_rm_{m['id']}"):
            try:
                break_store.remove_manager(db, m)
            except break_store.StoreError as e:
                st.error(f"Could not remove {m['name']}: {e}")
            else:
                st.rerun()
    with st.form("brk_add", clear_on_submit=True, border=False):
        a1, a2 = st.columns([5, 1.2], vertical_alignment="bottom")
        new = a1.text_input(f"Add a name to {store} yourself", max_chars=break_store.NAME_MAX,
                            placeholder="Name as it should appear in the history")
        if a2.form_submit_button("Add", width="stretch") and new.strip():
            try:
                outcome = break_store.add_manager(db, store, new)
            except break_store.StoreError as e:
                st.error(str(e))
            else:
                st.success(f"{break_store.clean_name(new)} {outcome}.")
                st.rerun()

    # ── History ──
    st.markdown("**Edit history** — every change made in the tracker's Admin tab, and "
                "every change to the manager lists above. It can be added to but not "
                "edited or deleted.")
    tz = ZoneInfo(STORE_TZ)
    today = datetime.now(tz).date()
    h1, h2 = st.columns([2, 3])
    pick = h1.selectbox("Store", ["All stores"] + stores, key="brk_hist_store")
    span = h2.date_input("Dates", (today - timedelta(days=6), today), max_value=today,
                         key="brk_hist_dates")
    span = tuple(span) if isinstance(span, (list, tuple)) else (span,)
    first, last = span[0], span[-1]          # a half-picked range is one day
    since = datetime.combine(first, datetime.min.time(), tz)
    until = datetime.combine(last + timedelta(days=1), datetime.min.time(), tz)
    try:
        rows = break_store.history(db, None if pick == "All stores" else pick, since, until)
    except break_store.StoreError as e:
        st.error(f"Could not read the history: {e}")
        return
    if not rows:
        st.caption("Nothing recorded for that store and those dates.")
        return

    def when(ts):
        t = ts.astimezone(tz)
        return f"{t:%b} {t.day}, {t.hour % 12 or 12}:{t:%M %p}"

    table = []
    for r in rows:
        got, dev = break_store.parse_ts(r["at"]), break_store.parse_ts(r["device_at"])
        note = ""
        # The database stamps "Received" itself. A tablet clock set wrong, or a
        # change that sat in the outbox while the tablet was offline, shows up
        # as a gap between the two.
        if dev and got:
            gap = (got - dev).total_seconds()
            if gap < -120:
                note = "⚠️ tablet clock was ahead"
            elif gap > 600:
                note = f"sent {int(gap // 60)} min late (offline)"
        table.append({"When": when(dev or got), "Received": when(got) if got else "",
                      "Store": r["store"], "Manager": r["manager"], "Action": r["action"],
                      "Detail": r["detail"], "Device": r["device"], "Note": note})
    df = pd.DataFrame(table)
    st.caption(f"{len(df)} change{'s' if len(df) != 1 else ''}, newest first. Times are "
               "Michigan time. **When** is the tablet's clock; **Received** is the "
               "database's, which the tablet can't change.")
    st.dataframe(df, hide_index=True, width="stretch")
    st.download_button("⬇️  Download as CSV", df.to_csv(index=False).encode("utf-8"),
                       file_name=f"break-history-{first}-to-{last}.csv", mime="text/csv",
                       key="brk_hist_csv")


def _settings_deals():
    """Stored weekly deals: what is held, and getting rid of a week."""
    st.markdown('<div class="cat-hdr">🏷️ Weekly deals storage</div>',
                unsafe_allow_html=True)

    if not (DEALS_AVAILABLE and DEAL_STORE_AVAILABLE):
        st.error("`deals.py` or `deal_store.py` is missing from the repo root.")
        return
    db = init_supabase()
    if db is None:
        st.warning("No Supabase connection — check **SUPABASE_URL** and **SUPABASE_KEY** "
                   "in the app's secrets. Weeks cannot be stored or deleted until that "
                   "is fixed.")
        return
    try:
        stored = deal_store.weeks(db)
    except deal_store.StoreError as e:
        st.error(f"Supabase refused the request — `{e}`")
        return

    if not stored:
        st.info(f"No weeks stored. Upload a sheet in the tag tabs and press Save. "
                f"The newest {deal_store.KEEP} are kept; older ones drop off on their own.")
        return

    st.caption(f"{len(stored)} of {deal_store.KEEP} slots used. A week uploaded again "
               "replaces the one stored under that date rather than pushing the other out.")

    for w in stored:
        week = w["week"]
        live = deal_store.is_current(week)
        c1, c2, c3 = st.columns([3, 3, 1.4])
        c1.markdown(f"**{deal_store.week_label(week)}**"
                    + ("  ·  :green[covers today]" if live else "  ·  :grey[not this week]"))
        c2.caption(f"`{w['name'] or 'unnamed'}`"
                   + (f"  ·  saved {w['uploaded_at'][:10]}" if w["uploaded_at"] else ""))

        key = f"set_del_{week.isoformat()}"
        if st.session_state.get(f"{key}_armed"):
            # Deleting is not undoable and the sheet may not be to hand, so the
            # button asks once rather than going on the first click.
            warn = (" This is the week that covers today — tags will print without "
                    "sale bubbles until another is uploaded." if live else "")
            st.warning(f"Delete **{deal_store.week_label(week)}**?{warn}")
            d1, d2, _ = st.columns([1.2, 1.2, 4])
            if d1.button("Yes, delete", type="primary", key=f"{key}_yes"):
                try:
                    deal_store.delete(db, week)
                except deal_store.StoreError as e:
                    st.error(f"Could not delete: {e}")
                else:
                    st.session_state.pop(f"{key}_armed", None)
                    st.success(f"Deleted {deal_store.week_label(week)}.")
                    st.rerun()
            if d2.button("Cancel", key=f"{key}_no"):
                st.session_state.pop(f"{key}_armed", None)
                st.rerun()
        elif c3.button("🗑️ Delete", key=key):
            st.session_state[f"{key}_armed"] = True
            st.rerun()

    with st.expander("What is stored", expanded=False):
        st.caption(
            "The parsed store columns from the weekly export — roughly 24KB a week, "
            "not the 2MB file. Each week keeps every store's column, so one upload "
            "serves all locations and the tag tabs pick which column to read.")

    _settings_deal_check(db, stored)


def _unmatched_deals(sheet, db):
    """Per store, the sheet's deals that no product in its live stock takes, so
    a misspelled brand ("Smoorehouse") is caught before tags print without it.
    Deals that only meet deli flower are left out: deli never gets a product
    bubble, by design. Returns ({deal text: [stores]}, [stores with no stock])."""
    misses, no_stock = {}, []
    for store in sheet.stores:
        got = live_stock.latest(db, store)
        if not got:
            no_stock.append(store)
            continue
        rows = build_tag_rows(got[0])
        for d in sheet.deals(store):
            if d.section.startswith("bulk flower"):    # deli shelf: no bubble by design
                continue
            if any(deals_mod.matches(d, r) for r in rows):
                continue
            deli = [r for r in rows if deals_mod.is_deli(r)]
            if any(deals_mod._brand_hit(b, deals_mod._norm(r.get("brand", "")))
                   for r in deli for b in d.brands):
                continue
            misses.setdefault(d.text, []).append(store)
    return misses, no_stock


def _settings_deal_check(db, stored):
    """Check a stored week's deals against every store's live stock."""
    st.markdown('<div class="cat-hdr">🔎 Deals that match nothing in stock</div>',
                unsafe_allow_html=True)
    st.caption("Runs the sheet against each store's live stock and lists the deals no product "
               "takes: usually a brand spelled differently from Dutchie, or a brand not in stock. "
               "Those deals print no bubble anywhere. Deli flower deals are left out (deli never "
               "gets a bubble).")
    weeks = [w["week"] for w in stored]
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    week = c1.selectbox("Week", weeks, format_func=deal_store.week_label, key="dchk_week",
                        index=next((i for i, w in enumerate(weeks) if deal_store.is_current(w)), 0))
    if c2.button("Check against stock", key="dchk_go", use_container_width=True):
        sheet = deal_store.get(db, week)
        if sheet is None:
            st.error("That week isn't stored any more.")
            return
        with st.spinner("Checking every store's stock (takes a little while)..."):
            st.session_state["dchk_result"] = (week, _unmatched_deals(sheet, db))
    res = st.session_state.get("dchk_result")
    if not res or res[0] != week:
        return
    misses, no_stock = res[1]
    if no_stock and len(no_stock) == len(deal_store.get(db, week).stores):
        st.info("No live stock to check against yet: it arrives once Smilez Reports sends it "
                "(Reports › Settings › ZiggyBot stock).")
        return
    if not misses:
        st.success("Every deal matches something in stock at its stores.")
    else:
        st.warning(f"{len(misses)} deal(s) match nothing at one or more stores.")
        st.dataframe(pd.DataFrame(
            [{"Deal (as written on the sheet)": t,
              "Matches nothing at": ", ".join(ss_) if len(ss_) < 8 else "every store"}
             for t, ss_ in sorted(misses.items(), key=lambda x: -len(x[1]))]),
            hide_index=True, use_container_width=True)
    if no_stock:
        st.caption("No live stock yet for: " + ", ".join(no_stock))


# ════════════════════════════════════════════════════════════════════════════════
# NAVIGATION
# ════════════════════════════════════════════════════════════════════════════════
# Routing is Streamlit's, the menu is ours — see shell.py for why the built-in
# sidebar menu is not used. Each page needs an explicit url_path: Streamlit
# infers one from the callable's name otherwise, and two pages that share a
# name collide.
st.markdown(shell.CSS, unsafe_allow_html=True)
st.markdown(studio.CSS, unsafe_allow_html=True)
st.markdown(ziggy.CSS, unsafe_allow_html=True)
if studio.on_cloud():
    st.markdown(studio.CLOUD_CSS, unsafe_allow_html=True)

# Home is the default page, so it is the one served at "/". Streamlit does not
# route a default page's own url_path, which is why a deep link to the old
# default (hook-tags) used to 404; a page nobody links to by path avoids that.
_HOME = st.Page(studio.page_home, title="Home", icon=":material/home:",
                url_path="home", default=True)
_STUDIO = st.Page(studio.page_studio, title="Shelf tags", icon=":material/sell:",
                  url_path="shelf-tags")
_CUSTOM = st.Page(studio.page_custom, title="Custom tags", icon=":material/edit_note:",
                  url_path="custom-tags")
_SECTIONS = {
    "": [_HOME],
    # Strain Sniffer is ZiggyBot's main feature, so it sits first.
    "Find": [
        st.Page(render_strain_ai, title="Strain Sniffer", icon=":material/spa:",
                url_path="strain"),
    ],
    "Print": [
        _STUDIO,
        _CUSTOM,
    ],
    "Stock": [
        st.Page(render_inventory, title="Inventory balance", icon=":material/bar_chart:",
                url_path="inventory"),
        st.Page(render_dead_stock, title="Aging stock", icon=":material/schedule:",
                url_path="aging-stock"),
        st.Page(transfer_scan.render, title="Transfers", icon=":material/qr_code_scanner:",
                url_path="transfer-check"),
    ],
    "Tools": [
        st.Page(render_store_tools, title="Store tools", icon=":material/handyman:",
                url_path="store-tools"),
    ],
}
_TRAILING = [st.Page(render_settings, title="Settings", icon=":material/settings:",
                     url_path="settings")]
# The classic tag pages are off the menu; their old links and bookmarks open
# Shelf tags on the same kind of tag instead of a "page not found".
_RETIRED = {"hook-tags": "hook", "preroll-tags": "pr4"}
_OLD = [st.Page(render_hook_tags, title="Hook tags · classic", url_path="hook-tags"),
        st.Page(render_preroll_tags, title="Preroll tags · classic", url_path="preroll-tags")]

_nav = st.navigation(
    [pg for pages in _SECTIONS.values() for pg in pages] + _TRAILING + _OLD,
    position="hidden")
_by_path = {pg.url_path: pg for pages in _SECTIONS.values() for pg in pages + _TRAILING}
studio.configure(
    init_db=init_supabase, build_rows=build_tag_rows, fix_outdoor=fix_outdoor_prices,
    pages={"home": _HOME, "studio": _STUDIO, "custom": _CUSTOM, "aging": _by_path["aging-stock"],
           "inventory": _by_path["inventory"], "strain": _by_path["strain"],
           "tools": _by_path["store-tools"], "settings": _by_path["settings"],
           "transfers": _by_path["transfer-check"]})
studio.new_run()
transfer_names.configure(context=studio.context)
transfer_scan.configure(context=studio.context)
terp_match.configure(build_rows=build_tag_rows, fix_prices=fix_outdoor_prices,
                     groq_key=st.secrets.get("GROQ_API_KEY", ""), groq_model=GROQ_MODEL,
                     db=init_supabase)
support.configure(init_db=init_supabase, context=studio.context,
                  page_title=lambda: _nav.title)
usage.configure(init_db=init_supabase, context=studio.context,
                page_title=lambda: _nav.title)
usage.track_downloads()
if _nav.url_path in _RETIRED:
    studio.context()        # takes the link's ?store= along before leaving
    st.session_state.update(zb_fmt=_RETIRED[_nav.url_path], zb_step=1)
    st.switch_page(_STUDIO)
shell.sidebar(_SECTIONS, _TRAILING, _nav.url_path, top=studio.store_picker,
              bottom=support.button,
              badges={"settings": _feedback_open() or None})
studio.context_bar(_smilez_mark(), _nav.url_path)
if _nav.url_path != "settings":
    studio.choose_store_banner()
# Nothing opens until the store is picked: tags carry the store's deals (the
# fallback is the first store, Allegan), and usage has to count for a store.
# Settings stays open for the admins.
if _nav.url_path != "settings" and not studio.context()["store_chosen"]:
    st.stop()
usage.opened(_nav.title)
if _nav.url_path != "settings":
    studio.whats_new_popup()     # on every page: many stores bookmark a page, not Home
_nav.run()
