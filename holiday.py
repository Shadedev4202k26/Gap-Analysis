"""The December flight: Ziggy as Rudolph pulls Smilez Santa across the title band.

Shows on its own from December 1 to 31 (Michigan time) and goes away on
January 1. It takes the place of Ziggy's usual run at the wordmark (ziggy.py),
plays when the app opens, and plays again when his bubble is clicked.

To remove it for good: delete this file, tools/holiday_art.py and
static/holiday-*.webp, and the `holiday` lines in app.py and studio.py.

CSS only, drawn over the band: it takes no room and takes no clicks.
- Ziggy and Santa are pictures (tools/holiday_art.py builds them).
- The reindeer, sleigh and sack are drawn here as small SVG pictures.
"""
import base64
import datetime as dt
from urllib.parse import quote
from zoneinfo import ZoneInfo

DELAY = 1.2          # after the page draws, so it is not lost in the load
DURATION = 11.0      # in, a slow glide past the middle, and away
SCENE_W, SCENE_H = 556, 132
PHONE_SCALE = 0.6


def on(today=None):
    today = today or dt.datetime.now(ZoneInfo("America/Detroit")).date()
    return today.month == 12


def _uri(svg):
    return f'url("data:image/svg+xml,{quote(svg)}")'


def _svg(w, h, body):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">{body}</svg>'


INK = "#16102A"      # the dark outline, as around Ziggy


