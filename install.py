"""Install only Council's allowlisted skill files into one Hermes home. Offline, no pip."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--home",
        type=Path,
        default=Path(os.getenv("HERMES_HOME") or "~/.hermes"),
        help="Hermes home of the intended profile",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Install only; configure later with /council setup",
    )
    parser.add_argument(
        "--check", action="store_true", help="Verify the bundled files without installing"
    )
    args = parser.parse_args()
    if sys.version_info < (3, 9) or os.name != "posix":
        parser.error("Use Python 3.9+ on macOS, Linux, or WSL.")
    os.umask(0o077)
    home = args.home.expanduser().resolve()
    dest = home / "skills/council"
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    files = {}
    for name, digest in manifest["files"].items():
        p = Path(name)
        if not (
            name == "SKILL.md"
            or (
                len(p.parts) == 2
                and p.parts[0] in ("scripts", "templates", "references")
                and ".." not in p.parts
            )
        ):
            parser.error("Unexpected file path in manifest")
        src = ROOT / "council" / p
        if src.resolve() != src or not src.is_file():
            parser.error(f"Missing or linked source: {name}")
        data = src.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            parser.error(f"Integrity check failed: {name}")
        files[name] = data
    if "SKILL.md" not in files or "scripts/panel.py" not in files:
        parser.error("Incomplete archive")
    print(f"Council {manifest['version']} · {len(files)} skill files verified")
    if args.check:
        return
    if dest.parent.is_symlink() or dest.is_symlink() or dest.exists():
        parser.error(f"Refusing to overwrite an existing skill or follow a linked directory: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    for alternative in dest.parent.glob("*/council/SKILL.md"):
        parser.error(f"Another Council is already installed: {alternative}")
    staging = Path(tempfile.mkdtemp(dir=dest.parent, prefix=".council-stage-"))
    try:
        for name, data in files.items():
            out = staging / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
            if out.read_bytes() != data:
                raise OSError("Copy verification failed")
        staging.rename(dest)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    print(f"Installed: {dest}")
    if sys.stdin.isatty() and not args.non_interactive and not (home / "council.json").exists():
        if input("Configure your panel now? [Y/n] ").strip().lower() not in ("n", "no"):
            sys.path.insert(0, str(dest / "scripts"))
            from panel import save, wizard

            save(wizard(), home / "council.json")
    if not (home / "council.json").exists():
        print("Start a new Hermes chat in this profile and send /council setup.")
    else:
        print(
            "Existing configuration retained. Run /council doctor in a new chat."
            if args.non_interactive
            else "Start a new Hermes chat and send /council doctor."
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, EOFError, KeyboardInterrupt) as exc:
        sys.exit(str(exc) or "Setup cancelled. Run /council setup to continue.")
