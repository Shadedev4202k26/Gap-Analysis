"""Check the Transfers page's rules without a browser or a database. Run from the repo root.

    python tools/check_transfers.py

Covers: the colour rules (green on the manifest, yellow scanned twice, red not on the
manifest), removing a scan (the tag goes back to what it should be, the scan stays in
the log and the Excel download), saving scans, and the saved-manifest list. It uses a
small in-memory stand-in for Supabase, so nothing is written anywhere real.
"""
import copy
import json
import os
import sys
from io import BytesIO

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402

import manifest_store  # noqa: E402
import scan_store  # noqa: E402
import transfer_scan as ts  # noqa: E402


class _Res:
    def __init__(self, data):
        self.data = data


class _Q:
    def __init__(self, db, name):
        self.db, self.name, self.op = db, name, "select"
        self.f, self.p, self.conf, self.o, self.n = [], None, None, None, None

    def select(self, *a):
        return self

    def upsert(self, p, on_conflict=None):
        self.op, self.p, self.conf = "upsert", p, on_conflict
        return self

    def update(self, p):
        self.op, self.p = "update", p
        return self

    def eq(self, c, v):
        self.f.append((c, v))
        return self

    def in_(self, c, v):
        self.f.append((c, list(v)))
        return self

    def order(self, c, desc=False):
        self.o = (c, desc)
        return self

    def limit(self, n):
        self.n = n
        return self

    def _hit(self, r):
        return all((r.get(c) in v) if isinstance(v, list) else r.get(c) == v for c, v in self.f)

    def execute(self):
        if self.name in self.db.missing:
            raise Exception("{'message': \"Could not find the table 'public.%s' in the schema cache\", "
                            "'code': 'PGRST205'}" % self.name)
        rows = self.db.t.setdefault(self.name, [])
        if self.op == "select":
            out = [copy.deepcopy(r) for r in rows if self._hit(r)]
            if self.o:
                out.sort(key=lambda r: str(r.get(self.o[0])), reverse=self.o[1])
            return _Res(out[: self.n] if self.n else out)
        if self.op == "upsert":
            p = json.loads(json.dumps(self.p))
            old = next((r for r in rows if r.get(self.conf) == p.get(self.conf)), None)
            if old:
                old.update(p)
            else:
                rows.append(p)
        else:
            for r in rows:
                if self._hit(r):
                    r.update(self.p)
        return _Res([])


class FakeDB:
    def __init__(self, missing=()):
        self.t, self.missing = {}, set(missing)

    def table(self, name):
        return _Q(self, name)


bad = []


def check(what, ok, detail=""):
    print(("  ✅ " if ok else "  ❌ ") + what + ("" if ok else f"   ← {detail}"))
    if not ok:
        bad.append(what)


def T(i):
    return "1A4TEST000000000000000%02d" % i


ROWS = [{"tag": T(i), "item": f"Item {i}", "qty": "1 ea", "manifest": "M1", "sender": "Acme"}
        for i in range(1, 6)]
MAN = {r["tag"] for r in ROWS}
OTHER = "1A4OTHER0000000000000X99"


def run(scans):
    """Scan these in order, the way the page does; returns (scanned, extras, log)."""
    scanned, extras, log = {}, {}, []
    for n, raw in enumerate(scans, 1):
        status, tag, note = ts.check(raw, MAN, scanned)
        when = f"1:{n:02d} PM"
        if status == "ok":
            scanned[tag] = when
        elif status == "extra" and len(tag) == 24:
            extras.setdefault(tag, when)
        log.append({"n": n, "time": when, "status": status, "tag": tag, "note": note, "item": ""})
    return scanned, extras, log


print("Colours (unchanged)")
sc, ex, lg = run([T(1), T(1), T(2), OTHER])
check("on the manifest = ok", lg[0]["status"] == "ok" and lg[2]["status"] == "ok")
check("scanned twice = dupe", lg[1]["status"] == "dupe")
check("not on the manifest = extra", lg[3]["status"] == "extra" and OTHER in ex)
check("only the first scan gives the time", sc[T(1)] == "1:01 PM")

print("Removing scans")
sc, ex, lg = run([T(1), T(1), T(2), OTHER, OTHER])
ts.remove_scans(lg, sc, ex, [2], "2:00 PM")
check("removing a 'scanned again' leaves the tag green, first time kept",
      sc[T(1)] == "1:01 PM" and lg[0]["status"] == "ok" and lg[1]["removed"] == "2:00 PM")
sc, ex, lg = run([T(1), T(1), T(2), OTHER])
ts.remove_scans(lg, sc, ex, [1], "2:00 PM")
check("removing the first scan: the next one becomes the green one",
      sc[T(1)] == "1:02 PM" and lg[1]["status"] == "ok" and lg[0].get("removed"))
ts.remove_scans(lg, sc, ex, [2], "2:05 PM")
check("removing the last scan: the tag is 'not scanned' again", T(1) not in sc)
check("other tags untouched", sc == {T(2): "1:03 PM"})
sc, ex, lg = run([T(1), OTHER, OTHER])
ts.remove_scans(lg, sc, ex, [2], "2:00 PM")
check("a red tag scanned twice stays red until both are removed",
      OTHER in ex and ex[OTHER] == "1:03 PM")
