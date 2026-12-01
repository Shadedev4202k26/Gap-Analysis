#!/usr/bin/env python3
"""Did my change alter a kind of tag it wasn't meant to? Build every kind with
an OLD and a NEW copy of the code and compare the pictures.

    python tools/compare_tags.py <old checkout> <new checkout> [--dpi 100] [--out DIR]

Make the old copy with:  git worktree add --detach ../old origin/main

Every kind of sheet is built from the same made-up tags (all three strain
colours, each kind of deal, long names, a sale price, and both a hybrid-first
and an indica-first mixed sheet), so it needs no data files. It prints one line
per kind: "same", or how many pixels differ, and saves a picture (old, new,
changed spots in red) for each kind that differs. Anything that differs and
wasn't meant to is a bug in the change, not in this tool.

Needs pdftk and poppler on PATH, like the app (README → Running it locally).
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

# ── the sample tags ─────────────────────────────────────────────────────────
def _row(brand, strain, thc, price, typ, deal=None):
    r = {"brand": brand, "strain": strain, "thc": thc, "price": price, "type": typ}
    if deal:
        r["deal"] = deal
    return r


BULK = {"bulk": True, "tiers": ["BUY 5", "15% OFF"]}
SAMPLE = [
    _row("TOP SMOKE | 1G", "MENDO BREATH", "25 %", "$2", "indica", BULK),
    _row("DRAGONFLY | 1G", "JEALOUSY", "26 %", "$1", "indica", {"tiers": ["5/$4", "70/$49"]}),
    _row("PRESSURE PACK | 1G", "LEMON CHERRY GELATO", "28 %", "$10", "hybrid",
         {"badge": "30% OFF", "was": "$10", "now": "$7"}),
    _row("DOGHOUSE | 1G", "GRATIOT GOLD", "28 %", "$5.75", "sativa", {"badge": "3/$15"}),
    _row("FAT J | 1.5G", "DEEP FRIED ICE CREAM", "26 %", "$3.25", "hybrid", {"badge": "3/$7.50"}),
    _row("GOLDKINE | 1G", "GLITTER BOMB", "27 %", "$5.50", "hybrid",
         {"badge": "40% OFF", "was": "$5.50", "now": "$3.30"}),
    _row("JUNGLE JUICE | .5G | 5PK", "PERMANENT MARKER", "37 %", "$17.50", "indica", BULK),
    _row("ZOOTED | 1G", "GRAND DADDY PURPLE", "23 %", "$2.50", "indica", BULK),
    _row("GOLD CROWN | ROYAL JUNIORS | TARANTULA | .7G | 5PK", "VERY BERRY", "50 %", "$28", "sativa"),
    _row("SEED JUNKY | 1G", "PINEAPPLE FRUZ", "26 %", "$9.50", "sativa", BULK),
    _row("GIVING TREE | 1G", "CAPTAIN KRUNCH", "28 %", "$6.50", "hybrid", BULK),
    _row("OFF | 1G", "HAWAIIAN RUNTZ", "28 %", "$11", "hybrid", BULK),
    _row("WOJO | 1G", "ORANGE CAKE", "23 %", "$9", "hybrid"),
    _row("DOPE DEPT | 1.5G", "FUN DIP", "26 %", "$18", "sativa", BULK),
]
HYBRID_FIRST = sorted(SAMPLE, key=lambda r: r["type"] != "hybrid")      # stable
INDICA_FIRST = sorted(SAMPLE, key=lambda r: r["type"] != "indica")

TEMPLATES = {
    "hook": {"sativa": "Sativa_Hook.pdf", "hybrid": "Hybrid_Hook.pdf", "indica": "Indica_Hook.pdf"},
    "pr35": {"sativa": "Sativa_Prerolls.pdf", "hybrid": "Hybrid_Prerolls.pdf", "indica": "Indica_Prerolls.pdf"},
    "pr4": {"sativa": "Sativa_Prerolls_4in.pdf", "hybrid": "Hybrid_Prerolls_4in.pdf",
            "indica": "Indica_Prerolls_4in.pdf"},
}


def build_all(repo, out):
    """Child process: build every kind of sheet with the code in `repo`."""
    sys.path.insert(0, repo)
    os.chdir(repo)
    import build_dual
    import combine_tags
    import preroll_tags

    def sep(tpl, rows):
        g = {}
        for r in rows:
            g.setdefault(r["type"], []).append(r)
        with tempfile.TemporaryDirectory() as td:
            return preroll_tags.build_separate(tpl, g, td)

    def mix(tpl, rows):
        with tempfile.TemporaryDirectory() as td:
            return combine_tags.build_combined(tpl, rows, td)

    def dual(size, rows):
        with tempfile.TemporaryDirectory() as td:
            return build_dual.build_sheet(rows, td, size=size)

    jobs = {}
    for k, tpl in TEMPLATES.items():
        jobs[f"{k}_separate_pages"] = lambda t=tpl: sep(t, SAMPLE)
        jobs[f"{k}_mixed_hybrid_first"] = lambda t=tpl: mix(t, HYBRID_FIRST)
        jobs[f"{k}_mixed_indica_first"] = lambda t=tpl: mix(t, INDICA_FIRST)
    jobs["split_3.5"] = lambda: dual("3.5", SAMPLE)
    jobs["split_4"] = lambda: dual("4", SAMPLE)
    status = {}
    for name, job in jobs.items():
        try:
            with open(os.path.join(out, name + ".pdf"), "wb") as f:
                f.write(job())
            status[name] = "ok"
        except Exception as e:                                   # noqa: BLE001
            status[name] = f"{type(e).__name__}: {e}"
    json.dump(status, open(os.path.join(out, "_status.json"), "w"))


def pages(pdf, dpi, work):
    import glob
    for f in glob.glob(os.path.join(work, "pg-*.png")):
        os.remove(f)
    subprocess.run(["pdftoppm", "-png", "-r", str(dpi), pdf, os.path.join(work, "pg")],
                   check=True, capture_output=True)
    from PIL import Image
    return [Image.open(f).convert("RGB") for f in sorted(glob.glob(os.path.join(work, "pg-*.png")))]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--dpi", type=int, default=100)
    ap.add_argument("--out", default=None, help="where to keep the PDFs and pictures")
    a = ap.parse_args()
    out = os.path.abspath(a.out or tempfile.mkdtemp(prefix="compare_tags_"))
    me = os.path.abspath(__file__)
    dirs = {}
    for label, repo in (("old", a.old), ("new", a.new)):
        dirs[label] = os.path.join(out, label)
        os.makedirs(dirs[label], exist_ok=True)
        r = subprocess.run([sys.executable, me, "--build", os.path.abspath(repo), dirs[label]],
                           capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"building with the {label} copy failed:\n{r.stderr[-1500:]}")
    import numpy as np
    from PIL import Image
    st = {k: json.load(open(os.path.join(dirs[k], "_status.json"))) for k in dirs}
    work = tempfile.mkdtemp(prefix="cmp_png_")
    differ = 0
    print(f"{'kind of sheet':32s} result")
    for name in sorted(st["new"]):
        o, n = st["old"].get(name, "missing"), st["new"][name]
        if o != "ok" or n != "ok":
            differ += 1
            print(f"{name:32s} COULD NOT BUILD  old: {o}  new: {n}")
            continue
        po = pages(os.path.join(dirs["old"], name + ".pdf"), a.dpi, work)
        pn = pages(os.path.join(dirs["new"], name + ".pdf"), a.dpi, work)
        if len(po) != len(pn):
            differ += 1
            print(f"{name:32s} DIFFERENT: {len(po)} pages before, {len(pn)} now")
            continue
        px, shots = 0, []
        for i, (x, y) in enumerate(zip(po, pn), 1):
            if x.size != y.size:
                px += x.size[0] * x.size[1]
                continue
            d = np.abs(np.asarray(x).astype(int) - np.asarray(y).astype(int)).max(2) > 40
            if d.any():
                px += int(d.sum())
                mark = np.asarray(y).copy()
                mark[d] = (255, 0, 0)
                w, h = x.size
                sheet = Image.new("RGB", (w * 3 + 20, h), "white")
                sheet.paste(x, (0, 0))
                sheet.paste(y, (w + 10, 0))
                sheet.paste(Image.fromarray(mark.astype("uint8")), (2 * w + 20, 0))
                path = os.path.join(out, f"{name}_page{i}_old_new_changes.png")
                sheet.save(path)
                shots.append(path)
        if px:
            differ += 1
            print(f"{name:32s} DIFFERENT: {px} pixels over {len(po)} page(s)  -> {os.path.basename(shots[0])}")
        else:
            print(f"{name:32s} same ({len(po)} page{'s' if len(po) != 1 else ''})")
    print(f"\n{differ} kind(s) differ. Files are in {out}")
    sys.exit(1 if differ else 0)


if __name__ == "__main__":
    if "--build" in sys.argv:                  # the child process main() starts
        i = sys.argv.index("--build")
        build_all(sys.argv[i + 1], sys.argv[i + 2])
    else:
        main()
