"""A read-only copy of one collection as a static web page, for people who aren't on
your tailnet (docs/deploy-laptop.md, "Sharing your collection").

Static on purpose: `tailscale funnel` serves the folder as files, and no app code runs
for visitors, so there's nothing to sign in to, change or spend. It's rebuilt every
hour (deadwax-share.timer), or now with `make share`.

What's in it: artist, title, year, label, catalogue number, country, level (album /
edition / pressing), a Discogs link, and one cover thumbnail per record (the front,
else side A's label). What isn't: prices, value, grades, rating, notes, runouts, the
other photos, group photos (they show your room) and full-size originals.

    data/share/              what's served
      index.html             a blank page, so the folder itself can't be listed
      <token>/index.html     the collection
      <token>/c/<n>.jpg      the thumbnails (already stored without metadata)
    data/share.token         the token, kept outside the served folder

The token is the link: anyone who has it can see the page, nobody can guess it.
`--new-link` replaces it (the old link stops working); `--off` takes the page down.

    deadwax-share [--email you@example.com] [--title "..."] [--new-link | --off]
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path

from .accounts import PLACEHOLDER_OWNER, Accounts, normalize_email
from .db import Database
from .discogs_db import DiscogsDB
from .store import Store

# The cover thumbnail: the first of these roles that has a photo.
COVER_ROLES = ("front", "label_a")
LEVELS = {"album": "Album", "edition": "Edition"}  # a pressing is the finished state: no badge


def _sort_key(r: dict) -> tuple:
    """Like the app's collection: the artist's sort name ("Beatles, The"), else the
    artist as written minus a leading "The"; then year, then title."""
    artist = r.get("artist_sort") or r.get("artist") or ""
    if not r.get("artist_sort") and artist.lower().startswith("the "):
        artist = artist[4:]
    return (artist.casefold(), r.get("year") or 9999, (r.get("title") or "").casefold())


def records(store: Store, discogs: DiscogsDB | None, user_id: str) -> list[dict]:
    """The user's records as the page shows them, sorted, each with `cover` (a thumbnail
    Path or None). Only the public fields: nothing of the record's values or notes."""
    items = [i for i in store.list_items(user_id) if i.get("artist") or i.get("title")]
    rid = {
        i["id"]: r
        for i in items
        if (r := i.get("release_id") or i.get("album_release_id") or i.get("discogs_release_id"))
    }
    sorts = discogs.artist_sorts(list(rid.values())) if discogs else {}
    out = []
    for i in items:
        full = store.get_item(i["id"]) or {"photos": []}
        by_role: dict[str, dict] = {}
        for p in full["photos"]:
            by_role.setdefault(p["role"], p)
        cover = None
        for role in COVER_ROLES:
            if role in by_role:
                thumb = store.photo_dir / i["id"] / f"{by_role[role]['id']}_thumb.jpg"
                cover = thumb if thumb.is_file() else None
                break
        edition = i.get("edition") or {}
        level = i.get("level")
        if level in LEVELS and i.get("master_id"):
            link = f"https://www.discogs.com/master/{i['master_id']}"
        elif i.get("release_id"):
            link = f"https://www.discogs.com/release/{i['release_id']}"
        else:
            link = None
        out.append(
            {
                "artist": i.get("artist") or "",
                "artist_sort": sorts.get(rid[i["id"]]) if i["id"] in rid else None,
                "title": i.get("title") or "",
                "year": i.get("year"),
                # an album has no label/catno (levels.py): show only what it has
                "label": i.get("label") or edition.get("label"),
                "catno": i.get("catno") or edition.get("catno"),
                "country": edition.get("country"),
                "level": LEVELS.get(level or ""),
                "link": link,
                "cover": cover,
            }
        )
    out.sort(key=_sort_key)
    return out


# --- the page ---------------------------------------------------------------------------

