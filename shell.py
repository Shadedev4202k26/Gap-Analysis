"""The app shell: sidebar navigation and store picker, the week bar, styling.

Why the navigation is hand-built rather than st.navigation's own menu:
that menu renders each section as a COLLAPSIBLE group, it removes the links
from the DOM when collapsed, and the collapsed state survives a page reload.
A user who collapses a group cannot get those pages back, and hiding the
control to prevent it only makes the trap permanent. So the routing is
Streamlit's (`position="hidden"`) and the menu is ours, built from st.page_link.

The sidebar cannot be dismissed either — it is the only navigation. The expand
button stays styled and live all the same: Streamlit auto-collapses the sidebar
on a narrow screen, and without it a tablet would have no way back.

Every selector below is a `data-testid`, checked against Streamlit 1.63. The
`st-emotion-cache-*` classes are build hashes and must never be relied on.
"""
import streamlit as st

SIDEBAR_W = 268   # 248 clipped "Inventory balance" in the old font

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Poppins:wght@600;700;800&display=swap');

/* ── app chrome ─────────────────────────────────────────────────────────── */
/* Never display:none the header — it carries the button that reopens a
   collapsed sidebar. Zero it and hide only the Deploy menu inside it. */
header[data-testid="stHeader"]{{background:transparent!important;height:0!important;min-height:0!important}}
[data-testid="stDecoration"]{{display:none!important}}
[data-testid="stAppDeployButton"]{{display:none!important}}
[data-testid="stMainMenu"]{{display:none!important}}
/* Streamlit Cloud's Share / star / edit icons sit in the zero-height header, so they were
   drawn half off the top of the page. Staff don't use them. */
[data-testid="stToolbarActions"]{{display:none!important}}
/* the button that reopens the menu: a yellow sticker, like the main buttons */
[data-testid="stExpandSidebarButton"]{{position:fixed!important;top:12px!important;left:12px!important;
    z-index:200!important;background:var(--yellow)!important;border:2px solid #111!important;
    box-shadow:var(--sticker)!important;border-radius:10px!important;width:40px!important;height:40px!important;
    display:flex!important;align-items:center!important;justify-content:center!important}}
