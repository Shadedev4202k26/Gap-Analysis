"""Manifests a store has saved for a delivery that hasn't come yet (Transfers page).

A store can drop in a manifest ahead of the truck, keep it in a list, and pick it from
the list when the delivery arrives. A saved manifest is kept under the same key the
scans use (`scan_store.key`: the store plus the manifest's package tags), so a manifest
saved here and the same file dropped in later are the same check, and the scans taken
on it are found either way.

The app's key is public, so the table only lets the app add and update a row, never
delete one: "Remove" marks the manifest removed, and the list stops showing it. Saving
the same manifest again brings it back. Table and policies: README -> "Transfer scans".
If the table is missing, the rest of Transfers works exactly as before and the page
says the saved list isn't set up yet (`missing`).
"""
import datetime

TABLE = "transfer_manifests"
LIST_MAX = 40            # saved manifests shown per store; a store has a handful at a time
_KEEP = ("tag", "item", "qty", "manifest", "sender")


def missing(err):
    """True when an error means the table isn't in the database yet (and not a network blip)."""
    e = str(err or "").lower()
    return TABLE in e and any(w in e for w in ("schema cache", "does not exist", "pgrst205", "42p01"))


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def save(db, key, store, rows, name="", label="", manifest_no="", sender=""):
    """Put a manifest on the store's list. Returns an error text, or None when saved."""
    if db is None:
        return "no Supabase connection"
    try:
        db.table(TABLE).upsert({
            "manifest_key": key, "store": (store or "")[:60], "label": (label or "").strip()[:80],
            "manifest_no": (manifest_no or "")[:60], "sender": (sender or "")[:120],
            "file_name": (name or "")[:200], "packages": len(rows),
            "manifest_rows": [{k: r.get(k, "") for k in _KEEP} for r in rows],
            "removed": False, "saved_at": _now(),
        }, on_conflict="manifest_key").execute()
    except Exception as e:                                   # noqa: BLE001
        return str(e)
    return None


def listing(db, store):
    """([saved manifests, newest first], error or None). The rows themselves are left out
    (`rows` fetches them); each item has key, label, manifest_no, sender, file_name,
    packages and saved_at."""
    if db is None:
        return [], "no Supabase connection"
    try:
        data = (db.table(TABLE)
                .select("manifest_key,label,manifest_no,sender,file_name,packages,saved_at")
                .eq("store", store or "").eq("removed", False)
                .order("saved_at", desc=True).limit(LIST_MAX).execute().data)
    except Exception as e:                                   # noqa: BLE001
        return [], str(e)
    return [dict(d, key=d["manifest_key"]) for d in data or []], None


def rows(db, key):
    """(the manifest's package rows, error or None)."""
    if db is None:
        return [], "no Supabase connection"
    try:
        data = (db.table(TABLE).select("manifest_rows").eq("manifest_key", key)
                .limit(1).execute().data)
    except Exception as e:                                   # noqa: BLE001
        return [], str(e)
    if not data:
        return [], "That manifest is no longer in the list."
    return [dict({k: "" for k in _KEEP}, **r) for r in (data[0]["manifest_rows"] or [])], None


def is_listed(db, key):
    """(True when this manifest is on its store's list, error or None)."""
    if db is None:
        return False, "no Supabase connection"
    try:
        data = (db.table(TABLE).select("removed").eq("manifest_key", key).limit(1).execute().data)
    except Exception as e:                                   # noqa: BLE001
        return False, str(e)
    return bool(data) and not data[0].get("removed"), None


def remove(db, key):
    """Take a manifest off the list (marked removed, never deleted). Its scans are kept.
    Returns an error text, or None."""
    if db is None:
        return "no Supabase connection"
    try:
        db.table(TABLE).update({"removed": True, "saved_at": _now()}).eq("manifest_key", key).execute()
    except Exception as e:                                   # noqa: BLE001
        return str(e)
    return None


def title(item):
    """What the list calls a manifest: the store's own label, else the manifest number, else the file."""
    if item.get("label"):
        return item["label"]
    if item.get("manifest_no"):
        return f"Manifest {item['manifest_no']}"
    return item.get("file_name") or "Saved manifest"
