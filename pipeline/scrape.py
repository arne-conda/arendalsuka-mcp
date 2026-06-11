#!/usr/bin/env python3
"""Scrape Arendalsuka event pages.

Reads the sitemap, diffs against the local HTML cache, and fetches
new/changed pages politely (default 1 req/s). Idempotent: re-running
only fetches what is missing unless --force.

Usage:
    python scrape.py [--limit N] [--force] [--rate 1.0]
"""
import argparse
import hashlib
import json
import pathlib
import re
import sys
import time

import requests

BASE = "https://www.arendalsuka.no"
SITEMAP_INDEX = f"{BASE}/sitemaps-1-sitemap.xml"
UA = (
    "arendalsuka-mcp/0.1 (+https://github.com/arne-conda/arendalsuka-mcp; "
    "unofficial program guide; contact: see repo)"
)
ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "html"
STATE = ROOT / "data" / "scrape_state.json"

session = requests.Session()
session.headers["User-Agent"] = UA


def get_event_urls() -> list[str]:
    r = session.get(SITEMAP_INDEX, timeout=30)
    r.raise_for_status()
    section_maps = re.findall(r"<loc>([^<]*section-events[^<]*)</loc>", r.text)
    urls = []
    for sm in section_maps:
        r = session.get(sm, timeout=30)
        r.raise_for_status()
        urls += re.findall(r"<loc>([^<]+)</loc>", r.text)
        time.sleep(0.5)
    # keep only event pages
    return sorted(u for u in urls if "/program/" in u)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="max pages to fetch (0 = all)")
    ap.add_argument("--force", action="store_true", help="refetch everything")
    ap.add_argument("--rate", type=float, default=1.0, help="requests per second")
    args = ap.parse_args()

    CACHE.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text()) if STATE.exists() else {}

    urls = get_event_urls()
    print(f"sitemap: {len(urls)} event urls")

    pending = []
    for u in urls:
        slug = u.rstrip("/").rsplit("/", 1)[-1]
        if args.force or not (CACHE / f"{slug}.html").exists():
            pending.append((slug, u))
    if args.limit:
        pending = pending[: args.limit]
    print(f"to fetch: {len(pending)}")

    ok = err = 0
    for i, (slug, u) in enumerate(pending, 1):
        try:
            r = session.get(u, timeout=30)
            if r.status_code == 200:
                (CACHE / f"{slug}.html").write_text(r.text)
                state[slug] = {
                    "url": u,
                    "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                    "sha256": hashlib.sha256(r.text.encode()).hexdigest(),
                }
                ok += 1
            else:
                print(f"  {r.status_code} {u}", file=sys.stderr)
                err += 1
        except requests.RequestException as e:
            print(f"  ERR {u}: {e}", file=sys.stderr)
            err += 1
        if i % 100 == 0:
            print(f"  {i}/{len(pending)} (ok={ok} err={err})")
            STATE.write_text(json.dumps(state, indent=1))
        time.sleep(1.0 / args.rate)

    STATE.write_text(json.dumps(state, indent=1))
    print(f"done: ok={ok} err={err} cached_total={len(list(CACHE.glob('*.html')))}")


if __name__ == "__main__":
    main()
