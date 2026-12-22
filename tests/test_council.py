"""Deterministic orchestration tests. No keys or inference."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import c, fixture

fixture()


class Tests(unittest.TestCase):
    def setUp(self):
        self.s = c.new_state("test topic")
        self.log = []

    def record(self, seat, messages):
        data = json.loads(messages[1]["content"])
        self.log.append((seat, data))
        return {"text": "fixture-" + data["phase"] + "-" + data["seat"], "model": c.ROUTES[seat][1]}

    def run_stage(self, fn=None):
        c.stage(self.s, fn or self.record, lambda: None)

    def test_routes(self):
        self.assertEqual(set(self.s["panel"]), {"s1", "s2", "s3", "s4"})
        self.assertEqual({m for p, m in c.ROUTES.values()}, {f"model-{i}" for i in range(1, 5)})
        for invalid in (["s2", "glm"], ["s1"], ["s3", "s3"]):
            with self.assertRaises(ValueError):
                c.new_state("x", panel=invalid)

    def test_configured_model_id_is_pinned(self):
        self.assertEqual(c.ROUTES["s4"], ("fixture", "model-4"))

    def test_blind_rounds(self):
        self.run_stage()
        self.assertEqual(len(self.log), 4)
        self.assertTrue(all(d["history"] == [] for _, d in self.log))
        c.add_note(self.s, "strongest counterexample?")
        self.run_stage()
        self.assertEqual({d["target"] for _, d in self.log[4:]}, set("ABCD"))
        for _, d in self.log[4:]:
            self.assertNotEqual(d["target"], d["seat"])
            self.assertEqual(set(d["history"][0]["answers"]), set("ABCD"))
            self.assertIn("strongest counterexample?", json.dumps(d))
            self.assertNotIn("fixture-cross", json.dumps(d))
        self.run_stage()
        self.run_stage()
        self.assertEqual(self.log[-1][0], "s2")
        self.assertEqual(len(self.log[-1][1]["history"]), 3)
        self.assertEqual(self.s["used"], 13)
        self.assertTrue(c.done(self.s))
        self.run_stage()
        self.assertEqual(len(self.log), 13)

    def test_failure_resume_preserves_independence(self):
        def fail(seat, messages):
            if seat == "s4":
                raise RuntimeError("do-not-save")
            return self.record(seat, messages)

        self.run_stage(fail)
        self.assertFalse(c.done(self.s))
        self.assertNotIn("do-not-save", json.dumps(self.s))
        self.assertEqual(len(self.log), 3)
        with self.assertRaises(ValueError):
            c.add_note(self.s, "bias")
        self.run_stage()
        self.assertEqual(len(self.log), 4)
        self.assertEqual(self.log[-1][0], "s4")
        self.assertEqual(self.log[-1][1]["history"], [])
        self.assertEqual(self.s["used"], 5)

    def test_cap_and_subset(self):
        with self.assertRaises(ValueError):
            c.new_state("x", cap=12)
        self.s = c.new_state("x", panel=["s3", "s1"], rounds=1, cap=3)
        self.run_stage()
        self.run_stage()
        self.assertEqual(self.s["used"], 3)
        self.assertEqual(self.log[-1][0], "s3")
        self.assertTrue(c.done(self.s))
        self.s = c.new_state("x", cap=13)
        self.run_stage(lambda *_: 1 / 0)
        with self.assertRaises(ValueError):
            self.run_stage()
        self.assertEqual(self.s["used"], 4)

    def test_reject_wrong_model_and_hidden_text(self):
        for k in ("s1", "s3", "s4"):
            with self.assertRaises(ValueError):
                c.transport.check_model(c.CONFIG["seats"][k], "other-model")
        self.assertEqual(c.public_text("<think>not public</think> Public."), "Public.")
        for text in ("", "<think>unfinished", "mistake</think>"):
            with self.assertRaises(ValueError):
                c.public_text(text)


if __name__ == "__main__":
    unittest.main()
