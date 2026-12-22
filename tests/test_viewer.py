"""Offline invariants for the read-only council monitor."""

import fcntl
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import c, fixture

fixture()
import viewer as v


class RoomTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(c, "ROOT", Path(tmp.name))
        root.start()
        self.addCleanup(root.stop)
        self.s = c.new_state("What about </script><script>attack()</script>?")
        self.folder = v.create(self.s)

    @staticmethod
    def answer(seat, messages):
        return dict(
            text="<think>private</think> Public <b>only</b>.", reported="internal", provider="secret"
        )

    def test_create_without_dispatch_and_scope(self):
        self.assertEqual(self.s["used"], 0)
        self.assertEqual(v.resolve(self.folder.name), self.folder)
        for name in ("..", "/tmp", "A" * 16, "deadbeefdeadbeef"):
            with self.assertRaises(ValueError):
                v.resolve(name)
        self.assertEqual(self.folder.stat().st_mode & 0o077, 0)
        self.assertEqual(v.snapshot(self.folder)["status"], "ready")

    def test_real_order_targets_and_subset(self):
        for panel in (["s3", "s1"], ["s4", "s2", "s3"], list(c.ROUTES)):
            s = c.new_state("question", panel)
            c.stage(s, self.answer, lambda: None)
            c.add_note(s, "test note")
            for _ in range(3):
                c.stage(s, self.answer, lambda: None)
            d = v.project(s, False)
            self.assertEqual(d["status"], "complete")
            self.assertEqual(len(d["events"]), len(panel) * 3 + 1)
            self.assertEqual(d["notes"], {"cross": "test note"})
            self.assertEqual(d["events"][-1]["seat"], s["moderator"])
            self.assertEqual(
                [e["seat"] for e in d["events"] if e["phase"] == "cross"], list(s["answers"]["cross"])
            )
            for e in d["events"]:
                packet = json.loads(c.prompt(s, e["phase"], e["seat"])[1]["content"])
                self.assertEqual(s["letters"].get(e["target"]), packet.get("target"))

    def test_public_only_and_no_script_breakout(self):
        c.stage(self.s, self.answer, lambda: None)
        self.s["extra"] = "secret"
        d = v.project(self.s, False)
        self.assertEqual(d["status"], "paused")
        html = v.render(d)
        for value in ("secret", "private", "internal", "</script><script>attack", "<b>only</b>"):
            self.assertNotIn(value, html)
        self.assertIn("Public ", html)
        self.assertIn("\\u003c/script>", html)
        self.assertIn('"watch":false', html)

    def test_active_pending_interruption_and_failure(self):
        def save():
            c.save_atomic(self.folder / "state.json", json.dumps(self.s))

        with (self.folder / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.s.update(active=True, errors={"s4": "HTTP 503", "s1": "interrupted or in flight"})
            save()
            live = v.snapshot(self.folder)
            self.assertEqual(live["status"], "live")
            self.assertEqual(live["working"], ["s1"])
            self.assertEqual(live["failed"], {"s4": "HTTP 503"})
        stopped = v.snapshot(self.folder)
        self.assertEqual(stopped["status"], "blocked")
        self.assertEqual(stopped["working"], [])
        self.assertEqual(stopped["failed"]["s1"], "Interrupted")
        self.s.update(active=False, errors={}, failure="provider setup failed")
        save()
        self.assertEqual(v.snapshot(self.folder)["status"], "blocked")

    def test_loopback_read_only_single_run(self):
        with v.Room(self.folder) as room:
            self.assertEqual(room.server_address[0], "127.0.0.1")
            worker = threading.Thread(target=room.serve_forever, daemon=True)
            worker.start()
            try:

                def get(path, verb="GET", headers=None):
                    conn = HTTPConnection(*room.server_address, timeout=3)
                    conn.request(verb, path, headers=headers or {})
                    r = conn.getresponse()
                    self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
                    payload = r.read()
                    conn.close()
                    return r.status, payload

                self.assertIn(b'"watch":true', get(room.path)[1])
                self.assertEqual(json.loads(get(room.path + "state")[1])["status"], "ready")
                for path in ("/", room.path + "state.json", room.path + "../state.json"):
                    self.assertEqual(get(path)[0], 404)
                self.assertNotEqual(get(room.path, "POST")[0], 200)
                self.assertNotEqual(get(room.path, headers={"Host": "other.test"})[0], 200)
                c.stage(self.s, self.answer, lambda: None)
                c.save_atomic(self.folder / "state.json", json.dumps(self.s))
                self.assertEqual(len(json.loads(get(room.path + "state")[1])["events"]), 4)
            finally:
                room.shutdown()
                worker.join(3)


if __name__ == "__main__":
    unittest.main()
