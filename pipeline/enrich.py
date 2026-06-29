#!/usr/bin/env python3
"""Enrich parsed events with LLM-assigned topics, audience, and an English
one-line summary. Idempotent: skips events whose content_hash is unchanged
in data/enriched.json.

Requires ANTHROPIC_API_KEY in the environment.

Usage:
    python enrich.py [--limit N] [--model claude-haiku-4-5-20251001]
"""
import argparse
import concurrent.futures
import json
import os
import pathlib
import sys
import time

import requests
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
EVENTS = ROOT / "data" / "events.json"
OUT = ROOT / "data" / "enriched.json"
TAXONOMY = pathlib.Path(__file__).parent / "taxonomy.yaml"

API_URL = "https://api.anthropic.com/v1/messages"


def build_system(tax: dict) -> str:
    topic_lines = "\n".join(
        f"- {t['id']}: {t['label']} ({t['hint']})" for t in tax["topics"]
    )
    audiences = ", ".join(tax["audiences"])
    return f"""You classify events from Arendalsuka (Norway's largest political festival) for a public search index.

Topics (choose 1-3, use the id values):
{topic_lines}

Audiences (choose 1-2): {audiences}

Respond with ONLY a JSON object:
{{"topics": ["id", ...], "audiences": ["...", ...], "summary_en": "<one factual English sentence, max 25 words, describing what the event is about>"}}"""


def classify(ev: dict, system: str, model: str, api_key: str) -> dict:
    desc = (ev.get("description") or "")[:2000]
    speakers = "; ".join(
        "{} ({}, {})".format(s["name"], s.get("role") or "", s.get("org") or "")
        for s in (ev.get("speakers") or [])[:8]
    )
    user = (
        f"Title: {ev.get('title')}\n"
        f"Organizer: {ev.get('organizer')}\n"
        f"Type: {ev.get('event_type')}\n"
        f"Official themes: {', '.join(ev.get('themes') or [])}\n"
        f"Organizer tags: {', '.join(ev.get('tags') or [])}\n"
        f"Speakers: {speakers}\n"
        f"Description: {desc}"
    )
    r = requests.post(
        API_URL,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": 300,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        },
        timeout=60,
    )
    r.raise_for_status()
    text = r.json()["content"][0]["text"].strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    return json.loads(text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--model", default="claude-haiku-4-5-20251001")
    args = ap.parse_args()

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        sys.exit("ANTHROPIC_API_KEY not set")

    tax = yaml.safe_load(TAXONOMY.read_text())
    valid_topics = {t["id"] for t in tax["topics"]}
    system = build_system(tax)

    events = json.loads(EVENTS.read_text())
    enriched = {e["slug"]: e for e in json.loads(OUT.read_text())} if OUT.exists() else {}

    todo = [
        e for e in events
        if e["slug"] not in enriched
        or enriched[e["slug"]].get("content_hash") != e["content_hash"]
    ]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(events)} events, {len(todo)} to enrich")

    done = err = 0
    WORKERS = 10

    def _enrich_one(ev):
        cls = classify(ev, system, args.model, api_key)
        ev["topics"] = [t for t in cls.get("topics", []) if t in valid_topics][:3]
        ev["audiences"] = cls.get("audiences", [])[:2]
        ev["summary_en"] = cls.get("summary_en", "")
        return ev

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(_enrich_one, ev): ev for ev in todo}
        for i, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            ev = futures[fut]
            try:
                result = fut.result()
                enriched[result["slug"]] = result
                done += 1
            except Exception as e:  # noqa: BLE001
                print(f"ERR {ev['slug']}: {e}", file=sys.stderr)
                err += 1
            if i % 50 == 0:
                print(f"  {i}/{len(todo)} (ok={done} err={err})")
                OUT.write_text(json.dumps(list(enriched.values()), ensure_ascii=False, indent=1))

    OUT.write_text(json.dumps(list(enriched.values()), ensure_ascii=False, indent=1))
    print(f"done: ok={done} err={err} total={len(enriched)}")


if __name__ == "__main__":
    main()