def _reindeer(far=False):
    """One reindeer facing right, legs galloping. `far` is the partner on the
    other side of the harness, drawn darker."""
    coat, coat_d, cream = (("#8A4F26", "#5E3318", "#D9B48A") if not far
                           else ("#5C3319", "#3F210F", "#9C7C5C"))

    def leg(x, y, cls, shade, d):
        return (f'<g class="{cls}" style="transform-origin:{x}px {y}px">'
                f'<path d="{d}" fill="none" stroke="{INK}" stroke-width="9.5" stroke-linecap="round" stroke-linejoin="round"/>'
                f'<path d="{d}" fill="none" stroke="{shade}" stroke-width="5.5" stroke-linecap="round" stroke-linejoin="round"/>'
                f'</g>')

    def hoofed(x, y, cls, shade, back):
        if back:
            d = f"M{x} {y} l-7 12 l3 12"
            hx, hy = x - 4, y + 24
        else:
            d = f"M{x} {y} l5 12 l-1 12"
            hx, hy = x + 4, y + 24
        g = leg(x, y, cls, shade, d)
        hoof = f'<path d="M{hx - 4} {hy + 1} q4 -4 8 0 l1 4 h-10 z" fill="{INK}"/>'
        return g.replace("</g>", hoof + "</g>")

    body = (f'<path d="M20 50 C18 38 32 35 46 38 C54 40 58 38 62 32 L68 22 C70 16 76 13 83 15 '
            f'C90 17 92 22 97 25 C103 28 102 37 94 38 C88 39 82 38 79 36 '
            f'C78 46 76 58 66 62 C54 68 32 67 24 62 C20 59 20 55 20 50 Z"')
    tail = "M22 47 C12 44 9 36 14 33 C18 34 22 40 28 43 Z"
    antler = ("M77 17 C70 10 68 6 70 1 M73 11 C68 11 64 9 63 5 "
              "M83 16 C84 9 87 5 93 4 M85 9 C89 11 93 11 96 9")
    style = ("<style>.a{animation:a .52s ease-in-out infinite alternate}"
             ".b{animation:b .52s ease-in-out infinite alternate}"
             ".c{animation:a .52s ease-in-out -.1s infinite alternate}"
             ".d{animation:b .52s ease-in-out -.1s infinite alternate}"
             "@keyframes a{from{transform:rotate(-32deg)}to{transform:rotate(26deg)}}"
             "@keyframes b{from{transform:rotate(28deg)}to{transform:rotate(-24deg)}}</style>")
    parts = [style,
             '<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">'
             f'<stop offset="0" stop-color="{"#C07A3E" if not far else "#7C4824"}"/>'
             f'<stop offset=".55" stop-color="{coat}"/><stop offset="1" stop-color="{coat_d}"/>'
             '</linearGradient></defs>',
             hoofed(34, 56, "b", coat_d, True), hoofed(60, 57, "d", coat_d, False),
             f'<path d="{antler}" fill="none" stroke="{INK}" stroke-width="6.4" stroke-linecap="round"/>',
             f'<path d="{antler}" fill="none" stroke="{"#E3B77C" if not far else "#A98558"}" stroke-width="3" stroke-linecap="round"/>',
             f'<path d="{tail}" fill="{cream}" stroke="{INK}" stroke-width="2.4" stroke-linejoin="round"/>',
             body + f' fill="url(#g)" stroke="{INK}" stroke-width="2.6" stroke-linejoin="round"/>',
             # belly, chest, a gloss along the back
             f'<path d="M30 61 C42 56 58 55 66 48 C68 58 60 64 48 65 C40 65 34 64 30 61 Z" fill="{cream}" opacity=".85"/>',
             '<path d="M28 43 C36 39 44 40 50 42" fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" opacity=".35"/>',
             # ear
             f'<path d="M71 21 C64 21 59 17 58 12 C65 10 72 13 75 18 Z" fill="{coat}" stroke="{INK}" stroke-width="2.2" stroke-linejoin="round"/>',
             '<path d="M70 19 C66 18 63 16 62 14 C66 13 70 15 72 18 Z" fill="#E79A94"/>',
             # eye, muzzle, nose, smile
             f'<ellipse cx="82" cy="23.5" rx="3" ry="3.8" fill="{INK}"/><circle cx="83" cy="22" r="1.2" fill="#fff"/>',
             f'<path d="M88 28 C94 25 101 27 101 31 C101 36 95 38 89 36 C86 34 86 30 88 28 Z" fill="{cream}"/>',
             f'<ellipse cx="98.5" cy="29" rx="3.6" ry="3" fill="{INK}"/>',
             f'<path d="M89 34 q4 3 8 0" fill="none" stroke="{INK}" stroke-width="1.5" stroke-linecap="round"/>',
             # collar with a little Smilez face
             f'<path d="M63 32 C66 40 72 44 79 41" fill="none" stroke="{INK}" stroke-width="8" stroke-linecap="round"/>',
             '<path d="M63 32 C66 40 72 44 79 41" fill="none" stroke="#E3122B" stroke-width="5" stroke-linecap="round"/>',
             f'<circle cx="72" cy="47" r="6" fill="#FDE904" stroke="{INK}" stroke-width="1.8"/>',
             f'<path d="M68.5 43.6l2.6 2.6m0-2.6l-2.6 2.6M73 43.6l2.6 2.6m0-2.6L73 46.2" stroke="{INK}" stroke-width="1.1" stroke-linecap="round"/>',
             f'<path d="M68.6 48.8 q3.4 3.8 6.8 0 z" fill="#E3122B" stroke="{INK}" stroke-width=".8"/>',
             hoofed(28, 55, "a", coat, True), hoofed(66, 55, "c", coat, False)]
    return _svg(104, 88, "".join(parts))


