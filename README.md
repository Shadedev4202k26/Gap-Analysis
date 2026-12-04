# ZiggyBot

Streamlit app for Smilez: shelf tags, inventory tools and store utilities.

Runs on Streamlit Cloud at https://ziggyz.streamlit.app, deployed from
`app.py` on `main` — a change is not live until it is merged there. Templates, assets and the tag engine all
live at the repo root because the app imports them by bare name.

```
/            app.py preroll_tags.py combine_tags.py build_dual.py
             deals.py deal_store.py sale_badges.py build_split.py
             packages.txt requirements.txt
             *.pdf (9 tag templates)  smilez-wordmark-white.png  *.html
/tools/      strip_logo.py build_wide.py build_hook.py tune_text.py
```

`tools/` is build-time only and never imported by the app.

## Running it locally

Needs Python 3.10+ (`streamlit` requires it), plus two command-line tools the
tag builders shell out to: **pdftk** fills the template forms and **pdftoppm**
(from poppler) rasterises pages for the mixed-type sheets. Both must be on PATH
or the builders fail at the point of generating a PDF, not at startup.

### macOS

```bash
brew install python@3.12 pdftk-java poppler
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py
```

### Windows

Use **pdftk-java**, the same pdftk as macOS and Streamlit Cloud. Do not install
PDFtk Server (`PDFLabs.PDFtk.Server` in winget): it is the old 2.02 native build
and cannot fill these templates at all — every builder fails with
`Unhandled Java Exception in create_output(): java.io.CharConversionException`,
even for plain ASCII text. pdftk-java is not in winget, so it needs a Java
runtime plus the jar. In PowerShell:

```powershell
winget install --id Python.Python.3.12 -e
winget install --id EclipseAdoptium.Temurin.21.JRE -e
```

