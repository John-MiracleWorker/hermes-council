"""Deterministic protocol checks. These fixtures do not exercise real providers."""

import argparse
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixtures import c, fixture

fixture()
import viewer as v

QUESTION = "Would the revised loan rule also work for infrequent readers?"
REASON = "The new exception has not been tested against the original objection."
PROBE = dict(action="probe", challenger="A", respondent="B", question=QUESTION, reason=REASON)
STOP = dict(action="evidence", reason="Only measured hold times can settle the remaining question.")


class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.decisions = []

    def plan(self, *flags):
        parser = argparse.ArgumentParser()
        self.assertTrue(hasattr(c, "plan_flags"), "No adaptive planning for CLI or viewer yet")
        c.plan_flags(parser)
        self.s = c.plan("A public test", parser.parse_args(flags))
        self.s["letters"] = dict(zip(self.s["panel"], "ABCD"))
        return self.s

    def respond(self, seat, messages):
        packet = json.loads(messages[1]["content"])
        self.log.append((seat, packet))
        if packet["phase"] == "review":
            review = self.decisions.pop(0)
            if isinstance(review, Exception):
                raise review
            return dict(text=json.dumps(review))
        return dict(text="Test argument by " + packet["seat"] + " in " + packet["phase"])

    def advance(self, n=1):
        for _ in range(n):
            c.stage(self.s, self.respond, lambda: None)
            self.s = json.loads(json.dumps(self.s))
            self.assertFalse(self.s["errors"])
            self.assertLessEqual(self.s["used"], self.s["cap"])

    def finish(self):
        for _ in range(40):
            if c.done(self.s):
                return
            self.advance()
        self.fail("No termination")

    def test_default_and_legacy(self):
        self.assertEqual(self.plan()["max_exchanges"], 4)
        self.assertEqual(self.s["cap"], 27)
        self.plan("--rounds", "3")
        self.finish()
        self.assertEqual(self.s["used"], 13)
        self.assertEqual(self.s["cap"], 15)
        self.assertNotIn("review", [x[1]["phase"] for x in self.log])
        self.assertTrue(
            c.done(
                {
                    k: v
                    for k, v in self.s.items()
                    if k not in ("max_exchanges", "exchanges", "stop", "reviewing")
                }
            )
        )

    def test_evidence_stop_no_extra_rounds(self):
        self.plan()
        self.decisions = [STOP]
        self.finish()
        self.assertEqual(self.s["stop"]["code"], "evidence")
        self.assertEqual(self.s["used"], 14)
        self.assertEqual(len(v.project(self.s, False)["events"]), 13)
        self.assertIn(STOP["reason"], c.transcript(self.s))
        self.assertEqual(self.log[-1][1]["phase"], "synthesis")

    def test_two_sequential_turns_and_public_projection(self):
        self.plan()
        self.decisions = [PROBE, STOP]
        self.advance(3)
        self.assertEqual(c.missing(self.s)[0], ("review", "s2"))
        self.assertEqual(v.project(self.s, True)["current"], "review")
        self.advance()
        self.assertEqual(self.log[-1][1]["seat"], "editor")
        self.assertEqual(c.missing(self.s), [("probe_1", "s1"), ("reply_1", "s2"), ("synthesis", "s2")])
        c.add_note(self.s, "Check the exception explicitly")
        self.advance(2)
        a, b = [row[1] for row in self.log[-2:]]
        self.assertEqual((a["seat"], a["target"], b["seat"], b["target"]), ("A", "B", "B", "A"))
        self.assertEqual(a["focus"]["question"], QUESTION)
        self.assertIn("Check the exception explicitly", str(b["public_challenges"]))
        self.assertEqual(b["history"][-1]["answers"], {"A": "Test argument by A in probe_1"})
        self.finish()
        self.assertEqual(self.s["used"], 17)
        self.assertIn("Test argument by B in reply_1", str(self.log[-1][1]["history"]))
        self.assertNotIn("s2", str(self.log[-1][1]))
        data = v.project(self.s, False)
        self.assertEqual(data["total"], 15)
        self.assertEqual(data["exchanges"][0]["question"], QUESTION)
        self.assertEqual(data["stop"]["reason"], STOP["reason"])
        self.assertEqual([e["target"] for e in data["events"][-3:]], ["s2", "s1", None])
        self.assertNotIn('"action":', json.dumps(data))
        self.assertIn(REASON, c.transcript(self.s))

    def test_duplicate_stops(self):
        self.plan()
        self.decisions = [PROBE, {**PROBE, "question": QUESTION.upper().rstrip("?") + "!!"}]
        self.finish()
        self.assertEqual(len(self.s["exchanges"]), 1)
        self.assertEqual(self.s["stop"]["code"], "repeat")

    def test_bad_review_never_routes_or_leaks(self):
        for value in (
            "not valid",
            [],
            dict(PROBE, challenger="B"),
            dict(PROBE, respondent="Z"),
            dict(PROBE, question=""),
            dict(PROBE, question="<think>secret</think>"),
            dict(PROBE, reason=2),
            RuntimeError("secret"),
        ):
            with self.subTest(value=str(value)):
                self.plan()
                self.decisions = [value]
                self.finish()
                self.assertEqual(self.s["stop"]["code"], "unavailable")
                self.assertNotIn("secret", json.dumps(self.s))
                self.assertEqual(self.s["used"], 14)

    def test_call_limit_reserves_synthesis(self):
        for limit, used, pairs in [(13, 13, 0), (15, 13, 0), (16, 16, 1), (18, 16, 1), (19, 19, 2)]:
            with self.subTest(cap=limit):
                self.plan("--max-calls", str(limit))
                self.decisions = [
                    PROBE,
                    dict(PROBE, question="Which grace period changes the outcome for long queues?"),
                ]
                self.finish()
                self.assertEqual(self.s["used"], used)
                self.assertEqual(len(self.s["exchanges"]), pairs)
                self.assertEqual(self.s["stop"]["code"], "budget")
                self.assertEqual(self.log[-1][1]["phase"], "synthesis")

    def test_retry_keeps_prior_exchange(self):
        self.plan("--panel", "s3,s4", "--max-exchanges", "1")
        self.decisions = [PROBE]
        self.advance(5)
        c.stage(self.s, lambda *_: 1 / 0, lambda: None)
        self.assertEqual(c.missing(self.s)[0], ("reply_1", "s4"))
        self.finish()
        self.assertEqual(self.s["stop"]["code"], "limit")
        self.assertEqual([k for k, m in self.log if m["phase"] == "probe_1"], ["s3"])
        self.assertEqual(self.log[-1][0], "s3")

    def test_interrupted_review_reserves_last_call(self):
        self.plan("--max-calls", "16")
        self.advance(3)
        self.s["errors"] = {"s2": "interrupted or in flight"}
        self.s["used"] += 1
        self.finish()
        self.assertEqual(self.s["used"], 14)
        self.assertEqual(self.s["stop"]["code"], "budget")

    def test_interactive_pause_points(self):
        self.plan()
        self.decisions = [PROBE, STOP]
        stops = []
        while not c.done(self.s):
            self.advance()
            if c.pause_boundary(self.s):
                stops.append(c.missing(self.s)[0][0])
        self.assertEqual(stops, ["cross", "rebuttal", "probe_1"])

    def test_bound_and_no_model_substitution(self):
        self.plan("--max-exchanges", "8")
        self.decisions = [
            dict(PROBE, question=q)
            for q in (
                "Which assumption drives the decision?",
                "Could discounts make the alternative feasible?",
                "Whose interests should take priority?",
                "Does a reminder require a phone?",
                "Would a lost title be billed before the deadline?",
                "What if the library had no staff?",
                "Can the queue clear without fees?",
                "How does the revision address duplicate copies?",
            )
        ]
        self.finish()
        self.assertEqual(self.s["used"], 37)
        self.assertEqual(len(self.s["exchanges"]), 8)
        self.assertEqual(self.s["stop"]["code"], "limit")
        self.assertTrue(all(k == "s2" for k, m in self.log if m["phase"] == "review"))
        self.assertNotIn("review", self.s["answers"])


if __name__ == "__main__":
    unittest.main()
