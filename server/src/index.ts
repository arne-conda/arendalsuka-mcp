/**
 * Arendalsuka MCP — public, read-only, stateless MCP server.
 *
 * Implements MCP Streamable HTTP transport (stateless mode) by hand:
 * no sessions, no SSE, every POST is an independent JSON-RPC exchange.
 * That keeps the attack surface minimal and every response cacheable.
 */

export interface Env {
  DB: D1Database;
  VEC: VectorizeIndex;
  AI: Ai;
}

const PROTOCOL_VERSION = "2025-06-18";
const MAX_LIMIT = 50;
const VALID_DAYS = ["2026-08-10", "2026-08-11", "2026-08-12", "2026-08-13", "2026-08-14"];

const SERVER_INFO = {
  name: "arendalsuka-mcp",
  title: "Arendalsuka 2026 program (unofficial)",
  version: "0.1.0",
};

const INSTRUCTIONS = `Unofficial search index for the Arendalsuka 2026 program (Arendal, Norway, 10-14 August 2026, ~2000 events).
Event content is in Norwegian; semantic search works in any language.
Valid days: 2026-08-10 (Mandag) through 2026-08-14 (Fredag).
Use list_topics to discover valid topic filter values before filtering.
Always cite the source_url when presenting an event, and tell users to verify
times on arendalsuka.no - the program changes up until the festival.`;

// ---------------------------------------------------------------------------
// Tool definitions (JSON Schema)
// ---------------------------------------------------------------------------

const TOOLS = [
  {
    name: "search_events",
    description:
      "Semantic + keyword search across all Arendalsuka events. Best first stop for any topical query (e.g. 'defence tech and AI', 'havvind', 'kommunal beredskap'). Returns compact event summaries.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Search query, any language" },
        day: { type: "string", enum: VALID_DAYS, description: "Optional ISO date filter" },
        topic: { type: "string", description: "Optional taxonomy topic id (see list_topics)" },
        limit: { type: "number", description: "Max results, default 10, max 50" },
      },
      required: ["query"],
    },
  },
  {
    name: "list_events",
    description:
      "Deterministic filtered list of events by day and optional topic/venue/organizer/format. Use for exhaustive lists ('all defence events on Tuesday').",
    inputSchema: {
      type: "object",
      properties: {
        day: { type: "string", enum: VALID_DAYS },
        topic: { type: "string", description: "Taxonomy topic id (see list_topics)" },
        venue: { type: "string", description: "Venue name (exact, see list_venues)" },
        organizer: { type: "string", description: "Organizer name substring" },
        event_type: { type: "string", description: "e.g. Debatt, Samtale, Seminar" },
        limit: { type: "number", description: "Max results, default 25, max 50" },
      },
      required: ["day"],
    },
  },
  {
    name: "get_event",
    description: "Full details for one event by slug: description, speakers, venue, times, accessibility.",
    inputSchema: {
      type: "object",
      properties: { slug: { type: "string", description: "Event slug from search results" } },
      required: ["slug"],
    },
  },
  {
    name: "search_speakers",
    description:
      "Find speakers by name, organisation or role across all events. Use for 'is anyone from Equinor speaking?' or 'which events does Jonas Gahr Støre appear at?'.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Name, organisation or role substring" },
        limit: { type: "number", description: "Max results, default 20, max 50" },
      },
      required: ["query"],
    },
  },
  {
    name: "get_day_overview",
    description: "Counts of events per topic, venue and hour for one day. Gives a map of the day before drilling in.",
    inputSchema: {
      type: "object",
      properties: { day: { type: "string", enum: VALID_DAYS } },
      required: ["day"],
    },
  },
  {
    name: "list_topics",
    description: "All taxonomy topic ids with event counts. Call before filtering by topic.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "list_venues",
    description: "All venues with address and event counts.",
    inputSchema: { type: "object", properties: {} },
  },
];

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function clampLimit(v: unknown, dflt: number): number {
  const n = typeof v === "number" && Number.isFinite(v) ? Math.floor(v) : dflt;
  return Math.max(1, Math.min(n, MAX_LIMIT));
}