def _sack():
    """The gifts riding behind Santa."""
    def gift(x, y, s, box, ribbon, turn):
        return (f'<g transform="rotate({turn} {x + s / 2} {y + s / 2})">'
                f'<rect x="{x}" y="{y}" width="{s}" height="{s}" rx="3" fill="{box}" stroke="{INK}" stroke-width="2.2"/>'
                f'<path d="M{x + s / 2} {y}v{s}M{x} {y + s * .42}h{s}" stroke="{ribbon}" stroke-width="4"/>'
                f'<path d="M{x + s / 2} {y} c-9 -9 -13 2 0 0 c13 2 9 -9 0 0" fill="{ribbon}" stroke="{INK}" stroke-width="1.4"/></g>')
    return _svg(90, 80, gift(10, 14, 24, "#9B2BD8", "#FDE904", -14)
                + gift(36, 6, 22, "#2FBF45", "#fff", 10)
                + gift(52, 22, 22, "#12A9F0", "#FF2E93", -6)
                + f'<path d="M12 36 C28 28 62 30 74 40 C88 54 82 76 62 78 L24 78 C2 74 0 50 12 36 Z" fill="#1F8A3B" stroke="{INK}" stroke-width="2.6"/>'
                  '<path d="M14 46 C24 38 40 36 52 39" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round" opacity=".3"/>')


def _sleigh():
    body = ("M20 18 C34 12 44 22 46 34 C50 50 66 56 94 56 C122 56 140 52 150 38 "
            "C156 24 170 18 180 26 C190 36 180 50 170 43 C168 40 170 36 174 37 "
            "C177 60 164 90 132 92 L52 92 C24 90 12 66 14 40 C14 30 14 24 20 18 Z")
    runner = "M16 108 L146 108 C176 108 190 94 184 82 C180 76 171 80 174 86"
    struts = "M52 90 L48 107 M126 90 L132 107"
    return _svg(196, 116,
                '<defs><linearGradient id="r" x1="0" y1="0" x2="0" y2="1">'
                '<stop offset="0" stop-color="#FF4152"/><stop offset=".5" stop-color="#DE0F26"/>'
                '<stop offset="1" stop-color="#8E0016"/></linearGradient>'
                '<linearGradient id="y" x1="0" y1="0" x2="0" y2="1">'
                '<stop offset="0" stop-color="#FFF08A"/><stop offset="1" stop-color="#E69A00"/></linearGradient></defs>'
                f'<path d="{struts}" stroke="{INK}" stroke-width="9" stroke-linecap="round"/>'
                f'<path d="{struts}" stroke="url(#y)" stroke-width="4.5" stroke-linecap="round"/>'
                f'<path d="{runner}" fill="none" stroke="{INK}" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>'
                f'<path d="{runner}" fill="none" stroke="#F4B400" stroke-width="5.5" stroke-linecap="round" stroke-linejoin="round"/>'
                f'<path d="{body}" fill="url(#r)" stroke="{INK}" stroke-width="3" stroke-linejoin="round"/>'
                # gold trim under the rim, and a shine
                '<path d="M20 24 C33 20 39 28 41 38 C46 56 66 62 94 62 C124 62 144 56 154 41 C160 30 170 26 176 31" '
                'fill="none" stroke="#FFD21F" stroke-width="5" stroke-linecap="round"/>'
                '<path d="M24 52 C28 70 38 80 56 84" fill="none" stroke="#fff" stroke-width="4" stroke-linecap="round" opacity=".4"/>')


def _wordmark():
    try:
        with open("smilez-wordmark-white.png", "rb") as fh:
            return f'url(data:image/png;base64,{base64.b64encode(fh.read()).decode()})'
    except OSError:
        return "none"


# ── the scene, left to right: sleigh, two pairs of reindeer, Rudolph ─────────
# (class, left, top, width, height), in scene px
_PAIRS = [(188, 34), (292, 30)]
_BULBS = ["#FF3B3B", "#FDE904", "#38E05A", "#2EC7FF", "#FF4FB4"]
# the strand of lights that is the reins: Santa's glove to Ziggy's collar
_REINS = [(151, 45), (205, 80), (262, 66), (310, 76), (366, 62), (420, 80), (468, 74), (516, 84)]
_SPARKS = [(-8, 74, 7), (-30, 90, 5), (-52, 68, 6), (-76, 86, 4), (-100, 76, 5), (-126, 92, 3)]

