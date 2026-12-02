import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_probe_positive_anchor.py - X2-A-4 (adopted from the X2 cross-validation, fakes only): the read-only probe
# reports "no enabled start" / "no plan card" only when the positive anchor prompt_input resolved in the same snapshot
# (spec 20-6); with the anchor missing (label drift, unrendered document) it raises UI_LOCATOR_MISS instead.
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import locators  # noqa: E402
import steps  # noqa: E402
from test_plan_steps import BOUND, AutoTree, cfg, load, locs, rename  # noqa: E402


class ProbePositiveAnchorTests(unittest.TestCase):
    def test_probe_requires_positive_anchor_before_reporting_no_start(self):
        spec = load("plan_flow_ko.json")
        spec["state"] = "cancelled"  # active plan1_start on BOUND
        # Simulate UI label drift / unloaded UI: both prompt_input anchor and plan_start miss.
        rename(spec, "Gemini 프롬프트 입력", "Gemini 프롬프트 입력란")
        rename(spec, "연구 시작", "조사 시작")
        tree = AutoTree(spec)
        with self.assertRaises(locators.LocatorMiss) as cm:
            steps.probe_conversation(tree, locs(), cfg(), BOUND)
        self.assertEqual(cm.exception.payload["locator"], "prompt_input")


if __name__ == "__main__":
    unittest.main()