function str(v: unknown, maxLen = 200): string | null {
  if (typeof v !== "string") return null;
  const s = v.trim().slice(0, maxLen);
  return s.length ? s : null;
}

interface EventRow {
  slug: string;
  title: string;
  summary_en: string | null;
  organizer: string | null;
  event_type: string | null;
  day: string | null;
  weekday: string | null;
  start_time: string | null;
  end_time: string | null;
  venue: string | null;
  venue_room: string | null;
  venue_address: string | null;
  topics: string | null;
  themes: string | null;
  source_url: string;
}

function compact(r: EventRow) {
  return {
    slug: r.slug,
    title: r.title,
    summary_en: r.summary_en,
    organizer: r.organizer,
    event_type: r.event_type,
    day: r.day,
    weekday: r.weekday,
    time: r.start_time ? `${r.start_time}-${r.end_time ?? "?"}` : null,
    venue: r.venue,
    topics: r.topics ? JSON.parse(r.topics) : [],
    source_url: r.source_url,
  };
}

const COMPACT_COLS = `slug, title, summary_en, organizer, event_type, day, weekday,
  start_time, end_time, venue, venue_room, venue_address, topics, themes, source_url`;

// ---------------------------------------------------------------------------
// Tool implementations
// ---------------------------------------------------------------------------

async function searchEvents(env: Env, args: Record<string, unknown>) {
  const query = str(args.query, 300);
  if (!query) throw new Error("query is required");
  const day = VALID_DAYS.includes(args.day as string) ? (args.day as string) : null;
  const topic = str(args.topic, 60);
  const limit = clampLimit(args.limit, 10);

  // 1. semantic: embed query, fetch generous topK, post-filter
  const scores = new Map<string, number>();
  try {
    const emb = (await env.AI.run("@cf/baai/bge-m3", { text: [query] })) as {
      data: number[][];
    };
    const vec = await env.VEC.query(emb.data[0], { topK: 30, returnMetadata: "indexed" });
    for (const m of vec.matches) {
      const slug = (m.metadata as Record<string, string>)?.slug ?? m.id;
      scores.set(slug, m.score);
    }
  } catch {
    // embedding/vector outage -> fall through to keyword only
  }

  // 2. keyword: FTS5 (quote tokens to avoid FTS syntax injection)
  const ftsQuery = query
    .split(/\s+/)
    .filter((t) => t.length > 1)
    .slice(0, 8)
    .map((t) => `"${t.replaceAll('"', "")}"`)
    .join(" OR ");
  if (ftsQuery) {
    const fts = await env.DB.prepare(
      `SELECT slug, rank FROM events_fts WHERE events_fts MATCH ? ORDER BY rank LIMIT 30`
    )
      .bind(ftsQuery)
      .all<{ slug: string; rank: number }>();
    for (const r of fts.results) {
      // rank is negative (better = lower); convert to a small bonus
      scores.set(r.slug, (scores.get(r.slug) ?? 0) + 0.3);
    }
  }

  if (scores.size === 0) return { results: [], hint: "No matches. Try broader or Norwegian terms." };

  const slugs = [...scores.keys()];
  const placeholders = slugs.map(() => "?").join(",");
  const conds = [`slug IN (${placeholders})`];
  const binds: unknown[] = [...slugs];
  if (day) { conds.push("day = ?"); binds.push(day); }
  if (topic) { conds.push("topics LIKE ?"); binds.push(`%"${topic}"%`); }

  const rows = await env.DB.prepare(
    `SELECT ${COMPACT_COLS} FROM events WHERE ${conds.join(" AND ")}`
  )
    .bind(...binds)
    .all<EventRow>();

  const ranked = rows.results
    .sort((a, b) => (scores.get(b.slug) ?? 0) - (scores.get(a.slug) ?? 0))
    .slice(0, limit)
    .map(compact);
  return { results: ranked, total_candidates: scores.size };
}

