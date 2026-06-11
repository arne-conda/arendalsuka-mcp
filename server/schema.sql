-- Arendalsuka MCP — D1 schema
DROP TABLE IF EXISTS events;
DROP TABLE IF EXISTS speakers;
DROP TABLE IF EXISTS events_fts;

CREATE TABLE events (
  slug TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  description TEXT,
  summary_en TEXT,
  organizer TEXT,
  event_type TEXT,
  day TEXT,              -- ISO date 2026-08-10..14
  weekday TEXT,          -- Mandag..Fredag
  start_time TEXT,       -- HH:MM
  end_time TEXT,
  venue TEXT,
  venue_room TEXT,
  venue_address TEXT,
  wheelchair_accessible INTEGER DEFAULT 0,
  registration_required INTEGER DEFAULT 0,
  streamed INTEGER DEFAULT 0,
  themes TEXT,           -- JSON array (official site themes)
  tags TEXT,             -- JSON array (organizer free-form tags)
  topics TEXT,           -- JSON array (our taxonomy ids)
  audiences TEXT,        -- JSON array
  source_url TEXT NOT NULL,
  content_hash TEXT
);

CREATE INDEX idx_events_day ON events(day);
CREATE INDEX idx_events_venue ON events(venue);

CREATE TABLE speakers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_slug TEXT NOT NULL REFERENCES events(slug),
  name TEXT NOT NULL,
  role TEXT,
  org TEXT,
  label TEXT             -- e.g. Ordstyrer
);

CREATE INDEX idx_speakers_event ON speakers(event_slug);
CREATE INDEX idx_speakers_name ON speakers(name);

CREATE VIRTUAL TABLE events_fts USING fts5(
  slug UNINDEXED, title, description, organizer, tags, speaker_text
);
