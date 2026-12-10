"""Build the two pictures the holiday sleigh flight uses (holiday.py):

    static/holiday-santa.webp   Smilez Santa cut out of the 2026 holiday flyer art
    static/holiday-ziggy.webp   Ziggy's running strip with antlers and a red nose

    python tools/holiday_art.py path/to/smilez-christmas-santa-spherical.png

Only for building those files, not for running the app. Delete it with
holiday.py after the holidays.
"""
import os
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")

# Santa's outline, traced on a 2x crop of the flyer that starts at x=420.
SANTA = [
    (825, 92), (870, 60), (920, 32), (975, 14), (1040, 9), (1100, 20), (1150, 40), (1186, 62),
    (1222, 105), (1258, 162), (1292, 216), (1320, 262), (1326, 300), (1316, 345), (1300, 385),
    (1294, 404), (1316, 424), (1333, 456), (1336, 495), (1322, 534), (1290, 564), (1246, 574),
    (1200, 562), (1172, 532), (1160, 494), (1150, 505), (1128, 506), (1112, 530), (1086, 575),
    (1062, 606), (1102, 620), (1141, 648), (1140, 678), (1124, 690), (1180, 702), (1232, 738),
    (1264, 772), (1279, 802), (1275, 848), (1258, 884), (1222, 900), (1196, 915), (1150, 940),
    (1060, 940), (960, 938), (820, 940), (700, 932), (600, 920), (492, 902), (484, 880),
    (494, 840), (508, 826), (498, 780), (430, 768), (372, 756), (330, 744), (298, 754),
    (250, 736), (221, 702), (211, 668), (216, 642), (246, 640), (200, 624), (140, 602),
    (88, 580), (58, 556), (28, 540), (25, 516), (40, 492), (70, 473), (118, 469), (172, 481),
    (216, 487), (228, 480), (208, 450), (205, 426), (225, 408), (254, 407), (284, 438),
    (318, 468), (342, 498), (368, 494), (402, 502), (440, 532), (449, 568), (474, 574),
    (502, 594), (532, 601), (542, 590), (534, 566), (558, 542), (590, 534), (618, 544),
    (600, 515), (588, 468), (584, 420), (590, 376), (608, 330), (628, 306), (616, 272),
    (611, 240), (624, 200), (658, 164), (700, 134), (750, 109), (800, 95),
]


def santa(art):
    src = Image.open(art).convert("RGB")
    crop = src.crop((420, 0, 1102, 480)).resize((2728, 1920), Image.LANCZOS)   # 4x
    mask = Image.new("L", crop.size, 0)
    ImageDraw.Draw(mask).polygon([(x * 2, y * 2) for x, y in SANTA], fill=255)
    mask = mask.filter(ImageFilter.MinFilter(5))            # trim the background fringe
    crop.putalpha(mask)
    out = crop.crop(crop.getbbox())
    out = out.resize((420, round(420 * out.height / out.width)), Image.LANCZOS)
    out.save(os.path.join(STATIC, "holiday-santa.webp"), quality=90, method=6)
    print("santa", out.size)


# ── Ziggy as Rudolph ────────────────────────────────────────────────────────
W, H, N = 107, 100, 8      # one frame of ziggy-run.webp
PAD_TOP, PAD_R = 34, 5     # room for antlers above and the nose in front
K = 8                      # drawn this much larger, then shrunk, for smooth edges
# Measured per frame: the tip of the nose, and the top of the head between the ears.
NOSE = [(93.6, 28.4), (94.0, 28.8), (94.2, 31.8), (93.6, 35.4),
        (93.2, 38.0), (93.6, 37.4), (93.8, 33.8), (92.4, 31.8)]
HEAD = [(79, 17), (80, 17), (80, 21), (80, 25), (79, 29), (80, 28), (79, 25), (78, 21)]

EDGE, ANTLER, SHINE = (22, 18, 38, 255), (160, 98, 48, 255), (222, 166, 100, 255)


