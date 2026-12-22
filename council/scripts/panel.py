"""Offline Council setup and configuration validation. No model calls."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from council_v3 import parse

HOME = Path(os.getenv("HERMES_HOME") or "~/.hermes").expanduser().resolve()
CONFIG = HOME / "council.json"
SLOTS = ("s1", "s2", "s3", "s4")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def clean_id(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 192
        and value == value.strip()
        and value.isprintable()
        and not any(x in value for x in ("://", "?", "@", "\\", "<", ">", '"'))
        and not value.startswith(("sk-", "AIza", "ghp_", "REPLACE_", "/"))
    )


def validate(config):
    require(
        type(config) is dict and not set(config) - {"moderator", "seats"},
        "Use only moderator and seats in council.json.",
    )
    rows = config.get("seats")
    require(type(rows) is list and 2 <= len(rows) <= 4, "Choose 2–4 seats.")
    result = {}
    for slot, raw in zip(SLOTS, rows):
        require(
            type(raw) is dict
            and not set(raw)
            - {
                "provider",
                "model",
                "label",
                "vision",
                "base_url",
                "key_env",
                "aliases",
                "evidence_bytes",
                "stream",
            },
            f"{slot}: unexpected setting. Never store keys here.",
        )
        row = dict(raw)
        provider = row.get("provider")
        model = row.get("model")
        require(
            isinstance(provider, str)
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,79}", provider)
            and provider.lower() not in ("auto", "default", "none")
            and not provider.startswith("REPLACE_"),
            f"{slot}: specify an exact provider.",
        )
        require(clean_id(model), f"{slot}: specify an exact model ID, not a URL or token.")
        label = row.setdefault("label", slot.upper())
        require(
            isinstance(label, str)
            and re.fullmatch(r"[\w.-]{1,8}", label)
            and all(label.casefold() != s["label"].casefold() for s in result.values()),
            f"{slot}: unique label required (1–8 letters, digits, dots, underscores or dashes).",
        )
        require(
            type(row.setdefault("vision", False)) is bool
            and type(row.setdefault("stream", provider == "google-ai-ultra")) is bool,
            "vision and stream must be true or false.",
        )
        n = row.setdefault("evidence_bytes", 16000)
        require(type(n) is int and 8000 <= n <= 32000, "evidence_bytes must be 8000–32000.")
        aliases = row.setdefault("aliases", [])
        require(
            isinstance(aliases, list)
            and len(aliases) <= 10
            and all(clean_id(a) and "*" not in a for a in aliases),
            "Only explicit model aliases are allowed.",
        )
        if provider == "compatible":
            url = row.get("base_url")
            require(
                isinstance(url, str) and not re.search(r"[\s\\?#]", url),
                "Provide a clean API base URL, without tokens or parameters.",
            )
            u = urlsplit(url)
            require(
                u.hostname
                and u.username is None
                and u.password is None
                and (
                    u.scheme == "https"
                    or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1"))
                ),
                "Use HTTPS or loopback HTTP. No embedded credentials.",
            )
            require(
                not u.path.endswith("/chat/completions") and u.port != 0,
                "Use an API base, not the full completions URL.",
            )
            row["base_url"] = url.rstrip("/")
            if "key_env" in row:
                require(
                    type(row["key_env"]) is str
                    and re.fullmatch("COUNCIL_[A-Z0-9_]+_KEY", row["key_env"]),
                    "Use a dedicated environment variable named COUNCIL_<NAME>_KEY.",
                )
            require(not row["stream"], "Direct compatible endpoints use non-streaming chat completions.")
        else:
            require(
                "key_env" not in row and "base_url" not in row,
                "For native providers use Hermes authentication and routing, not per-seat secrets.",
            )
        require(
            all(
                (provider, model, row.get("base_url")) != (s["provider"], s["model"], s.get("base_url"))
                for s in result.values()
            ),
            "Choose distinct models or endpoints.",
        )
        result[slot] = row
    chair = config.get("moderator", "s1")
    require(
        isinstance(chair, str) and chair in result, "Moderator must be a configured slot such as s1."
    )
    return {"seats": result, "moderator": chair}


def load(path=None):
    path = CONFIG if path is None else path
    require(
        path.is_file() and not path.is_symlink(),
        f"No regular configuration at {path}. Run /council setup.",
    )
    require(path.stat().st_size < 65536, "Panel config is too large.")
    return validate(parse(path.read_bytes()))


def signature(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def save(proposal, path=None):
    path = CONFIG if path is None else path
    validate(proposal)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(proposal, f, indent=2, ensure_ascii=False)
            f.write("\n")
    except FileExistsError:
        raise ValueError(
            f"Configuration exists. Review or edit {path}; setup never overwrites it."
        ) from None
    require(load(path) == validate(proposal), "Configuration verification failed.")
    return path


def wizard():
    print(
        "Use exact Hermes provider and model IDs, or “compatible” for a Chat Completions endpoint. Never enter API keys."
    )
    count = int(input("How many seats? [2–4, default 2] ") or "2")
    require(2 <= count <= 4, "Choose 2–4 seats.")
    seats = []
    for i in range(1, count + 1):
        label = input(f"Seat {i} display name (1–8 characters): ").strip() or f"S{i}"
        provider = input("Provider ID or compatible: ").strip()
        model = input("Exact model ID: ").strip()
        row = dict(
            label=label,
            provider=provider,
            model=model,
            vision=input("Send approved images to this model? [y/N] ").lower() in ("y", "yes"),
        )
        if provider == "compatible":
            row["base_url"] = input("API base URL (usually ends in /v1): ").strip()
            key = input("Dedicated variable NAME like COUNCIL_LOCAL_KEY (blank for no key): ").strip()
            if key:
                row["key_env"] = key
        seats.append(row)
    return {"seats": seats, "moderator": "s" + (input("Moderator seat number [1]: ").strip() or "1")}


def hermes_root():
    override = os.getenv("COUNCIL_HERMES_ROOT")
    paths = (
        [Path(override).expanduser()]
        if override
        else [HOME / "hermes-agent", Path.home() / ".hermes/hermes-agent"]
    )
    return next(
        (
            p
            for p in paths
            if (p / "hermes_bootstrap.py").is_file() and (p / "agent/auxiliary_client.py").is_file()
        ),
        None,
    )


def doctor(config):
    seats = config["seats"]
    problems = []
    for k, seat in seats.items():
        if seat.get("key_env") and not os.getenv(seat["key_env"]):
            problems.append(f"{k}: missing {seat['key_env']}")
    native = any(s["provider"] != "compatible" for s in seats.values())
    if native and hermes_root() is None and importlib.util.find_spec("hermes_bootstrap") is None:
        problems.append(
            "Native adapter not found. Set COUNCIL_HERMES_ROOT to the Hermes Agent checkout and run with its Python."
        )
    count = len(seats)
    return dict(
        configuration="valid",
        config=str(CONFIG),
        moderator=config["moderator"],
        seats={
            k: {field: s[field] for field in ("label", "model", "provider", "vision", "evidence_bytes")}
            for k, s in seats.items()
        },
        default_call_cap=3 * count + 15,
        issues=problems,
        network="not tested",
        pillow=importlib.util.find_spec("PIL") is not None,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    cmd = ap.add_subparsers(dest="command", required=True)
    cmd.add_parser("setup").add_argument("--from-file", type=Path)
    cmd.add_parser("doctor")
    cmd.add_parser("paths")
    args = ap.parse_args()
    if args.command == "paths":
        scratch = HOME / "cache/scratch"
        scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
        root = hermes_root()
        print(
            json.dumps(
                {
                    "config": str(CONFIG),
                    "scratch": str(scratch),
                    "hermes_python": str(root / "venv/bin/python") if root else None,
                }
            )
        )
        return
    if args.command == "setup":
        proposal = parse(args.from_file.read_bytes()) if args.from_file else wizard()
        print(f"Saved {save(proposal)}. Run /council doctor. No requests sent.")
        return
    report = doctor(load())
    print(json.dumps(report, indent=2))
    return 2 if report["issues"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, EOFError, KeyboardInterrupt) as exc:
        sys.exit(str(exc) or "Cancelled.")
