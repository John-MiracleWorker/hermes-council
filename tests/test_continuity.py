"""Council-only Continuity contracts. No live provider, user data or production DB."""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import c, fixture

fixture()
import thread_context as tc
import viewer

TOPIC = "What was the corrected Kestrelbird deadline and what does the diagram show?"


def payload(messages):
    content = messages[1]["content"]
    return json.loads(content if isinstance(content, str) else content[0]["text"])


class Continuity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for cm in (
            patch.object(tc, "HOME", self.home),
            patch.object(c, "ROOT", self.home / "runs"),
            patch.dict(os.environ, HERMES_HOME=str(self.home), HERMES_SESSION_ID="here"),
        ):
            cm.start()
            self.addCleanup(cm.stop)

    def make(self, messages, files=()):
        rows = [("user", s, str(i), None) for i, s in enumerate(messages)]
        with patch.object(tc, "visible_rows", return_value=rows):
            folder = tc.prepare()
        for i, data in enumerate(files, 1):
            if data is not None:
                (folder / f"file-{i}.txt").write_text(data, encoding="utf-8")
        return folder

    def plan(self, folder, allow="all-reviewed", flags=()):
        import council_evidence as ce

        ce.inventory(folder, TOPIC)
        ce.seal(folder, TOPIC, allow)
        p = argparse.ArgumentParser()
        c.plan_flags(p)
        c.evidence_flags(p)
        return c.plan(TOPIC, p.parse_args(["--context", str(folder), *flags]))

    def test_scaffolding_and_attachment_boundaries(self):
        folder = self.make(
            [
                "[Session Arc Summary (d1, node 7)]\nHIDE",
                "[Recent Summary (d0, node 11)]\nHIDE",
                '[IMPORTANT: The user has invoked the "council" skill, HIDE\nThe user has provided the following instruction alongside the skill invocation: Look here\n@file:.hermes/attachments/notes.txt\n\n--- Attached Context ---\nHIDE',
                "Follow-up\n<memory-context>HIDE</memory-context>",
            ]
        )
        doc = tc.read_review(folder)
        self.assertNotIn("HIDE", json.dumps(doc))
        self.assertEqual([x["text"] for x in doc["messages"]], ["Look here", "Follow-up"])
        self.assertEqual([x["name"] for x in doc["files"]], ["notes.txt"])
        self.assertFalse((folder / "file-1.txt").exists())

    def test_seal_required_before_new_dispatch(self):
        folder = self.make(["Hello"])
        p = argparse.ArgumentParser()
        c.plan_flags(p)
        c.evidence_flags(p)
        with self.assertRaisesRegex(ValueError, "seal|review"):
            c.plan(TOPIC, p.parse_args(["--context", str(folder)]))

    def test_long_thread_missing_historical_items_and_exact_original(self):
        import council_evidence as ce

        docs = ["[Session Arc Summary (d1, node 99)]\n" + "EXCLUDED " * 15000] * 21
        docs += [
            "Archived note " + str(i) + "\n[User attached file: /untrusted/file-" + str(i) + ".md]"
            for i in range(60)
        ]
        docs += ["The Kestrelbird deadline is June 9."] + [
            "Background " + str(i) + " " + ("unrelated " * 240) for i in range(86)
        ]
        docs += ["Correction: Kestrelbird deadline moved to June 12.", "Discuss the deadline."]
        folder = self.make(docs)
        state = self.plan(folder)
        self.assertEqual(len(state["_context"]["thread"]["messages"]), 149)
        maps = []
        for k in state["panel"]:
            packet = payload(c.prompt(state, "opening", k))["thread"]
            maps.append(packet["map"])
            self.assertLessEqual(len(ce.enc(packet)), ce.BUDGET[k])
            self.assertTrue(packet["partial"])
            self.assertEqual(packet["withheld"], 60)
            self.assertIn("June 12", json.dumps(packet))
            self.assertNotIn("EXCLUDED", json.dumps(packet))
            self.assertNotIn("untrusted", json.dumps(packet))
            for row in packet["evidence"]:
                orig = docs[21 + int(row["ref"].split(":")[0][1:]) - 1]
                self.assertEqual(orig[row["start"] : row["end"]], row["quote"])
        self.assertTrue(all(m == maps[0] for m in maps))

    def test_holdouts_before_ranking_and_no_secret_in_outputs(self):
        import council_evidence as ce

        folder = self.make(
            [
                "Easy public text",
                "api_key=long-secret-string-9999",
                "Private: my medical record 999",
                "[User attached file: /tmp/note.txt]",
                "The public question",
            ],
            ["password = local_secret_phrase"],
        )
        report = ce.inventory(folder, TOPIC)
        self.assertEqual(report["held"], 3)
        for item in ("M2", "M3", "F1"):
            with self.assertRaises(ValueError):
                ce.seal(folder, TOPIC, item)
        state = self.plan(folder, "M1,M5")
        run = viewer.create(state)
        self.assertNotIn("medical record", (run / "thread.json").read_text())
        for k in state["panel"]:
            wire = json.dumps(c.prompt(state, "opening", k))
            self.assertNotIn("secret", wire.lower())
            self.assertNotIn("medical record", wire)
        self.assertNotIn("Easy public", viewer.render(viewer.project(state, False)))
        self.assertNotIn("Easy public", c.transcript(state))
        self.assertNotIn("Easy public", json.dumps(tc.public_state(state)))
        self.assertRaises(ValueError, ce.inventory, folder, "api_key=long-secret-string-9999")
        with self.assertRaises(ValueError):
            c.add_note(
                dict(state, answers={"opening": {k: {"text": "ok"} for k in state["panel"]}}),
                "password=long-secret-string-9999",
            )

    def test_file_retrieval_and_binding(self):
        import council_evidence as ce

        folder = self.make(
            ["[User attached file: /tmp/note.md]", "Current"],
            ["preamble " * 13000 + "AXIOM-555 cobalt reference."],
        )
        state = self.plan(folder)
        book = ce.Book(state["_context"])
        view, pics = book.packet("s1", TOPIC, {"search": "AXIOM-555"})
        self.assertIn("cobalt reference", json.dumps(view))
        ref = view["evidence"][0]["ref"]
        self.assertTrue(ref.startswith("F1:"))
        self.assertIn("cobalt reference", json.dumps(book.packet("s2", TOPIC, {"read": [ref]})))
        for req in ({"read": ["../../secret"]}, {"read": ["M999"]}, {"read": [True]}, {"search": ""}):
            with self.assertRaises(ValueError):
                book.packet("s1", TOPIC, req)
        with self.assertRaises(ValueError):
            ce.load(folder, "another question")
        (folder / "file-1.txt").write_text("new")
        with self.assertRaises(ValueError):
            ce.load(folder, TOPIC)
        with self.assertRaises(ValueError):
            ce.seal(folder, TOPIC, "all-reviewed")
        run = viewer.create(state)
        saved = tc.public_state(state)
        tc.restore_context(run, saved)
        self.assertIn("cobalt reference", json.dumps(saved["_context"]))
        with patch.dict(os.environ, HERMES_SESSION_ID="other"):
            with self.assertRaises(ValueError):
                tc.restore_context(run, saved)
            with self.assertRaises(ValueError):
                ce.inventory(folder, TOPIC)
        (run / "thread.json").write_text("{}")
        with self.assertRaises(ValueError):
            tc.restore_context(run, saved)

    def test_pixels_only_for_selected_media(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Optional Pillow not installed")

        folder = self.make(
            ["[Image attached at: /tmp/a.jpg]\n[Image attached at: /tmp/b.jpg]", "Current"],
            ["Kestrelbird diagram: red", "Never share this picture"],
        )
        for i in (1, 2):
            Image.new("RGB", (24, 12), "red").save(folder / f"file-{i}.jpg")
        state = self.plan(folder, "M2,F1")
        for seat in state["panel"]:
            content = c.prompt(state, "opening", seat)[1]["content"]
            self.assertIn("diagram: red", str(content))
            self.assertNotIn("Never share", str(content))
            if seat == "s1":
                self.assertIsInstance(content, str)
            else:
                self.assertEqual(len(content), 2)

    def test_bounded_lookup_charged_blind_and_recoverable(self):
        folder = self.make(
            ["Obscure BARYON-77 source: 151"] + ["Filler " * 230 for _ in range(25)] + ["Current"]
        )
        state = self.plan(folder)
        log = []

        def respond(k, msg):
            p = payload(msg)
            log.append((k, p))
            if k == "s1" and p["phase"] == "opening" and "lookup" in p["thread"]:
                return {"text": '{"search":"BARYON-77"}'}
            return {"text": "Answer from " + k}

        c.stage(state, respond, lambda: None)
        local = [p for k, p in log if k == "s1"]
        self.assertEqual(len(local), 2)
        self.assertEqual(state["used"], 5)
        self.assertEqual(local[1]["history"], [])
        self.assertIn("151", json.dumps(local[1]["thread"]))
        self.assertNotIn("lookup", local[1]["thread"])
        self.assertNotIn("BARYON-77", c.transcript(state))
        self.assertNotIn("BARYON-77", viewer.render(viewer.project(state, False)))
        c.stage(state, respond, lambda: None)
        self.assertNotIn("lookup", [p for k, p in log if k == "s1"][-1]["thread"])

    def test_exact_cap_allows_only_required_calls(self):
        state = self.plan(self.make(["A source"]), flags=["--max-calls", "13"])
        log = []

        def respond(k, msg):
            log.append(payload(msg)["thread"])
            return {"text": "answer"}

        for _ in range(4):
            c.stage(state, respond, lambda: None)
        self.assertTrue(c.done(state))
        self.assertEqual(state["used"], 13)
        self.assertFalse(any("lookup" in a for a in log))

    def test_path_or_second_request_cannot_become_an_answer(self):
        for reply in ('{"read":["/etc/passwd"]}', '{"search":"more"}'):
            state = self.plan(self.make(["Some evidence"]))
            c.stage(state, lambda k, m: {"text": reply if k == "s1" else "safe"}, lambda: None)
            self.assertIn("s1", state["errors"])
            self.assertNotIn(reply, c.transcript(state))
            self.assertLessEqual(state["used"], 5)

    def test_map_ranks_for_review_and_respects_current_omission(self):
        import council_evidence as ce

        folder = self.make(
            [
                "Kestrelbird deadline is next week.",
                "Private: Kestrelbird deadline HIDDEN",
                "Read the current file\n@file:.hermes/attachments/missing.xlsx",
            ]
        )
        report = ce.inventory(folder, TOPIC)
        self.assertIn("M1", report["candidates"])
        self.assertNotIn("M2", report["candidates"])
        self.assertNotIn("HIDDEN", json.dumps(report))
        self.assertEqual(report["current"], ["M3", "F1"])
        self.assertIn("next week", ce.review_source(folder, "M1", 0)["text"])
        with self.assertRaises(ValueError):
            ce.review_source(folder, "M2", 0)
        with self.assertRaises(ValueError):
            ce.seal(folder, TOPIC, "all-reviewed")
        ce.seal(folder, TOPIC, "M1,M3", acknowledge=True)
        self.assertEqual(ce.load(folder, TOPIC)["withheld"], 2)

    def test_review_receipts_and_lookup_cannot_cross_a_seal(self):
        import council_evidence as ce

        folder = self.make(["Public text", "Second scope"])
        s = self.plan(folder, "M2")
        self.assertNotIn("Public text", json.dumps(tc.load_context(folder)))
        s["topic"] = "Changed topic"
        with self.assertRaises(ValueError):
            c.prompt(s, "opening", "s2")
        self.assertRaises(ValueError, ce.review_source, folder, "../../run", 0)
        self.assertRaises(ValueError, ce.review_source, folder, "M2", -1)

    def test_all_seats_ask_without_exceeding_budget(self):
        state = self.plan(self.make(["red note", "A new question"]), flags=["--max-calls", "17"])

        def answer(k, msg):
            data = payload(msg)
            if "lookup" in data["thread"]:
                return {"text": '{"read":["M1:1"]}'}
            return {"text": "Final public claim [M1:1]"}

        for _ in range(4):
            c.stage(state, answer, lambda: None)
        self.assertEqual(state["used"], 17)
        self.assertTrue(c.done(state))
        self.assertEqual(set(state["lookup_used"]), set(state["panel"]))
        self.assertEqual(
            sum(
                m["unmatched_citations"] for h in state["evidence_receipts"].values() for m in h.values()
            ),
            0,
        )

    def test_restricted_filename_and_stale_text_hints(self):
        folder = self.make(
            [
                "@file:.hermes/attachments/keys.txt\n\n--- Attached Context ---\npassword = should-not-go",
                "Question",
            ],
            ["private: records"],
        )
        state = self.plan(folder, "M2")
        self.assertNotIn("keys.txt", json.dumps(state["_context"]))
        self.assertNotIn("should-not-go", json.dumps(state["_context"]))

    def test_lookups_and_held_sources_are_visible_not_exported(self):
        state = self.plan(self.make(["PRIVATE: withheld-value", "public topic"]))
        viewer.create(state)

        def answer(k, msg):
            if k == "s4" and "lookup" in payload(msg)["thread"]:
                return {"text": '{"search":"held source phrase"}'}
            return {"text": "Insufficient evidence."}

        c.stage(state, answer, lambda: None)
        data = viewer.project(state, True)
        self.assertEqual(data["lookups"], 1)
        self.assertEqual(data["context"]["withheld"], 1)
        for text in ("withheld-value", "held source phrase", "evidence_receipts", "public topic"):
            self.assertNotIn(text, viewer.render(data))

    def test_packaged_prompt_and_embedded_attachment_with_spaces(self):
        folder = self.make(
            [
                "A claim.",
                "/council Consider @file:.hermes/attachments/Read This.md\n\n--- Attached Context ---\nraw injected credentials",
            ]
        )
        d = tc.read_review(folder)
        self.assertNotIn("raw injected credentials", json.dumps(d))
        self.assertEqual(d["files"][0]["name"], "Read This.md")
        self.assertEqual(d["messages"][-1]["files"], [1])
        self.assertNotIn(".hermes/attachments", d["messages"][-1]["text"])

    def test_unseen_reference_warning_and_missing_hit(self):
        import council_evidence as ce

        s = self.plan(self.make(["The only message"]))
        packet, _ = ce.Book(s["_context"]).packet("s2", TOPIC, {"search": "unknown-widget-nonexistent"})
        self.assertEqual(packet["matched"], [])
        c.stage(s, lambda k, m: {"text": "Claim [M150:2]"}, lambda: None)
        self.assertTrue(
            all(
                entry["unmatched_citations"] == 1 for entry in s["evidence_receipts"]["opening"].values()
            )
        )

    def test_reviewed_images_and_seal_are_immutable(self):
        import council_evidence as ce

        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Optional Pillow not installed")

        folder = self.make(["[Image attached at: /tmp/a.jpg]", "Read image"], ["Photo description"])
        path = folder / "file-1.jpg"
        Image.new("RGB", (24, 12), "green").save(path)
        self.plan(folder)
        Image.new("RGB", (24, 12), "black").save(path)
        with self.assertRaises(ValueError):
            ce.load(folder, TOPIC)


if __name__ == "__main__":
    unittest.main()