Download `pdftk-all.jar` from the latest
[pdftk-java release](https://gitlab.com/pdftk-java/pdftk/-/releases) into
`C:\pdftk-java`, create `C:\pdftk-java\pdftk.cmd` containing

```bat
@echo off
java -jar "%~dp0pdftk-all.jar" %*
```

and add `C:\pdftk-java` to PATH. `preroll_tags.py` looks pdftk up with
`shutil.which`, which is what lets it find a `.cmd` wrapper at all.

poppler is not in winget. Download the latest `Release-*.zip` from
[oschwartz10612/poppler-windows](https://github.com/oschwartz10612/poppler-windows/releases),
unzip it somewhere permanent such as `C:\poppler`, and add its `Library\bin`
folder to PATH. Then:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\streamlit run app.py
```

**pdftk is not optional.** `preroll_tags._fill_template` shells out to it to
fill the template forms and there is no fallback, so every builder needs it.
The app starts happily without it and fails only when you press Generate, which
is why it is worth checking both tools are visible first:

```powershell
pdftk --version
pdftoppm -v
```

Note the venv layout differs: `.venv\Scripts\` on Windows against
`.venv/bin/` on macOS. Every command in this README that starts `.venv/bin/`
becomes `.venv\Scripts\` on Windows.

### Local secrets

`streamlit run` reads `.streamlit/secrets.toml`, which is gitignored and must be
created by hand on each machine — see **Weekly deals storage** below. Without it
the app still runs; the deals panel says storage is unavailable and explains
why.

## Weekly deals storage

The deals sheet is uploaded once a week and kept in Supabase, so whoever opens
the app next picks a week instead of hunting for the export again. Two weeks are
held: the one being printed, and the one before it — that second week is what
makes "only what changed" answerable.

Without the table the app still works; the deals panel falls back to a
per-session upload and says so.

### Creating the table

1. Open [supabase.com](https://supabase.com), sign in, and pick the project this
   app already uses — the same one behind `SUPABASE_URL` in the Streamlit Cloud
   secrets, the one holding `checklist_tasks` and `messages`.
2. In the left sidebar choose **SQL Editor**, then **New query**.
3. Paste this in and press **Run**:

   ```sql
   create table if not exists public.deal_sheets (
       week_start  date primary key,
       name        text        not null default '',
       payload     jsonb       not null,
       uploaded_at timestamptz not null default now()
   );

   -- Privileges first. RLS policies decide WHICH ROWS a role may see; these
   -- decide whether it may touch the table at all. Creating a table through
   -- the Table Editor adds them for you, raw SQL does not, and without them
   -- every request fails with "permission denied for table deal_sheets".
   grant usage on schema public to anon, authenticated;
   grant select, insert, update, delete on public.deal_sheets to anon, authenticated;

   alter table public.deal_sheets enable row level security;

   -- The app connects with the key in the Streamlit secrets, the same one the
   -- checklist and messages tables use, so that role needs read and write here.
   -- Granted to both roles so it works whichever key is in the secrets.
   -- Dropped first so this whole block can be run again safely.
   drop policy if exists "deal sheets read"   on public.deal_sheets;
   drop policy if exists "deal sheets insert" on public.deal_sheets;
   drop policy if exists "deal sheets update" on public.deal_sheets;
   drop policy if exists "deal sheets delete" on public.deal_sheets;

   create policy "deal sheets read"
       on public.deal_sheets for select to anon, authenticated using (true);
   create policy "deal sheets insert"
       on public.deal_sheets for insert to anon, authenticated with check (true);
   create policy "deal sheets update"
       on public.deal_sheets for update to anon, authenticated
       using (true) with check (true);
   create policy "deal sheets delete"
       on public.deal_sheets for delete to anon, authenticated using (true);
   ```

   This lets anyone holding the app's key read and write the deals sheets, which
   is the same posture as the checklist and messages tables already in the
   project. There is nothing sensitive in a deals export.

4. It should report success with no rows. Check it under **Table Editor** →
   `deal_sheets`.
5. Reload the app. The deals panel should stop showing the "not being saved
   between visits" note.

If your Streamlit secrets hold the `service_role` key, the policies are
unnecessary — that role bypasses row level security — but running them anyway
does no harm, and they are what makes the `anon` key work.

To confirm it worked without touching the app, run this in the SQL Editor; it
should return one row and then remove it again:

```sql
insert into public.deal_sheets (week_start, name, payload)
values ('1999-01-04', 'connection test', '{}'::jsonb);
select week_start, name from public.deal_sheets where week_start = '1999-01-04';
delete from public.deal_sheets where week_start = '1999-01-04';
```

### Using it

* **Upload** — the Excel workbook (.xlsx), not a CSV: from 2026-10-21 the
  deals uploaders take nothing else, because only the workbook keeps the
  strikethrough the deals team uses to take a line or a brand off a deal. Only
  its first tab is read. The filename sets the week, so keep the date in it
  (`10-19-26 Weekly Deals-Smilez.xlsx` files under the week of Oct 19). Drop it
  in and press **Save**; anything older than the last two weeks is dropped
  automatically. Re-uploading a corrected workbook for a week already stored
  replaces it rather than pushing the other week out. Inventory exports and
  the other uploads stay CSV.
* **Week** — pick which stored week the tags print from. A week that does not
  cover today is flagged in the picker and warned about above the tags.
* **Store** — the export carries a column per location and some deals genuinely
  differ, so tags read the selected store's column.
* **Only what changed** — compares the two stored weeks and prints just the tags
  whose deal is new, different, or has ended. An ended deal counts: that shelf
  tag is still advertising a discount the store no longer honours.

## Break & lunch tracker

`break-lunch-tracker.html` runs under **Store tools**. Its **Admin** tab — adding
associates and changing their breaks — opens only after a manager taps their
name from that store's list. The first time, they type it in and it is added to
the list. There is no PIN: every Admin change is recorded with the manager's
name and the time instead, and reviewed under **Settings → Break & lunch
tracker**, which is also where a typo or a leaver is taken off a store's list.

The roster itself still lives in the tablet's browser; only the manager lists
and the history are in Supabase.

### Creating the tables

Run this in the Supabase **SQL Editor**, the same way as the deals table above.
It is safe to run again.

```sql
create table if not exists public.break_managers (
    id         bigint generated always as identity primary key,
    store      text        not null check (length(store) between 1 and 60),
    name       text        not null check (length(name) between 1 and 40),
    active     boolean     not null default true,
    created_at timestamptz not null default now(),
    unique (store, name)
);

create table if not exists public.break_audit (
    id        bigint generated always as identity primary key,
    at        timestamptz not null default now(),   -- set by the database, never the tablet
    device_at timestamptz,                          -- the tablet's own clock, for comparison
    store     text not null check (length(store)   between 1 and 60),
    manager   text not null check (length(manager) between 1 and 60),
    action    text not null check (length(action)  between 1 and 60),
    detail    text not null default '' check (length(detail) <= 2000),
    device    text not null default '' check (length(device) <= 60)
);
create index if not exists break_audit_store_at on public.break_audit (store, at desc);

-- The app's key is in every tracker page, so it gets the least that works.
-- Managers: read, add, and switch active on or off — never delete, so a
-- removed manager's name still matches their history.
-- History: read and add only. No update, no delete, and `at` and `id` are not
-- insertable, so nothing holding the key can rewrite or backdate a change.
grant usage on schema public to anon, authenticated;
revoke all on public.break_managers, public.break_audit from anon, authenticated;
grant select on public.break_managers, public.break_audit to anon, authenticated;
grant insert (store, name) on public.break_managers to anon, authenticated;
grant update (active)      on public.break_managers to anon, authenticated;
grant insert (device_at, store, manager, action, detail, device)
      on public.break_audit to anon, authenticated;

alter table public.break_managers enable row level security;
alter table public.break_audit    enable row level security;

drop policy if exists "break managers read"   on public.break_managers;
drop policy if exists "break managers insert" on public.break_managers;
drop policy if exists "break managers update" on public.break_managers;
drop policy if exists "break audit read"      on public.break_audit;
drop policy if exists "break audit insert"    on public.break_audit;

create policy "break managers read"   on public.break_managers
    for select to anon, authenticated using (true);
create policy "break managers insert" on public.break_managers
    for insert to anon, authenticated with check (true);
create policy "break managers update" on public.break_managers
    for update to anon, authenticated using (true) with check (true);
create policy "break audit read"      on public.break_audit
    for select to anon, authenticated using (true);
create policy "break audit insert"    on public.break_audit
    for insert to anon, authenticated with check (true);
```

Nothing else to set up: each store's list fills in as its managers sign in.

### What the history can and can't tell you

* **When** is the tablet's clock and **Received** is the database's. The tablet
  can't change Received, so a tablet clock set wrong shows up as "tablet clock
  was ahead", and a change made offline shows as "sent N min late" — the tracker
  holds changes while offline and sends them when the connection is back.
* Signing in is picking or typing a name, not proving it. Anyone at the tablet
  can tap any manager's name or add a new one, and removing someone in Settings
  only takes them off the list — they can type their name again. The history
  makes all of that visible afterwards rather than preventing it.
* A typed name that matches one on the list, ignoring case, signs in as that
  person, so "jess" doesn't become a second Jess. "Jessica" still would.
* The Break tab's **Start** and **Back** buttons are floor actions and are not
  signed in or recorded. Marking a break done or undoing it from **Admin** is.
* The key in the page can add history rows as well as read them, so a row could
  be forged by someone who pulls the key out of the page source. It cannot
  remove or change a real one.
* Clearing the tablet's browser data loses the roster and anything still
  waiting to be sent. Everything already received stays.

## Support requests

**Request support**, under Settings at the bottom of the sidebar, opens a window
that invites anyone using the app to report a problem, suggest something or ask
a question. It offers two ways, and both reach Chad:

* **Send in ZiggyBot** — saved to Supabase with the store and page it came
  from, and read under **Settings → Feedback** (the first tab, which Settings
  opens on; the open count shows on the tab and on the Settings link in the left
  menu), where each can be marked done (or reopened). Nothing there can be
  edited or deleted.
* **Email Chad instead** — opens the person's email app addressed to
  chad@shopsmilez.com, with what they typed already in it.

The sender's **name is required** (Send stays greyed out until one is typed),
so Chad can follow up to say it's fixed or ask for more; a reply email is
recommended (the form asks for it, and says so again once a message and name are typed). A
Burton suggestion signed "Smiley :D" left nobody to answer. The window also asks for detail
(which page, what was clicked, what was expected, what happened) and says screenshots or
photos help; those go by **Email Chad instead**, whose pre-filled email reminds the sender to
attach them. The form saves text only: photos would sit in a table anyone holding the public
key can read, and the Supabase free plan is short of storage.

If the table below is missing, the form says so and points people to email.

### Creating the table

Run this in the Supabase **SQL Editor**. It is safe to run again.

```sql
create table if not exists public.support_requests (
    id      bigint generated always as identity primary key,
    at      timestamptz not null default now(),
    kind    text not null check (length(kind) between 1 and 40),
    message text not null check (length(message) between 1 and 4000),
    name    text not null default '' check (length(name)    <= 80),
    contact text not null default '' check (length(contact) <= 120),
    store   text not null default '' check (length(store)   <= 60),
    page    text not null default '' check (length(page)    <= 80),
    status  text not null default 'open' check (status in ('open', 'done'))
);

-- Add requests and mark them done; never edit or delete one, never set its time.
grant usage on schema public to anon, authenticated;
revoke all on public.support_requests from anon, authenticated;
grant select on public.support_requests to anon, authenticated;
grant insert (kind, message, name, contact, store, page)
      on public.support_requests to anon, authenticated;
grant update (status) on public.support_requests to anon, authenticated;

alter table public.support_requests enable row level security;

drop policy if exists "support read"   on public.support_requests;
drop policy if exists "support insert" on public.support_requests;
drop policy if exists "support update" on public.support_requests;

create policy "support read"   on public.support_requests
    for select to anon, authenticated using (true);
create policy "support insert" on public.support_requests
    for insert to anon, authenticated with check (true);
create policy "support update" on public.support_requests
    for update to anon, authenticated using (true) with check (true);
```

The app's key is public, so anyone who pulls it out of a page could read these
requests — that is why the form asks people to leave out passwords and customer
details, and why the reply contact is optional.

## Transfer names

**Transfers → Dutchie names** turns each product on a Metrc manifest into
the name Dutchie uses. There is no written rule for those names, so it reads the
names already in Dutchie (every store's live stock) and builds from how the same
brand's other products are written (`naming.py`).

Every name has a status: **Exact** (already in Dutchie, or approved before) is
pre-ticked; **Check it** (built from the brand's pattern) and **Type it**
(brand not recognised) are left for a person to approve or change. The tool
never marks a name it built itself as exact. Checked on the seven manifests from
2026-11-23 (135 products already in Dutchie): with the product in Dutchie, 114
came back exact and none was wrong; hiding each product in turn and asking for it
back (what a new strain from a known brand looks like), 112 were rebuilt exactly.
The rest are things a manifest doesn't say (Hyman puts "Eclair" last, its stylus
names add a flavour). Loose flower shipped by weight (grams, not "ea") is named
`BULK | Brand | Strain`.

**Abbreviations.** A manifest may write a brand short ("CC Gelato 1g Preroll" for
Common Citizen). The tool reads an abbreviation as a brand when it is the initials
of one Dutchie brand only, when it is in `KNOWN_ABBREVIATIONS` in `naming.py`
(add a line there for a new one), or when someone approved a name for it before
(`learn_aliases`: no setup, it is read from the saved names below). It is never
marked Exact: the row says "CC read as Common Citizen" and waits for a tick.

**A name somebody types over counts as approved**, ticked or not, so it is
remembered too; clearing the name leaves the row out.

**Remember the names I approved** saves them, so the same wording is an exact
match next time. That needs this table; without it the tab still works and says
names can't be remembered yet. Run in the Supabase **SQL Editor** (safe to run
again):

```sql
create table if not exists public.transfer_names (
    item_key   text primary key check (length(item_key) between 1 and 300),
    item       text not null check (length(item) <= 300),
    name       text not null check (length(name) between 1 and 200),
    sender     text not null default '' check (length(sender) <= 120),
    updated_at timestamptz not null default now()
);

-- Remember and correct names; never delete one.
grant usage on schema public to anon, authenticated;
revoke all on public.transfer_names from anon, authenticated;
grant select, insert on public.transfer_names to anon, authenticated;
grant update on public.transfer_names to anon, authenticated;   -- an upsert rewrites every column

alter table public.transfer_names enable row level security;

drop policy if exists "names read"   on public.transfer_names;
drop policy if exists "names insert" on public.transfer_names;
drop policy if exists "names update" on public.transfer_names;

create policy "names read"   on public.transfer_names
    for select to anon, authenticated using (true);
create policy "names insert" on public.transfer_names
    for insert to anon, authenticated with check (true);
create policy "names update" on public.transfer_names
    for update to anon, authenticated using (true) with check (true);
```

The app's key is public, so these are product names only: nothing about people.

## Transfer scans

**Transfers** saves each scan check as it goes (`scan_store.py`), so a refresh,
a tablet that went to sleep or a closed tab doesn't lose a long transfer. A check is
kept under the store plus the manifest's package tags: drop the same manifest in again
at the same store and the scans come back ("Picked up where this transfer left off").
**Start over** saves an empty check in its place; the app's key can add and update a
row but never delete one.

Without the table below nothing breaks: scanning works as before and the page says
scans aren't being saved. Run in the Supabase **SQL Editor** of the **Ziggybot**
project (safe to run again):

```sql
create table if not exists public.transfer_scans (
    scan_key      text primary key check (length(scan_key) between 1 and 120),
    store         text not null default '' check (length(store) <= 60),
    manifest_name text not null default '' check (length(manifest_name) <= 200),
    packages      integer not null default 0,
    state         jsonb not null,
    updated_at    timestamptz not null default now()
);

-- Save and update a check; never delete one.
grant usage on schema public to anon, authenticated;
revoke all on public.transfer_scans from anon, authenticated;
grant select, insert, update on public.transfer_scans to anon, authenticated;

alter table public.transfer_scans enable row level security;

drop policy if exists "scans read"   on public.transfer_scans;
drop policy if exists "scans insert" on public.transfer_scans;
drop policy if exists "scans update" on public.transfer_scans;

create policy "scans read"   on public.transfer_scans
    for select to anon, authenticated using (true);
create policy "scans insert" on public.transfer_scans
    for insert to anon, authenticated with check (true);
create policy "scans update" on public.transfer_scans
    for update to anon, authenticated using (true) with check (true);
```

The app's key is public, so these rows are package tags and product names only:
nothing about people. Scan times are Michigan time.

**Remove a scan** (under the scan log) marks a scan removed instead of deleting it: the
scan stays in the saved log with a `removed` time, the page stops counting it, and the
tag goes back to how it was without that scan (a manifest tag with no scans left is not
scanned again; a tag that was only scanned red leaves the red list). The Excel
download keeps the scan, labelled `REMOVED (was: …)`, with a "Removed at" column. This
lives inside the saved `state`, so it needs no change to the table.

### Saved manifests

A store can drop in a manifest ahead of the truck, press **Save for later**, and pick it
from the store's list (**Check this one**) when the delivery comes; the list shows each
one as Waiting, Started (N of M scanned) or Checked. It is kept under the same key as the
scans (`manifest_store.py`), so a saved manifest and the same file dropped in later are the
same check. **Remove** marks it removed (the table follows the same add-and-update-only
rule); its scans are kept, and saving it again brings it back.

Without this table, Transfers works as before and says saved manifests "aren't switched
on yet". Run in the Supabase **SQL Editor** of the **Ziggybot** project (safe to run again):

```sql
create table if not exists public.transfer_manifests (
    manifest_key  text primary key check (length(manifest_key) between 1 and 120),
    store         text not null default '' check (length(store) <= 60),
    label         text not null default '' check (length(label) <= 80),
    manifest_no   text not null default '' check (length(manifest_no) <= 60),
    sender        text not null default '' check (length(sender) <= 120),
    file_name     text not null default '' check (length(file_name) <= 200),
    packages      integer not null default 0,
    manifest_rows jsonb not null,
    removed       boolean not null default false,
    saved_at      timestamptz not null default now()
);

create index if not exists transfer_manifests_store_idx
    on public.transfer_manifests (store, saved_at desc);

-- Save, update and mark removed; never delete one.
grant usage on schema public to anon, authenticated;
revoke all on public.transfer_manifests from anon, authenticated;
grant select, insert, update on public.transfer_manifests to anon, authenticated;

alter table public.transfer_manifests enable row level security;

drop policy if exists "manifests read"   on public.transfer_manifests;
drop policy if exists "manifests insert" on public.transfer_manifests;
drop policy if exists "manifests update" on public.transfer_manifests;

create policy "manifests read"   on public.transfer_manifests
    for select to anon, authenticated using (true);
create policy "manifests insert" on public.transfer_manifests
    for insert to anon, authenticated with check (true);
create policy "manifests update" on public.transfer_manifests
    for update to anon, authenticated using (true) with check (true);
```

Rows are package tags, product names and the sending company's name (as printed on the
manifest): nothing about people. Check it works: `python tools/check_transfers.py`
covers the rules without a database.

## Strain memory

**Strain Sniffer** saves every good live lookup (`strain_cache.py`), so a strain is
searched on Google once and then read back for every store, and survives app
restarts and deploys (the old memory lived inside the running app and was wiped by
each one). Google's free plan allows only a small number of searches a day, so this
is what keeps the allowance for strains nobody has looked up yet. A saved profile is
used for 180 days; profiles that found nothing ("Unknown strain") are never saved.
The app's key can add and update a row but never delete one.

Without the table below nothing breaks: lookups work as before. Run in the Supabase
**SQL Editor** of the **Ziggybot** project (safe to run again):

```sql
create table if not exists public.strain_lookups (
    lookup_key text primary key check (length(lookup_key) between 1 and 200),
    strain     text not null default '' check (length(strain) <= 100),
    brand      text not null default '' check (length(brand) <= 100),
    profile    jsonb not null,
    updated_at timestamptz not null default now()
);

-- Save and update a profile; never delete one.
grant usage on schema public to anon, authenticated;
revoke all on public.strain_lookups from anon, authenticated;
grant select, insert, update on public.strain_lookups to anon, authenticated;

alter table public.strain_lookups enable row level security;

drop policy if exists "lookups read"   on public.strain_lookups;
drop policy if exists "lookups insert" on public.strain_lookups;
drop policy if exists "lookups update" on public.strain_lookups;

create policy "lookups read"   on public.strain_lookups
    for select to anon, authenticated using (true);
create policy "lookups insert" on public.strain_lookups
    for insert to anon, authenticated with check (true);
create policy "lookups update" on public.strain_lookups
    for update to anon, authenticated using (true) with check (true);
```

The app's key is public, so these rows are strain and brand names and their public
profiles: nothing about people.

Also, a Gemini model that answers "quota used up" (429) is not asked again until
Google's daily reset (midnight Pacific), and `gemini-2.5-flash` is tried first.

## Usage

**Settings → Usage by store** shows which stores use which tools: a heat map of
stores × tools, a bar chart per store, and when each store last finished a job
in each tool. It reads a log the app keeps in Supabase (`usage.py`):

* **opened** — a visit opened a tool (once per visit, not every click)
* **used** — a job finished: any download (tag PDFs, reports, tracker files)
  or a strain search

Each line has the store, the tool and the time. Nothing about the person or
the device is saved; `visit` is a random id so one visit counts once.

A device that never picked its store is logged as **Store not picked**, not as
the first store in the list. Home asks such a device to pick its store, and
**Settings → Store links** lists each store's own link to bookmark.

### Creating the table

Run this in the Supabase **SQL Editor**. It is safe to run again.

```sql
create table if not exists public.ziggy_usage (
    id           bigint generated always as identity primary key,
    at           timestamptz not null default now(),
    visit        text not null check (length(visit) <= 40),
    store        text not null check (length(store) <= 60),
    store_chosen boolean not null,
    tool         text not null check (length(tool) between 1 and 60),
    action       text not null check (action in ('opened', 'used')),
    detail       text not null default '' check (length(detail) <= 120)
);
create index if not exists ziggy_usage_at on public.ziggy_usage (at);

-- Add lines and read them; never edit or delete one, never set its time.
grant usage on schema public to anon, authenticated;
revoke all on public.ziggy_usage from anon, authenticated;
grant select on public.ziggy_usage to anon, authenticated;
grant insert (visit, store, store_chosen, tool, action, detail)
      on public.ziggy_usage to anon, authenticated;

alter table public.ziggy_usage enable row level security;

drop policy if exists "usage read"   on public.ziggy_usage;
drop policy if exists "usage insert" on public.ziggy_usage;

create policy "usage read"   on public.ziggy_usage
    for select to anon, authenticated using (true);
create policy "usage insert" on public.ziggy_usage
    for insert to anon, authenticated with check (true);
```

## Tags

Three builders, all filling the same nine templates through `pdftk`:

* `preroll_tags.build_separate` — a page per strain type
* `combine_tags.build_combined` — strain types mixed on one page
* `build_dual.build_sheet` — two strains per tag, each half in its own colour

`sale_badges` draws the badges over the filled page: red for a weekly sale,
violet for the standing bulk deals that run every week, plus the cut guides.

The 2 × 5 preroll tags (3.5″ and 4″) are laid out by `preroll_layout`, not by
the boxes baked into their templates: those sit off-centre in the printed frames
(up to 6pt on hybrid art) and some run into the border. Each tag is placed from
its own frame (`combine_tags.CELL_CACHE`), one brand size and one THC/price size
is chosen per sheet, a strain too long for one line goes on two at full size, a
bar in the strain's colour runs under the brand line (as on the hook tags), the
bubble is centred on the tag, and a sale's struck-out old price sits small above
the new one. Hook and split tags don't use it.

A mixed-colour sheet of coloured-frame tags (prerolls) is built tag by tag with
nothing underneath: the cut lines are drawn once at the true tag edges. It used
to lay a whole sheet of the first colour under the tags, whose own border sits a
few points off (hybrid art ~6pt left of the others'), which showed as a second
border line down the left and along the top, and as a strip of the wrong colour
beside a tag of another colour. Hook tags still use the base sheet.

**Before changing anything that makes tags, run `tools/compare_tags.py`.** It
builds every kind (hook, 3.5″, 4″ and split; separate and mixed sheets) from the
same made-up tags with an old and a new copy of the code and says which kinds
changed. Only the kinds you meant to touch should differ:

```bash
git worktree add --detach ../old origin/main
python tools/compare_tags.py ../old .          # prints "same" or "DIFFERENT" per kind
```

The Smilez wordmark is **not** in the templates. It used to be, and covering it
at fill time could not work on the hook tags — it sat in the same band as the
strain, so a patch large enough to hide it clipped large strain text and a patch
small enough to spare the text left a sliver showing. `tools/strip_logo.py`
removes it from the art instead. Re-export a template from Illustrator and you
have to run that script again (its first version cut a notch out of every
preroll tag's bottom border; running it again repaints an older patch):

```bash
python tools/strip_logo.py            # rewrite all nine templates in place
python tools/strip_logo.py --check    # report only
```

## Known gaps

* Badges render in Helvetica-Bold, not the tags' embedded Paralucent-Heavy.
* No live deal source. Dutchie's POS API could feed this later, but keys are
  partner-gated and there is no report that exports "products currently on
  sale". Do not build on Dutchie Plus — it is being sunset in 2026.
* Custom tags carry no category, so they get no bulk-deal badge.
