"""The Home dashboard, the week & store context, and the Shelf tags flow.

Built to the navigation mockup (the "ZiggyBot UI redesign" canvas): one place to
print every shelf tag, in three steps — format and source, pick tags beside a
live sheet preview, then review the real pages and print.

Two things make it feel less like a script re-running top to bottom:

- The week and store are chosen once rather than in an expander inside each
  tag tab: the store at the top of the sidebar, for every page, and the week
  in the bar above the pages that print against it. They live in session
  state and everything reads them through context().
- The picker runs inside an st.fragment, so ticking a tag re-runs the picker
  alone — not the sidebar, the context bar or the rest of the page — and the
  preview beside it is HTML drawn from the same rows, not a PDF build. A real
  sheet takes two to four seconds to build; the preview has to keep up with a
  click. The real pages are built once, in step 3.

app.py hands its own helpers over with configure(), because this module cannot
import app.py (it is the running script).
"""
import datetime as dt
import html
import json
import os
import re
import subprocess
import tempfile

import pandas as pd
import streamlit as st

import combine_tags
import deal_store
import live_stock
import stock_filter
import deals as deals_mod
import preroll_tags
import sale_badges
import aging
import build_dual
import whats_new
import ziggy
import holiday

_deps = {}


def configure(**kw):
    """init_db, build_rows, fix_outdoor, pages={name: st.Page}."""
    _deps.update(kw)


def _page(name):
    return _deps.get("pages", {}).get(name)


esc = html.escape

# The eight stores, for pages that need a store without a deals sheet loaded
# (Store tools, Settings). A loaded sheet's own store columns come first.
KNOWN_STORES = ["Allegan", "Burton", "Corunna", "Quincy", "Reading", "Sturgis",
                "Three Rivers", "Wayne"]

# ── formats ─────────────────────────────────────────────────────────────────
FORMATS = {
    "hook": {"label": "Hook tag", "sub": "24 per sheet · 2.5″ × 1.25″", "cols": 3,
             "style": "hook",
             "templates": {"sativa": "Sativa_Hook.pdf", "hybrid": "Hybrid_Hook.pdf",
                           "indica": "Indica_Hook.pdf"}},
    "pr35": {"label": "Preroll 3.5″", "sub": "10 per sheet", "cols": 2, "style": "pr",
             "templates": {"sativa": "Sativa_Prerolls.pdf", "hybrid": "Hybrid_Prerolls.pdf",
                           "indica": "Indica_Prerolls.pdf"}},
    "pr4": {"label": "Preroll 4″", "sub": "10 per sheet", "cols": 2, "style": "pr4",
            "templates": {"sativa": "Sativa_Prerolls_4in.pdf", "hybrid": "Hybrid_Prerolls_4in.pdf",
                          "indica": "Indica_Prerolls_4in.pdf"}},
}
TYPES = ["sativa", "hybrid", "indica"]
TYPE_ORDER = TYPES
PREROLL_FMTS = ("pr35", "pr4")


@st.cache_data(show_spinner=False)
def _per_page(path):
    return preroll_tags.slots_per_page(path)


def per_page(fmt):
    return _per_page(FORMATS[fmt]["templates"]["hybrid"])


SPLIT = "split"


def _mix():
    """How strain types share a sheet: False (a page per type), True (mixed), or
    SPLIT — two strains per preroll tag, each half in its own type colour, so
    types always mix. Split is a preroll layout: a hook tag is too small."""
    ss = st.session_state
    if ss.get("zb_split") and ss.get("zb_fmt") in ("pr35", "pr4"):
        return SPLIT
    return ss.get("zb_mix", False)


