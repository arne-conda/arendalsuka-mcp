#!/usr/bin/env python3
"""Parse cached Arendalsuka event HTML into structured JSON records.

Reads data/html/*.html, writes data/events.json (list of event dicts).
Contact-person email/phone is deliberately NOT extracted (data minimization).

Usage:
    python parse.py [--limit N]
"""
import argparse
import hashlib
import json
import pathlib
import re

from bs4 import BeautifulSoup

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "html"
OUT = ROOT / "data" / "events.json"

MONTHS = {
    "januar": 1, "februar": 2, "mars": 3, "april": 4, "mai": 5, "juni": 6,
    "juli": 7, "august": 8, "september": 9, "oktober": 10, "november": 11,
    "desember": 12,
}
YEAR = 2026


def txt(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)) if el else ""


def parse_event(html: str, slug: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    ev: dict = {"slug": slug, "source_url": f"https://www.arendalsuka.no/program/{slug}"}

    # --- JSON-LD: description + headline -------------------------------
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        for node in data.get("@graph", [data] if isinstance(data, dict) else []):
            if isinstance(node, dict) and node.get("description"):
                ev["description"] = node["description"]
                break

    # --- title ----------------------------------------------------------
    ev["title"] = txt(soup.find("h1"))

    # --- organizer ------------------------------------------------------
    for p in soup.find_all("p"):
        t = txt(p)
        if t.startswith("Arrangeres av"):
            ev["organizer"] = t.removeprefix("Arrangeres av").strip()
            break

    # --- pills: event type (indigo) + themes + free-form tags -----------
    ev["event_type"] = None
    ev["themes"] = []
    ev["tags"] = []
    type_pill = soup.find("span", class_=re.compile(r"bg-indigo-500"))
    header_block = type_pill.find_parent("div") if type_pill else None
    if type_pill:
        ev["event_type"] = txt(type_pill)
    for span in soup.find_all("span", class_=re.compile(r"bg-pink-100")):
        label = txt(span)
        if not label:
            continue
        # skip pills inside related-event cards elsewhere on the page
        if span.find_parent("a") or span.find_parent(attrs={"data-card-subjects": True}):
            continue
        if header_block and header_block in span.parents:
            ev["themes"].append(label)
        else:
            ev["tags"].append(label)

    # --- sidebar: day, time, venue, accessibility -----------------------
    ev["day"] = ev["start_time"] = ev["end_time"] = None
    full = soup.get_text(" ", strip=True)
    m = re.search(
        r"(Mandag|Tirsdag|Onsdag|Torsdag|Fredag|Lørdag|Søndag)\s+(\d{1,2})\.\s*([a-zæøå]+)",
        full,
    )
    if m and m.group(3) in MONTHS:
        ev["day"] = f"{YEAR}-{MONTHS[m.group(3)]:02d}-{int(m.group(2)):02d}"
        ev["weekday"] = m.group(1)
    m = re.search(r"[Kk]l\.?\s*(\d{1,2}[:.]\d{2})\s*[–\-]\s*(\d{1,2}[:.]\d{2})", full)
    if m:
        ev["start_time"] = m.group(1).replace(".", ":")
        ev["end_time"] = m.group(2).replace(".", ":")

    # venue: name is a bare text node beside the map-pin svg; the sibling
    # div.pl-12 holds optional room + address as <p> elements
    ev["venue"] = ev["venue_room"] = ev["venue_address"] = None
    pin = soup.find("path", attrs={"d": re.compile(r"^M6 14\.4853")})
    if pin:
        svg = pin.find_parent("svg")
        row = svg.find_parent("div") if svg else None
        if row is not None:
            name = txt(row).strip()
            ev["venue"] = name or None
            ps = []
            for detail in row.find_next_siblings("div"):
                ps += [txt(p) for p in detail.find_all("p") if txt(p)]
            if len(ps) >= 2:
                ev["venue_room"], ev["venue_address"] = ps[0], ps[-1]
            elif len(ps) == 1:
                ev["venue_address"] = ps[0]

    ev["wheelchair_accessible"] = "Rullestoltilpasset lokale" in full
    ev["registration_required"] = bool(re.search(r"Påmelding|påmelding", full))
    ev["streamed"] = bool(re.search(r"Strømmes|Direktesendes|strømmes", full))

    # --- speakers (Medvirkende) -----------------------------------------
    ev["speakers"] = []
    for h2 in soup.find_all("h2"):
        if txt(h2) == "Medvirkende":
            container = h2.find_next_sibling("div")
            if not container:
                break
            for item in container.find_all("div", recursive=False):
                name_el = item.find("span", class_=re.compile(r"text-lg"))
                name = txt(name_el)
                if not name:
                    continue
                badge = item.find("span", class_=re.compile(r"bg-black-100"))
                role_label = txt(badge) or None  # e.g. "Ordstyrer"
                detail = txt(item.find("p"))
                role, org = None, None
                if detail and "," in detail:
                    role, org = [x.strip() for x in detail.split(",", 1)]
                elif detail:
                    role = detail
                ev["speakers"].append(
                    {"name": name, "role": role, "org": org, "label": role_label}
                )
            break

    ev["content_hash"] = hashlib.sha256(
        json.dumps(ev, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:16]
    return ev


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--src", default=str(CACHE), help="dir with cached html")
    args = ap.parse_args()

    files = sorted(pathlib.Path(args.src).glob("*.html"))
    if args.limit:
        files = files[: args.limit]

    events, errors = [], 0
    for f in files:
        try:
            events.append(parse_event(f.read_text(), f.stem))
        except Exception as e:  # noqa: BLE001 — survey run, report and continue
            print(f"ERR {f.name}: {e}")
            errors += 1

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(events, ensure_ascii=False, indent=1))
    print(f"parsed {len(events)} events ({errors} errors) -> {OUT}")

    # field coverage report
    if events:
        keys = ["title", "description", "organizer", "event_type", "day",
                "start_time", "venue", "venue_address", "themes", "speakers"]
        for k in keys:
            n = sum(1 for e in events if e.get(k))
            print(f"  {k:18} {n}/{len(events)}")


if __name__ == "__main__":
    main()
