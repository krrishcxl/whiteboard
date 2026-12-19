#!/usr/bin/env python3
"""
Whiteboard AI CLI — describe what to draw in plain English.

Usage:
  python -m cli.draw [OPTIONS] ["your drawing prompt"]

If no prompt is given, starts an interactive REPL.
If no board is specified, creates a new one automatically.

Options:
  --board  -b   Board ID or slug
  --url    -u   Whiteboard server URL  (default: http://localhost:8000)
  --model  -m   Model name             (default: gpt-4o)
                  OpenAI:    gpt-4o, gpt-4o-mini, o3, o4-mini …
                  Anthropic: claude-opus-4-7, claude-sonnet-4-6 …
  --verbose -v  Print generated code before running

Provider is inferred from the model name:
  claude-*  →  Anthropic  (requires ANTHROPIC_API_KEY)
  anything else  →  OpenAI  (requires OPENAI_API_KEY)
"""
from __future__ import annotations

import argparse
import builtins
import colorsys
import getpass
import json
import math
import os
import random
import re
import sys
import traceback
import uuid
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

import requests

# ─── Config ──────────────────────────────────────────────────────────────────
_DEFAULT_SERVER = os.getenv("WB_URL", "http://localhost:8000")
_DEFAULT_MODEL  = os.getenv("WB_MODEL", "gpt-4o")
_user_id: str = ""  # set after signing in

_SERVER: str = _DEFAULT_SERVER
_API:    str = _DEFAULT_SERVER + "/api/v1"


def _provider(model: str) -> str:
    """Return 'anthropic' for claude-* models, 'openai' for everything else."""
    return "anthropic" if model.startswith("claude-") else "openai"