def tags_on(n, mix):
    """Physical tags for n chosen rows: a split tag carries two."""
    return -(-n // 2) if mix == SPLIT else n


def slots(fmt, mix):
    """Rows one sheet holds."""
    return per_page(fmt) * (2 if mix == SPLIT else 1)


# ── the week & store context ────────────────────────────────────────────────
def _db():
    try:
        return _deps["init_db"]()
    except Exception:                                       # noqa: BLE001
        return None


@st.cache_data(ttl=120, show_spinner=False)
def _stored_weeks(_db, bust):
    return deal_store.weeks(_db)


@st.cache_data(ttl=300, show_spinner=False)
def _reports_sheets(_db):
    return deal_store.reports_sheets(_db)


def _take_reports_sheet(db):
    """Deals sheets uploaded in Smilez Reports (this week's, next week's)
    become this app's too, so they needn't be uploaded twice. Checked once per
    hand-off per visit; the first visit after one stores it for everyone."""
    ss = st.session_state
    info = _reports_sheets(db)
    if not info or ss.get("zb_reports_sheets") == info:
        return
    ss["zb_reports_sheets"] = info
    took = False
    for one in info:                         # oldest first, so a re-upload wins
        try:
            took = bool(deal_store.take_from_reports(db, one)) or took
        except deal_store.StoreError:
            pass                             # the manual upload still works
    if took:
        ss["zb_weeks_bust"] = ss.get("zb_weeks_bust", 0) + 1
        ss.pop("zb_sheets", None)


def _sheet_for(db, week):
    """A stored week's Sheet, read once per session."""
    cache = st.session_state.setdefault("zb_sheets", {})
    key = week.isoformat()
    if key not in cache:
        sheet = deal_store.get(db, week)
        cache[key] = sheet.to_dict() if sheet else None
    d = cache[key]
    return deals_mod.Sheet.from_dict(d) if d else None


def context():
    """What every page prints against. Computed once per run.

    {"db", "why", "weeks": [{"week", "name"}], "week", "sheet", "stores",
     "store", "deals", "prev", "prev_week"}
    """
    ss = st.session_state
    cached = ss.get("_zb_ctx_run")
    if cached and cached[0] == ss.get("_zb_run_id"):
        return cached[1]

    db, why, stored = _db(), None, []
    if db is None:
        why = "no Supabase connection, so a sheet uploaded here lasts this session only"
    else:
        _take_reports_sheet(db)
        try:
            stored = _stored_weeks(db, ss.get("zb_weeks_bust", 0))
        except deal_store.StoreError as e:
            why, db = f"Supabase refused the request — {e}", None

    # Sheets uploaded this session but not stored — the only kind when Supabase
    # is unreachable. Kept like the store keeps them: the newest KEEP weeks.
    local = ss.get("zb_local_sheets", {})
    weeks = [{"week": w["week"], "name": w["name"]} for w in stored]
    for iso, d in local.items():
        lw = dt.date.fromisoformat(iso)
        if all(w["week"] != lw for w in weeks):
            weeks.append({"week": lw, "name": d.get("name", "")})
    weeks.sort(key=lambda w: w["week"], reverse=True)

    week = ss.get("zb_week")
    if week not in [w["week"] for w in weeks]:
        # The week that covers today, not the newest: a sheet loaded early for
        # next week would otherwise take over every tag printed this week.
        week = next((w["week"] for w in weeks if deal_store.is_current(w["week"])),
                    weeks[0]["week"] if weeks else None)
        ss["zb_week"] = week

    sheet = None
    if week is not None:
        if week.isoformat() in local:
            sheet = deals_mod.Sheet.from_dict(local[week.isoformat()])
        elif db is not None:
            try:
                sheet = _sheet_for(db, week)
            except deal_store.StoreError as e:
                why = f"could not read {deal_store.week_label(week)} back — {e}"

    sheet_stores = list(sheet.stores) if sheet else []
    stores = sheet_stores + [s for s in KNOWN_STORES if s not in sheet_stores]
    # One store for the whole app, picked in the sidebar. It rides in the URL
    # too, so a store's tablet opened from a bookmark starts on that store.
    # A device that has done neither falls back to the first store, but only
    # for this visit: the fallback is kept out of the URL, so bookmarking the
    # page doesn't turn it into a choice, and the usage log counts it apart.
    store = ss.get("zb_store") or st.query_params.get("store")
    if store in stores:
        if not ss.get("zb_store"):
            ss["zb_store_chosen"] = True            # arrived with ?store=
    else:
        store, ss["zb_store_chosen"] = stores[0], False
    ss["zb_store"] = store
    chosen = bool(ss.get("zb_store_chosen"))
    if chosen and st.query_params.get("store") != store:
        st.query_params["store"] = store
    current = sheet.deals(store) if store in sheet_stores else []

    prev, prev_week = None, None
    # The week before this one, never a later one: once next week's sheet is
    # in (Tuesday or Wednesday) it is the newest, and "only what changed" took
    # it as last week.
    others = [w["week"] for w in weeks if week is not None and w["week"] < week]
    if others and sheet:
        prev_week = max(others)
        try:
            if prev_week.isoformat() in local:
                other = deals_mod.Sheet.from_dict(local[prev_week.isoformat()])
            else:
                other = _sheet_for(db, prev_week) if db is not None else None
            prev = other.deals(store) if other and store in other.stores else None
        except deal_store.StoreError:
            prev = None

    ctx = {"db": db, "why": why, "weeks": weeks, "week": week, "sheet": sheet,
           "stores": stores, "store": store, "store_chosen": chosen, "deals": current,
           "prev": prev, "prev_week": prev_week}
    ss["_zb_ctx_run"] = (ss.get("_zb_run_id"), ctx)
    return ctx


def new_run():
    """Mark the start of a script run so context() recomputes once per run."""
    st.session_state["_zb_run_id"] = st.session_state.get("_zb_run_id", 0) + 1


def _week_status(week):
    """(dot for the week button, what it means) — the dot keeps the bar short."""
    if week is None:
        return ":orange[●]", "No deals sheet loaded — tags print without sale bubbles."
    if deal_store.is_current(week):
        return ":green[●]", "This week covers today."
    return ":orange[▲]", "Not this week — today falls outside it. Check before printing."


def _pick_week(label_to_week):
    st.session_state["zb_week"] = label_to_week[st.session_state["zb_week_radio"]]


def _week_panel(ctx):
    st.markdown('<div class="zb-panel-h">Week</div>', unsafe_allow_html=True)
    if ctx["weeks"]:
        labels = {}
        for w in ctx["weeks"]:
            tag = "  · covers today" if deal_store.is_current(w["week"]) else ""
            labels[f"{deal_store.week_label(w['week'])}{tag}"] = w["week"]
        names = list(labels)
        # zb_week is the one record of the chosen week; the radio is only a view
        # of it, re-pointed every run. Left to keep its own value it drifts: a
        # keyed widget holds its old pick when its options change underneath it.
        st.session_state["zb_week_radio"] = next(
            (n for n in names if labels[n] == ctx["week"]), names[0])
        st.radio("Week", names, key="zb_week_radio", label_visibility="collapsed",
                 on_change=_pick_week, args=(labels,))
        slots = f"{min(len(ctx['weeks']), deal_store.KEEP)} of {deal_store.KEEP} week slots used"
        extra = ("" if len(ctx["weeks"]) >= 2 else
                 " — a second week unlocks “This Week's Price Changes”.")
        st.caption(slots + extra)
    else:
        st.caption("No week loaded yet. Drop this week's deals sheet below.")

    st.markdown('<div class="zb-panel-h">Add a week</div>', unsafe_allow_html=True)
    up = st.file_uploader("Weekly deals sheet", type=deals_mod.upload_types(),
                          key="zb_dealfile", label_visibility="collapsed",
                          help="The Excel workbook (.xlsx) — it keeps the strikethrough "
                               "that takes a brand off a deal.")
    if up is not None:
        note = deals_mod.upload_note(up.name)
        if note and note[0] == "error":
            st.error(note[1])
            return
        if note:
            st.warning(note[1])
        try:
            sheet = deals_mod.load_sheet(up.getvalue(), up.name)
        except Exception as e:                              # noqa: BLE001
            st.error(f"Could not read that sheet: {e}")
            return
        if not sheet.week:
            st.error(f"`{up.name}` has no date in its name. Rename it like "
                     "`9-28-26 Weekly Deals.xlsx`.")
            return
        label = deal_store.week_label(sheet.week)
        if ctx["db"] is None:
            if st.button(f"Use {label} for this session", type="primary", key="zb_dealuse"):
                local = st.session_state.setdefault("zb_local_sheets", {})
                local[sheet.week.isoformat()] = sheet.to_dict()
                for old in sorted(local, reverse=True)[deal_store.KEEP:]:
                    local.pop(old)
                st.session_state["zb_week"] = sheet.week
                st.rerun()
        elif st.button(f"Save {label} for everyone", type="primary", key="zb_dealsave"):
            try:
                deal_store.save(ctx["db"], sheet)
            except deal_store.StoreError as e:
                st.error(f"Could not save: {e}")
                return
            st.session_state["zb_weeks_bust"] = st.session_state.get("zb_weeks_bust", 0) + 1
            st.session_state.get("zb_sheets", {}).pop(sheet.week.isoformat(), None)
            st.session_state["zb_week"] = sheet.week
            st.rerun()
    if ctx["why"]:
        st.caption(f"⚠️ Weeks are not shared: {ctx['why']}.")
    if _page("settings"):
        st.page_link(_page("settings"), label="Manage stored weeks", icon=":material/tune:")


def _pick_store():
    v = st.session_state.get("zb_store_pick")
    if v:
        st.session_state["zb_store"] = v
        st.session_state["zb_store_chosen"] = True
        st.query_params["store"] = v


def store_picker():
    """The app-wide store, at the top of the sidebar. Tags read its deals column,
    Store tools signs managers in to it, Settings opens on it."""
    ctx = context()
    # Empty until this device picks its store, so nobody prints Allegan's tags
    # by leaving the first store in place.
    st.session_state["zb_store_pick"] = ctx["store"] if ctx["store_chosen"] else None
    st.selectbox("Store", ctx["stores"], key="zb_store_pick", placeholder="Select a store",
                 on_change=_pick_store)


WEEK_PAGES = {"", "home", "shelf-tags"}   # pages that print against the top bar's week


@st.cache_data(show_spinner=False)
def _avatar():
    import base64
    try:
        with open("ziggy-avatar.webp", "rb") as fh:   # crop of the shop's Ziggy artwork
            b = base64.b64encode(fh.read()).decode()
    except OSError:
        return ""
    return f'<img class="zb-av" src="data:image/webp;base64,{b}" alt="">'


def context_bar(mark_html, current, title="", eyebrow=""):
    """The title band above every page: the page's title, the deals week where tags
    are printed, and the wordmark. The store lives in the sidebar because every
    page uses it."""
    ctx = context()
    # Kept short — an icon, no WEEK label, the week's status as a dot.
    with st.container(key="zbctx", horizontal=True, vertical_alignment="center", gap="small"):
        if current in WEEK_PAGES:
            week_txt = deal_store.week_label(ctx["week"]) if ctx["week"] else "Load a week"
            dot, status = _week_status(ctx["week"])
            with st.popover(f"{dot} {week_txt}", icon=":material/calendar_month:", help=status):
                _week_panel(ctx)
                if ctx["deals"]:
                    st.caption(f"{ctx['store']} runs {len(ctx['deals'])} deals this week.")
        if title:
            st.markdown('<div class="zb-bandtitle">'
                        + (f'<div class="zb-eyebrow">{html.escape(eyebrow)}</div>' if eyebrow else "")
                        + f'<h1>{html.escape(title)}</h1></div>', unsafe_allow_html=True)
        # Ziggy's run across the bar to the wordmark (ziggy.py) — absolute,
        # so it takes no room in the row.
        st.markdown(ziggy.HTML + holiday.html(), unsafe_allow_html=True)
        # Smilez × Ziggy, at the right end of the bar: the two names side by side.
        # Clicking Ziggy's bubble plays the run again (ziggy.replay_bubble).
        st.markdown(f'{ziggy.REPLAY_INPUT}<span class="zb-ctxmark" aria-label="Smilez × ZiggyBot">'
                    f'{mark_html}<span class="zb-x" aria-hidden="true">×</span>'
                    f'{ziggy.replay_bubble(_avatar())}</span>', unsafe_allow_html=True)
    return ctx


# ── home ────────────────────────────────────────────────────────────────────
def _greeting():
    tz = None
    try:
        from zoneinfo import ZoneInfo
        if st.context.timezone:
            tz = ZoneInfo(st.context.timezone)
    except Exception:                                       # noqa: BLE001
        tz = None
    h = dt.datetime.now(tz).hour
    return "Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening"


def _inventory_stats():
    """Numbers from the inventory export loaded in Shelf tags, or else from the
    store's live stock; None when there is neither."""
    ss = st.session_state
    df, name = ss.get("zb_inv"), ss.get("zb_inv_name", "")
    if df is None:
        got = live_stock.latest(_deps["init_db"](), context()["store"])
        if not got:
            return None
        df, name = got[0], f"live stock, {live_stock.when(got[1])}"
        sig = (context()["store"], got[1])
        hit = ss.get("zb_inv_stats")
        if hit and hit[0] == sig:           # counted once per copy, not on every rerun
            return hit[1]
    out = {"rows": len(df), "name": name}
    # Counted by aging.py, exactly as the Aging stock page counts: Metrc packages
    # aged from the day the store received them.
    pkgs, err = aging.packages(df)
    if not err:
        out["packages"] = len(pkgs)
        # The same starting age as the page's slider, so the two numbers agree.
        out["aged"] = sum(1 for p in pkgs if p["age"] >= aging.PAGE_DAYS)
        out["over180"] = sum(1 for p in pkgs if p["age"] >= 180)
    cat = next((c for c in df.columns if c.strip().lower() == "category"), None)
    if cat:
        out["outdoor"] = int(df[cat].astype(str).str.contains("outdoor", case=False).sum())
        out["cats"] = int(df[cat].nunique())
    if ss.get("zb_inv") is None:
        ss["zb_inv_stats"] = (sig, out)
    return out


def _card(key, page, html_body):
    """A dashboard card whose whole surface opens `page`."""
    with st.container(key=f"zbcard_{key}"):
        st.markdown(html_body, unsafe_allow_html=True)
        if page is not None:
            st.page_link(page, label="Open", icon=":material/arrow_forward:")


def choose_store_banner():
    """Asks a device that never picked its store to pick it, on every page —
    the sidebar's picker is out of sight on a phone."""
    ctx = context()
    if ctx["store_chosen"]:
        return
    with st.container(key="zbpickstore"):
        st.warning("**Which store is this?** Pick your store to open ZiggyBot — tags "
                   "print with its deals. Then bookmark the page: it will open on your "
                   "store from then on.", icon=":material/storefront:")
        st.selectbox("Your store", ctx["stores"], index=None, key="zb_store_first",
                     placeholder="Select a store", on_change=_first_store)


def _first_store():
    v = st.session_state.get("zb_store_first")
    if v:
        st.session_state["zb_store_pick"] = v
        _pick_store()


# Strain Sniffer's three ways in; terp_match.MODES holds the same list.
SNIFF_MODES = ["🔍 Look up a strain", "🛍️ Like something we sell", "✨ By feel & flavor"]


def render_home():
    ctx = context()
    inv = _inventory_stats()
    wk = deal_store.week_label(ctx["week"]) if ctx["week"] else None
    if not ctx["store_chosen"]:
        where = "for your store once you select it above"
    elif ctx["store"] and wk:
        where = f'for <b>{esc(ctx["store"])}</b>, week of <b>{esc(wk)}</b>'
    else:
        where = "once this week's deals sheet is loaded"
    st.markdown(f'<div class="zb-home-h"><h1>{_greeting()}</h1>'
                f'<p>Everything below is {where}.</p></div>', unsafe_allow_html=True)

    left, right = st.columns([7, 5], gap="medium")
    with left:
        with st.container(key="zbhero"):
            st.markdown(
                '<div class="zb-hero"><div class="zb-hero-k">FIND · FOR A CUSTOMER</div>'
                '<h2>👃 Strain Sniffer</h2><p>Tell Ziggy what they like and see what&#39;s on '
                f'<b>{esc(ctx["store"] or "your store")}</b>&#39;s shelves that matches, '
                'by real lab terpenes, with this week&#39;s deals.</p></div>',
                unsafe_allow_html=True)
            with st.form("zb_home_sniff", clear_on_submit=True, border=False):
                q, go = st.columns([3, 1], vertical_alignment="bottom", gap="small")
                strain = q.text_input("A strain they love", placeholder="e.g. Gary Payton, Runtz…",
                                      label_visibility="collapsed")
                sniff = go.form_submit_button("Sniff", type="primary", icon=":material/arrow_forward:",
                                              use_container_width=True)
            b1, b2 = st.columns(2, gap="small")
            like = b1.button("Something we sell", icon=":material/inventory_2:",
                             key="zb_home_like", use_container_width=True,
                             help="Pick one of our products they like to find others like it")
            feel = b2.button("Feel & flavor", icon=":material/mood:",
                             key="zb_home_feel", use_container_width=True,
                             help="Relaxed, energetic, citrus, piney…")
            ss = st.session_state
            if sniff and strain.strip():
                import usage
                usage.log("used", "Strain Sniffer", f"Searched {strain.strip()[:60]}")
                ss.update(sniff_mode=SNIFF_MODES[0], last_strain=strain.strip(), last_brand="")
                st.switch_page(_page("strain"))
            if like or feel:
                ss["sniff_mode"] = SNIFF_MODES[1] if like else SNIFF_MODES[2]
                st.switch_page(_page("strain"))
    with right:
        if ctx["sheet"]:
            botw = sum(1 for d in ctx["deals"] if getattr(d, "kind", "") == "botw")
            n_weeks = min(len(ctx["weeks"]), deal_store.KEEP)
            note = ("" if n_weeks >= 2 else
                    '<div class="zb-note">Only one week is stored, so “This Week\'s Price Changes” '
                    'is unavailable. Load last week\'s sheet from the Week menu to compare.</div>')
            st.markdown(
                f'<div class="zb-stats"><div class="zb-stats-h">This week\'s deals'
                f'<span>{esc(ctx["sheet"].name or "")}</span></div>'
                f'<div class="zb-stat-grid">'
                f'<div><b>{len(ctx["deals"])}</b><i>deals for {esc(ctx["store"] or "")}</i></div>'
                f'<div><b>{botw}</b><i>brands of the week &amp; month</i></div>'
                f'<div><b>{len(ctx["stores"])}</b><i>stores in this sheet</i></div>'
                f'<div><b>{n_weeks} / {deal_store.KEEP}</b><i>week slots used</i></div>'
                f'</div>{note}</div>', unsafe_allow_html=True)
        else:
            st.markdown(
                '<div class="zb-stats"><div class="zb-stats-h">This week\'s deals</div>'
                '<div class="zb-empty">No deals sheet loaded. Open <b>Week</b> in the bar '
                'above and drop this week\'s export — tags print without sale bubbles '
                'until then.</div></div>', unsafe_allow_html=True)

    st.markdown('<div class="zb-sec">Print, stock &amp; tools</div>', unsafe_allow_html=True)
    c0, c1, c2, c4 = st.columns(4, gap="small")
    with c0:
        _card("tags", _page("studio"),
              '<div class="zb-card"><div class="zb-card-h">Shelf tags</div>'
              '<div class="zb-card-b">Hook, preroll and split tags with this week&#39;s deals, '
              'in three steps. Custom tags are in the menu.</div></div>')
    with c1:
        if inv and "aged" in inv:
            body = (f'<b class="zb-big">{inv["aged"]:,}</b> packages received '
                    f'{aging.PAGE_DAYS}+ days ago'
                    f'<br><span>{inv["over180"]:,} past 180 · of {inv["packages"]:,} '
                    f'in {esc(inv["name"])}</span>')
        else:
            body = "Your store's oldest packages, from Dutchie or an inventory export."
        _card("aging", _page("aging"),
              f'<div class="zb-card"><div class="zb-card-h">Aging stock</div>'
              f'<div class="zb-card-b">{body}</div></div>')
    with c2:
        body = (f'<b class="zb-big">{inv["rows"]:,}</b> packages loaded'
                f'<br><span>{inv.get("cats", 0)} categories</span>'
                if inv else "Find products missing from the sales floor that the vault has.")
        _card("inv", _page("inventory"),
              f'<div class="zb-card"><div class="zb-card-h">Inventory balance</div>'
              f'<div class="zb-card-b">{body}</div></div>')
    with c4:
        _card("tools", _page("tools"),
              '<div class="zb-card"><div class="zb-card-h">Store tools</div>'
              '<div class="zb-card-b">Curbside, breaks &amp; lunches, and the games.</div></div>')


# ── shelf tags: rows ────────────────────────────────────────────────────────
def _deal_kind(deal):
    if not deal:
        return None
    if deal.get("shelf"):
        return "shelf"
    if deal.get("bulk"):
        return "bulk"
    return "sale"


def _badge_lines(deal):
    if not deal:
        return []
    lines = deal.get("tiers") or ([deal["badge"]] if deal.get("badge") else [])
    return [sale_badges.normalize(t) for t in lines if t]


def _badge_text(deal):
    txt = " · ".join(_badge_lines(deal))
    if deal and deal.get("was") and deal.get("now"):
        txt = (txt + "  " if txt else "") + f"{deal['was']} → {deal['now']}"
    return txt


def _source_rows():
    """The undecorated rows for the chosen source."""
    ss = st.session_state
    src = ss.get("zb_src", "csv")
    if src == "csv":
        return ss.get("zb_rows") or []
    if src == "live":
        return ss.get("zb_live_rows") or []
    return []


def _decorated(fmt, ctx):
    """Source rows with this week's deals, standing bulk deals and shelves on.

    Worked out once per (source, format, week, store) and kept: matching every
    deal against a few thousand products is the slow part of the whole page.
    """
    ss = st.session_state
    bubbles = ss.get("zb_bubbles", True)
    base = _source_rows()
    sig = (ss.get("zb_src"), ss.get("zb_rows_sig"), ss.get("zb_live_sig"), len(base), fmt,
           str(ctx["week"]), ctx["store"], bubbles, len(ctx["deals"] or []),
           str(ctx["prev_week"]))
    hit = ss.get("zb_dec")
    if hit and hit[0] == sig:
        return hit[1]
    rows = [dict(r, rid=i) for i, r in enumerate(base)]
    for r in rows:                       # accessories have no THC: pandas says "nan"
        for f in ("brand", "strain", "thc", "price"):
            if str(r.get(f, "")).strip().lower() == "nan":
                r[f] = ""
    # On every tag style: a tag moved to another style must keep its price.
    if _deps.get("fix_outdoor"):
        _deps["fix_outdoor"](rows)
    # Sale bubbles off means no bubble of any kind — weekly, standing bulk or
    # shelf. Leaving the standing ones on made the switch look broken.
    if bubbles:
        if ctx["deals"]:
            deals_mod.attach(rows, ctx["deals"])
        deals_mod.attach_bulk(rows)
        deals_mod.attach_shelf(rows)
    changed = set()
    if ctx["prev"] is not None and ctx["deals"]:
        changed = {r["rid"] for r in deals_mod.changed(rows, ctx["prev"], ctx["deals"])}
    for r in rows:
        r["_kind"] = _deal_kind(r.get("deal"))
        r["_changed"] = r["rid"] in changed
        r["_outdoor"] = "outdoor" in str(r.get("category", "")).lower()
    ss["zb_dec"] = (sig, rows)
    return rows


EDITABLE = {"Strain": "strain", "Brand line": "brand", "THC": "thc", "Price": "price",
            "Type": "type"}


# Categories whose tags carry a THC number. Edibles take theirs from the name (mg),
# and accessories have none, so a blank there is normal.
HAS_THC = re.compile(r"flower|pre-?roll|cart|vape|concentrate|extract|tier|stash|shake", re.I)


def missing_thc(rows):
    """The picked tags that should show a THC number and don't, one per product."""
    out = {}
    for r in rows:
        if not str(r.get("thc", "") or "").strip() and HAS_THC.search(str(r.get("category", "") or "")):
            out.setdefault(r.get("product") or f'{r.get("brand", "")} {r.get("strain", "")}', r)
    return list(out.values())


def _thc_warning(chosen):
    """Dutchie often attaches the lab result a while after a delivery is received, so a
    new package comes through with no THC (Burton, 2026-12-07: filled 15 minutes
    later). Say so before it is printed blank."""
    gone = missing_thc(chosen)
    if not gone:
        return
    names = ", ".join(f'{r.get("strain") or r.get("product") or "?"}'
                      + (f' ({r["brand"].replace("|", "·")})' if r.get("brand") else "")
                      for r in gone[:4])
    more = f" and {len(gone) - 4} more" if len(gone) > 4 else ""
    live = st.session_state.get("zb_src") == "live"
    fix = ("**Press Back to the first step, then Refresh** to get the newest stock (you pick "
           "the products again), or type the THC in the table."
           if live else "Type the THC in the table, or load a newer copy of the stock.")
    st.warning(f"**{len(gone)} picked product{'s have' if len(gone) != 1 else ' has'} no THC yet:** "
               f"{esc(names)}{more}. Dutchie often adds it a while after a delivery. {fix}",
               icon=":material/science:")


def _chosen(rows):
    """Selected rows, edits applied, each repeated by its quantity, in grid
    order — or, for split tags, in the order they were ticked, which is how
    staff choose the pairs."""
    ss = st.session_state
    sel, edits = ss.setdefault("zb_sel", {}), ss.setdefault("zb_edit", {})
    if _mix() == SPLIT:
        by_rid = {r["rid"]: r for r in rows}
        rows = [by_rid[rid] for rid in sel if rid in by_rid]
    out = []
    for r in rows:
        q = sel.get(r["rid"], 0)
        if not q:
            continue
        rr = dict(r)
        rr.update(edits.get(r["rid"], {}))
        out.extend(dict(rr) for _ in range(q))
    return out


def _pages(chosen, fmt, mix):
    per = slots(fmt, mix)
    if mix:
        return [chosen[i:i + per] for i in range(0, len(chosen), per)]
    pages = []
    for t in TYPE_ORDER:
        g = [r for r in chosen if r.get("type", "hybrid") == t]
        pages += [g[i:i + per] for i in range(0, len(g), per)]
    return pages


# ── shelf tags: the preview ─────────────────────────────────────────────────
SHELF_CSS = {"stash": ("#6B33A3", "#fff", None), "blue": ("#2161C2", "#fff", None),
             "white": ("#fff", "#14161F", "#73737F"), "red": ("#D12924", "#fff", None),
             "outdoor": ("#17804A", "#fff", None)}


def _badge_html(deal):
    lines = _badge_lines(deal)
    if not lines:
        return ""
    kind = _deal_kind(deal)
    if kind == "shelf" and deal.get("shelf") in SHELF_CSS:
        fill, ink, ol = SHELF_CSS[deal["shelf"]]
    elif kind == "bulk":
        fill, ink, ol = "#4A2982", "#D9CCF5", None
    else:
        fill, ink, ol = "#D12924", "#fff", None
    cls = "zt-bd multi" if len(lines) > 1 else "zt-bd"
    border = f"box-shadow:inset 0 0 0 1px {ol};" if ol else ""
    return (f'<span class="{cls}" style="background:{fill};color:{ink};{border}">'
            + "".join(f"<span>{esc(x)}</span>" for x in lines) + "</span>")


def _tag_html(r, style):
    t = r.get("type", "hybrid")
    deal = r.get("deal") or {}
    if deal.get("was") and deal.get("now"):
        price = (f'<span class="zt-p md"><b>{esc(sale_badges.normalize(deal["now"]))}</b>'
                 f'<s>{esc(sale_badges.normalize(deal["was"]))}</s></span>')
    else:
        price = f'<span class="zt-p">{esc(str(r.get("price", "")))}</span>'
    return (f'<div class="zt {style} {t}"><div class="zt-in">'
            f'<div class="zt-b">{esc(str(r.get("brand", "")))}</div>'
            f'<div class="zt-ln"></div>'
            f'<div class="zt-s">{esc(str(r.get("strain", "")))}</div>'
            f'<div class="zt-f"><span class="zt-t">{esc(str(r.get("thc", "")))}</span>'
            f'{_badge_html(deal)}{price}</div></div></div>')


def sheet_html(page_rows, fmt, mix=False):
    f = FORMATS[fmt]
    per = per_page(fmt)
    if mix == SPLIT:
        rows = list(page_rows) + [None] * (2 * per - len(page_rows))
        cells = ['<div class="zt-pair">' + "".join(
            _tag_html(x, f["style"]) if x else '<div class="zt empty"></div>'
            for x in rows[i:i + 2]) + '</div>' for i in range(0, 2 * per, 2)]
    else:
        cells = [_tag_html(r, f["style"]) for r in page_rows]
        cells += ['<div class="zt empty"></div>'] * (per - len(page_rows))
    return (f'<div class="zb-sheet {f["style"]}" style="--cols:{f["cols"]};'
            f'--rows:{per // f["cols"]}">{"".join(cells)}</div>')


# ── shelf tags: building the real thing ─────────────────────────────────────
# The files that decide what a finished sheet looks like: the builders and the
# art they fill. See _build_version().
_BUILD_FILES = ("studio.py", "preroll_tags.py", "preroll_layout.py", "combine_tags.py",
                "sale_badges.py", "build_dual.py", "build_split.py", "deals.py")


def _build_version():
    """A number that changes whenever the code or art behind a sheet does.

    _build_pdf keeps every sheet it builds, and a Streamlit Cloud update swaps in
    new code without clearing that cache. Keyed on the tag selection alone, a
    selection built before an update came back looking exactly as it did before:
    on 2026-12-01 Burton's sheets showed the old notched border and tiny bubbles
    after the preroll clean-up (#142, #143) was live. Passing this in makes the
    first request after an update build the sheet afresh.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    names = set(_BUILD_FILES)
    for f in FORMATS.values():
        names.update(f["templates"].values())
    stamps = []
    for n in names:
        try:
            stamps.append(os.path.getmtime(os.path.join(here, n)))
        except OSError:
            pass
    return max(stamps) if stamps else 0.0


@st.cache_data(show_spinner=False, max_entries=6)
def _build_pdf(fmt, mix, rows_json, version):
    rows = json.loads(rows_json)
    templates = FORMATS[fmt]["templates"]
    with tempfile.TemporaryDirectory() as td:
        if mix == SPLIT:
            return build_dual.build_sheet(rows, td, size="4" if fmt == "pr4" else "3.5")
        if mix:
            return combine_tags.build_combined(templates, rows, td)
        grouped = {}
        for r in rows:
            grouped.setdefault(r.get("type", "hybrid"), []).append(r)
        return preroll_tags.build_separate(templates, grouped, td)


@st.cache_data(show_spinner=False, max_entries=6)
def _thumbs(pdf, dpi=72):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "s.pdf")
        with open(p, "wb") as fh:
            fh.write(pdf)
        subprocess.run(["pdftoppm", "-png", "-r", str(dpi), p, os.path.join(td, "p")],
                       check=True, capture_output=True)
        return [open(os.path.join(td, n), "rb").read()
                for n in sorted(os.listdir(td)) if n.endswith(".png")]


def _clean(r):
    return {k: v for k, v in r.items() if not k.startswith("_") and k != "rid"}


# ── shelf tags: the page ────────────────────────────────────────────────────
STEPS = ["Source & format", "Pick tags", "Review & print"]


def _rail(step):
    parts = []
    for i, name in enumerate(STEPS, 1):
        state = "done" if i < step else "on" if i == step else ""
        mark = "✓" if i < step else str(i)
        parts.append(f'<div class="zb-step {state}"><span>{mark}</span>{esc(name)}</div>')
        if i < len(STEPS):
            parts.append(f'<div class="zb-step-bar {"done" if i < step else ""}"></div>')
    st.markdown(f'<div class="zb-rail">{"".join(parts)}</div>', unsafe_allow_html=True)


def _option(key, title, sub, selected, glyph, disabled=False):
    """A selectable card. The real button covers the card, so the whole card is
    the target and it is still a button to a keyboard or a screen reader."""
    cls = "zb-opt" + (" on" if selected else "") + (" off" if disabled else "")
    check = '<span class="zb-opt-ck">✓</span>' if selected else ""
    with st.container(key=f"zbopt_{key}"):
        st.markdown(f'<div class="{cls}">{check}<div class="zb-opt-g">{glyph}</div>'
                    f'<div class="zb-opt-t">{esc(title)}</div>'
                    f'<div class="zb-opt-s">{esc(sub)}</div></div>', unsafe_allow_html=True)
        return st.button(f"{title} — {sub}", key=f"zboptb_{key}", disabled=disabled,
                         use_container_width=True)


GLYPH = {
    "hook": '<i style="width:44px;height:26px"></i>',
    "pr35": '<i style="width:52px;height:26px"></i>',
    "pr4": '<i style="width:60px;height:26px"></i>',
    "split": '<i style="width:28px;height:26px;border-color:#F59E0B"></i>'
             '<i style="width:28px;height:26px;border-color:#A78BFA"></i>',
    "live": '<svg viewBox="0 0 24 24"><path d="M4 12a8 8 0 0 1 13.7-5.6M20 12a8 8 0 0 1-13.7 5.6"/><path d="M18 3v4h-4M6 21v-4h4"/></svg>',
    "csv": '<svg viewBox="0 0 24 24"><path d="M14 2.8H6.8a1.8 1.8 0 0 0-1.8 1.8v14.8a1.8 1.8 0 0 0 1.8 1.8h10.4a1.8 1.8 0 0 0 1.8-1.8V7.6Z"/><path d="M14 2.8v4.8h5"/></svg>',
    "hand": '<svg viewBox="0 0 24 24"><path d="M11 4.8H5.6a1.8 1.8 0 0 0-1.8 1.8v11.8a1.8 1.8 0 0 0 1.8 1.8h11.8a1.8 1.8 0 0 0 1.8-1.8V13"/><path d="M17.6 3.4a1.9 1.9 0 0 1 2.7 2.7L12.6 13.8l-3.6 1 1-3.6Z"/></svg>',
}


def _footer(back_label, on_back, summary, next_label, on_next, next_ok=True, key="s"):
    with st.container(key="zbfoot", horizontal=True, vertical_alignment="center"):
        if back_label and st.button(back_label, key=f"zbf_back_{key}",
                                    icon=":material/arrow_back:"):
            on_back()
        st.markdown(f'<span class="zb-grow"></span><span class="zb-foot-sum">{summary}</span>',
                    unsafe_allow_html=True)
        if next_label and st.button(next_label, key=f"zbf_next_{key}", type="primary",
                                    disabled=not next_ok, icon=":material/arrow_forward:",
                                    icon_position="right"):
            on_next()


def _go(step):
    st.session_state["zb_step"] = step
    st.rerun(scope="app")


def _live(ctx, refresh=False):
    """This store's live stock for the visit (pinned, so a push mid-pick doesn't
    reshuffle the grid), as tag rows. Returns its updated time, or None when
    there is no live copy."""
    ss = st.session_state
    got = live_stock.pin(_deps["init_db"](), ctx["store"], "zb_live_pin", refresh=refresh)
    if not got:
        return None
    df, at = got
    sig = f"{ctx['store']}:{at.isoformat()}"
    if ss.get("zb_live_sig") != sig:
        ss.update(zb_live_rows=_deps["build_rows"](df), zb_live_sig=sig, zb_sel={}, zb_edit={},
                  zb_grid_v=ss.get("zb_grid_v", 0) + 1)
    return at


def default_source(ctx):
    """Live stock when there is a copy for this store, the CSV upload otherwise."""
    return "live" if live_stock.latest(_deps["init_db"](), ctx["store"]) else "csv"


def _load_csv(up):
    sig = f"{up.name}:{up.size}"
    ss = st.session_state
    if ss.get("zb_rows_sig") == sig:
        return
    df = pd.read_csv(up)
    df.columns = [str(c).strip('="').strip() for c in df.columns]
    if "Product" not in df.columns:
        st.error("That file has no `Product` column — is it the Dutchie inventory export?")
        return
    rows = _deps["build_rows"](df)
    ss.update(zb_rows=rows, zb_rows_sig=sig, zb_inv=df, zb_inv_name=up.name,
              zb_sel={}, zb_edit={}, zb_grid_v=ss.get("zb_grid_v", 0) + 1)


def _setting(where, key, default, label, help_, disabled=False):
    """A toggle whose value outlives the step it is drawn on.

    Streamlit drops a widget's state on the first run that does not draw it, so
    a toggle keyed straight to the setting would reset the moment step 2 opens.
    The widget gets its own key and copies into the setting on change.
    """
    ss = st.session_state
    ss.setdefault(key, default)

    def keep():
        ss[key] = ss[f"{key}_w"]
    where.toggle(label, value=ss[key], key=f"{key}_w", on_change=keep, help=help_,
                 disabled=disabled)


MIX_HELP = ("Put sativa, hybrid and indica on the same sheet instead of a page "
            "per type. Saves paper; every tag keeps its own colour.")
BUBBLES_HELP = ("Off prints the tags with no bubble at all: no weekly sale, no standing "
                "BUY 5 / BUY 10G deal, no deli shelf. It turns back on every time Shelf "
                "tags is opened or a new batch is started.")


def _bubbles_on():
    """Sale bubbles back on, the toggle too. A store reported bulk bubbles not
    printing: the switch had been left off earlier in the day, and it kept that
    for the rest of the visit."""
    st.session_state["zb_bubbles"] = True
    st.session_state.pop("zb_bubbles_w", None)   # the toggle redraws from zb_bubbles


def _bubbles_warning():
    if not st.session_state.get("zb_bubbles", True):
        st.warning("**Sale bubbles are off.** These tags print with no bubble at all: no "
                   "weekly sale, no bulk deal (BUY 5 / BUY 10G), no deli shelf. Switch "
                   "**Sale bubbles** back on unless that's what you want.",
                   icon=":material/warning:")
CHANGED_HELP = ("Show only the tags whose deal or price is new, different or ended — the "
                "ones on the shelf that are now wrong. Every other tag keeps the one it has.")


def _step2_options(ctx, changed):
    """Step 1's settings again on step 2, where their effect shows in the preview.

    They share step 1's settings, so either step can change them. "Only what
    changed" here is the Changed filter: switching it on picks that pill, and
    picking another pill switches it off.
    """
    ss = st.session_state
    o1, o2, o3 = st.columns(3, gap="small")
    _setting(o1, "zb_mix", False, "Mix types on one page", MIX_HELP,
             disabled=_mix() == SPLIT)
    _setting(o2, "zb_bubbles", True, "Sale bubbles", BUBBLES_HELP)
    _bubbles_warning()
    if changed:
        ss["zb_changed_view"] = ss.get("zb_filter") == "Changed"

        def flip():
            on = ss["zb_changed_view"]
            ss["zb_filter"] = "Changed" if on else "All"
            ss["zb_changed_only"] = on
        o3.toggle("This Week's Price Changes", key="zb_changed_view", on_change=flip,
                  help=f"Since {deal_store.week_label(ctx['prev_week'])}. {CHANGED_HELP}")


def _changes_state(ctx):
    """What the Price Changes button can do: (state, newest week, the week before it).

    The newest stored week is the one to change over to: next week's sheet as soon as
    it is in (so tags can be printed a few days early), this week's otherwise.
    state: none (no sheet), old (the newest has ended), single (nothing to compare
    with) or ready.
    """
    weeks = ctx["weeks"]
    if not weeks:
        return "none", None, None
    target = weeks[0]["week"]
    if target + dt.timedelta(days=6) < dt.date.today():
        return "old", target, None
    older = [w["week"] for w in weeks if w["week"] < target]
    if not older:
        return "single", target, None
    return "ready", target, max(older)


def _print_changes(ctx, target):
    """One press: that week, sale bubbles on, only the tags that changed, all ticked."""
    ss = st.session_state
    _bubbles_on()
    ss.update(zb_week=target, zb_changed_only=True, zb_filter="Changed")
    if live_stock.latest(_deps["init_db"](), ctx["store"]):
        ss.update(zb_src="live", zb_preselect_changed=True)
        _live(ctx)
        _go(2)
    st.rerun()                 # no live stock: the page asks for the inventory CSV


def _price_changes_card(ctx):
    """The changeover button at the top of Shelf tags: green once the deals sheet is in."""
    ss = st.session_state
    state, target, prev = _changes_state(ctx)
    ready = state == "ready"
    label = deal_store.week_label(target) if target else ""
    if ready:
        early = target > dt.date.today()
        has_live = bool(live_stock.latest(_deps["init_db"](), ctx["store"]))
        text = (f"<b>{esc(label)}</b> deals are in"
                + (f", starting {target:%A}. Print them now and hang them on {target:%A}."
                   if early else ".")
                + f" Prints the tags whose deal or price changed since "
                  f"{esc(deal_store.week_label(prev))}, as <b>"
                  f"{esc(FORMATS[ss.get('zb_fmt', 'hook')]['label'])}</b> (change the format below).")
        if not has_live:
            text += (f" There is no live stock for {esc(ctx['store'] or 'this store')} yet, so "
                     "you will drop in the inventory CSV next.")
    elif state == "single":
        text = ("Only one week is stored, so Ziggy can't tell what changed. Load last week's "
                "sheet from the Week menu.")
    elif state == "old":
        text = (f"The newest deals sheet ({esc(label)}) has ended. This button turns green "
                "when the new deals sheet is in.")
    else:
        text = "No deals sheet is loaded yet. This button turns green when it is."
    with st.container(key="zbchange_ready" if ready else "zbchange_wait"):
        left, right = st.columns([3, 1.3], vertical_alignment="center", gap="large")
        with left:
            st.markdown(f'<div class="zb-h2" style="margin-top:0">This Week\'s Price Changes</div>'
                        f'<div class="zb-sub">{text}</div>', unsafe_allow_html=True)
        with right:
            if st.button("Ready to print" if ready else "Waiting for the deals sheet",
                         key="zb_changes_go", type="primary", disabled=not ready,
                         icon=":material/print:" if ready else ":material/hourglass_empty:",
                         width="stretch"):
                _print_changes(ctx, target)


@st.dialog("Refresh the stock?")
def _confirm_refresh(ctx):
    """Taking the newest stock clears the tags picked from the old copy."""
    ss = st.session_state
    n = len(ss.get("zb_sel") or {})
    st.markdown(f"**Refreshing clears the {n:,} products you picked.** It takes the newest "
                "stock from Dutchie, and picks made from the old copy don't carry over.")
    c1, c2 = st.columns(2)
    if c1.button("No, keep them", key="zb_ref_no", type="primary", width="stretch"):
        st.rerun()
    if c2.button("Yes, refresh", key="zb_ref_yes", width="stretch"):
        _live(ctx, refresh=True)
        st.rerun()


def _step1(ctx):
    ss = st.session_state
    fmt = ss.setdefault("zb_fmt", "hook")
    src = ss.setdefault("zb_src", default_source(ctx))
    _price_changes_card(ctx)

    st.markdown('<div class="zb-h2">What are you printing?</div>', unsafe_allow_html=True)
    split = _mix() == SPLIT
    cols = st.columns(4, gap="small")
    for c, key in zip(cols[:3], FORMATS):
        with c:
            if _option(key, FORMATS[key]["label"], FORMATS[key]["sub"],
                       fmt == key and not split, GLYPH[key]):
                ss.update(zb_fmt=key, zb_split=False)
                st.rerun()
    with cols[3]:
        if _option("split", "Split tag", "2 strains per tag · 20 per sheet", split,
                   GLYPH["split"]):
            _pick_format(SPLIT)
            st.rerun()
    if split:
        _split_size()

    st.markdown('<div class="zb-h2">Where do the products come from?</div>',
                unsafe_allow_html=True)
    live_at = _live(ctx) if src == "live" else live_stock.latest(_deps["init_db"](), ctx["store"])
    live_at = live_at[1] if isinstance(live_at, tuple) else live_at
    c0, c1, c2 = st.columns(3, gap="small")
    with c0:
        sub = f"Updated {live_stock.when(live_at)}" if live_at else "Not set up yet"
        if _option("live", "Live stock", sub, src == "live", GLYPH["live"], disabled=not live_at):
            ss["zb_src"] = "live"
            st.switch_page(_page("studio"))
    with c1:
        if _option("csv", "Import inventory CSV", "Dutchie export", src == "csv", GLYPH["csv"]):
            ss["zb_src"] = "csv"
            st.switch_page(_page("studio"))
    with c2:
        if _option("hand", "Type them by hand", "One-off tags", src == "hand", GLYPH["hand"]):
            start_custom()

    o1, o2, o3 = st.columns(3, gap="small")
    _setting(o1, "zb_mix", False, "Mix types on one page", MIX_HELP,
             disabled=_mix() == SPLIT)
    _setting(o2, "zb_bubbles", True, "Sale bubbles", BUBBLES_HELP)
    if ctx["prev"] is not None:
        _setting(o3, "zb_changed_only", False,
                 "This Week's Price Changes",
                 f"Compared with {deal_store.week_label(ctx['prev_week'])}. {CHANGED_HELP}")
    _bubbles_warning()

    ready = True
    if src == "live":
        rows = ss.get("zb_live_rows") or []
        if rows:
            old = live_at and live_stock.is_old(live_at)
            a, b = st.columns([5, 1], vertical_alignment="center")
            a.markdown(
                f'<div class="zb-loaded">✓ <b>{len(rows):,}</b> products in stock at '
                f'<b>{esc(ctx["store"])}</b> · live from Dutchie, updated '
                f'<b>{live_stock.when(live_at)}</b>'
                + (' · <b style="color:#8A5A00">older than usual: pushes may have stopped</b>'
                   if old else "") + '</div>', unsafe_allow_html=True)
            if b.button("Refresh", icon=":material/refresh:", key="zb_live_refresh",
                        help="Take the newest copy. Tags already picked are cleared."):
                if ss.get("zb_sel"):
                    _confirm_refresh(ctx)
                else:
                    _live(ctx, refresh=True)
                    st.rerun()
        ready = bool(rows)
    if src == "csv":
        up = st.file_uploader("Inventory export", type=["csv"], key="zb_csv",
                              label_visibility="collapsed")
        if up is not None:
            _load_csv(up)
        rows = ss.get("zb_rows") or []
        if rows:
            n_out = sum(1 for r in rows if "outdoor" in str(r.get("category", "")).lower())
            st.markdown(
                f'<div class="zb-loaded">✓ <b>{len(rows):,}</b> products from '
                f'<code>{esc(ss.get("zb_inv_name", ""))}</code>'
                + (f' · {n_out} outdoor at the fixed price' if n_out else "")
                + '</div>', unsafe_allow_html=True)
        ready = bool(rows)
    fmt_l = ("Split tag · " if _mix() == SPLIT else "") + FORMATS[ss["zb_fmt"]]["label"]
    src_l = {"live": "Live stock", "csv": "Import CSV", "hand": "Typed by hand"}[src]

    def nxt():
        if ss.get("zb_changed_only") and ctx["prev"] is not None:
            ss["zb_filter"] = "Changed"
        _go(2)
    _footer("Home", lambda: st.switch_page(_page("home")), f"{fmt_l} · {src_l}",
            "Next — pick tags", nxt, next_ok=ready, key="1")


FILTERS = ["All", "On sale", "Changed", "Outdoor", "Selected"]
PILL_NAMES = {"Changed": "Price changes"}      # what the pill says; "Changed" stays its key


@st.fragment
def _step2(ctx):
    ss = st.session_state
    fmt, mix = ss["zb_fmt"], _mix()
    if ss.get("zb_src") == "hand":
        return _step2_hand(ctx)
    rows = _decorated(fmt, ctx)
    sel, edits = ss.setdefault("zb_sel", {}), ss.setdefault("zb_edit", {})
    if ss.pop("zb_preselect_changed", False):       # came from the Price Changes button
        sel.clear()
        sel.update({r["rid"]: 1 for r in rows if r["_changed"]})
        ss["zb_grid_v"] = ss.get("zb_grid_v", 0) + 1

    left, right = st.columns([13, 10], gap="large")
    with left:
        _format_pick()
        if ss.get("zb_changed_only") and ctx["prev"] is not None and ctx["week"] \
                and not any(r["_changed"] for r in rows):
            st.success(f"**No tags change at {ctx['store']}** in "
                       f"{deal_store.week_label(ctx['week'])} compared with "
                       f"{deal_store.week_label(ctx['prev_week'])}. Nothing to reprint.")
        _step2_options(ctx, ctx["prev"] is not None and any(r["_changed"] for r in rows))
        # Search (any words, any order), Category and Brand: stock_filter, the
        # same bar as Inventory balance and Aging stock.
        keep = stock_filter.bar(
            "zb", [r.get("product") or r.get("brand", "") for r in rows],
            [r.get("category") or "—" for r in rows],
            extra=[f'{r.get("strain", "")} {r.get("brand", "")}' for r in rows])
        q, cat = ss.get("zb_q") or "", ss.get("zb_cat") or "All categories"
        brand = ss.get("zb_brand") or stock_filter.ALL_BRANDS
        ql = (q.strip().lower() + ("" if brand == stock_filter.ALL_BRANDS else f" @{brand}")).strip()
        # The rows the search, category and brand leave. The filter counts are
        # taken from these, so a pill never promises tags the grid cannot show.
        scope = [r for r, k in zip(rows, keep) if k]
        test = {"All": lambda r: True,
                "On sale": lambda r: r["_kind"] == "sale",
                "Changed": lambda r: r["_changed"],
                "Outdoor": lambda r: r["_outdoor"],
                "Selected": lambda r: bool(sel.get(r["rid"]))}
        counts = {f: sum(1 for r in scope if t(r)) for f, t in test.items()}
        # Which pills exist is decided on every row, so they do not come and go
        # as the category changes; only their counts do.
        shown = [f for f in FILTERS if f in ("All", "On sale", "Selected")
                 or any(test[f](r) for r in rows)]
        if ss.get("zb_filter") not in shown:
            ss["zb_filter"] = "All"
        st.segmented_control("Filter", shown, key="zb_filter", label_visibility="collapsed",
                             format_func=lambda f: f"{PILL_NAMES.get(f, f)}  {counts[f]:,}")
        filt = ss.get("zb_filter") or "All"
        view_rows = [r for r in scope if test[filt](r)]
        _select_bar(view_rows, sel, filt, cat, ql, fmt)

        if not view_rows:
            _no_matches(filt, cat, (q or "").strip(), brand)
        else:
            def val(r, f):
                return edits.get(r["rid"], {}).get(f, r.get(f, ""))
            view = pd.DataFrame(
                {"Print": [bool(sel.get(r["rid"])) for r in view_rows],
                 "Qty": [sel.get(r["rid"], 1) or 1 for r in view_rows],
                 "Strain": [val(r, "strain") for r in view_rows],
                 "Brand line": [val(r, "brand") for r in view_rows],
                 "THC": [val(r, "thc") for r in view_rows],
                 "Price": [val(r, "price") for r in view_rows],
                 "Type": [val(r, "type") or "hybrid" for r in view_rows],
                 "Deal": [_badge_text(r.get("deal")) for r in view_rows]},
                index=[r["rid"] for r in view_rows])
            # Typed explicitly: pandas guesses float for an all-empty column, and
            # a checkbox column over floats is an error, not an empty grid.
            view = view.astype({"Print": bool, "Qty": int})
            gkey = f"zbgrid_{fmt}_{filt}_{hash((ql, cat))}_{ss.get('zb_grid_v', 0)}"
            out = st.data_editor(
                view, key=gkey, hide_index=True, use_container_width=True, height=470,
                disabled=["Deal"], num_rows="fixed",
                column_config={
                    "Print": st.column_config.CheckboxColumn("", width=36),
                    "Qty": st.column_config.NumberColumn("Qty", min_value=0, max_value=60,
                                                         step=1, width=52),
                    "Strain": st.column_config.TextColumn(width="medium"),
                    "Brand line": st.column_config.TextColumn(width="medium"),
                    "THC": st.column_config.TextColumn(width=64),
                    "Price": st.column_config.TextColumn(width=70),
                    "Type": st.column_config.SelectboxColumn(options=TYPES, width=86,
                                                             required=True),
                    "Deal": st.column_config.TextColumn(width="small"),
                })
            if len(out):
                diff = (out.astype(str) != view.astype(str)).any(axis=1)
                base = {r["rid"]: r for r in view_rows}
                membership = False
                for rid in out.index[diff]:
                    row, r = out.loc[rid], base[rid]
                    qty = int(row["Qty"] or 0)
                    if bool(row["Print"]) != bool(view.loc[rid, "Print"]):
                        want = bool(row["Print"])          # ticked or unticked
                    elif qty != int(view.loc[rid, "Qty"]):
                        want = qty > 0                     # a quantity picks it too
                    else:
                        want = rid in sel
                    if want:
                        membership |= rid not in sel
                        sel[rid] = max(1, qty)
                    elif rid in sel:
                        membership = True
                        sel.pop(rid)
                    e = {}
                    for col, f in EDITABLE.items():
                        if str(row[col]) != str(r.get(f, "")):
                            e[f] = row[col]
                    if e:
                        edits[rid] = e
                    else:
                        edits.pop(rid, None)
                if membership and filt == "Selected":
                    ss["zb_grid_v"] = ss.get("zb_grid_v", 0) + 1
                    st.rerun(scope="fragment")

        st.caption("Tick a tag to print it. Every cell but Deal can be edited — "
                   "changes print exactly as typed.")
        if mix == SPLIT:
            st.caption("**Split tags pair up in the order you tick them:** the 1st and "
                       "2nd share a tag, then the 3rd and 4th. Untick and tick again to "
                       "move one to the end.")

    chosen = _chosen(rows)
    with right:
        _thc_warning(chosen)
        _preview(chosen, fmt, mix)
    _step2_footer(chosen, fmt, mix, ctx)


def _preview(chosen, fmt, mix):
    ss = st.session_state
    pages = _pages(chosen, fmt, mix) or [[]]
    n = len(pages)
    pg = min(ss.get("zb_pg", 1), n)
    kinds = [r.get("_kind") for r in chosen]
    chips = "".join(
        f'<span class="zb-chip {k}"><i></i>{kinds.count(k)} {lab}</span>'
        for k, lab in (("sale", "on sale"), ("bulk", "bulk"), ("shelf", "shelf"))
        if kinds.count(k))
    st.markdown(f'<div class="zb-prev-h"><b>Sheet preview</b>'
                f'<span>page {pg} of {n}</span>{chips}</div>', unsafe_allow_html=True)
    st.markdown(sheet_html(pages[pg - 1], fmt, mix), unsafe_allow_html=True)
    if n > 1:
        p = st.segmented_control("Page", list(range(1, n + 1)), default=pg,
                                 key=f"zb_pgsel_{n}", label_visibility="collapsed",
                                 format_func=lambda i: f"{i}")
        if p and p != pg:
            ss["zb_pg"] = p
            st.rerun(scope="fragment")


# A sheet takes about this long to build, per format (seconds, measured).
BUILD_S = {"hook": 2.5, "pr35": 0.6, "pr4": 0.9}


@st.dialog("Clear your picks?")
def _confirm_clear_picks():
    """Unticking everything cannot be undone, so it asks first."""
    ss = st.session_state
    sel = ss.get("zb_sel") or {}
    st.markdown(f"**This unticks all {len(sel):,} products you picked** "
                f"({sum(sel.values()):,} tags). You would have to pick them again.")
    c1, c2 = st.columns(2)
    if c1.button("No, keep them", key="zb_clr_no", type="primary", width="stretch"):
        st.rerun()
    if c2.button("Yes, clear them", key="zb_clr_yes", width="stretch"):
        sel.clear()
        ss["zb_grid_v"] = ss.get("zb_grid_v", 0) + 1
        st.rerun()


def _select_bar(view_rows, sel, filt, cat, ql, fmt):
    """Select all / clear, above the grid where they are always in reach."""
    ss = st.session_state
    n = len(view_rows)
    narrowed = filt != "All" or cat != "All categories" or ql
    todo = [r for r in view_rows if not sel.get(r["rid"])]
    with st.container(key="zbselbar", horizontal=True, vertical_alignment="center"):
        label = f"Select all {n:,}" + (" shown" if narrowed else "")
        if n and st.button(label if todo else f"All {n:,} selected", key="zb_selall",
                     icon=":material/done_all:", disabled=not todo):
            for r in todo:
                sel[r["rid"]] = 1
            ss["zb_grid_v"] = ss.get("zb_grid_v", 0) + 1
            st.rerun(scope="fragment")
        if st.button("Clear selection", key="zb_clear", icon=":material/close:",
                     disabled=not sel):
            _confirm_clear_picks()
    # Everything in one go is allowed — it is sometimes the job — but it should
    # not be a surprise: the whole 9/25 export is 166 hook sheets.
    total = sum(sel.values())
    sheets = -(-total // slots(fmt, _mix())) if total else 0
    if sheets > 20:
        mins = max(1, round(sheets * BUILD_S.get(fmt, 2.5) / 60))
        st.caption(f"⚠️ {total:,} tags is about {sheets:,} sheets — building them in the "
                   f"last step takes roughly {mins} min.")


def _widen(**state):
    st.session_state.update(state)


def _no_matches(filt, cat, q, brand=stock_filter.ALL_BRANDS):
    """Say why the grid is empty, and offer the way back out."""
    shelf = deals_mod.shelf_of({"category": cat}) if cat != "All categories" else None
    where = "" if cat == "All categories" else f" in <b>{esc(cat)}</b>"
    if brand != stock_filter.ALL_BRANDS:
        where += f" from <b>{esc(brand)}</b>"
    if shelf and filt in ("On sale", "Changed"):
        what = "is on sale" if filt == "On sale" else "has a changed deal"
        msg = (f"Nothing{where} {what}. Deli flower never takes a weekly deal — it "
               f"is priced by the shelf it sits on, so these tags carry the "
               f"<b>{esc(shelf[0])}</b> shelf badge instead.")
    else:
        bits = [f"<b>{esc(filt.lower())}</b>"] if filt != "All" else []
        if q:
            bits.append(f"matching <b>“{esc(q)}”</b>")
        msg = f"No products{where}" + (" " + " and ".join(bits) if bits else "") + "."
    st.markdown(f'<div class="zb-nomatch">{msg}</div>', unsafe_allow_html=True)
    c1, c2, _ = st.columns([1, 1, 2])
    if filt != "All":
        c1.button(f"Show all{' of ' + cat if cat != 'All categories' else ''}",
                  key="zb_nm_all", on_click=_widen, kwargs={"zb_filter": "All"})
    if cat != "All categories" or q or brand != stock_filter.ALL_BRANDS:
        c2.button("Clear search & filters", key="zb_nm_clear", on_click=_widen,
                  kwargs={"zb_cat": "All categories", "zb_q": "",
                          "zb_brand": stock_filter.ALL_BRANDS, stock_filter.SHARED_Q: ""})


def _step2_footer(chosen, fmt, mix, ctx):
    n = len(chosen)
    pages = len(_pages(chosen, fmt, mix))
    if mix == SPLIT:
        t = tags_on(n, mix)
        what = (f"<b>{n}</b> strain{'s' if n != 1 else ''} · {t} split "
                f"tag{'s' if t != 1 else ''}")
    else:
        what = f"<b>{n}</b> tag{'s' if n != 1 else ''} selected"
    summary = (f"{what} · {pages} "
               f"sheet{'s' if pages != 1 else ''} · {esc(FORMATS[fmt]['label'].lower())}"
               + (f" · {esc(ctx['store'])}" if ctx["store"] else ""))
    _footer("Back", lambda: _go(1), summary, "Review & print", lambda: _go(3),
            next_ok=n > 0, key="2")


HAND_COLS = ["Qty", "Brand line", "Strain", "THC", "Price", "Sale price", "Bubble", "Type"]


def start_custom():
    """Straight to the typing table, skipping step 1: Home's button and the
    "Type them by hand" card. The tag size is picked on the table's screen."""
    ss = st.session_state
    ss.setdefault("zb_fmt", "hook")
    ss.update(zb_src="hand", zb_step=2)
    st.switch_page(_page("custom"))


