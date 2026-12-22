"""Thread scoping, public data and attachment delivery without provider calls."""

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import c, fixture

fixture()
import viewer as v


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(c, "load_context"), "No per-thread evidence input")
        import thread_context as tc

        self.tc = tc
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for setter in (
            patch.object(tc, "HOME", self.root),
            patch.object(c, "ROOT", self.root / "cache/scratch/council"),
            patch.dict(
                os.environ,
                HERMES_SESSION_ID="mine",
                HERMES_SESSION_KEY="key",
                HERMES_HOME=str(self.root),
            ),
        ):
            setter.start()
            self.addCleanup(setter.stop)
        self.db = sqlite3.connect(self.root / "state.db")
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE sessions (id,session_key,profile_name);
        INSERT INTO sessions VALUES ('mine','key','default'),('other','key','default');
        CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id,role,content,message_uid,platform_message_id,display_kind,active,compacted,_compressed_summary,tool_calls,reasoning);
        CREATE TABLE session_admissions (target_session_id,admission_id,payload_json,status,outcome);
        """)
        for index, (sid, role, text, uid, kind) in enumerate(
            [
                ("mine", "user", "Old premise", "a", None),
                ("mine", "user", "Old premise", "a", None),
                ("mine", "user", "[Recent Summary (d0, node 4)]\nLEAK", "b", None),
                ("mine", "assistant", "Visible reply", "c", None),
                ("mine", "system", "LEAK", "d", None),
                ("mine", "tool", "LEAK", "e", None),
                ("other", "user", "LEAK", "f", None),
                ("mine", "assistant", "LEAK", "g", "hidden"),
                ("mine", "user", "Latest question", "h", None),
            ]
        ):
            self.db.execute(
                "insert into messages values(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    index,
                    sid,
                    role,
                    text,
                    uid,
                    uid,
                    kind,
                    int(index > 1),
                    int(index < 2),
                    0,
                    None,
                    "LEAK",
                ),
            )
        self.db.commit()

    def media(self, name, data, session="mine", admission="h", path=None):
        digest = hashlib.sha256(data).hexdigest()
        p = path or self.root / "cache/documents/native-inputs" / digest / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        payload = {"attachments_v1": {"media": [dict(path=str(p), size=len(data), sha256=digest)]}}
        self.db.execute(
            "insert into session_admissions values(?,?,?,?,?)",
            (session, admission, json.dumps(payload), "terminal", "completed"),
        )
        self.db.commit()
        return p

    def test_public_scoping_and_safe_replay(self):
        self.media("test.md", b"File premise")
        self.media("other.md", b"LEAK", "other")
        self.media("future.md", b"LEAK", "mine", "other-turn")
        folder = self.tc.prepare()
        ctx = c.load_context(folder)
        self.assertNotIn("LEAK", json.dumps(ctx))
        self.assertEqual(json.dumps(ctx).count("Old premise"), 1)
        self.assertIn("Visible reply", json.dumps(ctx))
        self.assertIn("File premise", json.dumps(ctx))
        s = c.new_state("Question")
        s["_context"] = ctx
        run = v.create(s)
        self.assertNotIn("File premise", (run / "state.json").read_text())
        s = json.loads((run / "state.json").read_text())
        c.restore_context(run, s)
        for phase in ("opening", "cross", "rebuttal", "synthesis"):
            for seat in c.seats(s, phase):
                data = json.loads(c.prompt(s, phase, seat)[1]["content"])
                self.assertEqual(data["thread"], ctx["thread"])
            c.stage(s, lambda *_: dict(text="Public answer"), lambda: None)
        self.assertNotIn("File premise", c.transcript(s))
        self.assertNotIn("Old premise", v.render(v.project(s, False)))
        with patch.dict(os.environ, HERMES_SESSION_ID="other"):
            with self.assertRaises(ValueError):
                c.load_context(folder)
            with self.assertRaises(ValueError):
                c.restore_context(run, s)

    def test_image_caption_for_local_pixels_for_cloud(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Optional Pillow not installed")
        import io

        buf = io.BytesIO()
        Image.new("RGB", (30, 20), "red").save(buf, format="PNG")
        self.media("plot.png", buf.getvalue())
        folder = self.tc.prepare()
        with self.assertRaises(ValueError):
            c.load_context(folder)
        (folder / "file-1.txt").write_text("A red test rectangle.")
        s = c.new_state("Question")
        s["_context"] = c.load_context(folder)
        for seat in s["panel"]:
            pack = c.prompt(s, "opening", seat)[1]["content"]
            if seat == "s1":
                self.assertIsInstance(pack, str)
            else:
                self.assertTrue(pack[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
                pack = pack[0]["text"]
            self.assertIn("red test rectangle", pack)
            self.assertEqual(json.loads(pack)["history"], [])
        self.assertNotIn("red test rectangle", v.render(v.project(s, False)))

    def test_wrong_key_and_prompt_paths_are_not_authority(self):
        with patch.dict(os.environ, HERMES_SESSION_KEY="wrong"):
            with self.assertRaises(ValueError):
                self.tc.prepare()
        trap = self.root / "private.txt"
        trap.write_text("LEAK")
        self.db.execute(
            "update messages set content=? where message_uid=?",
            ("[User attached file: " + str(trap) + "]", "h"),
        )
        self.db.commit()
        folder = self.tc.prepare()
        self.assertFalse((folder / "file-1.txt").exists())
        with self.assertRaises(ValueError):
            c.load_context(folder)

    def test_changed_bytes_and_credentials_block(self):
        p = self.media("test.txt", b"Clean")
        p.write_text("Dirty")
        with self.assertRaises(ValueError):
            c.load_context(self.tc.prepare())
        self.db.execute("delete from session_admissions")
        self.db.execute(
            "update messages set content=? where message_uid=?", ("api_key=not-a-real-secret-value", "h")
        )
        self.db.commit()
        with self.assertRaises(ValueError):
            c.load_context(self.tc.prepare())

    def test_private_markup_and_inline_system_noise(self):
        self.db.execute(
            "update messages set content=? where message_uid=?",
            ("<think>LEAK</think>Visible reply", "c"),
        )
        self.db.commit()
        evidence = json.dumps(c.load_context(self.tc.prepare()))
        self.assertIn("Visible reply", evidence)
        self.assertNotIn("LEAK", evidence)

    def test_oversize_never_silently_truncates(self):
        self.media("huge.txt", b"X" * 150000)
        with self.assertRaises(ValueError):
            c.load_context(self.tc.prepare())


if __name__ == "__main__":
    unittest.main()
