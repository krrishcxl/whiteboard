# Whiteboard AI — Technical Specification

## Overview

A collaborative drawing tool usable by humans and AI agents alike. The system exposes a persistent whiteboard surface where strokes, shapes, text, and images are recorded as an ordered event log. Any client (human browser, AI agent, CLI) interacts through the same HTTP + WebSocket API.

---

## System Architecture

```
┌─────────────────────────────────────────────┐
│                  Clients                    │
│  Browser UI  │  AI Agent  │  CLI / Script  │
└──────┬───────┴─────┬──────┴───────┬─────────┘
       │  WebSocket  │   REST API   │
       └─────────────┼──────────────┘
                     │
         ┌───────────▼────────────┐
         │    Whiteboard Server   │
         │  ┌──────────────────┐  │
         │  │  Session Manager │  │
         │  │  Event Bus       │  │
         │  │  Change Log      │  │
         │  └──────────────────┘  │
         └───────────┬────────────┘
                     │
         ┌───────────▼────────────┐
         │      Storage Layer     │
         │  Whiteboard Store      │
         │  Event Log Store       │
         └────────────────────────┘
```

---

## Core Concepts

### Whiteboard
A named, persistent canvas. Each whiteboard has:
- A unique ID and optional human-readable slug.
- An infinite 2-D coordinate space (origin `[0, 0]`, coordinates are floats).
- An ordered, append-only **event log** that records every mutation.
- A **snapshot** (materialized current state) rebuilt from the log on demand.

### Event
Every mutation to a whiteboard is an event. Events are immutable once written.

```
Event {
  seq       : uint64          // monotonically increasing per whiteboard
  id        : uuid
  ts        : ISO-8601 UTC
  client_id : string          // who produced it
  type      : EventType
  payload   : object          // type-specific data
}
```

### Element
A drawing primitive stored on the canvas. Elements have a stable `element_id` (UUID). Their state at any point in time is derived by replaying relevant events.

---

## Data Models

### Whiteboard Record
```
Whiteboard {
  id          : uuid
  slug        : string (unique, URL-safe)
  title       : string
  created_at  : timestamp
  updated_at  : timestamp
  owner_id    : string | null
  visibility  : "private" | "public" | "link-shared"
  link_role   : "viewer" | "commenter" | "editor"  // for people without a role of their own, unless private
  metadata    : object  // arbitrary key-value
}
```

### Element Types

| Type       | Key Fields |
|------------|------------|
| `stroke`   | points: `[x, y][]`, color, width, opacity, tool (`pen`/`marker`; `eraser` is white paint from older versions) |
| `shape`    | kind: `rect`/`ellipse`/`line`/`arrow`/`polygon`, x, y, w, h, style |
| `text`     | x, y, content, font, size, color, bold, italic |
| `image`    | x, y, w, h, opacity, image (id from `POST /whiteboards/:id/images`) |
| `group`    | element_ids: uuid[] |
| `frame`    | x, y, w, h, label — logical grouping / slide |

### Event Types

| EventType          | Description |
|--------------------|-------------|
| `element.create`   | New element added; payload = full element definition |
| `element.update`   | Partial update to an existing element (patch semantics) |
| `element.delete`   | Soft-delete an element |
| `element.move`     | Translate one or more elements by dx, dy |
| `element.reorder`  | Change z-index of elements |
| `canvas.pan`       | Informational viewport change (not persisted in snapshot) |
| `canvas.resize`    | Viewport size hint |
| `whiteboard.update`| Metadata change (title, visibility) |
| `cursor.move`      | Real-time cursor broadcast (never persisted) |

---

## Whiteboard Server API

Base URL: `https://<host>/api/v1`

### Authentication

All requests require a bearer token:
```
Authorization: Bearer <token>
```

Tokens are issued for an account (`POST /auth/token` with `username` and `password`) and expire after 30 days. `client_id` on events is the account's id. There is no anonymous access.

---

### Whiteboard Management

#### `POST /whiteboards`
Create a new whiteboard.

**Request body:**
```json
{
  "title": "My Board",
  "slug": "my-board",          // optional, auto-generated if omitted
  "visibility": "private",
  "metadata": {}
}
```

