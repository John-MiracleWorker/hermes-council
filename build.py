"""Assemble the shareable archive from a fixed list, never the contents of a profile."""

import argparse
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
SKILL = [
    "SKILL.md",
    "references/continuity.md",
    "references/setup.md",
    "references/LICENSE.md",
    "templates/panel.example.json",
    "templates/room.html",
] + [
    "scripts/" + n + ".py"
    for n in (
        "panel",
        "transport",
        "council",
        "viewer",
        "council_v3",
        "council_evidence",
        "thread_context",
    )
]
PROJECT = ["README.md", "NOTICE.md", "LICENSE", "install.py", "build.py", "manifest.json",
           "docs/room.png", "docs/phone.png", "docs/transcript.png", "examples/library.md", "examples/library.html"] + [
    "tests/" + n + ".py"
    for n in (
        "fixtures",
        "test_adaptive",
        "test_council",
        "test_continuity",
        "test_distribution",
        "test_thread",
        "test_viewer",
    )
]
VERSION = "0.5.1"


def content(name):
    path = ROOT / name
    if path.resolve() != path or not path.is_file():
        raise ValueError("Not an ordinary source file: " + name)
    return path.read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT.parent)
    args = parser.parse_args()
    if f"version: {VERSION}\n" not in content("council/SKILL.md").decode():
        raise ValueError("Version mismatch")
    files = {n: hashlib.sha256(content("council/" + n)).hexdigest() for n in SKILL}
    manifest = ROOT / "manifest.json"
    if manifest.is_symlink():
        raise ValueError("Linked manifest")
    manifest.write_text(
        json.dumps({"version": VERSION, "files": files}, indent=2) + "\n", encoding="utf-8"
    )
    name = f"hermes-council-{VERSION}"
    args.out.mkdir(parents=True, exist_ok=True)
    dest = args.out / (name + ".zip")
    if dest.is_symlink():
        raise ValueError("Linked archive")
    names = PROJECT + ["council/" + n for n in SKILL]
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for item in sorted(names):
            entry = zipfile.ZipInfo(name + "/" + item)
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, content(item), compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(dest) as z:
        if z.testzip() or len(z.namelist()) != len(names):
            raise ValueError("Invalid archive")
        for item in names:
            if z.read(name + "/" + item) != content(item):
                raise ValueError("Contents changed during build")
    print(dest)
    print(hashlib.sha256(dest.read_bytes()).hexdigest(), len(names), "files")


if __name__ == "__main__":
    main()