def _pick_format(key):
    """A format, or SPLIT: split tags print on a preroll sheet, so picking it
    from Hook tag moves to 4″, the size most bins use."""
    ss = st.session_state
    if key == SPLIT:
        ss["zb_split"] = True
        if ss.get("zb_fmt") not in ("pr35", "pr4"):
            ss["zb_fmt"] = "pr4"
    else:
        ss.update(zb_fmt=key, zb_split=False)


def _split_size():
    ss = st.session_state

    def keep():
        # Only while split is still picked: this control can fire once more on
        # the click that leaves Split tag, and put the tags back on a preroll size.
        if ss.get("zb_split") and ss.get("zb_split_w"):
            ss["zb_fmt"] = ss["zb_split_w"]
    ss["zb_split_w"] = ss["zb_fmt"]
    st.segmented_control("Split tag size", ["pr35", "pr4"], key="zb_split_w",
                         on_change=keep, format_func=lambda k: FORMATS[k]["label"])


def _format_pick():
    """Step 1's format cards as one row, on Pick tags and Review & print, so a
    batch made in the wrong tag style moves to the right one with its picks,
    edits and quantities. Prices and deals are worked out again from the same
    products; nobody picks them."""
    ss = st.session_state

    def keep():
        if not ss.get("zb_fmt_w"):
            return
        was = ss["zb_fmt"]
        _pick_format(ss["zb_fmt_w"])
        # A tag typed on a preroll size is a preroll, and has no category to say
        # so once it moves to a hook tag. Remember it, so its deal moves with it.
        typed = ss.get("zb_hand_saved")
        if (ss.get("zb_src") == "hand" and typed is not None
                and was in PREROLL_FMTS and ss["zb_fmt"] not in PREROLL_FMTS):
            ss["zb_hand_prerolls"] = {(r["brand"], r["strain"]) for r in _typed(typed)}
    ss["zb_fmt_w"] = SPLIT if _mix() == SPLIT else ss["zb_fmt"]
    st.segmented_control("Tag style: pick another and your tags move to it",
                         list(FORMATS) + [SPLIT], key="zb_fmt_w", on_change=keep,
                         format_func=lambda k: "Split tag" if k == SPLIT
                         else FORMATS[k]["label"])
    if _mix() == SPLIT:
        _split_size()