# ─── System prompt ────────────────────────────────────────────────────────────
_SYSTEM = """\
You are an AI artist that draws on a collaborative whiteboard by writing Python code.
Given a drawing request in plain English, respond with ONLY raw Python code
(no markdown fences, no explanation, just the code).
The code will be exec'd in a namespace that already has the following variables and
modules — do NOT redefine or re-import them:

  API      : str   — REST API base URL, e.g. "http://localhost:8000/api/v1"
  BOARD_ID : str   — target whiteboard ID
  TOKEN    : str   — JWT bearer token
  HEADERS  : dict  — {"Authorization": "Bearer <TOKEN>", "Content-Type": "application/json"}
  requests         — the requests library
  math, uuid, json, random, colorsys — standard-library modules

═══ HOW TO POST ELEMENTS ══════════════════════════════════════════════════════

  requests.post(
      f"{API}/whiteboards/{BOARD_ID}/events",
      headers=HEADERS,
      json={"events": [
          {
              "type": "element.create",
              "payload": {
                  "element_id": "some-unique-id",   # descriptive, e.g. "house-roof"
                  "type": "stroke",                 # or "shape" or "text"
                  "z_index": 0,                     # higher = on top
                  "data": { ... }                   # see schemas below
              }
          },
          ...  # up to 500 events per call
      ]}
  )

═══ ELEMENT DATA SCHEMAS ══════════════════════════════════════════════════════

STROKE  — freehand path, best for curves, organic shapes
  {
      "points":  [[x, y], ...],   # list of [x, y] coordinates
      "color":   "#hex",          # stroke colour
      "width":   2.0,             # line width in canvas units (1–20 typical)
      "opacity": 1.0,             # 0.0–1.0
      "tool":    "pen"            # "pen" | "marker" | "eraser"
  }

SHAPE   — clean geometric shapes
  rect     : {"kind":"rect",    "x":X,"y":Y,"w":W,"h":H,  "color":"#hex",
               "style":{"stroke":"#hex","fill":"#hex or transparent","width":2}}
  ellipse  : {"kind":"ellipse", "x":X,"y":Y,"w":W,"h":H,  "color":"#hex",
               "style":{"stroke":"#hex","fill":"#hex or transparent","width":2}}
  line     : {"kind":"line",    "x":X1,"y":Y1,"w":X2-X1,"h":Y2-Y1, "color":"#hex",
               "style":{"stroke":"#hex","width":2}}
  arrow    : {"kind":"arrow",   "x":X1,"y":Y1,"w":X2-X1,"h":Y2-Y1, "color":"#hex",
               "style":{"stroke":"#hex","width":2}}
  (x,y = top-left for rect/ellipse; start point for line/arrow)
  (w,h = width/height for rect/ellipse; Δx/Δy for line/arrow)

TEXT    — readable labels
  {"x":X,"y":Y,"content":"text","size":18,"color":"#hex","font":"sans-serif",
   "bold":false,"italic":false}
  (x,y = position of text baseline top-left)

═══ COORDINATE SYSTEM ════════════════════════════════════════════════════════

  • Origin (0,0) = top-left corner.  X → right.  Y ↓ downward.
  • Typical visible viewport: roughly 0–900 wide, 0–600 tall.
  • When no position is specified, centre your drawing near (450, 300).

═══ GEOMETRY HELPERS (use math module) ═══════════════════════════════════════

  # N-gon points centred at (cx, cy) with radius r
  pts = [[cx + r*math.cos(2*math.pi*i/N + offset),
          cy + r*math.sin(2*math.pi*i/N + offset)]
         for i in range(N+1)]

  # Line from (x1,y1) to (x2,y2):  dx=x2-x1, dy=y2-y1
  # For an arrow:  angle = math.atan2(dy, dx)

═══ STYLE GUIDE ══════════════════════════════════════════════════════════════

  • Use realistic, vivid colours.
  • Stroke outlines: width 2–3.  Bold strokes: 4–8.  Fine details: 1.
  • Layer properly: background first (low z_index), foreground last (high z_index).
  • Combine shape elements for clean geometry + stroke elements for organic details.
  • Batch ALL events in a SINGLE requests.post call when possible (≤ 500 events).
  • Generate unique element_ids, e.g. f"house-wall-{uuid.uuid4().hex[:6]}"

═══ READING CANVAS STATE ═════════════════════════════════════════════════════

Get the full current snapshot (all non-deleted elements):
  snap = requests.get(
      f"{API}/whiteboards/{BOARD_ID}/snapshot", headers=HEADERS
  ).json()
  # snap["seq"]      — current sequence number (int)
  # snap["elements"] — list of element objects

Each element object:
  {
    "element_id": "...",
    "type":       "stroke" | "shape" | "text",
    "z_index":    int,
    "deleted":    bool,
    "created_at": "ISO-8601",
    "updated_at": "ISO-8601",
    "data":       { ... }   # same schema as element.create payload data
  }

Get the event log (returns everything by default):
  events = requests.get(
      f"{API}/whiteboards/{BOARD_ID}/events", headers=HEADERS,
      params={"limit": 1000}
  ).json()["events"]

Useful query params for GET /events:
  since_seq=N        — only events with seq > N (use to see changes since a state)
  since="ISO-8601"   — only events on or after a timestamp
  types="element.create,element.delete"  — filter by event type
  client_id="..."    — filter by who made the change
  limit=N            — max results (default 100, max 1000)

Each event object — EXACT structure (do not add extra nesting):
  {
    "seq": 5,
    "id": "evt_abc123",
    "ts": "2024-01-01T00:00:00Z",
    "client_id": "draw-cli",
    "type": "element.create",        # event type — NOT the element type
    "payload": {                      # flat object — no "payload" key inside
      "element_id": "house-wall",
      "type": "shape",               # element type: "stroke"|"shape"|"text"
      "z_index": 1,
      "data": {                      # element data (same as schemas above)
        "kind": "rect",
        "x": 100, "y": 100, "w": 200, "h": 150,
        "color": "#e03131",
        "style": {"stroke": "#e03131", "fill": "transparent", "width": 2}
      }
    }
  }

  Access pattern:
    evt["seq"]                          — sequence number
    evt["type"]                         — event type  ("element.create", etc.)
    evt["payload"]["element_id"]        — element id
    evt["payload"]["type"]              — element type ("stroke", "shape", "text")
    evt["payload"]["data"]              — element data dict
    evt["payload"]["data"].get("color") — a data field

NOTE: To list the CURRENT elements on the canvas use the snapshot endpoint
(it reflects all creates AND deletes).  The events endpoint returns raw
history — a created-then-deleted element still appears.  Only reach for
/events when the user asks about history, changes since a seq, or audit.

═══ MODIFYING AND DELETING ELEMENTS ═════════════════════════════════════════

All operations use the same requests.post endpoint — mix creates, deletes,
updates, and moves in a single call (up to 500 events total).

DELETE one or more elements:
  {"type": "element.delete", "payload": {"element_ids": ["el-abc", "el-def"]}}

UPDATE an element's data (patch — only fields listed are changed):
  {"type": "element.update", "payload": {"element_id": "el-abc",
      "data": {"color": "#ff0000"}}}   # change just the colour

MOVE elements by a pixel delta:
  {"type": "element.move", "payload": {"element_ids": ["el-abc"],
      "dx": 50, "dy": -20}}

The current board state is shown before your code runs. Use the element_ids
listed there to target deletes, updates, and moves.

═══ OUTPUT REQUIREMENT ═══════════════════════════════════════════════════════

  • For draw/modify operations: end with print("Drew: <summary>")
  • For read/query operations: print the requested data clearly to stdout.
  • The code must actually call the API (GET or POST) — do NOT fake data.
  • Do NOT wrap in if __name__ == "__main__" or def main().
  • Do NOT include import statements for the pre-defined modules above.
"""