# Ziggy's frame in holiday-ziggy.webp is 112 x 134 (tools/holiday_art.py), shown at 0.96:
# he leads, so he is drawn a little bigger than the reindeer behind him
_Z = 0.96
_ZW, _ZH = 112 * _Z, 134 * _Z
# where the middle of his red nose is in each frame, in shown px, for the glow
_NOSE = [(93.6, 28.4), (94.0, 28.8), (94.2, 31.8), (93.6, 35.4),
         (93.2, 38.0), (93.6, 37.4), (93.8, 33.8), (92.4, 31.8)]


def _reins_svg():
    pts = _REINS
    d = f"M{pts[0][0]} {pts[0][1]}"
    bulbs = []
    for i in range(len(pts) - 1):
        (x0, y0), (x1, y1) = pts[i], pts[i + 1]
        mx, my = (x0 + x1) / 2, max(y0, y1) + 9          # each span sags a little
        d += f" Q{mx} {my} {x1} {y1}"
        for k, t in enumerate((0.3, 0.7)):
            x = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * mx + t * t * x1
            y = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * my + t * t * y1
            n = i * 2 + k
            bulbs.append(f'<circle class="k{n % 2}" cx="{x:.1f}" cy="{y + 3:.1f}" r="3.4" '
                         f'fill="{_BULBS[n % len(_BULBS)]}" stroke="{INK}" stroke-width="1.2"/>')
    style = ("<style>.k0{animation:t .8s steps(1) infinite}.k1{animation:t .8s steps(1) -.4s infinite}"
             "@keyframes t{50%{opacity:.45}}</style>")
    return _svg(SCENE_W, SCENE_H,
                style + f'<path d="{d}" fill="none" stroke="{INK}" stroke-width="3.6"/>'
                        f'<path d="{d}" fill="none" stroke="#FFD97A" stroke-width="1.6"/>' + "".join(bulbs))


def _flight(name):
    """Where the team is: in from the left, a glide past the middle, away."""
    at = "calc(50% - var(--hz-s) * {}px)"
    return (f"@keyframes {name}{{"
            f"0%{{left:calc(0% - var(--hz-s) * {SCENE_W + 150}px);transform:translateY(10px) rotate(-1deg);"
            "animation-timing-function:cubic-bezier(.2,.7,.4,1)}"
            f"30%{{left:{at.format(SCENE_W * 0.58)};transform:translateY(0) rotate(0deg);animation-timing-function:linear}}"
            f"68%{{left:{at.format(SCENE_W * 0.40)};transform:translateY(-2px) rotate(0deg);"
            "animation-timing-function:cubic-bezier(.55,0,.9,.5)}"
            "100%{left:calc(100% + 150px);transform:translateY(-22px) rotate(-3deg)}}")


