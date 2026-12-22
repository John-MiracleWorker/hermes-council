"""Council monitor. Read-only loopback view or a portable, offline HTML replay."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import council as c

TEMPLATE = Path(__file__).resolve().parents[1] / "templates/room.html"
FLIGHT = "interrupted or in flight"


def resolve(run_id):
    if not re.fullmatch("[0-9a-f]{16}", run_id):
        raise ValueError("Invalid run ID")
    folder = c.ROOT / run_id
    path = folder / "state.json"
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Run not found or expired")
    return folder


def create(state):
    folder = c.ROOT / secrets.token_hex(8)
    folder.mkdir(mode=0o700, parents=True)
    c.store_context(folder, state)
    c.save_atomic(folder / "state.json", json.dumps(c.public_state(state), ensure_ascii=False, indent=2))
    c.save_atomic(folder / "transcript.txt", c.transcript(state))
    return folder


def project(s, active):
    """Strict projection; exclude routes, reported aliases, raw errors and internal prompts."""
    todo = c.missing(s)
    events = []
    for phase in s["phases"]:
        for seat, reply in s["answers"].get(phase, {}).items():
            events.append(
                dict(
                    phase=phase,
                    seat=seat,
                    target=c.target(s, phase, seat),
                    text=c.public_text(reply["text"]),
                )
            )
    working, failed = [], {}
    for seat, reason in s["errors"].items():
        if reason == FLIGHT and active:
            working.append(seat)
        elif reason == FLIGHT:
            failed[seat] = "Interrupted"
        else:
            failed[seat] = reason if re.fullmatch(r"HTTP \d{3}", reason) else "Unavailable"
    if not todo:
        status = "complete"
    elif active:
        status = "live"
    elif s.get("failure") or failed or s.get("active"):
        status = "blocked"
    else:
        status = "paused" if events else "ready"
    return dict(
        topic=s["topic"],
        panel=s["panel"],
        display=s["display"],
        letters=s["letters"],
        moderator=s["moderator"],
        phases=s["phases"],
        notes=s["notes"],
        events=events,
        working=working,
        failed=failed,
        exchanges=s.get("exchanges", []),
        max_exchanges=s.get("max_exchanges", 0),
        stop=s.get("stop"),
        context={
            k: v
            for k, v in s.get("context_meta", {}).items()
            if k in ("messages", "files", "images", "format", "withheld")
        }
        or None,
        lookups=len(s.get("lookup_used", {})),
        pause_reason=s.get("pause_reason"),
        used=s["used"],
        cap=s["cap"],
        status=status,
        current=todo[0][0] if todo else None,
        total=len(events) + sum(p != "review" for p, _ in todo),
    )


def snapshot(folder):
    s = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    return project(s, c.running(folder, s))


def render(data, watch=False):
    # Escape every '<' in the inert JSON tag, including mixed-case closing tags.
    seed = json.dumps(dict(watch=watch, data=data), ensure_ascii=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    return TEMPLATE.read_text(encoding="utf-8").replace("@@COUNCIL_SEED@@", seed, 1)


def export(folder, data=None):
    path = folder / "debate.html"
    html = render(snapshot(folder) if data is None else data)
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, encoding="utf-8", delete=False) as out:
        out.write(html)
    os.replace(out.name, path)
    return path


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        self.request.settimeout(4)
        super().setup()

    def do_GET(self):
        room = self.server
        if self.headers.get("Host") != room.host or self.path not in (room.path, room.path + "state"):
            self.send_error(404)
            return
        is_page = self.path == room.path
        try:
            data = snapshot(room.folder)
            body = (render(data, True) if is_page else json.dumps(data, ensure_ascii=False)).encode(
                "utf-8"
            )
        except (OSError, ValueError, KeyError):
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header(
            "Content-Type", ("text/html" if is_page else "application/json") + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)
        room.last_read = time.monotonic()


class Room(ThreadingHTTPServer):
    def __init__(self, folder):
        self.folder = folder
        self.path = "/" + secrets.token_urlsafe(24) + "/"
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.url = "http://" + self.host + self.path
        self.timeout = 0.5
        self.last_read = time.monotonic()

    def watch(self, grace=45):
        # Only this process serves HTTP; the independent runner never depends on it.
        start = time.monotonic()
        initial = (self.folder / "state.json").stat().st_mtime_ns
        previous = None
        ended = None
        while True:
            d = snapshot(self.folder)
            now = time.monotonic()
            if d != previous:
                export(self.folder, d)
                previous = d
            changed = (self.folder / "state.json").stat().st_mtime_ns != initial
            if d["status"] == "complete" or (changed and d["status"] in ("paused", "blocked")):
                if ended is None:
                    ended = now
                if now - ended > grace:
                    break
            else:
                ended = None
            if now - start > 3600 or (now - self.last_read > 300 and d["status"] != "live"):
                break
            self.handle_request()


def main():
    os.umask(0o077)
    ap = argparse.ArgumentParser(description=__doc__)
    commands = ap.add_subparsers(dest="action", required=True)
    commands.add_parser("export").add_argument("id")
    w = commands.add_parser("watch")
    src = w.add_mutually_exclusive_group(required=True)
    src.add_argument("--id")
    src.add_argument("--input", type=Path)
    c.plan_flags(w)
    c.evidence_flags(w, required=False)
    args = ap.parse_args()
    if args.action == "export":
        print(export(resolve(args.id)))
        return
    if args.id is not None:
        if args.context or args.question_only:
            ap.error("Saved run evidence is immutable")
        if (
            args.panel is not None
            or args.rounds
            or args.max_exchanges is not None
            or args.brief
            or args.max_calls is not None
        ):
            ap.error("Do not change a saved run in the monitor")
        folder = resolve(args.id)
    else:
        if not (args.context or args.question_only):
            ap.error("Provide --context DIR or explicit --question-only")
        c.configure(c.settings.load())
        folder = create(c.plan(args.input.read_text(encoding="utf-8"), args))
    with Room(folder) as room:
        print(json.dumps(dict(id=folder.name, url=room.url, html=str(export(folder)))), flush=True)
        room.watch()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as e:
        sys.exit(str(e))
