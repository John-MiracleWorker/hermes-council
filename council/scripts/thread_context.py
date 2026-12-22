"""Local, reviewed evidence for one Council run. Never search other conversations."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

HOME = Path(os.getenv("HERMES_HOME") or "~/.hermes").expanduser().resolve()
MAX_TEXT = 90000
MAX_BYTES = 25 * 1024 * 1024
MAX_IMAGES = 10
SECRET = re.compile(
    r'(?i)(?:-----BEGIN [^\n]*PRIVATE KEY-----|\b(?:api[_-]?key|access[_-]?token|password|secret[_-]?key|authorization)\s*[=:]\s*["\x27]?\S{5,}|\b(?:sk-[\w-]{18,}|gh[pousr]_[\w-]{24,}|AIza[\w-]{30,})|\bbearer\s+[\w.\-]{16,})'
)
# Hints are *not* permission to open arbitrary files. Only gateway admissions own bytes.
HINT = re.compile(
    r"(?im)^(?:\[(?:Image attached(?: at)?|(?:Audio|Video) attached at|User attached (?:file|image)|User sent (?:audio|an image|a video|a file)|Attached file|(?:Replied-to )?(?:document|image|audio|video) [^\n]*? saved at|The user (?:attached|sent) [^\n]*? (?:saved )?at):\s*|\[Shared attachment\] file:\s*|MEDIA:\s*)([^\r\n]+)"
)
IMAGE = {".png", ".jpeg", ".jpg", ".webp", ".tiff", ".tif", ".heic", ".gif", ".bmp", ".avif"}


def session_id():
    sid = os.environ.get("HERMES_SESSION_ID")
    if not sid or Path(os.environ.get("HERMES_HOME", HOME)).resolve() != HOME.resolve():
        raise ValueError("No verified profile thread. Do not guess a session ID.")
    return sid


def folder_root():
    return HOME / "cache/scratch/council-context"


def visible_rows():
    sid = session_id()
    db = sqlite3.connect((HOME / "state.db").as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        db.execute("BEGIN")
        row = db.execute("SELECT session_key,profile_name FROM sessions WHERE id=?", (sid,)).fetchone()
        key = os.environ.get("HERMES_SESSION_KEY")
        profile = HOME.name if HOME.parent.name == "profiles" else "default"
        if not row or row[1] not in (None, "", profile) or (row[0] and row[0] != key):
            raise ValueError("Thread identity mismatch")
        sql = """SELECT m.role,m.content,m.message_uid,a.payload_json FROM messages m
             LEFT JOIN session_admissions a ON m.role='user' AND a.target_session_id=m.session_id
               AND a.admission_id=m.platform_message_id AND a.status IN ('terminal','started')
             WHERE m.session_id=? AND m.role IN ('user','assistant')
               AND (m.active=1 OR m.compacted=1) AND COALESCE(m._compressed_summary,0)=0
               AND COALESCE(m.display_kind,'') NOT IN ('hidden','internal','system')
               AND (m.tool_calls IS NULL OR m.tool_calls IN ('','[]','null')) ORDER BY m.id"""
        return list(db.execute(sql, (sid,)))
    finally:
        db.close()


def approved_bytes(ref):
    path = Path(ref["path"])
    digest = ref.get("sha256", "")
    roots = [HOME / d / "native-inputs" for d in ("cache/documents", "document_cache")]
    if (
        not re.fullmatch("[0-9a-f]{64}", digest)
        or path.parent.name != digest
        or path.parent.parent not in roots
        or path.resolve() != path
        or not path.is_file()
    ):
        raise ValueError("Missing or unverified committed upload")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Upload over local conversion limit")
    data = path.read_bytes()
    if len(data) != ref.get("size", len(data)) or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Upload changed")
    return data


def extract(folder, n, name, data):
    ext = Path(name).suffix.lower()
    if ext in IMAGE:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > 48_000_000 or getattr(image, "n_frames", 1) > 1:
                raise ValueError("Needs a reviewed image or sequence description")
            im = ImageOps.exif_transpose(image).convert("RGB")
            im.thumbnail((2048, 2048))
            im.save(folder / f"file-{n}.jpg", "JPEG", quality=92)
        return
    if ext == ".pdf":
        from pypdf import PdfReader

        pages = [page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages]
        if not pages or any(not page.strip() for page in pages):
            raise ValueError("PDF needs visual review")
        out = "\n\n".join(pages)
    elif ext in (".docx", ".xlsx", ".ipynb"):
        from panel import hermes_root

        root = hermes_root()
        if root:
            sys.path.insert(0, str(root))
        from tools.builtin.files.extract import extract_document_bytes

        out = extract_document_bytes(data, name)
    else:
        out = data.decode("utf-8-sig")
        if "\x00" in out:
            raise ValueError("Binary file")
    if not out.strip():
        raise ValueError("Empty extract")
    (folder / f"file-{n}.txt").write_text(out, encoding="utf-8")


GENERATED = ("[Recent Summary (", "[Session Arc Summary", "[Context summary", "[System:", "[Automated ")
SKILL_PROMPT = "The user has provided the following instruction alongside the skill invocation:"
FILE_HINT = re.compile(r"(?im)(?<!\S)@file:([^\r\n]+?)(?=[ \t]+@file:|\r?$)")


def authored(text):
    """Keep the utterance, not replay summaries, injected facts, skill boilerplate or attachment echoes."""
    text = text.strip()
    if text.startswith(GENERATED):
        return ""
    if text.startswith("[IMPORTANT: The user has invoked"):
        if SKILL_PROMPT not in text:
            return ""
        text = text.partition(SKILL_PROMPT)[2].strip()
    text = re.sub(r"<memory-context>.*?</memory-context>", "", text, flags=re.I | re.S)
    if "<memory-context>" in text.lower():
        raise ValueError("Incomplete runtime wrapper")
    if FILE_HINT.search(text):
        text = text.partition("--- Attached Context ---")[0]
    return text.strip()


def prepare():
    rows = visible_rows()
    folder_root().mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=folder_root()))
    messages, files, seen, paths = [], [], set(), {}
    for role, body, uid, payload_json in rows:
        if uid and uid in seen:
            continue
        payload = json.loads(payload_json or "{}")
        text = body or ""
        if role == "assistant":
            text = re.sub(r"<(think|thinking|reasoning)>.*?</\1>", "", text, flags=re.I | re.S)
            if re.search(r"</?(think|thinking|reasoning)\b", text, re.I):
                raise ValueError("Unclosed private markup; review locally before sharing")
            body = text
        if text.lstrip().startswith(GENERATED):
            continue
        if role == "user" and isinstance(payload.get("text"), str) and payload["text"].strip():
            text = payload["text"]  # human text, never an expanded skill or a hidden prompt
        text = authored(text)
        if role == "user" and (
            "<available_skills>" in text or "HERMES_SKILL_DIR" in text or "[Skill:" in text
        ):
            raise ValueError("Unverified generated prompt; review this thread before use")
        if uid:
            seen.add(uid)
        refs = []
        for key in ("attachments_v1", "native_text_v1", "api_turn_v1"):
            refs.extend((payload.get(key) or {}).get("media") or [])
        hints = [x.strip(" []\t").split(" | ")[0] for x in HINT.findall(body or "")]
        if text != body:
            hints.extend(x.strip(" []\t").split(" | ")[0] for x in HINT.findall(text))
        file_hints = FILE_HINT.findall(text)
        if not file_hints and role == "user":
            file_hints = FILE_HINT.findall(authored(body or ""))
        for hint in file_hints:
            hint = hint.strip().strip("`")
            if not hint:
                continue
            if hint.startswith(".hermes/attachments/"):
                hint = str(HOME / "attachments" / hint.split("/", 2)[2])
            if not any(Path(ref["path"]).name == Path(hint).name for ref in refs):
                hints.append(hint)
        items = []
        for ref in refs + [{"path": h} for h in hints]:
            path = ref["path"]
            if not path:
                continue
            if path in paths:
                if paths[path] not in items:
                    items.append(paths[path])
                continue
            n = len(files) + 1
            paths[path] = n
            name = Path(path).name
            entry = dict(index=n, name=name, source=path, image=Path(name).suffix.lower() in IMAGE)
            if "sha256" in ref:
                try:
                    extract(folder, n, name, approved_bytes(ref))
                    entry["review"] = "describe image" if entry["image"] else "check extract"
                except Exception:
                    entry["review"] = "verify upload and convert locally; no automatic fallback"
            else:
                entry["review"] = (
                    "verify attachment provenance before importing; text hints alone are not trusted"
                )
            files.append(entry)
            items.append(n)
        text = FILE_HINT.sub("", HINT.sub("", text)).strip()
        if not text and not items:
            continue
        messages.append(dict(role=role, text=text, files=items))
    if not messages:
        raise ValueError("No visible messages in this thread")
    doc = dict(session=session_id(), messages=messages, files=files)
    (folder / "review.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return folder


def read_review(folder):
    folder = Path(folder).absolute()
    if (
        folder.parent != folder_root()
        or folder.resolve() != folder
        or (folder / "review.json").is_symlink()
    ):
        raise ValueError("Expected a private thread review directory")
    doc = json.loads((folder / "review.json").read_text(encoding="utf-8"))
    if doc["session"] != session_id():
        raise ValueError("Wrong thread for this context")
    return doc


def load_context(folder):
    # Backwards-compatible reader for unversioned local inspection only. CLI runs require a seal.
    if (folder / "map.json").exists() or (folder / "seal.json").exists():
        from council_evidence import load

        return load(folder)
    doc = read_review(folder)
    thread = {"messages": doc["messages"], "files": []}
    images = []
    for f in doc["files"]:
        n = f["index"]
        path = folder / f"file-{n}.txt"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_TEXT * 4:
            raise ValueError(f"Item {n} requires a reviewed extract or image description")
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            raise ValueError(f"Item {n} has no usable text")
        part = dict(index=n, name=f["name"], text=text)
        if f["image"]:
            photo = folder / f"file-{n}.jpg"
            if photo.is_symlink() or not photo.is_file():
                raise ValueError(f"Item {n} needs verified pixels")
            if len(images) >= MAX_IMAGES or photo.stat().st_size > 4 * 1024 * 1024:
                raise ValueError("Image limit; ask to narrow scope")
            images.append(base64.b64encode(photo.read_bytes()).decode("ascii"))
            part["image_index"] = len(images)
        thread["files"].append(part)
    check = json.dumps(thread, ensure_ascii=False)
    if len(check) > MAX_TEXT or sum(map(len, images)) > 16 * 1024 * 1024:
        raise ValueError(
            "Thread too large; ask for a smaller scope or reviewed digest. Nothing dispatched."
        )
    if SECRET.search(check):
        raise ValueError("Possible credential in thread; remove locally before sharing")
    return dict(session=doc["session"], thread=thread, images=images)


def store_context(folder, s):
    ctx = s.get("_context")
    if not ctx:
        return
    if ctx["session"] != session_id():
        raise ValueError("Wrong thread")
    data = json.dumps(ctx, ensure_ascii=False).encode()
    with (folder / "thread.json").open("xb") as out:
        out.write(data)
    s["context_meta"] = dict(
        digest=hashlib.sha256(data).hexdigest(),
        messages=len(ctx["thread"]["messages"]),
        files=len(ctx["thread"]["files"]),
        images=len(ctx["images"]),
    )
    if ctx.get("format"):
        s["context_meta"].update(format=ctx["format"], withheld=ctx["withheld"])


def restore_context(folder, s):
    if not s.get("context_meta"):
        return
    path = folder / "thread.json"
    if path.is_symlink():
        raise ValueError("Invalid evidence file")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != s["context_meta"]["digest"]:
        raise ValueError("Evidence changed")
    ctx = json.loads(data)
    if ctx["session"] != session_id():
        raise ValueError("Cannot resume a council from another thread")
    s["_context"] = ctx


def public_state(s):
    return {k: v for k, v in s.items() if k != "_context"}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("prepare")
    for cmd in ("check", "import-verified"):
        p = commands.add_parser(cmd)
        p.add_argument("folder", type=Path)
        if cmd == "import-verified":
            p.add_argument("index", type=int)
    args = parser.parse_args()
    if args.action == "prepare":
        folder = prepare()
        doc = read_review(folder)
        print(
            json.dumps(
                dict(folder=str(folder), messages=len(doc["messages"]), items=doc["files"]),
                ensure_ascii=False,
            )
        )
    elif args.action == "import-verified":
        f = next((f for f in read_review(args.folder)["files"] if f["index"] == args.index), None)
        if not f:
            raise ValueError("No such item")
        path = Path(f["source"])
        if (
            not path.is_absolute()
            or ".." in path.parts
            or path.resolve() != path
            or not path.is_file()
            or path.stat().st_size > MAX_BYTES
        ):
            raise ValueError("Not a local, verified regular file")
        extract(args.folder, args.index, f["name"], path.read_bytes())
        print("Review the extracted text or provide the image description")
    else:
        from council_evidence import info, load

        print(json.dumps(info(load(args.folder))))


if __name__ == "__main__":
    try:
        main()
    except sqlite3.Error:
        sys.exit(
            "Thread unavailable: unsupported or missing Hermes history schema. Use question-only mode instead."
        )
    except (ValueError, OSError, ImportError) as exc:
        sys.exit(str(exc))
