#!/usr/bin/env python3
"""Generate D1 load SQL from data/enriched.json.

Writes data/d1_load.sql with parameter-free INSERT statements (values are
SQL-escaped). Apply with:
    npx wrangler d1 execute arendalsuka --remote --file=../data/d1_load.sql

Usage:
    python load.py [--src data/enriched.json]
"""
import argparse
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "d1_load.sql"


def q(v) -> str:
    """SQL-quote a value."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, dict)):
        v = json.dumps(v, ensure_ascii=False)
    return "'" + str(v).replace("'", "''") + "'"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(ROOT / "data" / "enriched.json"))
    args = ap.parse_args()

    events = json.loads(pathlib.Path(args.src).read_text())
    lines = ["DELETE FROM speakers;", "DELETE FROM events;", "DELETE FROM events_fts;"]

    for e in events:
        speaker_text = " ".join(
            f"{s.get('name','')} {s.get('role') or ''} {s.get('org') or ''}"
            for s in e.get("speakers") or []
        )
        lines.append(
            "INSERT INTO events (slug,title,description,summary_en,organizer,event_type,"
            "day,weekday,start_time,end_time,venue,venue_room,venue_address,"
            "wheelchair_accessible,registration_required,streamed,"
            "themes,tags,topics,audiences,source_url,content_hash) VALUES ("
            + ",".join(
                q(e.get(k))
                for k in [
                    "slug", "title", "description", "summary_en", "organizer",
                    "event_type", "day", "weekday", "start_time", "end_time",
                    "venue", "venue_room", "venue_address",
                    "wheelchair_accessible", "registration_required", "streamed",
                    "themes", "tags", "topics", "audiences",
                    "source_url", "content_hash",
                ]
            )
            + ");"
        )
        for s in e.get("speakers") or []:
            lines.append(
                "INSERT INTO speakers (event_slug,name,role,org,label) VALUES ("
                + ",".join(q(x) for x in [e["slug"], s.get("name"), s.get("role"), s.get("org"), s.get("label")])
                + ");"
            )
        lines.append(
            "INSERT INTO events_fts (slug,title,description,organizer,tags,speaker_text) VALUES ("
            + ",".join(
                q(x)
                for x in [
                    e["slug"], e.get("title"), e.get("description"), e.get("organizer"),
                    " ".join((e.get("tags") or []) + (e.get("themes") or [])),
                    speaker_text,
                ]
            )
            + ");"
        )

    OUT.write_text("\n".join(lines))
    n_speakers = sum(len(e.get("speakers") or []) for e in events)
    print(f"wrote {OUT}: {len(events)} events, {n_speakers} speakers, {len(lines)} statements")


if __name__ == "__main__":
    main()