[data-testid="stExpandSidebarButton"] span{{color:#111!important}}
.block-container{{padding:0 40px 108px!important;max-width:none!important}}
/* Style-only blocks (CSS injections) draw nothing but each still adds a 1rem gap, which
   pushed the title band down by 5 gaps. Drop them from the layout; their rules still apply. */
[data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] [data-testid="stMarkdownContainer"] > style:only-child){{display:none!important}}

/* ── the menu: black, a five-colour stripe along the top ─────────────────── */
section[data-testid="stSidebar"]{{background:linear-gradient(180deg,#111111 0%,#1A0B26 100%)!important;
    border-right:none!important;box-shadow:2px 0 18px rgba(17,6,26,.35);width:{SIDEBAR_W}px!important}}
section[data-testid="stSidebar"]::before{{content:"";position:absolute;inset:0 0 auto 0;height:5px;
    background:var(--stripe);z-index:3}}
[data-testid="stSidebarContent"]{{display:flex;flex-direction:column;height:100%}}
[data-testid="stSidebarHeader"]{{height:0!important;min-height:0!important;padding:0!important}}
[data-testid="stSidebarUserContent"]{{padding:14px 12px 12px!important;height:100%}}
/* the whole menu has to fit a laptop screen without scrolling */
section[data-testid="stSidebar"] [data-testid="stVerticalBlock"]{{gap:.2rem!important}}
[data-testid="stSidebarCollapseButton"]{{display:none!important}}

[data-testid="stPageLink"] a{{border-radius:8px!important;min-height:38px!important;
    padding:8px 10px!important;display:flex!important;align-items:center!important;gap:11px!important;
    background:transparent!important;text-decoration:none!important;transition:background .12s}}
[data-testid="stPageLink"] a:hover{{background:rgba(255,255,255,.10)!important}}
[data-testid="stPageLink"] p{{font-family:var(--body)!important;font-size:14px!important;
    font-weight:500!important;letter-spacing:0!important;text-transform:none!important;
    color:#F1EAF7!important;margin:0!important;white-space:nowrap}}
[data-testid="stPageLink"] [data-testid="stIconMaterial"]{{font-size:19px!important;color:#B7A8C6!important}}
/* Containers are keyed navactive_<path>, so match the class by prefix. The page
   you are on is a yellow item with black bold text. */
[class*="st-key-navactive"] [data-testid="stPageLink"] a{{background:var(--yellow)!important;
    box-shadow:0 2px 12px rgba(253,233,4,.30)!important}}
[class*="st-key-navactive"] [data-testid="stPageLink"] p{{color:#111!important;font-weight:700!important}}
[class*="st-key-navactive"] [data-testid="stPageLink"] [data-testid="stIconMaterial"]{{color:#111!important}}

/* the badge, then the name with "Bot" in yellow */
.zb-brand{{display:flex;flex-direction:column;align-items:center;gap:3px;padding:6px 6px 4px}}
.zb-brand img{{width:84px;max-width:100%;height:auto;display:block;filter:drop-shadow(0 4px 10px rgba(0,0,0,.5))}}
.zb-brand-name{{font-family:var(--display);font-weight:800;font-size:19px;letter-spacing:.02em;
    color:#fff;margin-top:4px;line-height:1;white-space:nowrap}}
.zb-brand-name em{{font-style:normal;color:var(--yellow)}}
.zb-brand-sub{{font-family:var(--body);font-size:11px;letter-spacing:.08em;
    color:#B7A8C6;margin-top:2px;white-space:nowrap}}
/* Request support: a button dressed as a nav link, so it sits in the list */
.st-key-zbsupport button{{background:transparent!important;border:none!important;
    box-shadow:none!important;justify-content:flex-start!important;min-height:44px!important;
    padding:8px 10px!important;border-radius:8px!important;gap:11px!important}}
.st-key-zbsupport button > div{{justify-content:flex-start!important;gap:11px!important}}
.st-key-zbsupport button:hover{{background:rgba(255,255,255,.10)!important}}
.st-key-zbsupport button p{{font-family:var(--body)!important;font-size:14px!important;
    font-weight:500!important;letter-spacing:0!important;text-transform:none!important;
    color:#F1EAF7!important;margin:0 0 0 3px!important}}
.st-key-zbsupport button [data-testid="stIconMaterial"]{{font-size:19px!important;
    color:#B7A8C6!important}}
/* the store picker: dark fill, light text */
.st-key-zbside_top{{margin:8px 0 2px;padding:0 4px}}
.st-key-zbside_top label p{{font-family:var(--body)!important;font-size:11px!important;font-weight:600!important;
    letter-spacing:.08em!important;color:#B99AD6!important;text-transform:uppercase!important}}
section[data-testid="stSidebar"] .stSelectbox>div>div{{background:#1F1230!important;border:1px solid #4A3660!important;
    color:#F1EAF7!important}}
section[data-testid="stSidebar"] .stSelectbox [data-baseweb="select"] *{{color:#F1EAF7!important}}
section[data-testid="stSidebar"] .stSelectbox svg{{fill:#B7A8C6!important}}
.zb-navsec{{font-family:var(--body);font-size:11px;font-weight:600;letter-spacing:.08em;
    color:#B99AD6;text-transform:uppercase;margin:8px 0 2px;padding:10px 10px 0;border-top:1px solid #332542}}

/* ── popovers ──────────────────────────────────────────────────────────── */
div[data-testid="stPopover"] button{{background:#fff!important;border:1.5px solid var(--b-purple)!important;
    border-radius:var(--rs)!important;color:var(--ink)!important;font-family:var(--display)!important;
    font-weight:600!important;font-size:14px!important;text-transform:none!important;
    letter-spacing:0!important;padding:9px 13px!important;min-height:40px!important;
    box-shadow:none!important;width:auto!important}}
div[data-testid="stPopover"] button:hover{{border-color:#111!important}}

.zb-page{{padding:26px 40px 0}}

</style>
"""


def brand():
    # Relative, not "/app/static": see ziggy.py (Streamlit Cloud serves the app in a frame).
    st.markdown('<div class="zb-brand"><img src="app/static/smilez-badge.webp" alt="Smilez">'
                '<div class="zb-brand-name">Ziggy<em>Bot</em></div>'
                '<div class="zb-brand-sub">Smilez · v3</div></div>', unsafe_allow_html=True)


def nav_link(page, current, badge=None):
    """One sidebar link. The container's key carries the active state to CSS.
    `badge` is a short count or word shown after the title."""
    state = "navactive" if page.url_path == current else "navidle"
    label = f"{page.title}  ·  {badge}" if badge else page.title
    with st.container(key=f"{state}_{page.url_path or 'home'}"):
        st.page_link(page, label=label, icon=page.icon, use_container_width=True)


def sidebar(sections, trailing, current, top=None, bottom=None, badges=None):
    """sections: {label: [Page]}. trailing: [Page] pinned at the bottom.
    top: drawn under the brand, above the links (the store picker).
    bottom: drawn under the trailing links (Request support).
    badges: {url_path: text} shown after a link's title (open feedback on Settings)."""
    badges = badges or {}
    with st.sidebar:
        brand()
        if top:
            with st.container(key="zbside_top"):
                top()
        for label, pages in sections.items():
            if label:
                st.markdown(f'<div class="zb-navsec">{label}</div>', unsafe_allow_html=True)
            for page in pages:
                nav_link(page, current, badges.get(page.url_path))
        st.markdown('<div style="flex-grow:1;min-height:20px"></div>', unsafe_allow_html=True)
        for page in trailing:
            nav_link(page, current, badges.get(page.url_path))
        if bottom:
            bottom()


def page_header(title):
    st.markdown(f'<div class="zb-page"><h2 style="margin:0 0 14px">{title}</h2></div>',
                unsafe_allow_html=True)