**Response `201`:**
```json
{
  "id": "wb_01HXZ...",
  "slug": "my-board",
  "title": "My Board",
  "created_at": "2026-05-12T10:00:00Z",
  "updated_at": "2026-05-12T10:00:00Z",
  "visibility": "private",
  "metadata": {}
}
```

---

#### `GET /whiteboards`
List whiteboards accessible to the caller. Supports pagination.

**Query params:**
| Param  | Type    | Default | Description |
|--------|---------|---------|-------------|
| `page` | int     | 1       | Page number |
| `per_page` | int | 20    | Items per page (max 100) |
| `sort` | string  | `updated_at:desc` | Sort field and direction |
| `scope` | string | `all`   | `mine`, `shared` (boards you were added to, public ones, and link-shared ones you have opened) or `all` |
| `q`    | string  |         | Only boards whose title contains this text |

Each item also has `owner_name`.

**Response `200`:**
```json
{
  "data": [ ...Whiteboard ],
  "pagination": { "page": 1, "per_page": 20, "total": 42, "total_pages": 3 }
}
```

---

#### `GET /whiteboards/:id`
Load a whiteboard by ID or slug.

**Response `200`:** Whiteboard object.

---

#### `PATCH /whiteboards/:id`
Update metadata (title, slug, visibility, metadata).

---

#### `DELETE /whiteboards/:id`
Soft-delete a whiteboard. Returns `204`.

---

### Snapshot (Current Canvas State)

#### `GET /whiteboards/:id/snapshot`
Returns the fully materialized current state of the canvas.

**Response `200`:**
```json
{
  "whiteboard_id": "wb_01HXZ...",
  "seq": 1042,
  "snapshot_at": "2026-05-12T10:05:00Z",
  "elements": [
    {
      "element_id": "el_...",
      "type": "stroke",
      "created_at": "...",
      "updated_at": "...",
      "deleted": false,
      "z_index": 1,
      "data": { "points": [[10,20],[15,25]], "color": "#000", "width": 2 }
    }
  ]
}
```

---

### Event Log (Change History)

#### `GET /whiteboards/:id/events`
Retrieve events (changes) from the log.

**Query params:**
| Param      | Type   | Default | Description |
|------------|--------|---------|-------------|
| `since_seq`| uint64 | —       | Return events with `seq > since_seq` |
| `since`    | ISO-8601 | —     | Return events with `ts >= since` |
| `until_seq`| uint64 | —       | Upper bound (inclusive) |
| `until`    | ISO-8601 | —     | Upper bound timestamp |
| `types`    | string | all     | Comma-separated EventType filter |
| `client_id`| string | all     | Filter by author |
| `limit`    | int    | 100     | Max events returned (max 1000) |
| `cursor`   | string | —       | Opaque pagination cursor |

`since_seq` and `since` are mutually exclusive; `since_seq` takes precedence.

**Response `200`:**
```json
{
  "whiteboard_id": "wb_01HXZ...",
  "events": [
    {
      "seq": 1001,
      "id": "evt_...",
      "ts": "2026-05-12T10:01:00Z",
      "client_id": "agent-gpt4",
      "type": "element.create",
      "payload": { ... }
    }
  ],
  "next_cursor": "cursor_opaque_string",
  "has_more": true
}
```

**Polling pattern for AI agents:**
```
GET /whiteboards/:id/events?since_seq=<last_known_seq>&limit=1000
```
Store the max `seq` from the response and repeat.

---

#### `POST /whiteboards/:id/events`
Append one or more events (draw / modify the canvas).

**Request body:**
```json
{
  "events": [
    {
      "type": "element.create",
      "payload": {
        "element_id": "el_...",   // client-generated UUID
        "type": "stroke",
        "z_index": 10,
        "data": {
          "points": [[0,0],[10,10],[20,5]],
          "color": "#ff0000",
          "width": 3,
          "opacity": 1.0,
          "tool": "pen"
        }
      }
    }
  ]
}
```

Events in a single request are written atomically and receive contiguous `seq` values.

**Response `201`:**
```json
{
  "accepted": [
    { "client_event_id": "el_...", "seq": 1043, "id": "evt_..." }
  ]
}
```