def _dollars(text):
    """'20' -> '$20', so a crossed-out price reads as money; anything else as typed."""
    t = str(text or "").strip()
    return f"${t}" if re.fullmatch(r"\d+(\.\d+)?", t) else t


def _own_deal(price, sale, bubble):
    """A typed row's own deal: Sale price crosses out Price, and Bubble is the
    red bubble's text. A Sale price with no Price to cross out just prints as
    the price ("_price")."""
    sale, bubble = str(sale or "").strip(), str(bubble or "").strip()
    deal = {}
    if bubble:
        deal["badge"] = bubble
    if sale and price:
        deal.update(was=_dollars(price), now=_dollars(sale))
    elif sale:
        deal["_price"] = sale
    return deal


def _typed(table):
    """The typing table's filled lines as tag rows, one per tag, without deals."""
    rows = []
    # Rows added past the first 6 arrive with every cell blank (NaN), Qty
    # included: blank text is "", and a blank Qty means 1 like the starting rows.
    for _, r in table.iterrows():
        r = {k: (None if pd.isna(v) else v) for k, v in r.items()}
        if not any(str(r[c] or "").strip() for c in ("Brand line", "Strain", "THC", "Price")):
            continue
        row = {"brand": str(r["Brand line"] or "").strip(),
               "strain": str(r["Strain"] or "").strip(),
               "thc": str(r["THC"] or "").strip(), "price": str(r["Price"] or "").strip(),
               "type": r["Type"] if r["Type"] in TYPES else "hybrid"}
        own = _own_deal(row["price"], r.get("Sale price"), r.get("Bubble"))
        if own:
            row["price"] = row["price"] or own.pop("_price", "")
            if own:
                row["own_deal"] = own
        qty = 1 if r["Qty"] is None else int(r["Qty"])
        rows.extend(dict(row) for _ in range(qty))
    return rows