def _css():
    box = "position:absolute;background-repeat:no-repeat;background-size:100% 100%"
    on_ = ".st-key-zbctx:has(#zb-replay:checked)"
    anim = f"{DURATION}s {DELAY}s 1 both"
    again = f"{DURATION}s .1s 1 both"
    far, near = _uri(_reindeer(far=True)), _uri(_reindeer())
    rules = [
        # in December the sleigh replaces Ziggy's run, and the wordmark stays whole
        ".st-key-zbctx .zb-ziggy{display:none!important}",
        ".st-key-zbctx .zb-ctxmark img.zb-mark{animation:none!important}",
        _flight("hzFly"), _flight("hzFly2"),
        "@keyframes hzBob{0%,100%{translate:0 0}50%{translate:0 -5px}}",
        f"@keyframes hzRun{{from{{background-position-x:0}}to{{background-position-x:-{_ZW * 8:.1f}px}}}}",
        "@keyframes hzGlow{0%,100%{opacity:.7;scale:.85}50%{opacity:1;scale:1.2}}",
        "@keyframes hzNose{" + "".join(
            f"{i * 12.5}%{{transform:translate({x * _Z:.1f}px,{(y + 34) * _Z:.1f}px)}}"
            for i, (x, y) in enumerate(_NOSE)) + "}",
        "@keyframes hzSpark{0%,100%{opacity:0;scale:.4}50%{opacity:1;scale:1}}",
        "@keyframes hzSnow{from{background-position:0 0,0 0}to{background-position:40px 144px,-30px 288px}}",
        f"@keyframes hzSnowOn{{0%,100%{{opacity:0}}12%,80%{{opacity:.8}}}}",
        f"@keyframes hzSnowOn2{{0%,100%{{opacity:0}}12%,80%{{opacity:.8}}}}",
        f".hz{{--hz-s:1;position:absolute;left:0;top:0;width:100%;height:138px;pointer-events:none;overflow:hidden}}",
        f".hz i{{display:block;font-style:normal}}",
        # the sky darkens behind them, so they stand out from the cloud artwork;
        # z-index -1 keeps it under the page title, the week button and the logos
        '.st-key-zbctx::before{content:"";position:absolute;inset:0 0 6px 0;z-index:-1;opacity:0;'
        "pointer-events:none;background:linear-gradient(180deg,rgba(9,6,38,.92),rgba(22,14,64,.7))}",
        "@keyframes hzNight{0%,100%{opacity:0}14%,76%{opacity:1}}",
        "@keyframes hzNight2{0%,100%{opacity:0}14%,76%{opacity:1}}",
        f".st-key-zbctx::before{{animation:hzNight {anim}}}",
        f"{on_}::before{{animation:hzNight2 {again}}}",
        f".hz-fly{{position:absolute;bottom:4px;width:{SCENE_W}px;height:{SCENE_H}px;"
        f"left:-{SCENE_W + 150}px;animation:hzFly {anim}}}",
        f".hz-scale{{position:absolute;inset:0;transform:scale(var(--hz-s));transform-origin:0 100%}}",
        ".hz-bob{position:absolute;inset:0;animation:hzBob 1.7s ease-in-out infinite}",
        # sleigh, Santa and his load
        f".hz-sack{{{box};left:6px;top:30px;width:76px;height:68px;background-image:{_uri(_sack())}}}",
        # mirrored so his open hand points the way they are flying
        f".hz-santa{{{box};left:46px;top:6px;width:114px;height:81px;transform:scaleX(-1);"
        "background-image:url(app/static/holiday-santa.webp)}",
        f".hz-sleigh{{{box};left:2px;top:42px;width:150px;height:89px;background-image:{_uri(_sleigh())}}}",
        f".hz-badge{{{box};left:30px;top:91px;width:21px;height:21px;"
        "background-image:url(app/static/smilez-badge.webp)}",
        f".hz-word{{{box};left:55px;top:96px;width:60px;height:11px;background-image:{_wordmark()}}}",
        f".hz-reins{{{box};left:0;top:0;width:{SCENE_W}px;height:{SCENE_H}px;"
        f"background-image:{_uri(_reins_svg())}}}",
        f".hz-deer{{{box};width:104px;height:88px;background-image:{near}}}",
        f".hz-deer.far{{background-image:{far};scale:.93}}",
        # Rudolph
        f".hz-rudolph{{position:absolute;left:446px;top:3px;width:{_ZW:.1f}px;height:{_ZH:.1f}px;"
        "animation:hzBob 1.7s ease-in-out -.5s infinite}",
        f".hz-dog{{position:absolute;inset:0;background:url(app/static/holiday-ziggy.webp) 0 0/{_ZW * 8:.1f}px {_ZH:.1f}px;"
        "animation:hzRun .42s steps(8) infinite;filter:drop-shadow(0 2px 3px rgba(0,0,0,.45))}",
        ".hz-at{position:absolute;left:0;top:0;width:0;height:0;animation:hzNose .42s step-end infinite}",
        ".hz-glow{position:absolute;left:-31px;top:-31px;width:62px;height:62px;border-radius:50%;"
        "mix-blend-mode:screen;animation:hzGlow 1.1s ease-in-out infinite;"
        "background:radial-gradient(circle,rgba(255,60,40,0) 0 8%,rgba(255,40,30,.75) 18%,"
        "rgba(255,20,20,.34) 40%,rgba(255,0,0,0) 70%)}",
        ".hz-spark{position:absolute;background:#FFF3A6;animation:hzSpark .9s ease-in-out infinite;"
        "clip-path:polygon(50% 0,62% 38%,100% 50%,62% 62%,50% 100%,38% 62%,0 50%,38% 38%)}",
        f".hz-snow{{position:absolute;inset:0;opacity:0;"
        "background-image:radial-gradient(1.8px 1.8px at 20px 30px,#fff 98%,transparent),"
        "radial-gradient(1.4px 1.4px at 90px 80px,#fff 98%,transparent);"
        "background-size:130px 144px,170px 144px}",
        f".hz-snow{{animation:hzSnow 5s linear infinite,hzSnowOn {anim}}}",
        # his bubble plays it again: a different animation name starts it over
        f"{on_} .hz-fly{{animation:hzFly2 {again}}}",
        f"{on_} .hz-snow{{animation:hzSnow 5s linear infinite,hzSnowOn2 {again}}}",
        # while they pass, the page title steps back (and the logos on a narrower
        # window), so nothing is drawn on top of anything else
        "@keyframes hzAside{0%,100%{opacity:1}14%,76%{opacity:.12}}",
        "@keyframes hzAside2{0%,100%{opacity:1}14%,76%{opacity:.12}}",
        f"@media (prefers-reduced-motion: no-preference){{.zb-bandtitle{{animation:hzAside {anim}}}"
        f"{on_} .zb-bandtitle{{animation:hzAside2 {again}}}}}",
        f"@media (max-width: 1250px) and (prefers-reduced-motion: no-preference)"
        f"{{.zb-ctxmark{{animation:hzAside {anim}}}{on_} .zb-ctxmark{{animation:hzAside2 {again}}}}}",
        "@media (min-width: 769px) and (max-width: 1150px){.hz{--hz-s:.8}}",
        f"@media (max-width: 768px){{.hz{{--hz-s:{PHONE_SCALE};height:114px}}}}",
        "@media (prefers-reduced-motion: reduce){.hz{display:none}.st-key-zbctx::before{display:none}}",
    ]
    return "<style>\n" + "\n".join(rules) + "\n</style>"


