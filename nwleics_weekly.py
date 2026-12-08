#!/usr/bin/env python3
"""Weekly snapshot of my.nwleics.gov.uk data for one property.

Stdlib only. No login needed: the site keys everything off a signed
`my_location` cookie, which it hands out for any property ID (UPRN-like,
e.g. nwl100012345678). We get a fresh cookie on each run, so nothing expires.

Collects:
  * home page: bin collection dates, calendar PDF, councillors, ward, MP,
    constituency, local news
  * every "My Nearest" layer (/data/<layer>.json), everything within --radius km

Writes <out>/YYYY-MM-DD.json, <out>/latest.json and <out>/map.html (an
interactive map, built from map_template.html next to this script), and prints
a summary that includes anything new in each layer since the previous snapshot.

Configuration comes from command-line flags, then environment variables, then
a .env file next to this script (see .env.example):
  NWLEICS_PROPERTY_ID   property id, e.g. nwl100012345678
  NWLEICS_ADDRESS       or an address to search for instead
  NWLEICS_RADIUS_KM     default 20
  NWLEICS_OUT           default ~/nwleics-data

Usage:
  ./nwleics_weekly.py                              # settings from .env
  ./nwleics_weekly.py --address "1 High Street Coalville"
  ./nwleics_weekly.py --id nwl100012345678 --radius 10 --out ~/nwleics-data
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import html
import http.cookiejar
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://my.nwleics.gov.uk"
UA = "nwleics-weekly/1.0 (personal script)"
DROP_FIELDS = {"entity", "distance_squared", "easting", "northing"}


class Client:
    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def get(self, path: str, accept: str = "*/*") -> bytes:
        url = path if path.startswith("http") else BASE + path
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": UA,
                "Accept": accept,
                "Accept-Encoding": "gzip",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": BASE + "/",
            },
        )
        with self.opener.open(req, timeout=30) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return body

    def json(self, path: str):
        return json.loads(self.get(path, "application/json"))

    def text(self, path: str) -> str:
        return self.get(path, "text/html").decode("utf-8", "replace")


def find_property(c: Client, address: str) -> tuple[str, str]:
    q = urllib.parse.quote(address)
    hits = c.json(f"/data/ac/addresses.json?term={q}")
    if not hits:
        sys.exit(f"No property matches {address!r}")
    if len(hits) > 1:
        print(f"{len(hits)} matches, using the first:", file=sys.stderr)
        for h in hits[:10]:
            print(f"  {h['value']}  {h['label']}", file=sys.stderr)
    return hits[0]["value"], hits[0]["label"]


def set_location(c: Client, prop_id: str) -> dict:
    """Get the signed location cookie; return the coordinates it carries."""
    c.get(f"/location?put={urllib.parse.quote(prop_id)}&rememberme=1&redirect=%2F")
    ck = next((ck for ck in c.jar if ck.name == "my_location"), None)
    if not ck:
        sys.exit(f"Site did not issue a location cookie for {prop_id!r}")
    # value is "v2:<hmac>~<json>", URL-encoded
    info = json.loads(urllib.parse.unquote(ck.value).split("~", 1)[1])
    return {"lat": float(info["latitude"]), "lon": float(info["longitude"]),
            "postcode": info.get("postcode"), "ward": info.get("ward")}


# --- home page parsing -------------------------------------------------------

def strip_tags(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def section(page: str, marker: str, end: str = r'<div class="footer|<div class="module|</div></div></div>') -> str:
    i = page.find(marker)
    if i < 0:
        return ""
    m = re.search(end, page[i + len(marker):])
    return page[i: i + len(marker) + (m.start() if m else 4000)]


def resolve_date(label: str, today: dt.date) -> str | None:
    """'Today' / 'Tomorrow' / 'Tue 15th Dec' -> ISO date (year inferred)."""
    label = label.strip().lower()
    if label == "today":
        return today.isoformat()
    if label == "tomorrow":
        return (today + dt.timedelta(days=1)).isoformat()
    m = re.match(r"\w+\s+(\d+)\w*\s+(\w{3})", label)
    if not m:
        return None
    month = dt.datetime.strptime(m.group(2).title(), "%b").month
    year = today.year + (1 if month < today.month - 1 else 0)
    return dt.date(year, month, int(m.group(1))).isoformat()


def parse_home(page: str, today: dt.date) -> dict:
    out: dict = {}

    m = re.search(r"Your location is:\s*<strong>(.*?)</strong>", page, re.S)
    out["address"] = strip_tags(m.group(1)) if m else None

    refuse = section(page, 'class="module refusecollectiondates"')
    out["collections"] = [
        {"date": resolve_date(strip_tags(d), today), "label": strip_tags(d),
         "type": strip_tags(t), "kind": cls}
        for d, cls, t in re.findall(
            r'<strong class="date">(.*?)</strong>\s*<a class="([^"]*)"[^>]*>(.*?)</a>',
            refuse, re.S)
    ]
    m = re.search(r'<a class="download pdf"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', refuse, re.S)
    out["collection_calendar"] = {"title": strip_tags(m.group(2)), "url": m.group(1)} if m else None

    news = section(page, 'class="module my-news"', r'class="attribution"')
    out["news"] = [
        {"date": strip_tags(d), "title": strip_tags(t), "url": u}
        for d, u, t in re.findall(
            r'<h4>(.*?)</h4>\s*<div class="item">.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            news, re.S)
    ]

    events = section(page, 'class="module my-events"', r'</div></div>')
    out["events"] = [strip_tags(e) for e in re.findall(r"<a[^>]*>(.*?)</a>", events, re.S)]

    reps = section(page, 'class="module representatives"', r'<div id="sidebar"')
    cl = re.search(r"district-councillors-list'>(.*?)</ul>", reps, re.S)
    out["councillors"] = [
        {"name": strip_tags(n), "url": html.unescape(u)}
        for u, n in re.findall(r'<a href="([^"]+)">(.*?)</a>', cl.group(1) if cl else "")
    ]
    m = re.search(r"Your borough ward is:(.*?)</p>", reps, re.S)
    out["ward"] = strip_tags(m.group(1)).rstrip(".") if m else None
    m = re.search(r"Member of Parliament \(MP\) is:\s*<ul>(.*?)</ul>", reps, re.S)
    out["mp"] = strip_tags(m.group(1)) if m else None
    m = re.search(r"Your constituency is:(.*?)</p>", reps, re.S)
    out["constituency"] = strip_tags(m.group(1)).rstrip(".") if m else None
    return out


# --- layers ------------------------------------------------------------------

def walk_layers(layers, parent=None):
    for l in layers:
        children = l.get("layers", [])
        # A parent with its own link (Education -> /data/schools) just repeats its children.
        if l.get("link", "").startswith("/data/") and not children:
            yield {"id": l["id"], "title": l["title"], "group": parent, "path": l["link"]}
        yield from walk_layers(children, l["title"])


def fetch_layer(c: Client, path: str, radius: float, cap: int) -> tuple[list, int | None]:
    """Results are sorted by distance, so page until we pass the radius."""
    results, total, page = [], None, 1
    while True:
        d = c.json(f"{path}.json?page={page}")
        total = d.get("total_results", total)
        batch = d.get("results", [])
        for r in batch:
            if (r.get("distance") or 0) > radius or len(results) >= cap:
                return results, total
            results.append({k: v for k, v in r.items() if k not in DROP_FIELDS})
        if not batch or page >= (d.get("total_pages") or 1):
            return results, total
        page += 1


def fetch_layers(c: Client, radius: float, cap: int) -> dict:
    index = c.json("/data.json")
    out, seen = {}, set()
    for layer in walk_layers(index["layers"]):
        if layer["path"] in seen:
            continue
        seen.add(layer["path"])
        try:
            results, total = fetch_layer(c, layer["path"], radius, cap)
        except Exception as e:  # one broken layer shouldn't kill the run
            out[layer["id"]] = {**layer, "error": str(e), "results": []}
            continue
        out[layer["id"]] = {**layer, "total_results": total, "results": results}
    return out


def write_map(snap: dict, dest: Path) -> bool:
    tpl = Path(__file__).with_name("map_template.html")
    if not tpl.exists():
        return False
    # "</" would let data close the <script> tag early
    data = json.dumps(snap, ensure_ascii=False).replace("</", "<\\/")
    dest.write_text(tpl.read_text().replace("/*__DATA__*/null", data, 1))
    return True


# --- diff / summary ----------------------------------------------------------

def diff_new(prev: dict | None, cur: dict) -> dict[str, list]:
    if not prev:
        return {}
    new = {}
    for lid, layer in cur["layers"].items():
        old_ids = {r.get("id") for r in prev.get("layers", {}).get(lid, {}).get("results", [])}
        added = [r for r in layer["results"] if r.get("id") not in old_ids]
        if added and old_ids:
            new[layer["title"]] = added
    old_news = {n["url"] for n in prev.get("home", {}).get("news", [])}
    added = [n for n in cur["home"]["news"] if n["url"] not in old_news]
    if added:
        new["News"] = added
    return new


def display_name(r: dict, layer: dict) -> str:
    """Some layers title every record with the layer's own name ("Litter Bin")
    or leave it blank; use notes/location then. Same rule as nameRecords() in
    map_template.html. Prefer
    real titles even when repeated (six police desks are all "Coalville")."""
    title = (r.get("title") or "").strip()
    generic = layer.get("title", "").lower().removesuffix("s")  # "Litter Bins" -> "litter bin"
    if title and title.lower() != generic:
        return title
    for k in ("notes", "location", "address"):
        v = re.sub(r"\s+", " ", (r.get(k) or "").split("\n")[0]).strip()
        if v:
            return v if len(v) <= 80 else v[:77] + "..."
    return title or layer.get("title", "?")


def summarise(snap: dict, new: dict) -> str:
    h = snap["home"]
    lines = [f"NWLeics snapshot {snap['fetched_at']}", f"  {h['address']}", ""]
    lines.append("Bin collections:")
    for c in h["collections"]:
        lines.append(f"  {c['date'] or c['label']:<12} {c['type']}")
    if not h["collections"]:
        lines.append("  none listed (not a household collection address?)")
    lines.append("")
    names = ", ".join(c["name"] for c in h["councillors"]) or "?"
    lines.append(f"Ward: {h['ward']}   Councillor(s): {names}")
    lines.append(f"MP: {h['mp']}   Constituency: {h['constituency']}")
    lines.append("")
    lines.append("Nearest:")
    for layer in snap["layers"].values():
        if layer.get("error"):
            lines.append(f"  {layer['title']:<38} ERROR {layer['error']}")
        elif layer["results"]:
            r = layer["results"][0]
            lines.append(f"  {layer['title']:<38} {display_name(r, layer)} ({r.get('distance', '?')} km)")
    if new:
        lines += ["", "New since last snapshot:"]
        by_title = {l["title"]: l for l in snap["layers"].values()}
        for title, items in new.items():
            lines.append(f"  {title}:")
            layer = by_title.get(title, {})
            for r in items[:10]:
                name = display_name(r, layer) if layer else r.get("title", "?")
                extra = f" ({r['distance']} km)" if "distance" in r else ""
                lines.append(f"    - {name}{extra}")
    return "\n".join(lines)


def load_dotenv(path: Path) -> None:
    """Minimal KEY=VALUE reader; real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.removeprefix("export ").strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        os.environ.setdefault(key, val)