def _hand_rows(table, fmt, ctx):
    """Typed tags with their deals worked out for this tag style."""
    ss = st.session_state
    rows = _typed(table)
    moved = ss.get("zb_hand_prerolls") or set()
    for r in rows:
        # Typed tags carry no category; on a preroll format they are prerolls,
        # and stay prerolls when moved to a hook tag.
        if fmt in PREROLL_FMTS or (r["brand"], r["strain"]) in moved:
            r["family_hint"] = sorted(deals_mod.PREROLLS)
        r["typed"] = True               # no category: see deals.bulk_for
    if ss.get("zb_bubbles", True):
        if ctx["deals"]:
            deals_mod.attach(rows, ctx["deals"])
        deals_mod.attach_bulk(rows)     # only where there is no weekly sale
    for r in rows:
        if r.get("own_deal"):           # typed on purpose, so it prints either way
            r["deal"] = dict(r["own_deal"])
        r["_kind"] = _deal_kind(r.get("deal"))
    return rows


def _step2_hand(ctx):
    ss = st.session_state
    left, right = st.columns([13, 10], gap="large")
    with left:
        _format_pick()
        _step2_options(ctx, False)
        st.markdown('<div class="zb-h2">Type your tags</div>', unsafe_allow_html=True)
        seed = ss.setdefault("zb_hand_seed", pd.DataFrame(
            [{"Qty": 1, "Brand line": "", "Strain": "", "THC": "", "Price": "",
              "Sale price": "", "Bubble": "", "Type": "hybrid"} for _ in range(6)]))
        # Streamlit forgets an editor's typing on any run that does not draw it, and
        # Review & print doesn't. Coming back from there, start the editor from what
        # was typed last, so Back never means typing it all again.
        if ss.pop("zb_hand_back", False) and ss.get("zb_hand_saved") is not None:
            seed = ss["zb_hand_seed"] = ss["zb_hand_saved"]
        out = st.data_editor(
            seed, key="zb_hand", num_rows="dynamic", hide_index=True,
            use_container_width=True, height=470,
            column_config={
                "Qty": st.column_config.NumberColumn(min_value=0, max_value=60, step=1,
                                                     width=44),
                "Brand line": st.column_config.TextColumn(width=100),
                "Strain": st.column_config.TextColumn(width=100),
                "THC": st.column_config.TextColumn(width=60),
                "Price": st.column_config.TextColumn(width=64),
                "Sale price": st.column_config.TextColumn(
                    "Sale", width=62, help="Crosses out the Price and prints this beside it"),
                "Bubble": st.column_config.TextColumn(
                    width=84, help="Your own red bubble, e.g. BOGO or 2/$30"),
                "Type": st.column_config.SelectboxColumn(options=TYPES, width=74),
            })
        st.caption("Text prints exactly as typed; blank lines stay blank. Brand names "
                   "still pick up this week's deals, unless the row has its own "
                   "**Sale** price (crosses out Price) or **Bubble**. A tag with no sale "
                   "gets the standing bulk deal bubble on preroll sizes, or on a hook "
                   "tag when the brand line says what it is (Preroll, Cart, Gummies, "
                   "Rosin, Flower).")
        if _mix() == SPLIT:
            st.caption("**Split tags pair up row by row:** rows 1 and 2 share a tag, "
                       "then 3 and 4. A Qty of 2 puts the same strain on both halves.")
    fmt, mix = ss["zb_fmt"], _mix()
    ss["zb_hand_saved"] = out.reset_index(drop=True)
    rows = _hand_rows(ss["zb_hand_saved"], fmt, ctx)
    with right:
        _preview(rows, fmt, mix)
    _step2_footer(rows, fmt, mix, ctx)