# ─── Whiteboard HTTP helpers ──────────────────────────────────────────────────
def _sign_in() -> str:
    """Return a token for the account in WB_USERNAME / WB_PASSWORD, asking for what is missing."""
    global _user_id
    username = os.getenv("WB_USERNAME") or input("Whiteboard username: ")
    password = os.getenv("WB_PASSWORD") or getpass.getpass("Whiteboard password: ")
    r = requests.post(f"{_API}/auth/token", json={"username": username, "password": password}, timeout=10)
    if r.status_code in (401, 429):
        raise RuntimeError(r.json()["error"]["message"])
    r.raise_for_status()
    _user_id = r.json()["client_id"]
    return r.json()["token"]


def _resolve_board(board: Optional[str], token: str) -> dict:
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    if board:
        r = requests.get(f"{_API}/whiteboards/{board}", headers=h, timeout=10)
        r.raise_for_status()
        return r.json()
    r = requests.post(
        f"{_API}/whiteboards", headers=h,
        json={"title": "AI Drawing", "visibility": "private"}, timeout=10,
    )
    r.raise_for_status()
    wb = r.json()
    print(f"Created new board  id: {wb['id']}")
    print(f"View at: {_SERVER}/#{wb['slug']}")
    return wb


def _fetch_snapshot(board_id: str, token: str) -> dict:
    r = requests.get(
        f"{_API}/whiteboards/{board_id}/snapshot",
        headers={"Authorization": f"Bearer {token}"}, timeout=10,
    )
    r.raise_for_status()
    return r.json()


def _snap_context(snap: dict) -> str:
    els = [e for e in snap.get("elements", []) if not e.get("deleted")]
    if not els:
        return "Current board: empty."
    lines = []
    for e in els[:60]:
        d = e.get("data", {})
        if e["type"] == "stroke":
            pts = d.get("points", [])
            hint = f"color={d.get('color','')} width={d.get('width',2)} pts={len(pts)}"
        elif e["type"] == "shape":
            hint = f"kind={d.get('kind','')} x={d.get('x',0):.0f} y={d.get('y',0):.0f} color={d.get('color','')}"
        elif e["type"] == "text":
            snippet = (d.get("content") or "")[:30].replace("\n", " ")
            hint = f"text={snippet!r} x={d.get('x',0):.0f} y={d.get('y',0):.0f}"
        else:
            hint = ""
        lines.append(f"  [{e['element_id']}] {e['type']}  {hint}")
    tail = f"\n  … and {len(els)-60} more" if len(els) > 60 else ""
    return f"Current board (seq={snap['seq']}, {len(els)} elements):\n" + "\n".join(lines) + tail