async function listEvents(env: Env, args: Record<string, unknown>) {
  const day = args.day as string;
  if (!VALID_DAYS.includes(day)) throw new Error(`day must be one of ${VALID_DAYS.join(", ")}`);
  const limit = clampLimit(args.limit, 25);

  const conds = ["day = ?"];
  const binds: unknown[] = [day];
  const topic = str(args.topic, 60);
  const venue = str(args.venue);
  const organizer = str(args.organizer);
  const eventType = str(args.event_type, 60);
  if (topic) { conds.push("topics LIKE ?"); binds.push(`%"${topic}"%`); }
  if (venue) { conds.push("venue = ?"); binds.push(venue); }
  if (organizer) { conds.push("organizer LIKE ?"); binds.push(`%${organizer}%`); }
  if (eventType) { conds.push("event_type = ?"); binds.push(eventType); }

  const rows = await env.DB.prepare(
    `SELECT ${COMPACT_COLS} FROM events WHERE ${conds.join(" AND ")}
     ORDER BY start_time LIMIT ?`
  )
    .bind(...binds, limit)
    .all<EventRow>();
  return { results: rows.results.map(compact), count: rows.results.length };
}

async function getEvent(env: Env, args: Record<string, unknown>) {
  const slug = str(args.slug, 200);
  if (!slug || !/^[a-z0-9-]+$/.test(slug)) throw new Error("invalid slug");
  const ev = await env.DB.prepare("SELECT * FROM events WHERE slug = ?")
    .bind(slug)
    .first<Record<string, unknown>>();
  if (!ev) return { error: "not_found", hint: "Use search_events to find valid slugs." };
  const speakers = await env.DB.prepare(
    "SELECT name, role, org, label FROM speakers WHERE event_slug = ?"
  )
    .bind(slug)
    .all();
  for (const k of ["themes", "tags", "topics", "audiences"]) {
    if (typeof ev[k] === "string") ev[k] = JSON.parse(ev[k] as string);
  }
  delete ev.content_hash;
  return { ...ev, speakers: speakers.results };
}

async function searchSpeakers(env: Env, args: Record<string, unknown>) {
  const query = str(args.query, 120);
  if (!query) throw new Error("query is required");
  const limit = clampLimit(args.limit, 20);
  const like = `%${query.replaceAll("%", "").replaceAll("_", "")}%`;
  const rows = await env.DB.prepare(
    `SELECT s.name, s.role, s.org, e.slug, e.title, e.day, e.start_time, e.venue, e.source_url
     FROM speakers s JOIN events e ON e.slug = s.event_slug
     WHERE s.name LIKE ? OR s.org LIKE ? OR s.role LIKE ?
     ORDER BY s.name, e.day, e.start_time LIMIT ?`
  )
    .bind(like, like, like, limit)
    .all();
  return { results: rows.results, count: rows.results.length };
}

async function getDayOverview(env: Env, args: Record<string, unknown>) {
  const day = args.day as string;
  if (!VALID_DAYS.includes(day)) throw new Error(`day must be one of ${VALID_DAYS.join(", ")}`);
  const [total, byHour, byVenue, byType] = await Promise.all([
    env.DB.prepare("SELECT COUNT(*) n FROM events WHERE day = ?").bind(day).first<{ n: number }>(),
    env.DB.prepare(
      `SELECT substr(start_time,1,2) hour, COUNT(*) n FROM events
       WHERE day = ? AND start_time IS NOT NULL GROUP BY 1 ORDER BY 1`
    ).bind(day).all(),
    env.DB.prepare(
      `SELECT venue, COUNT(*) n FROM events WHERE day = ? AND venue IS NOT NULL
       GROUP BY venue ORDER BY n DESC LIMIT 25`
    ).bind(day).all(),
    env.DB.prepare(
      `SELECT event_type, COUNT(*) n FROM events WHERE day = ? GROUP BY 1 ORDER BY n DESC`
    ).bind(day).all(),
  ]);
  return {
    day,
    total_events: total?.n ?? 0,
    by_hour: byHour.results,
    top_venues: byVenue.results,
    by_type: byType.results,
  };
}

async function listTopics(env: Env) {
  const rows = await env.DB.prepare(
    `SELECT j.value topic, COUNT(*) n
     FROM events, json_each(events.topics) j GROUP BY 1 ORDER BY n DESC`
  ).all();
  return { topics: rows.results };
}

