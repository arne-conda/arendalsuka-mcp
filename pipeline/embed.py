#!/usr/bin/env python3
"""Embed events with Workers AI bge-m3 and write Vectorize NDJSON.

Requires CF_ACCOUNT_ID and CF_API_TOKEN (Workers AI permission) in env.
Apply with:
    npx wrangler vectorize insert arendalsuka-events --file=../data/vectors.ndjson

Idempotent via data/embed_state.json (content_hash per slug).

Usage:
    python embed.py [--limit N]
"""
import argparse
import hashlib
import json
import os
import pathlib
import sys
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parent.parent
EVENTS = ROOT / "data" / "enriched.json"
OUT = ROOT / "data" / "vectors.ndjson"
STATE = ROOT / "data" / "embed_state.json"
MODEL = "@cf/baai/bge-m3"
BATCH = 20


def embed_texts(texts: list[str], account: str, token: str) -> list[list[float]]:
    r = requests.post(
        f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{MODEL}",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": texts},
        timeout=120,
    )
    r.raise_for_status()
    data = r.json()
    if not data.get("success"):
        raise RuntimeError(data.get("errors"))
    return data["result"]["data"]


MAX_ID = 64  # Vectorize limit


def vec_id(slug: str) -> str:
    """Deterministic ID that fits Vectorize 64-byte limit."""
    if len(slug.encode()) <= MAX_ID:
        return slug
    h = hashlib.sha256(slug.encode()).hexdigest()[:8]
    return slug[: MAX_ID - 9] + "-" + h


def doc_text(e: dict) -> str:
    parts = [
        e.get("title") or "",
        e.get("summary_en") or "",
        "Arrangør: " + (e.get("organizer") or ""),
        " ".join((e.get("themes") or []) + (e.get("tags") or []) + (e.get("topics") or [])),
        "; ".join(
            f"{s.get('name')} {s.get('role') or ''} {s.get('org') or ''}"
            for s in (e.get("speakers") or [])
        ),
        (e.get("description") or "")[:4000],
    ]
    return "\n".join(p for p in parts if p)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    account = os.environ.get("CF_ACCOUNT_ID")
    token = os.environ.get("CF_API_TOKEN")
    if not account or not token:
        sys.exit("CF_ACCOUNT_ID / CF_API_TOKEN not set")

    events = json.loads(EVENTS.read_text())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    todo = [e for e in events if state.get(e["slug"]) != e["content_hash"]]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(events)} events, {len(todo)} to embed")

    out = OUT.open("w")
    done = 0
    for i in range(0, len(todo), BATCH):
        batch = todo[i : i + BATCH]
        vecs = embed_texts([doc_text(e) for e in batch], account, token)
        for e, v in zip(batch, vecs):
            out.write(json.dumps({
                "id": vec_id(e["slug"]),
                "values": v,
                "metadata": {"day": e.get("day") or "", "slug": e["slug"]},
            }) + "\n")
            state[e["slug"]] = e["content_hash"]
            done += 1
        print(f"  {done}/{len(todo)}")
        time.sleep(0.5)
    out.close()
    STATE.write_text(json.dumps(state, indent=1))
    print(f"wrote {OUT} ({done} vectors)")


if __name__ == "__main__":
    main()