def _new_batch():
    """Clear every pick, edit and typed row, and start again at step 1."""
    ss = st.session_state
    ss.update(zb_sel={}, zb_edit={}, zb_grid_v=ss.get("zb_grid_v", 0) + 1)
    for k in ("zb_hand_seed", "zb_hand_saved", "zb_hand_back", "zb_hand_prerolls"):
        ss.pop(k, None)
    _bubbles_on()
    _go(1)


@st.dialog("Start a new batch?")
def _confirm_new_batch():
    """The one step with no way back: everything picked or typed is cleared."""
    st.markdown("**This clears every tag you picked, and every change you made to them.** "
                "You can't get them back.")
    st.markdown("Want to change something instead? Choose **No, keep my tags**, then press "
                "**Back to picking**: nothing is lost.")
    c1, c2 = st.columns(2)
    if c1.button("No, keep my tags", key="zb_nb_no", type="primary", width="stretch"):
        st.rerun()
    if c2.button("Yes, clear them", key="zb_nb_yes", width="stretch"):
        _new_batch()


def _step3(ctx):
    ss = st.session_state
    _format_pick()
    fmt, mix = ss["zb_fmt"], _mix()
    if ss.get("zb_src") == "hand":
        typed = ss.get("zb_hand_saved")
        chosen = _hand_rows(typed, fmt, ctx) if typed is not None else []
    else:
        chosen = _chosen(_decorated(fmt, ctx))
    if not chosen:
        st.info("Nothing selected yet.")
        _footer("Back", lambda: (ss.update(zb_hand_back=True), _go(2)), "", None, None, key="3")
        return
    kinds = [r.get("_kind") for r in chosen]
    pages = _pages(chosen, fmt, mix)
    tiles = [(tags_on(len(chosen), mix), "split tags" if mix == SPLIT else "tags"),
             (len(pages), "sheets"),
             (kinds.count("sale"), "on sale"), (kinds.count("bulk"), "bulk deal"),
             (kinds.count("shelf"), "shelf badge")]
    st.markdown('<div class="zb-tiles">' + "".join(
        f'<div><b>{n}</b><i>{esc(lab)}</i></div>' for n, lab in tiles) + '</div>',
        unsafe_allow_html=True)

    _bubbles_warning()
    if ss.get("zb_src") != "hand":
        _thc_warning(chosen)
    payload = json.dumps([_clean(r) for r in chosen], sort_keys=True, default=str)
    try:
        with st.spinner(f"Building {tags_on(len(chosen), mix)} "
                        f"{'split ' if mix == SPLIT else ''}{FORMATS[fmt]['label'].lower()}s…"):
            pdf = _build_pdf(fmt, mix, payload, _build_version())
            thumbs = _thumbs(pdf)
    except FileNotFoundError as e:
        st.error(f"A tool the tag builder needs is missing: {e}. See packages.txt.")
        return
    except Exception as e:                                  # noqa: BLE001
        st.error(f"Could not build the sheet: {e}")
        return

    stamp = dt.date.today().isoformat()
    label = ("Split " if mix == SPLIT else "") + FORMATS[fmt]["label"]
    name = f"{label.replace('″', 'in').replace(' ', '')}_{stamp}.pdf"
    st.download_button("Download PDF to print", pdf, name, "application/pdf",
                       type="primary", icon=":material/print:", key="zb_dl")
    st.markdown('<div class="zb-sec">The real pages</div>', unsafe_allow_html=True)
    grid = st.columns(min(3, len(thumbs)) or 1, gap="medium")
    for i, png in enumerate(thumbs):
        with grid[i % len(grid)]:
            st.image(png, caption=f"Page {i + 1}", use_container_width=True)

    def back():
        ss["zb_hand_back"] = True
        _go(2)
    _footer("Back to picking", back, f"{name}", "Start a new batch", _confirm_new_batch,
            key="3")


