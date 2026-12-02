"""Strain Sniffer's memory of good lookups, kept in Supabase so it survives restarts.

Every live Google lookup uses up part of a small free daily allowance, and the
old memory lived inside the running app, so each restart or deploy threw it
away and the same strains were searched again. A good profile is now saved once,
shared by every store, and read back before any search is made.

The app's key is public, so the table only lets the app add and update a row,
never delete one. Table and policies: README -> "Strain memory". If the table is
missing, lookups work exactly as before (only the in-app memory is used).
"""
import datetime

TABLE = "strain_lookups"
MAX_AGE_DAYS = 180      # a strain's lineage does not change; its listings drift slowly


def key(strain, brand):
    return f"{(strain or '').strip().lower()}|{(brand or '').strip().lower()}"[:200]


def is_good(profile):
    """Only a profile that actually found something is worth keeping."""
    if not isinstance(profile, dict) or "error" in profile:
        return False
    if "unknown strain" in str(profile.get("lineage", "")).lower():
        return False
    return bool(str(profile.get("classification", "")).strip())


def load(db, strain, brand):
    """The saved profile, or None (not saved, too old, or no table/connection)."""
    if db is None:
        return None
    try:
        data = (db.table(TABLE).select("profile,updated_at").eq("lookup_key", key(strain, brand))
                .limit(1).execute().data)
    except Exception:                                        # noqa: BLE001
        return None
    if not data:
        return None
    try:
        when = datetime.datetime.fromisoformat(str(data[0]["updated_at"]).replace("Z", "+00:00"))
        if (datetime.datetime.now(datetime.timezone.utc) - when).days > MAX_AGE_DAYS:
            return None
    except Exception:                                        # noqa: BLE001
        pass
    return data[0].get("profile") or None


def save(db, strain, brand, profile):
    """Keep a good profile. Returns an error text, or None when saved (or skipped)."""
    if db is None or not is_good(profile):
        return None
    try:
        db.table(TABLE).upsert({
            "lookup_key": key(strain, brand), "strain": (strain or "")[:100],
            "brand": (brand or "")[:100], "profile": profile,
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }, on_conflict="lookup_key").execute()
    except Exception as e:                                   # noqa: BLE001
        return str(e)
    return None
