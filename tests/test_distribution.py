"""Portable package acceptance tests. Use isolated homes, synthetic providers and no paid APIs."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Distribution(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "Test Profile"
        self.home.mkdir()
        self.env = {
            "PATH": os.defpath,
            "HOME": self.tmp.name,
            "HERMES_HOME": str(self.home),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.dest = self.home / "skills/council"
        self.cfg = self.home / "council.json"
        self.q = self.home / "input.txt"
        self.q.write_text("Should the library extend its hours?", encoding="utf-8")
        self.config = {
            "moderator": "s2",
            "seats": [
                {"label": "Cedar", "provider": "hermes-one", "model": "first"},
                {"label": "Lake", "provider": "hermes-two", "model": "second", "vision": True},
            ],
        }

    def cli(self, script, *args, ok=True, stdin=None):
        file = ROOT / "install.py" if script == "install" else self.dest / "scripts" / script
        self.assertTrue(file.is_file(), f"Missing entry point {file.name}")
        p = subprocess.run(
            [sys.executable, "-B", str(file), *map(str, args)],
            cwd=self.tmp.name,
            env=self.env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if ok:
            self.assertEqual(p.returncode, 0, (p.stdout, p.stderr))
        else:
            self.assertNotEqual(p.returncode, 0, p.stdout)
        return p

    def install(self):
        self.cli("install", "--non-interactive")
        self.assertTrue((self.dest / "SKILL.md").is_file())
        self.assertTrue((self.dest / "templates/room.html").is_file())

    def configure(self, config=None, ok=True):
        path = self.home / "proposal.json"
        path.write_text(json.dumps(config or self.config))
        return self.cli("panel.py", "setup", "--from-file", path, ok=ok)

    def test_install_and_conflict(self):
        self.install()
        self.assertFalse(self.cfg.exists())
        self.cli("panel.py", "doctor", ok=False)
        for seat in self.config["seats"]:
            seat.update(provider="compatible", base_url="http://localhost:11434/v1")
        self.configure()
        report = json.loads(self.cli("panel.py", "doctor").stdout)
        self.assertEqual(report["moderator"], "s2")
        self.assertEqual(len(report["seats"]), 2)
        self.assertEqual(self.cfg.stat().st_mode & 0o077, 0)
        original = self.cfg.read_bytes()
        (self.dest / "mine").write_text("Keep this")
        self.cli("install", "--non-interactive", ok=False)
        self.assertTrue((self.dest / "mine").exists())
        self.assertEqual(original, self.cfg.read_bytes())
        self.configure(ok=False)
        self.assertFalse((self.home / "config.yaml").exists())

    def test_reject_unsafe_or_invalid_config(self):
        self.install()
        for fields in [
            dict(api_key="do-not-store"),
            dict(provider="auto"),
            dict(label="<img>"),
            dict(vision="true"),
            dict(provider="compatible", base_url="http://outside.example/v1"),
            dict(provider="compatible", base_url="https://user:password@example.org/v1"),
            dict(provider="compatible", base_url="https://example.org/v1?secret=bad"),
            dict(provider="compatible", base_url="https://example.org/v1", key_env="HOME"),
            dict(aliases=["*"]),
            dict(model=""),
            dict(evidence_bytes=0),
        ]:
            cfg = json.loads(json.dumps(self.config))
            cfg["seats"][0].update(fields)
            with self.subTest(fields=fields):
                p = self.configure(cfg, ok=False)
                self.assertNotIn("do-not-store", p.stderr + p.stdout)
                self.assertFalse(self.cfg.exists())
        self.configure(dict(moderator="s4", seats=self.config["seats"]), ok=False)
        self.configure(dict(moderator="s1", seats=self.config["seats"][:1]), ok=False)

    def test_live_http_contract_and_replay(self):
        log = []

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                state = json.loads(body["messages"][1]["content"])
                log.append((self.path, body["model"], state["phase"], self.headers.get("Authorization")))
                out = json.dumps(
                    {
                        "model": body["model"],
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {"content": "Fixture " + state["phase"]},
                            }
                        ],
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        with ThreadingHTTPServer(("127.0.0.1", 0), Stub) as http:
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                self.install()
                self.env["COUNCIL_TEST_KEY"] = "ephemeral-only"
                for seat in self.config["seats"]:
                    seat.update(
                        provider="compatible",
                        base_url=f"http://127.0.0.1:{http.server_port}/v1",
                        key_env="COUNCIL_TEST_KEY",
                    )
                self.configure()
                self.cli("panel.py", "doctor")
                self.assertEqual(log, [])
                first = json.loads(
                    self.cli(
                        "council.py",
                        "new",
                        "--question-only",
                        "--input",
                        self.q,
                        "--rounds",
                        "3",
                        "--step",
                    ).stdout
                )
                self.assertEqual(first["status"], "paused")
                self.assertEqual(len(log), 2)
                saved = self.cfg.read_text()
                self.cfg.write_text(saved.replace("first", "not-the-original"))
                self.cli("council.py", "resume", first["id"], ok=False)
                self.assertEqual(len(log), 2)
                self.cfg.write_text(saved)
                final = json.loads(self.cli("council.py", "resume", first["id"]).stdout)
                self.assertEqual((final["status"], final["used"]), ("complete", 7))
                self.assertEqual(log[-1][1:3], ("second", "synthesis"))
                self.assertTrue(
                    all(r[3] == "Bearer ephemeral-only" and r[0] == "/v1/chat/completions" for r in log)
                )
                self.cfg.unlink()
                html = Path(self.cli("viewer.py", "export", first["id"]).stdout.strip()).read_text()
                self.assertIn("Cedar", html)
                self.assertIn("Lake", html)
                for text in ("ephemeral-only", "127.0.0.1", "COUNCIL_TEST_KEY"):
                    self.assertNotIn(text, html)
                    self.assertNotIn(text, (Path(final["transcript"]).parent / "state.json").read_text())
            finally:
                http.shutdown()
                worker.join(3)

    def test_wizard(self):
        self.install()
        self.cli("panel.py", "setup", stdin="2\nSky\nexample-a\nalpha\nn\nSea\nexample-b\nbeta\ny\n2\n")
        self.assertEqual(json.loads(self.cfg.read_text())["moderator"], "s2")
        self.assertEqual(json.loads(self.cfg.read_text())["seats"][1]["vision"], True)

    def test_missing_key_prevents_any_call(self):
        self.install()
        for seat in self.config["seats"]:
            seat.update(
                provider="compatible",
                base_url="http://localhost:11434/v1",
                key_env="COUNCIL_MISSING_KEY",
            )
        self.configure()
        report = json.loads(self.cli("panel.py", "doctor", ok=False).stdout)
        self.assertTrue(report["issues"])
        result = json.loads(
            self.cli("council.py", "new", "--question-only", "--input", self.q, ok=False).stdout
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["used"], 0)

    def test_no_implicit_context_and_no_redirects(self):
        self.install()
        hits = []

        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                hits.append(self.path)
                self.send_response(307)
                self.send_header("Location", "/other")
                self.end_headers()

            def do_GET(self):
                hits.append(self.path)
                self.send_error(500)

        with ThreadingHTTPServer(("127.0.0.1", 0), Redirect) as http:
            worker = threading.Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                for s in self.config["seats"]:
                    s.update(provider="compatible", base_url=f"http://127.0.0.1:{http.server_port}/v1")
                self.configure()
                self.cli("council.py", "new", "--input", self.q, ok=False)
                self.assertFalse(hits)
                report = json.loads(
                    self.cli(
                        "council.py",
                        "new",
                        "--input",
                        self.q,
                        "--question-only",
                        "--rounds",
                        "1",
                        ok=False,
                    ).stdout
                )
                self.assertEqual(report["status"], "blocked")
                self.assertEqual(hits, ["/v1/chat/completions"] * 2)
            finally:
                http.shutdown()
                worker.join(3)

    def test_reject_equivalent_endpoints(self):
        self.install()
        for url, seat in zip(
            ["http://localhost:11434/v1", "http://localhost:11434/v1/"], self.config["seats"]
        ):
            seat.update(model="same-model", provider="compatible", base_url=url)
        self.configure(ok=False)

    def test_fresh_profile_context_guard(self):
        self.install()
        self.cli("thread_context.py", "prepare", ok=False)
        self.assertFalse((self.home / "state.db").exists())


if __name__ == "__main__":
    unittest.main()