ts.remove_scans(lg, sc, ex, [3], "2:01 PM")
check("then it leaves the red list", OTHER not in ex)
n_removed = ts.remove_scans(lg, sc, ex, [3, 99], "2:02 PM")
check("removing twice, or a number that isn't there, does nothing", n_removed == 0 and len(lg) == 3)
check("the log keeps every scan", [e["n"] for e in lg] == [1, 2, 3] and len(ts.live(lg)) == 1)
sc, ex, lg = run([T(1), "12345", T(1)])
ts.remove_scans(lg, sc, ex, [2], "2:00 PM")
check("a scan that couldn't be matched can be removed too",
      ts.last_of(lg)[0] == "dupe" and sc[T(1)] == "1:01 PM")
check("banner goes back to the newest scan left", ts.last_of(lg)[1] == T(1))

print("Excel download")
sc, ex, lg = run([T(1), T(1), T(2), OTHER])
before = ts.results_xlsx(ROWS, sc, ex, lg)


def cols(b, sheet):
    return list(pd.read_excel(BytesIO(b), sheet_name=sheet).columns)


check("no removals: the scan log has the same columns as before",
      cols(before, "Scan log") == ["#", "Time", "Scanned", "Result", "Item", "Note"])
ts.remove_scans(lg, sc, ex, [2, 4], "2:00 PM")
x = pd.read_excel(BytesIO(ts.results_xlsx(ROWS, sc, ex, lg)), sheet_name=None, dtype=str)
check("scan log still has all 4 scans", len(x["Scan log"]) == 4)
check("removed ones say so", list(x["Scan log"]["Result"].fillna("")) ==
      ["On the manifest", "REMOVED (was: Scanned again)", "On the manifest",
       "REMOVED (was: NOT on the manifest)"])
check("removed ones say when", x["Scan log"]["Removed at"].fillna("").tolist() == ["", "2:00 PM", "", "2:00 PM"])
check("the Transfers sheet no longer lists the red tag",
      "NOT ON MANIFEST" not in set(x["Transfers"]["Result"]))

print("Saved scans")
db = FakeDB()
key = scan_store.key("Burton", [r["tag"] for r in ROWS])
sc, ex, lg = run([T(1), T(1), OTHER])
ts.remove_scans(lg, sc, ex, [2, 3], "2:00 PM")
check("save works", scan_store.save(db, key, "Burton", "m.pdf", 5, sc, ex, lg, 3) is None)
state, err = scan_store.load(db, key)
check("removed scans come back removed",
      err is None and [bool(e.get("removed")) for e in state["log"]] == [False, True, True])
check("and the tags come back right", state["scanned"] == {T(1): "1:01 PM"} and state["extras"] == {})
old = {"scanned": {T(1): "1:01 PM"}, "extras": {}, "n": 1,
       "log": [{"n": 1, "time": "1:01 PM", "status": "ok", "tag": T(1), "note": "", "item": ""}]}
db.t["transfer_scans"][0]["state"] = old
state, _ = scan_store.load(db, key)
check("scans saved before this change still load",
      len(ts.live(state["log"])) == 1 and ts.last_of(state["log"])[1] == T(1))
check("same manifest at another store is a different check",
      scan_store.key("Wayne", [r["tag"] for r in ROWS]) != key)
check("progress for the list", scan_store.progress(db, [key, "x"]) == {key: (1, 0)})

print("Saved manifests")
db = FakeDB()
check("nothing saved yet", manifest_store.listing(db, "Burton") == ([], None))
check("save", manifest_store.save(db, key, "Burton", ROWS, name="m.pdf", label="Friday",
                                  manifest_no="M1", sender="Acme") is None)
items, err = manifest_store.listing(db, "Burton")
check("it is listed for its store",
      err is None and len(items) == 1 and items[0]["key"] == key and items[0]["packages"] == 5)
check("and not for another store", manifest_store.listing(db, "Wayne") == ([], None))
got, err = manifest_store.rows(db, key)
check("rows come back as they went in",
      err is None and got == [{k: r[k] for k in ("tag", "item", "qty", "manifest", "sender")} for r in ROWS])
check("the key matches the scans' key", scan_store.key("Burton", [r["tag"] for r in got]) == key)
check("is_listed", manifest_store.is_listed(db, key) == (True, None)
      and manifest_store.is_listed(db, "no") == (False, None))
check("title uses the label, then the number, then the file",
      manifest_store.title(items[0]) == "Friday"
      and manifest_store.title({"manifest_no": "7"}) == "Manifest 7"
      and manifest_store.title({"file_name": "a.pdf"}) == "a.pdf")
check("remove", manifest_store.remove(db, key) is None and manifest_store.listing(db, "Burton")[0] == [])
check("a removed row is kept, not deleted",
      len(db.t["transfer_manifests"]) == 1 and db.t["transfer_manifests"][0]["removed"])
check("is_listed says no once removed", manifest_store.is_listed(db, key) == (False, None))
check("saving again brings it back", manifest_store.save(db, key, "Burton", ROWS) is None
      and len(manifest_store.listing(db, "Burton")[0]) == 1 and len(db.t["transfer_manifests"]) == 1)
gone = FakeDB(missing=["transfer_manifests"])
_, err = manifest_store.listing(gone, "Burton")
check("a missing table is recognised", manifest_store.missing(err))
check("other errors are not mistaken for it",
      not manifest_store.missing("connection reset") and not manifest_store.missing("no Supabase connection"))
check("saving without the table gives an error, no crash",
      manifest_store.missing(manifest_store.save(gone, key, "Burton", ROWS)))

print()
print("All good." if not bad else f"{len(bad)} check(s) failed: " + "; ".join(bad))
sys.exit(1 if bad else 0)
