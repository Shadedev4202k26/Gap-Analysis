"""Look strains up ahead of time so Strain Sniffer already knows them. Run from the repo root:

    python tools/prefill_strains.py                # list what would be searched, search nothing
    python tools/prefill_strains.py --run 10       # search up to 10, save the good ones

Scope (chosen 2026-11-25): flower in the -Secret Stash and -BLUE TIER categories,
plus Prepacked Flower Brands whose price is $25 or more at any store. Pairs sold
in the most stores go first. A brand + strain already in `strain_lookups` is
skipped, so it can be run again and again.

Each search is the same Gemini + Google Search lookup the app makes
(app.generate_strain_profile_grounded on gemini-2.5-flash), saved by
strain_cache.save, so Strain Sniffer reads it back with no search. Only a profile
that found something is saved. The run stops at the first "quota used up" (429),
which is Google's free daily cap, and says so. It prints every profile so a person
can read them: a wrong answer saved here stays for 180 days.

Reads .streamlit/secrets.toml (SUPABASE_URL, SUPABASE_KEY, GEMINI_API_KEY) or the
same names from the environment. Keys are never printed.
"""
import argparse
import ast
import base64
import gzip
import json
import os
import pathlib
import re
import sys
import time

import pandas as pd
import requests

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.chdir(REPO)

import strain_cache  # noqa: E402

STORES = ["Allegan", "Burton", "Corunna", "Quincy", "Reading", "Sturgis", "Three Rivers", "Wayne"]
MODEL = "gemini-2.5-flash"
PAUSE = 5                # seconds between searches: be gentle with the free allowance
PREPACK_MIN = 25.0


def app_functions(*names):
    """Functions out of app.py, which can't be imported outside Streamlit."""
    tree = ast.parse((REPO / "app.py").read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    space = {"requests": requests, "json": json, "re": re}
    exec(compile(ast.Module(nodes, []), "app.py", "exec"), space)
    return [space[n] for n in names]


def secret(name):
    if os.environ.get(name):
        return os.environ[name]
    import tomllib
    return tomllib.loads((REPO / ".streamlit/secrets.toml").read_text()).get(name, "")


def stock(db):
    """Every store's live stock, one table."""
    frames = []
    for store in STORES:
        data = db.table("ziggy_stock").select("payload").eq("store", store).limit(1).execute().data
        if not data:
            print(f"  ! no live stock for {store}")
            continue
        body = json.loads(gzip.decompress(base64.b64decode(data[0]["payload"])))
        df = pd.DataFrame(body["rows"], columns=body["cols"]).astype(str)
        df["Store"] = store
        frames.append(df)
    return pd.concat(frames)


def split_name(product):
    """(brand, strain) from a Dutchie name like 'BULK | Brand | Strain' or 'Brand | Strain | 3.5G Bag'."""
    parts = [x.strip() for x in product.split("|")]
    if parts[0].upper() == "BULK":
        parts = parts[1:]
    if len(parts) < 2:
        return "", parts[0] if parts else ""         # no brand to look up: left out below
    strain = re.sub(r"\s+smalls$", "", parts[1], flags=re.I).strip()
    return parts[0], strain


def candidates(df):
    """Brand + strain pairs in scope, most widely sold first: [(brand, strain, stores, categories)]."""
    price = pd.to_numeric(df["Current price"].str.replace(r"[^0-9.]", "", regex=True), errors="coerce")
    inscope = (df.Category.isin(["-Secret Stash", "-BLUE TIER"])
               | ((df.Category == "Prepacked Flower Brands") & (price >= PREPACK_MIN)))
    df = df[inscope & ~df.Product.str.contains("shake", case=False)].copy()   # shake bags: not flower strains
    names = df.Product.apply(split_name)
    df["brand"], df["strain"] = [n[0] for n in names], [n[1] for n in names]
    df = df[(df.brand != "") & (df.strain != "")]
    df["k"] = df.brand.str.lower() + "|" + df.strain.str.lower()
    grouped = df.groupby("k").agg(brand=("brand", "first"), strain=("strain", "first"),
                                  stores=("Store", "nunique"),
                                  cats=("Category", lambda s: ", ".join(sorted(set(s)))))
    grouped = grouped.sort_values(["stores", "strain"], ascending=[False, True])
    return list(grouped[["brand", "strain", "stores", "cats"]].itertuples(index=False, name=None))


def show(profile):
    keys = ("classification", "brand_type", "lineage", "cannabinoids", "effects")
    return "\n".join(f"      {k}: {str(profile.get(k, ''))[:140]}" for k in keys if profile.get(k))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=int, default=0, metavar="N", help="search up to N strains (default: only list)")
    args = ap.parse_args()

    from supabase import create_client
    db = create_client(secret("SUPABASE_URL"), secret("SUPABASE_KEY"))
    todo = candidates(stock(db))
    print(f"{len(todo)} brand + strain pairs in scope")
    left = [(b, s, n, c) for b, s, n, c in todo if strain_cache.load(db, s, b) is None]
    print(f"{len(todo) - len(left)} already saved, {len(left)} still to search")
    if not args.run:
        for b, s, n, c in left[:25]:
            print(f"  {n} store(s)  {b} | {s}   [{c}]")
        print("  ... (nothing searched; add --run N to search)")
        return

    gem_key = secret("GEMINI_API_KEY")
    if not gem_key:
        sys.exit("No GEMINI_API_KEY in secrets.")
    plain, grounded = app_functions("_plain", "generate_strain_profile_grounded")
    grounded.__globals__["_plain"] = plain
    saved = skipped = 0
    for i, (brand, strain, n, cats) in enumerate(left[:args.run], 1):
        print(f"[{i}/{min(args.run, len(left))}] {brand} | {strain}  ({n} stores)")
        got = grounded(gem_key, strain, MODEL, use_search=True, brand=brand)
        if "error" in got:
            print("      ✗", got["error"][:200])
            if "HTTP 429" in got["error"]:
                print("\nGoogle's free allowance is used up for today (it resets at midnight Pacific). Stopping.")
                break
            skipped += 1
        elif not strain_cache.is_good(got):
            print("      – nothing found, not saved")
            print(show(got))
            skipped += 1
        else:
            err = strain_cache.save(db, strain, brand, got)
            print(show(got))
            if err:
                print("      ✗ not saved:", err[:200])
                skipped += 1
            else:
                saved += 1
        time.sleep(PAUSE)
    print(f"\nSaved {saved}, not saved {skipped}.")


if __name__ == "__main__":
    main()