**Conflict handling:** If two clients write to the same `element_id` concurrently, the server applies last-write-wins per field. Clients should treat their local state as optimistic and reconcile against server events.

---

### Real-Time: WebSocket

#### `WS /whiteboards/:id/ws`

After upgrade, the server streams new events to the client in real-time. The client may also push events over the socket (same schema as `POST /events`).

**Handshake message (client → server):**
```json
{ "type": "subscribe", "since_seq": 1042 }
```
Server replays missed events, then pushes live.

**Broadcast message (server → client):**
```json
{ "type": "event", "event": { ...Event } }
```

**Cursor broadcast (ephemeral, never persisted):**
```json
{ "type": "cursor.move", "client_id": "...", "x": 120.5, "y": 88.3 }
```

Heartbeat: server sends `{ "type": "ping" }` every 30 s; client must reply `{ "type": "pong" }` within 10 s or be disconnected.

---

## Drawing API for AI Agents

AI agents interact exclusively via the REST/WebSocket API. Suggested workflow:

1. **Load or create a board:** `POST /whiteboards` or `GET /whiteboards/:id`.
2. **Read current state:** `GET /whiteboards/:id/snapshot`.
3. **Subscribe to changes:** open WebSocket with `since_seq` = snapshot `seq`.
4. **Draw:** `POST /whiteboards/:id/events` with `element.create` / `element.update`.
5. **Poll for human changes:** track `last_seq`; call `GET /events?since_seq=<last_seq>` periodically or rely on WebSocket push.

### Convenience: Batch Draw

To draw multiple elements in one round-trip, include up to **500 events** in a single `POST /events` body.

---

## Storage Layer

### Event Log Store
- Append-only table indexed by `(whiteboard_id, seq)`.
- `seq` is a per-whiteboard monotonic counter (CAS increment on write).
- Supports range queries: `seq > X`, `ts BETWEEN a AND b`.

### Snapshot Store
- Maintained asynchronously by an **event processor** that tails the log.
- Snapshot is a JSON document keyed by `whiteboard_id`.
- On read, serve cached snapshot + any events with `seq > snapshot_seq` applied in memory.

### Suggested backing stores
| Concern        | Option A              | Option B         |
|----------------|-----------------------|------------------|
| Event log      | PostgreSQL (JSONB)    | DynamoDB         |
| Snapshot       | PostgreSQL (JSONB)    | S3 + cache       |
| Real-time bus  | Redis Pub/Sub         | Kafka            |
| Binary assets  | S3 / object store     | —                |

---

## Error Responses

All errors follow:
```json
{
  "error": {
    "code": "NOT_FOUND",
    "message": "Whiteboard wb_xyz does not exist.",
    "details": {}
  }
}
```

| HTTP | Code | Meaning |
|------|------|---------|
| 400 | `INVALID_REQUEST` | Bad payload schema |
| 401 | `UNAUTHORIZED` | Missing or invalid token |
| 403 | `FORBIDDEN` | Insufficient permissions |
| 404 | `NOT_FOUND` | Resource not found |
| 409 | `CONFLICT` | Concurrent write conflict (retry advised) |
| 422 | `UNPROCESSABLE` | Valid schema but business rule violation |
| 429 | `RATE_LIMITED` | Too many requests |
| 500 | `INTERNAL_ERROR` | Server fault |

---

## Rate Limits

| Endpoint group           | Limit |
|--------------------------|-------|
| `POST /events`           | 200 req/s per whiteboard |
| `GET /events`            | 60 req/min per client |
| `POST /whiteboards`      | 10 req/min per client |
| WebSocket messages (in)  | 100 msg/s per connection |

---

## Versioning

API version is in the URL (`/api/v1`). Breaking changes increment the version. The server supports two versions simultaneously; older version is sunset after 6 months with advance notice.

---

## Open Questions / Future Work

- **Permissions model:** per-whiteboard ACLs (read/write/admin per user or team).
- **Undo/redo:** client-side via event reversal or server-side inverse events.
- **PDF export:** add `format=pdf` to `GET /whiteboards/:id/export` (PNG and SVG are implemented).
- **Templates:** pre-populated starting states.
- **AI agent registry:** named agents with per-agent rate limits and audit trail.
- **Webhooks:** `POST` to caller URL on new events matching a filter.