def _html():
    deer = "".join(
        f'<i class="hz-bob" style="animation-delay:-{n * .35 + .2:.2f}s">'
        f'<i class="hz-deer far" style="left:{x + 18}px;top:{y - 13}px"></i></i>'
        for n, (x, y) in enumerate(_PAIRS))
    near = "".join(
        f'<i class="hz-bob" style="animation-delay:-{n * .35 + .75:.2f}s">'
        f'<i class="hz-deer" style="left:{x}px;top:{y}px"></i></i>'
        for n, (x, y) in enumerate(_PAIRS))
    sparks = "".join(
        f'<i class="hz-spark" style="left:{x}px;top:{y}px;width:{s * 2}px;height:{s * 2}px;'
        f'animation-delay:-{i * .17:.2f}s"></i>' for i, (x, y, s) in enumerate(_SPARKS))
    return ('<div class="hz" aria-hidden="true"><i class="hz-snow"></i>'
            '<div class="hz-fly"><div class="hz-scale">'
            + deer
            + '<i class="hz-bob">' + sparks
            + '<i class="hz-sack"></i><i class="hz-santa"></i><i class="hz-sleigh"></i>'
              '<i class="hz-badge"></i><i class="hz-word"></i></i>'
            + near
            + '<i class="hz-reins"></i>'
              '<i class="hz-rudolph"><i class="hz-dog"></i><i class="hz-at"><i class="hz-glow"></i></i></i>'
              '</div></div></div>')


def css():
    return _css() if on() else ""


def html():
    return _html() if on() else ""