_CSS = """
:root{--bg:#f4efe6;--surface:#fffaf2;--ink:#1d1a16;--ink-2:#6b635a;--line:#d9d0c2;
--accent:#d24e22;color-scheme:light dark;font-family:ui-sans-serif,-apple-system,
BlinkMacSystemFont,"SF Pro Text","Segoe UI",sans-serif;-webkit-text-size-adjust:100%}
@media (prefers-color-scheme:dark){:root{--bg:#16130f;--surface:#211d18;--ink:#f1ebe2;
--ink-2:#a49b8f;--line:#3a342c;--accent:#ef6a3a}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
padding:calc(16px + env(safe-area-inset-top,0px)) 16px calc(32px + env(safe-area-inset-bottom,0px))}
header{max-width:1100px;margin:0 auto 16px}
h1{font-size:1.6rem;margin:0 0 4px}
.sub{color:var(--ink-2);margin:0 0 12px}
input{width:100%;font-size:16px;padding:10px 12px;border-radius:12px;
border:1px solid var(--line);background:var(--surface);color:var(--ink)}
ul{list-style:none;padding:0;margin:0 auto;max-width:1100px;display:grid;gap:14px;
grid-template-columns:repeat(auto-fill,minmax(150px,1fr))}
li{background:var(--surface);border:1px solid var(--line);border-radius:14px;overflow:hidden}
.img{aspect-ratio:1;background:var(--line);display:block;width:100%;object-fit:cover}
.txt{padding:8px 10px 10px;font-size:.9rem;line-height:1.3}
.a{font-weight:600}
.m{color:var(--ink-2);font-size:.8rem;margin-top:2px}
.badge{display:inline-block;font-size:.7rem;border:1px solid var(--line);border-radius:99px;
padding:0 6px;margin-left:4px;color:var(--ink-2)}
a{color:inherit;text-decoration:none}
a:hover .t{text-decoration:underline}
footer{max-width:1100px;margin:24px auto 0;color:var(--ink-2);font-size:.8rem}
"""

# Filters the list as you type; no other script on the page.
_JS = """
const q=document.getElementById('q'),items=[...document.querySelectorAll('li')],
n=document.getElementById('n');
q.addEventListener('input',()=>{const w=q.value.toLowerCase().split(/\\s+/).filter(Boolean);
let shown=0;for(const li of items){const ok=w.every(x=>li.dataset.s.includes(x));
li.hidden=!ok;if(ok)shown++}n.textContent=shown});
"""


def render(recs: list[dict], covers: dict[int, str], title: str, updated: dt.datetime) -> str:
    """The page. covers: index in recs -> thumbnail file name (under c/)."""
    e = html.escape
    cards = []
    for n, r in enumerate(recs):
        meta = " · ".join(str(x) for x in (r["year"], r["label"], r["catno"], r["country"]) if x)
        img = (
            f'<img class="img" src="c/{covers[n]}" alt="" loading="lazy">'
            if n in covers
            else '<div class="img"></div>'
        )
        badge = f'<span class="badge">{e(r["level"])}</span>' if r["level"] else ""
        body = (
            f'{img}<div class="txt"><div class="a">{e(r["artist"])}</div>'
            f'<div class="t">{e(r["title"])}{badge}</div><div class="m">{e(meta)}</div></div>'
        )
        if r["link"]:
            body = f'<a href="{e(r["link"])}" rel="noopener noreferrer">{body}</a>'
        search = " ".join(
            str(x) for x in (r["artist"], r["title"], r["year"], r["label"], r["catno"]) if x
        ).lower()
        cards.append(f'<li data-s="{e(search)}">{body}</li>')
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
<meta name="referrer" content="no-referrer">
<title>{e(title)}</title>
<style>{_CSS}</style>
</head>
<body>
<header>
<h1>{e(title)}</h1>
<p class="sub"><span id="n">{len(recs)}</span> records</p>
<input id="q" type="search" placeholder="Search artist, title, label, year…" autocomplete="off">
</header>
<ul>
{chr(10).join(cards)}
</ul>
<footer>Updated {updated:%-d %B %Y}. Record details from Discogs.</footer>
<script>{_JS}</script>
</body>
</html>
"""


_BLANK = (
    '<!DOCTYPE html><html><head><meta name="robots" content="noindex">'
    "<title>Nothing here</title></head><body></body></html>\n"
)


def publish(out_root: Path, token: str, page: str, covers: dict[str, Path]) -> None:
    """Write the page under out_root/token, swapping the whole folder in at once so a
    visitor never sees half of it. Anything else in out_root (an old link) goes."""
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "index.html").write_text(_BLANK)
    tmp, old, final = out_root / f".{token}.new", out_root / f".{token}.old", out_root / token
    for d in (tmp, old):
        shutil.rmtree(d, ignore_errors=True)
    (tmp / "c").mkdir(parents=True)
    for name, src in covers.items():
        shutil.copyfile(src, tmp / "c" / name)
    (tmp / "index.html").write_text(page)
    if final.exists():
        final.rename(old)
    tmp.rename(final)
    clear(out_root, keep=token)


def clear(out_root: Path, keep: str | None = None) -> None:
    """Remove every shared page except `keep` (and the blank index)."""
    if not out_root.is_dir():
        return
    for p in out_root.iterdir():
        if p.name in ("index.html", keep):
            continue
        shutil.rmtree(p) if p.is_dir() else p.unlink()


def build(
    store: Store,
    discogs: DiscogsDB | None,
    user_id: str,
    out_root: Path,
    token: str,
    title: str = "Record collection",
) -> int:
    """Build and publish the page. Returns the number of records on it."""
    recs = records(store, discogs, user_id)
    covers = {n: f"{n}.jpg" for n, r in enumerate(recs) if r["cover"]}
    page = render(recs, covers, title, dt.datetime.now())
    publish(out_root, token, page, {name: recs[n]["cover"] for n, name in covers.items()})
    return len(recs)


def token_for(path: Path, new: bool = False) -> str:
    """The link's token: made once (or again with new=True), readable by you only."""
    if path.is_file() and not new:
        return path.read_text().strip()
    token = secrets.token_urlsafe(16)
    path.write_text(token + "\n")
    path.chmod(0o600)
    return token