def main() -> None:
    load_dotenv(Path(__file__).with_name(".env"))
    env = os.environ.get
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--id", help="property id (env NWLEICS_PROPERTY_ID)")
    ap.add_argument("--address", help="search for a property instead of --id (env NWLEICS_ADDRESS)")
    ap.add_argument("--radius", type=float, default=float(env("NWLEICS_RADIUS_KM", 20)), help="km around the property (default %(default)s)")
    ap.add_argument("--max-per-layer", type=int, default=2000, help="cap per layer (default %(default)s)")
    ap.add_argument("--out", type=Path, default=Path(env("NWLEICS_OUT", "~/nwleics-data")).expanduser())
    ap.add_argument("--quiet", action="store_true", help="no summary on stdout")
    args = ap.parse_args()
    if not args.id and not args.address:  # flags win; otherwise fall back to env/.env
        args.id, args.address = env("NWLEICS_PROPERTY_ID") or None, env("NWLEICS_ADDRESS") or None
    if not args.id and not args.address:
        ap.error("set NWLEICS_PROPERTY_ID or NWLEICS_ADDRESS (in .env or the environment), or pass --id/--address")

    c = Client()
    prop_id = args.id
    if not prop_id:
        prop_id, label = find_property(c, args.address)
        print(f"Using {prop_id}: {label}", file=sys.stderr)
    location = set_location(c, prop_id)

    now = dt.datetime.now().astimezone()
    snap = {
        "fetched_at": now.isoformat(timespec="seconds"),
        "property_id": prop_id,
        "location": location,
        "radius_km": args.radius,
        "home": parse_home(c.text("/"), now.date()),
        "layers": fetch_layers(c, args.radius, args.max_per_layer),
    }

    args.out.mkdir(parents=True, exist_ok=True)
    latest = args.out / "latest.json"
    prev = json.loads(latest.read_text()) if latest.exists() else None
    if prev and prev.get("property_id") != prop_id:
        prev = None
    new = diff_new(prev, snap)
    snap["new_since_previous"] = new

    body = json.dumps(snap, indent=2, ensure_ascii=False)
    (args.out / f"{now.date().isoformat()}.json").write_text(body)
    latest.write_text(body)
    has_map = write_map(snap, args.out / "map.html")

    if not args.quiet:
        print(summarise(snap, new))
        print(f"\nSaved to {args.out}" + (f"  (map: {args.out / 'map.html'})" if has_map else ""))


if __name__ == "__main__":
    main()