def render_studio():
    ctx = context()
    step = st.session_state.setdefault("zb_step", 1)
    _rail(step)
    if step == 3:
        # The pick page's filters aren't drawn here, and Streamlit drops a widget's
        # value on a run that doesn't draw it. Writing each back keeps it, so Back
        # to picking finds the same search, category and filter.
        for k in ("zb_cat", "zb_brand", "zb_filter"):
            if k in st.session_state:
                st.session_state[k] = st.session_state[k]
    if step == 1:
        _step1(ctx)
    elif step == 2:
        _step2(ctx)
    else:
        _step3(ctx)


# ── styling ─────────────────────────────────────────────────────────────────
# Selectors are data-testid values and st-key-<key> classes only, checked
# against Streamlit 1.63. Never the st-emotion-cache-* hashes.
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Archivo:wght@700;800;900&display=swap');

/* The title band: dark purple with the cloud artwork, the page's title, a
   five-colour stripe along the bottom. It is also the context bar: the deals
   week sits at the left of its top row and the Smilez x Ziggy lockup at the
   right, and Ziggy runs along that row (ziggy.py measures from its right edge).
   The title sits below that row. */
.st-key-zbctx{position:relative;height:144px!important;min-height:144px;box-sizing:border-box;
  margin:0 -40px!important;width:calc(100% + 80px)!important;max-width:none!important;
  padding:12px 28px 0!important;gap:10px!important;flex-wrap:nowrap!important;
  align-items:flex-start!important;isolation:isolate;
  background:linear-gradient(100deg,rgba(17,6,26,.96) 0%,rgba(30,8,46,.90) 38%,rgba(42,11,64,.55) 68%,rgba(42,11,64,.12) 100%),
    url(app/static/smilez-clouds.webp) right 42%/max(760px,58%) auto no-repeat,
    linear-gradient(112deg,#14061F 0%,#2A0B40 60%,#4B0470 100%)}
.st-key-zbctx::after{content:"";position:absolute;inset:auto 0 0 0;height:6px;background:var(--stripe);z-index:5}
.st-key-zbctx [data-testid="stElementContainer"]:has(.zb-grow){flex:1 1 auto!important}
.st-key-zbctx [data-testid="stMarkdownContainer"] p{margin:0!important}
/* the title, bottom left of the band */
.st-key-zbctx [data-testid="stElementContainer"]:has(.zb-bandtitle){position:absolute!important;
  left:28px;bottom:24px;right:240px;width:auto!important;margin:0!important;z-index:3}
.zb-bandtitle .zb-eyebrow{color:var(--yellow);font:700 12px var(--display);letter-spacing:.14em;
  text-transform:uppercase;margin-bottom:6px}
.zb-bandtitle h1{font:800 clamp(28px,2.7vw,42px)/1.05 var(--display)!important;letter-spacing:-.02em!important;
  color:#fff!important;margin:0!important;padding:0!important;text-shadow:0 2px 0 rgba(0,0,0,.35)}
/* the week button, on the band */
.st-key-zbctx div[data-testid="stPopover"] button{background:rgba(17,6,26,.55)!important;color:#fff!important;
  border:1.5px solid rgba(255,255,255,.7)!important;backdrop-filter:blur(6px)}
.st-key-zbctx div[data-testid="stPopover"] button:hover{background:rgba(17,6,26,.75)!important;border-color:#fff!important}
.st-key-zbctx div[data-testid="stPopover"] button p,
.st-key-zbctx div[data-testid="stPopover"] button span{color:#fff!important}
/* The Smilez × Ziggy lockup sits at the right end of the top row, on its vertical
   centre line. Taken out of the flex row so the row's own alignment and
   Streamlit's markdown margins cannot push it off that line. */
.st-key-zbctx [data-testid="stElementContainer"]:has(.zb-ctxmark){position:absolute!important;
  right:28px;top:0;height:64px;width:auto!important;margin:0!important;z-index:3;
  display:flex!important;align-items:center}
.st-key-zbctx [data-testid="stElementContainer"]:has(.zb-ctxmark) [data-testid="stMarkdown"],
.st-key-zbctx [data-testid="stElementContainer"]:has(.zb-ctxmark) [data-testid="stMarkdownContainer"]{
  margin:0!important}
.st-key-zbctx [data-testid="stElementContainer"]:has(.zb-ctxmark) p{display:flex;margin:0!important}
.zb-ctxmark{display:flex;align-items:center;gap:12px;white-space:nowrap}
.zb-ctxmark img.zb-mark{height:19px;display:block}
.zb-ctxmark .zb-x{font-family:var(--body);font-weight:300;font-size:20px;line-height:1;
  color:rgba(255,255,255,.8)}
.zb-ctxmark img.zb-av{width:48px;height:48px;border-radius:50%;object-fit:cover;
  border:2px solid #fff;box-shadow:0 2px 10px rgba(0,0,0,.45)}
/* Narrow screens: Streamlit collapses the sidebar and floats its reopen button
   top-left, over the start of this band. */
@media (max-width: 768px){.block-container{padding:0 16px 140px!important}
  .st-key-zbctx{margin:0 -16px!important;width:calc(100% + 32px)!important;padding-left:64px!important;
    height:120px!important;min-height:120px;
    background:linear-gradient(180deg,rgba(17,6,26,.93) 0%,rgba(30,8,46,.86) 100%),
      url(app/static/smilez-clouds.webp) center/cover no-repeat,#14061F}
  .st-key-zbctx [data-testid="stElementContainer"]:has(.zb-bandtitle){left:16px;right:16px;bottom:20px}
  .zb-ctxmark{display:none}}
.zb-panel-h{font-family:var(--body);font-size:13px;font-weight:700;
  color:var(--muted);margin:4px 0 8px}
/* pop-ups: a sticker, with the stripe along the top */
[data-testid="stPopoverBody"]{min-width:340px;background:#fff!important;
  border:2px solid #111!important;border-radius:18px!important;box-shadow:6px 6px 0 #111!important;
  background:var(--stripe) top/100% 6px no-repeat,#fff!important;padding-top:14px!important}

/* shared */
.zb-h2{font-family:var(--display);font-weight:800;font-size:17px;color:var(--ink);margin:18px 0 10px}
.zb-sec{font-family:var(--body);font-size:13px;font-weight:700;
  color:var(--muted);margin:26px 0 10px}

/* step rail */
.zb-rail{display:flex;align-items:center;padding:20px 0 4px}
.zb-step{display:flex;align-items:center;gap:10px;font-size:14px;font-weight:600;color:var(--muted)}
.zb-step span{width:27px;height:27px;border-radius:50%;display:flex;align-items:center;
  justify-content:center;font-size:13px;font-weight:700;background:#fff;
  border:1.5px solid var(--b-purple);color:var(--muted)}
.zb-step.on{color:var(--ink);font-weight:700}
.zb-step.on span{background:var(--yellow);border:2px solid #111;color:#111}
.zb-step.done span{background:var(--green-d);border-color:var(--green);color:var(--green)}
.zb-step-bar{width:64px;height:2px;background:var(--border);margin:0 16px}
.zb-step-bar.done{background:var(--green)}

/* option cards: the button is stretched over the card and made invisible */
[class*="st-key-zbopt_"]{position:relative;gap:0!important}
[class*="st-key-zbopt_"] [data-testid="stElementContainer"]:has([data-testid="stButton"]){
  position:absolute!important;inset:0!important;margin:0!important;z-index:2;width:auto!important}
[class*="st-key-zbopt_"] [data-testid="stButton"],
[class*="st-key-zbopt_"] [data-testid="stButton"] > div,
[class*="st-key-zbopt_"] button{width:100%!important;height:100%!important}
[class*="st-key-zbopt_"] .stButton>button,[class*="st-key-zbopt_"] .stButton>button:disabled{
  opacity:0!important;cursor:pointer;box-shadow:none!important}
[class*="st-key-zbopt_"] .stButton>button:disabled{cursor:not-allowed}
.zb-opt{position:relative;box-sizing:border-box;min-height:118px;padding:16px 18px;border-radius:14px;
  background:#fff;border:1.5px solid var(--b-purple);display:flex;flex-direction:column;
  gap:6px;transition:border-color .12s,box-shadow .12s,transform .12s}
[class*="st-key-zbopt_"]:hover .zb-opt:not(.off){border-color:#111;box-shadow:var(--sticker);transform:translate(-1px,-1px)}
[class*="st-key-zbopt_"]:has(button:focus-visible) .zb-opt{outline:2px solid var(--cloud-purple);outline-offset:2px}
.zb-opt.on{background:#fff;border:2px solid #111;box-shadow:var(--sticker)}
.zb-opt.off{opacity:.5}
.zb-opt-g{display:flex;gap:3px;height:30px;align-items:center}
.zb-opt-g i{display:block;border-radius:4px;border:2px solid #8A97A0;box-sizing:border-box}
.zb-opt.on .zb-opt-g i{border-color:var(--purple);background:var(--purple-d)}
.zb-opt-g svg{width:22px;height:22px;fill:none;stroke:#56626A;stroke-width:1.8;
  stroke-linecap:round;stroke-linejoin:round}
.zb-opt.on .zb-opt-g svg{stroke:var(--purple)}
.zb-opt-t{font-family:var(--display);font-size:15px;font-weight:700;color:var(--ink)}
.zb-opt-s{font-size:12.5px;color:var(--muted)}
.zb-opt.on .zb-opt-s{color:var(--ink-soft)}
.zb-opt-ck{position:absolute;top:14px;right:14px;width:20px;height:20px;border-radius:50%;
  background:var(--yellow);border:2px solid #111;color:#111;font-size:11px;font-weight:800;display:flex;
  align-items:center;justify-content:center;box-sizing:border-box}

.zb-loaded{margin:6px 0 0;padding:12px 16px;border-radius:10px;background:var(--green-d);
  border:1px solid #BFE6B8;border-left:4px solid var(--green);font-size:13.5px;color:#14501B}
.zb-loaded code{background:transparent;color:#14501B;font-size:12.5px}
/* the changeover card: green and pressable once the deals sheet is in, quiet before */
.st-key-zbchange_ready,.st-key-zbchange_wait{margin:0 0 14px;padding:16px 20px;border-radius:14px;
  border:1px solid var(--border);background:#fff;box-shadow:var(--shadow)}
.st-key-zbchange_ready{background:var(--green-d);border:2px solid #111;box-shadow:var(--sticker)}
/* Chad asked for this one to turn green: it keeps its meaning, in sticker form */
.st-key-zbchange_ready .stButton>button[data-testid]{background:#16A34A!important;border:2px solid #111!important;
  color:#fff!important;font-weight:700;box-shadow:var(--sticker)!important}
.st-key-zbchange_ready .stButton>button[data-testid] p{color:#fff!important}
.st-key-zbchange_ready .stButton>button[data-testid]:hover{background:#15803D!important;border-color:#111!important}
.st-key-zb_changed_view p,.st-key-zb_changed_only p{white-space:normal!important;overflow:visible!important;
  text-overflow:clip!important;line-height:1.25}
.zb-sub{font-size:13px;color:var(--muted);margin-top:4px;line-height:1.45}
[data-testid="stFileUploaderDropzone"]{border:2px dashed var(--b-purple)!important;
  background:#fff!important;border-radius:13px!important;padding:26px!important}

/* pinned action bar */
.st-key-zbfoot{position:fixed!important;bottom:0;left:268px;right:0;height:76px;z-index:60;
  background:#fff;border-top:2px solid #111;
  padding:0 40px!important;gap:14px!important;width:auto!important}
.st-key-zbfoot [data-testid="stElementContainer"]:has(.zb-grow){flex:1 1 auto!important}
.zb-foot-sum{font-size:13px;color:var(--muted);white-space:nowrap}
.zb-foot-sum b{color:var(--ink)}
.st-key-zbfoot button{min-height:44px!important;padding:0 22px!important;white-space:nowrap}
@media (max-width: 900px){.st-key-zbfoot{left:0;height:auto;padding:10px 16px!important;
  flex-wrap:wrap!important;row-gap:8px!important}
  .st-key-zbfoot [data-testid="stElementContainer"]:has(.zb-grow){order:-1;flex:1 1 100%!important}
  .zb-foot-sum{white-space:normal}}
.st-key-zbfoot button:disabled{opacity:.45!important;box-shadow:none!important}

/* the tag style row and the filter row (All, On sale, Price changes ...): their
   buttons go on a second line where they don't fit side by side, as beside the
   sheet preview on a small screen. Streamlit would scroll them sideways
   instead, which hid the last ones. */
.st-key-zb_fmt_w [data-testid="stButtonGroup"] > div,
.st-key-zb_filter [data-testid="stButtonGroup"] > div{flex-wrap:wrap!important;gap:6px;
  overflow:visible!important}
.st-key-zb_fmt_w [data-testid="stButtonGroup"] button,
.st-key-zb_filter [data-testid="stButtonGroup"] button{margin:0!important;border-radius:8px!important}

/* picker */
.st-key-zbselbar{gap:8px!important;margin:-2px 0 2px}
.st-key-zbselbar button{min-height:36px!important;padding:0 14px!important;font-size:13px!important}
.st-key-zbselbar button:disabled{opacity:.45!important}
.zb-nomatch{box-sizing:border-box;min-height:120px;margin:4px 0 12px;padding:22px 24px;border-radius:12px;
  border:1.5px dashed var(--b-purple);background:#fff;font-size:14px;
  color:var(--ink-soft);line-height:1.55}
.zb-nomatch b{color:var(--ink)}
.zb-prev-h{display:flex;align-items:center;flex-wrap:wrap;gap:6px 14px;margin:2px 0 10px;font-size:13px;color:var(--muted)}
.zb-prev-h > *{white-space:nowrap}
.zb-prev-h b{font-family:var(--display);font-size:15px;color:var(--ink)}
.zb-chip{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--ink-soft);white-space:nowrap}
.zb-chip i{width:9px;height:9px;border-radius:3px;display:block}
.zb-chip.sale i{background:#D12924}.zb-chip.bulk i{background:#4A2982}.zb-chip.shelf i{background:#17804A}
[data-testid="stDataFrame"]{border-radius:10px;overflow:hidden;border:1px solid var(--border)}

/* the sheet — a scale drawing of the page, sized from the pane's width */
.zb-sheet{box-sizing:border-box;background:#fff;border-radius:6px;aspect-ratio:8.5/11;
  padding:4.2% 5.4%;display:grid;grid-template-columns:repeat(var(--cols),1fr);
  grid-template-rows:repeat(var(--rows),1fr);box-shadow:0 14px 36px -14px rgba(13,38,50,.45),
  0 0 0 1px #DDD6E6;max-height:640px;margin:0 auto}
.zt{container-type:size;box-sizing:border-box;border:.5px dashed #C9CCD6;position:relative;
  overflow:hidden;font-family:'Archivo',sans-serif;color:#101114}
.zt.empty{background:repeating-linear-gradient(135deg,#fff 0 6px,#F6F6F9 6px 12px)}
/* a split tag: two halves, each its own tag with its own type colour */
.zt-pair{display:flex;gap:2%;min-width:0;min-height:0}
.zt-pair>.zt{flex:1 1 0;min-width:0}
.zt-pair .zt.pr .zt-s,.zt-pair .zt.pr4 .zt-s{font-size:min(15cqh,10cqw);overflow-wrap:anywhere}
.zt-pair .zt.pr .zt-b,.zt-pair .zt.pr4 .zt-b{font-size:min(9cqh,8cqw)}
.zt-pair .zt-t,.zt-pair .zt-p{font-size:min(11cqh,10cqw)}
.zt-in{position:absolute;inset:6% 5%;display:flex;flex-direction:column;align-items:center;
  justify-content:space-between;text-align:center}
.zt-b{font-weight:800;font-size:8cqh;letter-spacing:.2px;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis;max-width:100%;text-transform:uppercase}
.zt-ln{width:92%;height:3.4cqh;border-radius:2px;background:var(--st)}
.zt-s{font-weight:900;font-size:13cqh;line-height:1.05;text-transform:uppercase;max-width:100%;
  overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.zt-f{display:flex;align-items:center;justify-content:space-between;width:100%;gap:3%}
.zt-t,.zt-p{font-weight:900;font-size:11cqh;white-space:nowrap}
.zt-p.md{display:flex;flex-direction:column;align-items:flex-end;line-height:1}
.zt-p.md s{font-size:7cqh;color:#6B6B75;text-decoration-color:#D12924}
.zt-bd{font-family:Helvetica,Arial,sans-serif;font-weight:700;font-size:8.5cqh;padding:2.5cqh 5cqw;
  border-radius:3cqh;white-space:nowrap;line-height:1;display:flex;flex-direction:column;gap:1cqh}
.zt-bd.multi{font-size:7cqh}
.zt.sativa{--st:#E8913A}.zt.hybrid{--st:#4EC3B0}.zt.indica{--st:#6F63C4}
/* prerolls: a coloured frame, not a stripe */
.zt.pr .zt-in,.zt.pr4 .zt-in{inset:9% 6%;background:#fff;border-radius:3cqh;padding:4% 4%;box-sizing:border-box}
.zt.pr,.zt.pr4{background:var(--fr)}
.zt.pr .zt-ln,.zt.pr4 .zt-ln{display:none}
.zt.pr.sativa,.zt.pr4.sativa{--fr:linear-gradient(135deg,#F7C548,#E4572E)}
.zt.pr.hybrid,.zt.pr4.hybrid{--fr:linear-gradient(135deg,#63CF8E,#39AFC9)}
.zt.pr.indica,.zt.pr4.indica{--fr:linear-gradient(135deg,#9A6FE0,#5747B0)}
.zt.pr .zt-b,.zt.pr4 .zt-b{font-size:9cqh}
.zt.pr .zt-s,.zt.pr4 .zt-s{font-size:15cqh}

/* home */
.zb-home-h{padding:22px 0 6px}
.zb-home-h h1{font-family:var(--display)!important;font-weight:800!important;font-size:30px!important;
  letter-spacing:-.02em;margin:0!important;padding:0!important;color:var(--ink)!important}
.zb-home-h p{margin:6px 0 0;font-size:15px;color:var(--muted)}
.zb-home-h b{color:var(--ink)}
.st-key-zbhero{position:relative;border-radius:16px;padding:26px 28px!important;
  background:#fff;border:2px solid #111;box-shadow:4px 4px 0 #111;min-height:232px;gap:14px!important}
.zb-hero-k{font-family:var(--display);font-size:12px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--purple)}
.zb-hero h2{font-family:var(--display)!important;font-weight:800!important;font-size:30px!important;
  margin:6px 0 6px!important;padding:0!important;color:var(--ink)!important;letter-spacing:-.02em}
.zb-hero p{margin:0;max-width:520px;font-size:14px;color:var(--ink-soft);line-height:1.5}
.zb-hero-steps{display:flex;gap:8px;margin-top:14px;flex-wrap:wrap}
.zb-hero-steps span{font-size:12.5px;font-weight:600;color:var(--purple);padding:5px 10px;border-radius:999px;
  background:var(--purple-d);border:1px solid #D9B3EB}
.st-key-zbhero button{min-height:44px;padding:0 26px!important}
.zb-stats{box-sizing:border-box;border-radius:16px;padding:22px 24px;background:#fff;
  border:1px solid var(--border);border-top:4px solid var(--cloud-blue);box-shadow:var(--shadow);min-height:232px}
.zb-stats-h{display:flex;align-items:baseline;justify-content:space-between;gap:10px;
  font-family:var(--display);font-weight:700;font-size:16px;color:var(--ink)}
.zb-stats-h span{font-family:var(--body);font-size:12px;color:var(--muted);
  font-weight:400;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:60%}
.zb-stat-grid{display:grid;grid-template-columns:1fr 1fr;gap:16px 18px;margin-top:16px}
.zb-stat-grid b{display:block;font-family:var(--body);font-variant-numeric:tabular-nums;font-size:30px;font-weight:800;
  color:var(--ink);line-height:1}
.zb-stat-grid i{font-style:normal;font-size:12.5px;color:var(--muted)}
.zb-note{margin-top:16px;font-size:12.5px;color:var(--amber-ink);padding:10px 12px;border-radius:9px;
  background:var(--amber-d);border:1px solid #E8D96A}
.zb-empty{margin-top:14px;font-size:13px;color:var(--muted);line-height:1.55}
[class*="st-key-zbcard_"]{position:relative;border-radius:16px;background:#fff;
  border:2px solid #111;box-shadow:4px 4px 0 #111;padding:18px 20px!important;min-height:150px;gap:6px!important;
  transition:transform .12s,box-shadow .12s}
[class*="st-key-zbcard_"]:hover{transform:translate(-2px,-2px);box-shadow:6px 6px 0 #111}
[class*="st-key-zbcard_"]:active{transform:translate(2px,2px);box-shadow:1px 1px 0 #111}
[class*="st-key-zbcard_"] [data-testid="stPageLink"] a::after{content:"";position:absolute;inset:0}
/* Every element wrapper is position:relative, which would trap the stretched
   link inside its own wrapper; and Streamlit's markdown carries a -1rem bottom
   margin that slides the next element up over it. */
[class*="st-key-zbcard_"] [data-testid="stElementContainer"],
[class*="st-key-zbcard_"] [data-testid="stPageLink"],
[class*="st-key-zbcard_"] [data-testid="stPageLink"] > div{position:static!important}
[class*="st-key-zbcard_"] [data-testid="stMarkdownContainer"],
[class*="st-key-zbopt_"] [data-testid="stMarkdownContainer"],
.st-key-zbhero [data-testid="stMarkdownContainer"]{margin-bottom:0!important}
[class*="st-key-zbcard_"] [data-testid="stElementContainer"]:has([data-testid="stPageLink"]){margin-top:auto}
[class*="st-key-zbcard_"] [data-testid="stPageLink"] a{padding:0!important;min-height:0!important}
[class*="st-key-zbcard_"] [data-testid="stPageLink"] p{font-size:13px!important;font-weight:700!important;color:var(--purple)!important}
[class*="st-key-zbcard_"] [data-testid="stPageLink"] [data-testid="stIconMaterial"]{font-size:15px!important;color:var(--purple)!important}
[class*="st-key-zbcard_"] [data-testid="stPageLink"] a:hover{background:transparent!important}
.zb-card-h{font-family:var(--display);font-weight:700;font-size:15px;color:var(--ink);margin-bottom:6px}
.zb-card-b{font-size:13px;color:var(--muted);line-height:1.5}
.zb-card-b span{font-size:12px}
.zb-big{font-family:var(--display);font-size:26px;color:var(--ink);margin-right:4px}

/* review */
.zb-tiles{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin:14px 0 18px}
.zb-tiles div{padding:14px 16px;border-radius:14px;background:#fff;border:1px solid var(--border);
  border-top:4px solid var(--cloud-blue);box-shadow:var(--shadow)}
.zb-tiles div:nth-child(4n+2){border-top-color:var(--cloud-pink)}
.zb-tiles div:nth-child(4n+3){border-top-color:var(--cloud-green)}
.zb-tiles div:nth-child(4n+4){border-top-color:var(--cloud-purple)}
.zb-tiles b{display:block;font-family:var(--body);font-variant-numeric:tabular-nums;font-size:26px;font-weight:800;color:var(--ink);line-height:1.05}
.zb-tiles i{font-style:normal;font-size:12.5px;color:var(--muted)}
[data-testid="stImage"] img{border-radius:6px;box-shadow:0 10px 30px -12px rgba(13,38,50,.45);border:1px solid var(--border)}
</style>
"""


# Streamlit Community Cloud draws its own controls over the bottom-right corner
# of the page — "Manage app" for the owner, a badge and avatar for everyone
# else, about 140 × 46px — outside the app, where CSS here cannot reach them.
# The pinned action bar keeps its buttons out of that corner instead.
CLOUD_CSS = """<style>
.st-key-zbfoot{padding-right:184px!important}
@media (max-width: 900px){.st-key-zbfoot{padding-right:16px!important;padding-bottom:58px!important}}
</style>"""


def on_cloud():
    try:
        return ".streamlit.app" in (st.context.url or "")
    except Exception:                                       # noqa: BLE001
        return False


def page_home():
    with st.container(key="zbhome"):
        render_home()


def whats_new_popup():
    whats_new.show(_page, context()["store"])


# Typed tags live on Custom tags and everything else on Shelf tags, so the
# menu lights up the page that is on screen. Arriving on one page in the
# other's mode switches the mode over.
def _fresh_visit():
    """Sale bubbles go back on when Shelf tags or Custom tags is opened from
    another page (the run before this one wasn't a tag page)."""
    ss = st.session_state
    run = ss.get("_zb_run_id", 0)
    if ss.get("zb_tag_run") != run - 1:
        _bubbles_on()
    ss["zb_tag_run"] = run


def page_custom():
    ss = st.session_state
    _fresh_visit()
    if ss.get("zb_src") != "hand":
        ss.setdefault("zb_fmt", "hook")
        ss.update(zb_src="hand", zb_step=2)
    with st.container(key="zbstudio"):
        render_studio()


def page_studio():
    ss = st.session_state
    _fresh_visit()
    if ss.get("zb_src") == "hand":
        ss.update(zb_src=default_source(context()), zb_step=1)
    with st.container(key="zbstudio"):
        render_studio()
