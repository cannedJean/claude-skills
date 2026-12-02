import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_edit_refuses_started_research.py - C-3 refinement (group C fix review): edit_plan never reopens a conversation
# whose research runs or ran. Before it invokes plan_edit it refuses with ALREADY_STARTED (nothing invoked) when a
# research signal is present or a user-query turn (the turn a research start posts) follows the newest plan-control
# turn. Fakes only (FakeTree on the research_flow fixture).
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import steps  # noqa: E402
from test_steps_research import BOUND, Clock, TimelineTree, acts, cfg, load, locs, remove  # noqa: E402

FEEDBACK = "2번 단계를 빼 주세요."


class EditRefusesStartedResearchTests(unittest.TestCase):
    def _edit(self, spec):
        clock = Clock()
        tree = TimelineTree(spec, clock)
        with self.assertRaises(steps.StepError) as cm:
            steps.edit_plan(tree, locs(), cfg(clock, turn_timeout_s=1), BOUND, FEEDBACK)
        return tree, cm.exception

    def test_running_research_is_already_started_and_nothing_is_invoked(self):
        spec = load("research_flow_ko.json")
        spec["state"] = "r06"
        tree, exc = self._edit(spec)
        self.assertEqual(exc.code, "ALREADY_STARTED")
        self.assertIn(exc.details["signal"], ("stop_response", "research_status"))
        self.assertEqual(acts(tree), [])

    def test_user_query_after_the_card_alone_is_already_started(self):
        spec = load("research_flow_ko.json")
        spec["state"] = "r06"
        for nid in ("b_stop", "research_panel", "r1_status"):   # no research signal left, only the user turn uq2
            remove(spec, nid, ["r06"])
        tree, exc = self._edit(spec)
        self.assertEqual(exc.code, "ALREADY_STARTED")
        self.assertEqual(exc.details["signal"], "user_query_after_card")
        self.assertEqual(acts(tree), [])

    def test_a_started_research_without_any_start_button_is_already_started_not_no_plan_card(self):
        # M2: the ALREADY_STARTED guard runs before NO_PLAN_CARD (only the plan-control turns are needed for it)
        spec = load("research_flow_ko.json")
        spec["state"] = "r06"
        remove(spec, "plan1_start", ["r06"])   # the card keeps plan_edit / retry: a plan-control turn, no start
        tree, exc = self._edit(spec)
        self.assertEqual(exc.code, "ALREADY_STARTED")
        self.assertEqual(acts(tree), [])


if __name__ == "__main__":
    unittest.main()