async function listVenues(env: Env) {
  const rows = await env.DB.prepare(
    `SELECT venue, venue_address, COUNT(*) n FROM events WHERE venue IS NOT NULL
     GROUP BY venue ORDER BY n DESC LIMIT 100`
  ).all();
  return { venues: rows.results };
}

async function callTool(env: Env, name: string, args: Record<string, unknown>) {
  switch (name) {
    case "search_events": return searchEvents(env, args);
    case "list_events": return listEvents(env, args);
    case "get_event": return getEvent(env, args);
    case "search_speakers": return searchSpeakers(env, args);
    case "get_day_overview": return getDayOverview(env, args);
    case "list_topics": return listTopics(env);
    case "list_venues": return listVenues(env);
    default: throw new Error(`unknown tool: ${name}`);
  }
}

// ---------------------------------------------------------------------------
// JSON-RPC / MCP plumbing
// ---------------------------------------------------------------------------

type RpcId = string | number | null;

function rpcResult(id: RpcId, result: unknown) {
  return { jsonrpc: "2.0", id, result };
}
function rpcError(id: RpcId, code: number, message: string) {
  return { jsonrpc: "2.0", id, error: { code, message } };
}

async function handleRpc(env: Env, msg: Record<string, unknown>): Promise<unknown | null> {
  const id = (msg.id ?? null) as RpcId;
  const method = msg.method as string;

  // notifications (no id) -> no response
  if (msg.id === undefined && typeof method === "string" && method.startsWith("notifications/")) {
    return null;
  }

  switch (method) {
    case "initialize":
      return rpcResult(id, {
        protocolVersion: PROTOCOL_VERSION,
        capabilities: { tools: {} },
        serverInfo: SERVER_INFO,
        instructions: INSTRUCTIONS,
      });
    case "ping":
      return rpcResult(id, {});
    case "tools/list":
      return rpcResult(id, { tools: TOOLS });
    case "tools/call": {
      const params = (msg.params ?? {}) as { name?: string; arguments?: Record<string, unknown> };
      try {
        const out = await callTool(env, params.name ?? "", params.arguments ?? {});
        return rpcResult(id, {
          content: [{ type: "text", text: JSON.stringify(out) }],
          isError: false,
        });
      } catch (e) {
        return rpcResult(id, {
          content: [{ type: "text", text: `Error: ${(e as Error).message}` }],
          isError: true,
        });
      }
    }
    default:
      return rpcError(id, -32601, `Method not found: ${method}`);
  }
}

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version",
};

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    if (url.pathname === "/" || url.pathname === "/health") {
      return new Response(
        JSON.stringify({ ok: true, server: SERVER_INFO.name, endpoint: "/mcp" }),
        { headers: { "content-type": "application/json", ...CORS_HEADERS } }
      );
    }

    if (url.pathname !== "/mcp") {
      return new Response("Not found", { status: 404 });
    }

    // Stateless mode: no SSE stream to offer on GET
    if (request.method === "GET") {
      return new Response("Method Not Allowed", { status: 405, headers: CORS_HEADERS });
    }
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405, headers: CORS_HEADERS });
    }

    let body: unknown;
    try {
      body = await request.json();
    } catch {
      return new Response(JSON.stringify(rpcError(null, -32700, "Parse error")), {
        status: 400,
        headers: { "content-type": "application/json", ...CORS_HEADERS },
      });
    }

    const messages = Array.isArray(body) ? body : [body];
    if (messages.length > 10) {
      return new Response(JSON.stringify(rpcError(null, -32600, "Batch too large")), {
        status: 400,
        headers: { "content-type": "application/json", ...CORS_HEADERS },
      });
    }

    const responses = (
      await Promise.all(messages.map((m) => handleRpc(env, m as Record<string, unknown>)))
    ).filter((r) => r !== null);

    if (responses.length === 0) {
      return new Response(null, { status: 202, headers: CORS_HEADERS });
    }
    const payload = Array.isArray(body) ? responses : responses[0];
    return new Response(JSON.stringify(payload), {
      headers: { "content-type": "application/json", ...CORS_HEADERS },
    });
  },
};