def _curve(p0, p1, p2, steps=40):
    """Points along a gentle bend from p0 to p2, pulled toward p1."""
    out = []
    for i in range(steps + 1):
        t = i / steps
        out.append(tuple((1 - t) ** 2 * p0[j] + 2 * (1 - t) * t * p1[j] + t * t * p2[j]
                         for j in range(2)))
    return out


def _limb(d, pts, w0, w1, fill, grow=0.0, shift=(0.0, 0.0)):
    """A rounded antler branch that thins from w0 to w1."""
    for i, (x, y) in enumerate(pts):
        r = (w0 + (w1 - w0) * i / (len(pts) - 1) + grow) * K / 2
        x, y = (x + shift[0]) * K, (y + shift[1]) * K
        d.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def antlers(head):
    """The two antlers, drawn to sit behind his ears."""
    hx, hy = head[0], head[1] + PAD_TOP
    limbs = []                                   # (points, width at base, at tip)
    for side, base in ((-1, hx - 5), (1, hx + 5)):
        def at(dx, dy, base=base, side=side):
            return (base + side * dx, hy + dy)
        limbs += [(_curve(at(0, 3), at(14, -14), at(9, -36)), 7.2, 3.4),
                  (_curve(at(7, -11), at(17, -12), at(20, -23)), 4.8, 2.8),
                  (_curve(at(10, -22), at(3, -24), at(1, -33)), 4.2, 2.6)]
    im = Image.new("RGBA", ((W + PAD_R) * K, (H + PAD_TOP) * K), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for pts, a, b in limbs:
        _limb(d, pts, a, b, EDGE, grow=2.6)
    for pts, a, b in limbs:
        _limb(d, pts, a, b, ANTLER)
    for pts, a, b in limbs:
        _limb(d, pts, a * 0.3, b * 0.3, SHINE, shift=(-0.9, -0.7))
    return im


def nose(at):
    """A shiny red ball over the end of his muzzle."""
    cx, cy = at[0] * K, (at[1] + PAD_TOP) * K
    r = 5.8 * K
    im = Image.new("RGBA", ((W + PAD_R) * K, (H + PAD_TOP) * K), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(110, 0, 12, 255))
    for i in range(24):                      # light from the upper left
        t = i / 23.0
        rr = r * (0.86 - 0.66 * t)
        ox, oy = cx - r * 0.24 * t, cy - r * 0.26 * t
        d.ellipse([ox - rr, oy - rr, ox + rr, oy + rr],
                  fill=(int(214 + 41 * t), int(12 + 90 * t ** 2), int(24 + 70 * t ** 2), 255))
    s = r * 0.2
    d.ellipse([cx - r * 0.42 - s, cy - r * 0.45 - s, cx - r * 0.42 + s, cy - r * 0.45 + s],
              fill=(255, 255, 255, 235))
    return im


def ziggy():
    strip = Image.open(os.path.join(STATIC, "ziggy-run.webp")).convert("RGBA")
    fw, fh = W + PAD_R, H + PAD_TOP
    out = Image.new("RGBA", (fw * 2 * N, fh * 2), (0, 0, 0, 0))     # 2x for sharp screens
    for i in range(N):
        dog = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
        dog.paste(strip.crop((i * W, 0, (i + 1) * W, H)), (0, PAD_TOP))
        dog = dog.resize((fw * K, fh * K), Image.BICUBIC)
        frame = antlers(HEAD[i])
        frame.alpha_composite(dog)
        frame.alpha_composite(nose(NOSE[i]))
        out.paste(frame.resize((fw * 2, fh * 2), Image.LANCZOS), (i * fw * 2, 0))
    out.save(os.path.join(STATIC, "holiday-ziggy.webp"), quality=92, method=6)
    print("ziggy", out.size)


if __name__ == "__main__":
    santa(sys.argv[1])
    ziggy()