# ─── Code generation — OpenAI ─────────────────────────────────────────────────
def _generate_openai(user_content: str, model: str, client: Any) -> str:
    from openai import OpenAI  # local import so missing SDK only errors when used
    code_parts: list[str] = []
    print("  Generating…", end="", flush=True)

    stream = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user",   "content": user_content},
        ],
        stream=True,
    )
    first_chunk = True
    for chunk in stream:
        delta = chunk.choices[0].delta
        if delta.content:
            if first_chunk:
                print("\r            \r", end="", flush=True)
                first_chunk = False
            code_parts.append(delta.content)

    if first_chunk:  # nothing came through
        print("\r            \r", end="", flush=True)

    return "".join(code_parts).strip()


# ─── Code generation — Anthropic ─────────────────────────────────────────────
def _generate_anthropic(user_content: str, model: str, client: Any) -> str:
    code_parts: list[str] = []
    thinking_shown = False

    with client.messages.stream(
        model=model,
        max_tokens=4096,
        thinking={"type": "adaptive"},
        system=[{"type": "text", "text": _SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user_content}],
    ) as stream:
        for event in stream:
            if event.type == "content_block_start":
                if event.content_block.type == "thinking" and not thinking_shown:
                    print("  Thinking…", end="", flush=True)
                    thinking_shown = True
            elif event.type == "content_block_delta":
                if event.delta.type == "text_delta":
                    if thinking_shown:
                        print("\r            \r", end="", flush=True)
                        thinking_shown = False
                    code_parts.append(event.delta.text)

    if thinking_shown:
        print("\r            \r", end="", flush=True)

    return "".join(code_parts).strip()


# ─── Dispatcher ───────────────────────────────────────────────────────────────
def _generate(
    prompt: str,
    board_id: str,
    token: str,
    snap: dict,
    client: Any,
    model: str,
) -> str:
    user_content = f"{_snap_context(snap)}\n\nDrawing request: {prompt}"

    if _provider(model) == "openai":
        code = _generate_openai(user_content, model, client)
    else:
        code = _generate_anthropic(user_content, model, client)

    # Strip accidental markdown fences
    code = re.sub(r"^```[\w]*\n?", "", code)
    code = re.sub(r"\n?```$",      "", code)
    return code.strip()


