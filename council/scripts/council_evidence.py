"""Council-only Continuity Lab bridge. Review locally, freeze a scope, serve bound spans.

No database mutations, service startup, model clients, tools or path-based model reads.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import thread_context as tc
from council_v3 import Index, enc, hashof, need, parse, sha

VERSION = "continuity-map-v3.0.0/1"
# Exact UTF-8 JSON evidence limits, not estimated context windows or token counts.
BUDGET = {f"s{i}": 16000 for i in range(1, 5)}
VISION = set()
MAP_BYTES = 2300
MAX_ARCHIVE = 16 * 1024 * 1024
MAX_CHUNKS = 24576
CHUNK = 1080
OVERLAP = 96
IMAGE_BYTES = 4 * 1024 * 1024
# Backstop, not a substitute for human/agent review. Quarantine the whole source,
# including its title and pixels, before indexing. Local output feeds cloud peers.
HOLD = re.compile(
    r"(?im)(?:^\s*(?:\[?private\]?|confidential|local[- ]only)\s*[:\-]|"
    r"\b(?:do not (?:upload|share|send (?:this|my|private))|keep (?:this|it) local)\b|"
    r"\b(?:ssn|social security number|medical record number|patient id|routing number|account number)\s*[:=#]|"
    r"\b\d{3}-\d{2}-\d{4}\b|\bAKIA[A-Z0-9]{16}\b|\bxox[baprs]-[\w-]+|"
    r"\b(?:token|api[_ -]?key|password|secret|client_secret|cookie|authorization)[\"\x27]?\s*[:=]\s*\S+|"
    r"<(?:memory-context|available_skills|system_prompt|think|reasoning|thinking)\b|"
    r"\[IMPORTANT: The user has invoked|\[(?:Session Arc|Recent) Summary \(|"
    r"/(?:Users|home)/[^/\s]+/\.(?:ssh|aws|config|hermes)/|(?:^|/)\.env(?:\.|$))"
)


def restricted(text):
    return bool(tc.SECRET.search(text) or HOLD.search(text))


def check_input(text):
    need(
        isinstance(text, str) and text.strip() and not restricted(text),
        "Sensitive or empty input. Review locally; no dispatch.",
    )


def _write(folder, name, data):
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode())
    os.replace(f.name, folder / name)


def _receipt(folder, name):
    path = folder / name
    need(
        path.is_file() and not path.is_symlink(),
        "Missing review or seal; run map and seal before dispatch",
    )
    return parse(path.read_bytes())


def _items(folder, topic):
    check_input(topic)
    doc = tc.read_review(folder)
    rows = {}
    last = None
    used = 0

    def register(key, role, text, name="", pixels=None, issue=None):
        nonlocal used
        if not issue and restricted(name + "\n" + text):
            issue = "privacy hold"
        if not issue and not text.strip():
            issue = "missing text"
        if issue:
            rows[key] = {"held": issue}
            return
        size = len(text.encode()) + len(pixels or b"")
        used += size
        need(used <= 64 * 1024 * 1024, "Local review exceeds 64 MiB; narrow the review before dispatch")
        rows[key] = {"role": role, "text": text, "name": name, "pixels": pixels}

    for n, m in enumerate(doc["messages"], 1):
        need(m["role"] in ("user", "assistant"), "Unexpected role")
        key = f"M{n}"
        if m["role"] == "user":
            last = (key, m)
        # Legacy reviews may predate the wrapper filter. Do not trust their raw strings.
        text = tc.authored(m["text"])
        if text:
            register(key, m["role"], text)
    for f in doc["files"]:
        n = f["index"]
        need(type(n) is int and n > 0 and f"F{n}" not in rows, "Invalid file identity")
        path = folder / f"file-{n}.txt"
        photo = folder / f"file-{n}.jpg"
        text = ""
        pixels = None
        issue = None
        if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_ARCHIVE:
            issue = "unverified, oversized or missing extract"
        else:
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeError:
                issue = "non-text extract"
        if f["image"] and not issue:
            if not photo.is_file() or photo.is_symlink() or not 0 < photo.stat().st_size <= IMAGE_BYTES:
                issue = "missing or oversized image"
            else:
                pixels = photo.read_bytes()
                if not pixels.startswith(b"\xff\xd8\xff"):
                    issue = "invalid image"
        register(f"F{n}", "image" if f["image"] else "document", text, f["name"], pixels, issue)
    current = []
    if last:
        key, m = last
        if key in rows:
            current.append(key)
        current.extend(f"F{n}" for n in m["files"])
    details = {}
    for ref, item in rows.items():
        if "held" in item:
            details[ref] = {"held": item["held"]}
        else:
            details[ref] = {
                "role": item["role"],
                "characters": len(item["text"]),
                "binding": hashof(
                    [ref, item["name"], item["role"], item["text"], sha(item["pixels"] or b"")]
                ),
            }
    proof = hashof([VERSION, doc["session"], topic.strip(), details, current])
    return rows, dict(binding=proof, current=current, sources=details, topic=topic.strip())


def inventory(folder, topic):
    rows, manifest = _items(folder, topic)
    available = [k for k in rows if "held" not in rows[k]]
    # Rank only after quarantine. No text, filenames or other session data in the receipt.
    search = Index(
        [
            dict(store_id=n, role=rows[k]["role"], content=rows[k]["name"] + " " + rows[k]["text"])
            for n, k in enumerate(available, 1)
        ]
    )
    ranked = search.search(topic, take=10, hops=1, limit=16)["ids"]
    candidates = [available[n - 1] for n in ranked]
    _write(folder, "map.json", manifest)
    return {
        "sources": len(rows),
        "held": sum("held" in r for r in rows.values()),
        "current": manifest["current"],
        "candidates": candidates,
        "map": str(folder / "map.json"),
    }


def review_source(folder, ref, offset):
    tc.read_review(folder)
    manifest = _receipt(folder, "map.json")
    need(type(offset) is int and offset >= 0 and ref in manifest["sources"], "Unknown review source")
    rows, actual = _items(folder, manifest["topic"])
    need(manifest == actual, "Sources changed; map again before reviewing")
    row = rows[ref]
    need("held" not in row, "This item is quarantined. No preview.")
    need(offset < len(row["text"]), "Review offset exceeds source length")
    end = min(len(row["text"]), offset + 4800)
    return dict(
        ref=ref,
        role=row["role"],
        name=row["name"],
        start=offset,
        end=end,
        more=end < len(row["text"]),
        text=row["text"][offset:end],
    )


def _freeze(rows, manifest, topic, allow, acknowledge):
    available = [k for k, v in rows.items() if "held" not in v]
    ids = available if allow == "all-reviewed" else [i.strip() for i in allow.split(",")]
    need(
        ids and len(ids) == len(set(ids)) and set(ids) <= set(available),
        "Unknown, repeated, held or empty selection. No dispatch.",
    )
    selected = set(ids)
    need(
        acknowledge or set(manifest["current"]) <= selected,
        "Current message or attachment unavailable. Ask before allowing an incomplete brief.",
    )
    thread = {"messages": [], "files": []}
    images = []
    total = 0
    for key, item in rows.items():
        if key not in selected:
            continue
        total += len(item["text"].encode()) + len(item["pixels"] or b"")
        need(total <= MAX_ARCHIVE, "Selected archive exceeds 16 MiB; narrow the review explicitly")
        entry = {"source": key, "role": item["role"], "text": item["text"]}
        if key.startswith("F"):
            entry["name"] = item["name"]
            if item["pixels"]:
                images.append(base64.b64encode(item["pixels"]).decode("ascii"))
                entry["image_index"] = len(images)
            thread["files"].append(entry)
        else:
            thread["messages"].append(entry)
    ctx = dict(
        session=tc.session_id(),
        format=VERSION,
        topic=topic.strip(),
        thread=thread,
        images=images,
        withheld=len(rows) - len(ids),
    )
    need(
        sum(
            (max(0, len(e["text"]) - OVERLAP) + CHUNK - OVERLAP - 1) // (CHUNK - OVERLAP) or 1
            for e in thread["messages"] + thread["files"]
        )
        <= MAX_CHUNKS,
        "Too many evidence spans",
    )
    return ctx


def seal(folder, topic, allow, acknowledge=False):
    rows, manifest = _items(folder, topic)
    need(_receipt(folder, "map.json") == manifest, "Review changed; remap and review again")
    ctx = _freeze(rows, manifest, topic, allow, acknowledge)
    _write(
        folder,
        "seal.json",
        {
            "binding": manifest["binding"],
            "allow": allow,
            "acknowledge": acknowledge,
            "topic": topic.strip(),
            "proof": hashof(ctx),
        },
    )
    return info(ctx)


def load(folder, topic=None):
    tc.read_review(folder)  # reject foreign sessions/paths before accessing even a receipt
    sealed = _receipt(folder, "seal.json")
    if topic is None:
        topic = sealed["topic"]
    need(topic.strip() == sealed["topic"], "Question differs from the reviewed scope")
    rows, manifest = _items(folder, topic)
    need(
        sealed["binding"] == manifest["binding"] and _receipt(folder, "map.json") == manifest,
        "Sources changed after review. Remap and review again.",
    )
    ctx = _freeze(rows, manifest, topic, sealed["allow"], sealed["acknowledge"])
    need(hashof(ctx) == sealed["proof"], "Sealed evidence changed")
    return ctx


def info(ctx):
    return dict(
        version=VERSION,
        messages=len(ctx["thread"]["messages"]),
        files=len(ctx["thread"]["files"]),
        images=len(ctx["images"]),
        withheld=ctx["withheld"],
        evidence_bytes=BUDGET,
    )


def lookup_request(text):
    """Reserve only a whole reply object for a single follow-up. No tools or paths."""
    stripped = re.sub(r"\A```(?:json)?\s*|\s*```\Z", "", text.strip(), flags=re.I)
    if not stripped.startswith("{"):
        return None
    try:
        value = parse(stripped)
    except ValueError:
        if re.search(r'"(?:read|search)"\s*:', stripped):
            raise ValueError("Invalid evidence request")
        return None
    if isinstance(value, dict) and ("read" in value or "search" in value):
        need(set(value) in ({"read"}, {"search"}), "Invalid evidence request")
        return value
    return None


class Book:
    """One immutable index per phase. No provider sees unapproved or unselected originals."""

    def __init__(self, ctx):
        need(
            ctx.get("format") == VERSION and ctx["session"] == tc.session_id(), "Invalid evidence scope"
        )
        self.ctx = ctx
        self.sources = {}
        self.meta = {}
        self.by_ref = {}
        self.first = {}
        self.last_user = None
        rows = []
        for item in ctx["thread"]["messages"] + ctx["thread"]["files"]:
            key = item["source"]
            text = item["text"]
            need(key not in self.sources and re.fullmatch("[MF][1-9][0-9]*", key), "Invalid reference")
            self.sources[key] = item
            self.first[key] = len(rows) + 1
            if item["role"] == "user":
                self.last_user = len(rows) + 1
            start = 0
            page = 0
            while start < len(text):
                page += 1
                n = len(rows) + 1
                need(n <= MAX_CHUNKS, "Too many evidence spans")
                ref = f"{key}:{page}"
                chunk = text[start : start + CHUNK]
                self.meta[n] = (key, ref, start)
                self.by_ref[ref] = n
                rows.append(dict(store_id=n, role=item["role"], content=chunk))
                if start + CHUNK >= len(text):
                    break
                start += CHUNK - OVERLAP
        self.index = Index(rows)
        self.topic = ctx["topic"]
        self.primary = self.rank(self.topic)
        self.catalog = self.catalogue()

    def rank(self, question):
        result = self.index.search(question, take=8, hops=1, limit=24)
        # File names are useful locators but are never represented as source quotations.
        matches = [
            n
            for k, n in self.first.items()
            if self.sources[k].get("name") and self.sources[k]["name"].casefold() in question.casefold()
        ]
        return list(dict.fromkeys(matches + result["ids"]))

    def catalogue(self):
        result = []
        priority = self.primary + list(reversed([n for k, n in self.first.items() if k.startswith("F")]))
        priority += list(reversed(list(self.first.values())))
        seen = set()
        for n in priority:
            key, _, _ = self.meta[n]
            if key in seen:
                continue
            seen.add(key)
            item = self.sources[key]
            pages = (max(0, len(item["text"]) - CHUNK) + CHUNK - OVERLAP - 1) // (CHUNK - OVERLAP) + 1
            row = dict(id=key, kind=item["role"], parts=pages)
            if "name" in item:
                row["name"] = item["name"][:80]
            if len(enc(result + [row])) > MAP_BYTES:
                break
            result.append(row)
        return result

    def _resolve(self, request):
        if request is None:
            return []
        need(type(request) is dict, "Invalid evidence request")
        if set(request) == {"search"}:
            q = request["search"]
            need(
                isinstance(q, str) and 1 <= len(q.strip()) <= 300 and not restricted(q), "Invalid search"
            )
            return self.rank(q)[:4]
        need(set(request) == {"read"}, "Unknown evidence request")
        refs = request["read"]
        need(
            type(refs) is list
            and 1 <= len(refs) <= 4
            and all(type(x) is str and x in self.by_ref for x in refs)
            and len(set(refs)) == len(refs),
            "Invalid or unavailable reference",
        )
        return [self.by_ref[x] for x in refs]

    def packet(self, seat, query, request=None, can_ask=False):
        cap = BUDGET[seat]
        requested = self._resolve(request)
        data = {
            "version": VERSION,
            "map": self.catalog,
            "sources": len(self.sources),
            "map_partial": len(self.catalog) < len(self.sources),
            "withheld": self.ctx["withheld"],
            "partial": True,
            "evidence": [],
        }
        if can_ask and request is None:
            data["lookup"] = (
                "One optional read of 1-4 ref:part IDs or one short search. Otherwise answer now."
            )
        if request is not None:
            data["matched"] = [self.meta[n][1] for n in requested]
        # A direct request outranks automatic discovery. Keep corrections, relevant files,
        # and the most recent human text in view even if generic terms occur often.
        chosen = list(requested)
        ranked = self.rank(query) if query != self.topic else self.primary
        chosen += ranked[:3] + self.primary[:2]
        if self.last_user:
            chosen.append(self.last_user)
        chosen += [
            v for k, v in reversed(list(self.first.items())) if self.sources[k]["role"] == "image"
        ][:2]
        chosen += [v for k, v in reversed(list(self.first.items())) if k.startswith("F")][:2]
        chosen += ranked[3:] + self.primary[2:]
        chosen += list(reversed(list(self.meta)))
        pictures = []
        slots = {}
        seen = set()
        bytes_sent = 0
        size = len(enc(data))
        for n in chosen:
            if n in seen:
                continue
            seen.add(n)
            if size > cap - 160 or len(data["evidence"]) >= 32:
                break
            key, ref, offset = self.meta[n]
            item = self.sources[key]
            span = self.index.excerpt(n, query, limit=CHUNK)
            quote = self.index.expand(span)
            start = offset + span["start"]
            end = offset + span["end"]
            need(item["text"][start:end] == quote, "Stale evidence span")
            row = dict(ref=ref, role=item["role"], start=start, end=end, quote=quote)
            new_img = None
            if item.get("image_index"):
                if seat in VISION and key not in slots and len(pictures) < 2:
                    image = self.ctx["images"][item["image_index"] - 1]
                    if bytes_sent + len(image) <= 6 * 1024 * 1024:
                        new_img = image
                if new_img:
                    row["pixel_slot"] = len(pictures) + 1
                elif key in slots:
                    row["pixel_slot"] = slots[key]
                else:
                    row["description_only"] = True
            extra = len(enc(row)) + 1
            if size + extra + 2 > cap:
                continue
            if new_img:
                pictures.append(new_img)
                bytes_sent += len(new_img)
                slots[key] = len(pictures)
            data["evidence"].append(row)
            size += extra
        data["partial"] = bool(data["withheld"] or len(data["evidence"]) < len(self.meta))
        if request is not None:
            returned = {row["ref"] for row in data["evidence"]}
            data["matched"] = [ref for ref in data["matched"] if ref in returned]
            if "read" in request:
                need(len(data["matched"]) == len(requested), "Requested spans exceed evidence budget")
        need(len(enc(data)) <= cap, "Evidence over budget")
        return data, pictures


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name in ("map", "seal", "check", "inspect", "review"):
        p = commands.add_parser(name)
        p.add_argument("folder", type=Path)
        if name in ("map", "seal"):
            p.add_argument("--input", type=Path, required=True)
        if name == "review":
            p.add_argument("ref")
            p.add_argument("--offset", type=int, default=0)
        if name == "seal":
            p.add_argument("--allow", required=True, help="Reviewed IDs like M4,M8,F1 or all-reviewed")
            p.add_argument(
                "--ack-incomplete",
                action="store_true",
                help="Only after permission to omit current material",
            )
        if name == "inspect":
            p.add_argument("--seat", choices=BUDGET, default="s1")
            p.add_argument("--read", help="Comma-separated bound references, e.g. M2:1,F3:4")
    args = parser.parse_args()
    import panel

    seats = panel.load()["seats"]
    BUDGET.clear()
    BUDGET.update({k: v["evidence_bytes"] for k, v in seats.items()})
    VISION.update(k for k, v in seats.items() if v["vision"])
    if args.cmd == "inspect" and args.seat not in seats:
        p.error("Unconfigured seat")
    folder = args.folder
    if args.cmd in ("map", "seal"):
        topic = args.input.read_text(encoding="utf-8").strip()
    if args.cmd == "map":
        result = inventory(folder, topic)
    elif args.cmd == "review":
        result = review_source(folder, args.ref, args.offset)
    elif args.cmd == "seal":
        result = seal(folder, topic, args.allow, args.ack_incomplete)
    else:
        ctx = load(folder)
        if args.cmd == "check":
            result = info(ctx)
        else:
            book = Book(ctx)
            result = book.packet(
                args.seat, ctx["topic"], {"read": args.read.split(",")} if args.read else None
            )[0]
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(str(exc))