def _tailnet_name() -> str | None:
    """This machine's tailnet name (laptop.tail1234.ts.net), for printing the link."""
    try:
        out = subprocess.run(
            ["tailscale", "status", "--json"], capture_output=True, text=True, timeout=5
        )
        return json.loads(out.stdout)["Self"]["DNSName"].rstrip(".") or None
    except Exception:
        return None


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="deadwax-share", description="A read-only web page of your collection."
    )
    ap.add_argument("--email", help="whose collection (default: DEADWAX_OWNER_EMAIL)")
    ap.add_argument("--title", default="Record collection", help="the page's heading")
    ap.add_argument("--port", default="8443", help="the funnel's port, for the printed link")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--new-link", action="store_true", help="replace the link")
    group.add_argument("--off", action="store_true", help="take the page down")
    args = ap.parse_args(argv)

    data = Path(os.environ.get("DEADWAX_DATA", "data"))
    out_root, token_file = data / "share", data / "share.token"
    if args.off:
        clear(out_root)
        token_file.unlink(missing_ok=True)
        print("share: taken down (the next `make share` makes a new link)")
        return

    url = os.environ.get("DEADWAX_DATABASE_URL")
    db = Database(url) if url else Database.sqlite(data / "collection.sqlite")
    try:
        _share(args, db, data, out_root, token_file)
    finally:
        db.close()  # a Postgres pool's threads must stop before the interpreter does


def _share(
    args: argparse.Namespace, db: Database, data: Path, out_root: Path, token_file: Path
) -> None:
    email = normalize_email(
        args.email or os.environ.get("DEADWAX_OWNER_EMAIL") or PLACEHOLDER_OWNER
    )
    user = Accounts(db).user_by_email(email) if email else None
    if user is None:
        raise SystemExit(f"share: no account for {email!r} (start the app once, or --email)")
    discogs_path = Path(os.environ.get("DEADWAX_DISCOGS", data / "db" / "current.sqlite"))
    discogs = DiscogsDB(discogs_path) if discogs_path.exists() else None

    token = token_for(token_file, new=args.new_link)
    n = build(Store(db, data / "photos"), discogs, user["id"], out_root, token, args.title)
    host = _tailnet_name() or "<this machine>.<tailnet>.ts.net"
    print(f"share: {n} records at https://{host}:{args.port}/{token}/")


if __name__ == "__main__":
    main()