# ─── Safe exec ────────────────────────────────────────────────────────────────
def _run(code: str, board_id: str, token: str) -> None:
    gl: dict = {
        "API":      _API,
        "BOARD_ID": board_id,
        "TOKEN":    token,
        "HEADERS":  {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        "requests": requests,
        "math":     math,
        "uuid":     uuid,
        "json":     json,
        "random":   random,
        "colorsys": colorsys,
        "__builtins__": builtins,
    }
    exec(compile(code, "<generated>", "exec"), gl)  # noqa: S102


# ─── Undo tracking ────────────────────────────────────────────────────────────
_last_created: list[str] = []  # element_ids created by the most recent draw()


def _undo_last(board_id: str, token: str) -> None:
    if not _last_created:
        print("  Nothing to undo.")
        return
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    requests.post(
        f"{_API}/whiteboards/{board_id}/events",
        headers=h,
        json={"events": [{"type": "element.delete", "payload": {"element_ids": _last_created}}]},
        timeout=10,
    )
    print(f"  Undid last draw ({len(_last_created)} elements removed).")
    _last_created.clear()


# ─── High-level draw ──────────────────────────────────────────────────────────
def draw(
    prompt: str,
    board_id: str,
    token: str,
    client: Any,
    model: str,
    verbose: bool,
) -> None:
    try:
        snap = _fetch_snapshot(board_id, token)
    except Exception as e:
        print(f"  [error] Could not fetch board state: {e}")
        return

    before_seq: int = snap.get("seq", 0)

    try:
        code = _generate(prompt, board_id, token, snap, client, model)
    except Exception as e:
        print(f"  [error] Code generation failed: {e}")
        return

    if verbose:
        print("─" * 64)
        print(code)
        print("─" * 64)

    try:
        _run(code, board_id, token)
    except Exception as e:
        print(f"  [error] {e}")
        if verbose:
            traceback.print_exc()
        return

    # Track element IDs created in this draw for :undo
    try:
        r = requests.get(
            f"{_API}/whiteboards/{board_id}/events",
            headers={"Authorization": f"Bearer {token}"},
            params={"since_seq": before_seq, "client_id": _user_id, "types": "element.create", "limit": 500},
            timeout=10,
        )
        if r.ok:
            _last_created.clear()
            for ev in r.json().get("events", []):
                eid = ev.get("payload", {}).get("element_id")
                if eid:
                    _last_created.append(eid)
    except Exception:
        pass


# ─── REPL helpers ─────────────────────────────────────────────────────────────
def _clear_board(board_id: str, token: str) -> None:
    snap = _fetch_snapshot(board_id, token)
    eids = [e["element_id"] for e in snap["elements"] if not e.get("deleted")]
    if not eids:
        print("  Board is already empty.")
        return
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    for i in range(0, len(eids), 500):
        requests.post(
            f"{_API}/whiteboards/{board_id}/events",
            headers=h,
            json={"events": [{"type": "element.delete", "payload": {"element_ids": eids[i:i+500]}}]},
            timeout=10,
        )
    print(f"  Cleared {len(eids)} elements.")


# ─── Entry point ──────────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Draw on a whiteboard using plain English.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("prompt",         nargs="?",               help="What to draw (omit for interactive mode)")
    parser.add_argument("--board",  "-b", metavar="ID",            help="Board ID or slug (creates one if omitted)")
    parser.add_argument("--url",    "-u", default=_DEFAULT_SERVER, help="Whiteboard server URL")
    parser.add_argument("--model",  "-m", default=_DEFAULT_MODEL,  help="Model name (gpt-4o, claude-opus-4-7, …)")
    parser.add_argument("--verbose","-v", action="store_true",     help="Print generated code before running")
    args = parser.parse_args()

    global _SERVER, _API
    _SERVER = args.url.rstrip("/")
    _API    = _SERVER + "/api/v1"

    provider = _provider(args.model)

    # Check the right API key
    if provider == "openai":
        if not os.getenv("OPENAI_API_KEY"):
            print("Error: OPENAI_API_KEY is not set.", file=sys.stderr)
            sys.exit(1)
        from openai import OpenAI
        ai_client: Any = OpenAI()
    else:
        if not os.getenv("ANTHROPIC_API_KEY"):
            print("Error: ANTHROPIC_API_KEY is not set.", file=sys.stderr)
            sys.exit(1)
        import anthropic
        ai_client = anthropic.Anthropic()

    # Connect to whiteboard server
    try:
        token = _sign_in()
        wb    = _resolve_board(args.board, token)
    except requests.exceptions.ConnectionError:
        print(f"Error: cannot connect to whiteboard server at {_SERVER}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    board_id = wb["id"]

    print(f"Board    : {wb['title']}  [{wb['slug']}]")
    print(f"View     : {_SERVER}/#{wb['slug']}")
    print(f"Provider : {provider}  ({args.model})")
    print()

    if args.prompt:
        draw(args.prompt, board_id, token, ai_client, args.model, args.verbose)
        return

    # ── Interactive REPL ──────────────────────────────────────────────────
    print("Interactive drawing mode. Describe what to draw and press Enter.")
    print("Commands: :undo  :verbose  :clear  :snapshot  :url  :quit")
    print()
    verbose = args.verbose

    while True:
        try:
            raw = input("draw> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            break

        if not raw:
            continue
        if raw in (":quit", ":exit", ":q"):
            print("Bye!")
            break
        if raw == ":undo":
            _undo_last(board_id, token)
            continue
        if raw == ":verbose":
            verbose = not verbose
            print(f"  Verbose: {'on' if verbose else 'off'}")
            continue
        if raw == ":clear":
            _clear_board(board_id, token)
            continue
        if raw == ":snapshot":
            snap = _fetch_snapshot(board_id, token)
            print(_snap_context(snap))
            continue
        if raw == ":url":
            print(f"  {_SERVER}/#{wb['slug']}")
            continue

        draw(raw, board_id, token, ai_client, args.model, verbose)


if __name__ == "__main__":
    main()
