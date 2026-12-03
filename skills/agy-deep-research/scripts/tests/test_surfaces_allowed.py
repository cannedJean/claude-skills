import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_surfaces_allowed.py - X2-A-8 (first two tests adopted from the X2 cross-validation): spec 11/12's surface check.
# Every document of our window must match a `surfaces_allowed` pattern (re.search with the patterns' own anchors:
# the top-bar pattern is a prefix); anything else (crash_reporting_dialog.html, settings.html, measured live to appear
# sometimes) is UNEXPECTED_SURFACE with no URL in the details. Checked at the fresh chat, at every bind and inside
# every poll (_Poll.snap and the research wait's reader); in the research wait it ends the wait (collect later).
# Fakes only (FakeTree).
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import steps  # noqa: E402
from test_plan_steps import BOUND, AutoTree, acts, cfg, load, locs, set_auto  # noqa: E402

CRASH = "app://bundle/src/crash_reporting_dialog.html"


def extra_doc(url, nid="crash_dlg"):
    return {"id": nid, "ct": "Document", "role": "RootWebArea", "value": url, "children": []}


class UnexpectedSurfaceCheckTests(unittest.TestCase):
    def test_disallowed_document_in_window_raises_unexpected_surface(self):
        spec = load("plan_flow_ko.json")
        spec["state"] = "cancelled"
        spec["states"]["cancelled"]["documents"].append(extra_doc(CRASH))
        tree = AutoTree(spec)
        with self.assertRaises(steps.StepError) as cm:
            steps.probe_conversation(tree, locs(), cfg(), BOUND)
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertEqual(cm.exception.details, {"reason": "document"})   # never the URL

    def test_fresh_chat_refuses_disallowed_document(self):
        spec = load("plan_flow_ko.json")
        spec["state"] = "fresh_hydrogen_std"
        spec["states"]["fresh_hydrogen_std"]["documents"].append(extra_doc("app://bundle/src/settings.html",
                                                                           "settings_dlg"))
        tree = AutoTree(spec)
        with self.assertRaises(steps.StepError) as cm:
            steps.ensure_fresh_chat(tree, locs(), cfg())
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")

    def test_surface_appearing_during_the_plan_wait_fails_closed(self):
        spec = load("plan_flow_ko.json")
        spec["state"] = "bound"
        spec["states"]["card"]["documents"].append(extra_doc(CRASH))
        tree = AutoTree(spec)
        with self.assertRaises(steps.StepError) as cm:
            steps.wait_plan_and_cancel(tree, locs(), cfg(), BOUND, 0)
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertNotIn(CRASH, json.dumps(cm.exception.details))
        # the wait ends at once, but its running countdown is never left behind (best effort, recorded)
        self.assertEqual(acts(tree), [("act", "plan1_cancel", "invoke")])
        self.assertIs(cm.exception.details["stop_attempt"]["cancel_invoked"], True)

    def test_allowed_surfaces_pass_and_top_bar_is_a_prefix(self):
        lc = locs()
        docs = [steps.Node(id=str(i), ct="Document", value=v) for i, v in enumerate(
            (BOUND, steps.FRESH_URL, "app://bundle/src/top_bar/top_bar.html", "blob:https://gemini.google.com/x"))]
        steps._check_surfaces(docs, lc)   # no error
        for bad in ("", "https://gemini.google.com/app/xyz", "https://evil.example/app", CRASH,
                    "x app://bundle/src/top_bar/top_bar.html"):
            with self.subTest(url=bad):
                with self.assertRaises(steps.StepError) as cm:
                    steps._check_surfaces(docs + [steps.Node(id="b", ct="Document", value=bad)], lc)
                self.assertEqual(cm.exception.details, {"reason": "document"})
        with self.assertRaises(steps.StepError):   # fail closed: no allow-list allows nothing
            steps._check_surfaces(docs[:1], dict(lc, surfaces_allowed=[]))

    def test_bind_checks_surfaces(self):
        spec = load("plan_flow_ko.json")
        spec["state"] = "cancelled"
        spec["states"]["cancelled"]["documents"].append(extra_doc(CRASH))
        tree = AutoTree(spec)
        self.assertEqual(steps.bind_conversation(tree, BOUND).value, BOUND)   # without locs: identity only
        with self.assertRaises(steps.StepError) as cm:
            steps.bind_conversation(tree, BOUND, locs())
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")


class ResearchWaitSurfaceTests(unittest.TestCase):
    def test_surface_during_the_research_wait_ends_it(self):
        from test_steps_research import Clock, TimelineTree, cfg as rcfg, load as rload, locs as rlocs
        spec = rload("research_flow_ko.json")
        spec["state"] = "r03"
        spec["states"]["r05"]["documents"].append(extra_doc(CRASH))
        clock = Clock()
        tree = TimelineTree(spec, clock)
        with self.assertRaises(steps.StepError) as cm:
            steps.wait_research(tree, rlocs(), rcfg(clock), BOUND)
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertEqual(cm.exception.details["reason"], "document")
        self.assertIn("longest_no_change_s", cm.exception.details)   # the wait's bookkeeping is kept
        self.assertNotIn(CRASH, json.dumps(cm.exception.details))
        self.assertEqual(tree.actions, [])


if __name__ == "__main__":
    unittest.main()
