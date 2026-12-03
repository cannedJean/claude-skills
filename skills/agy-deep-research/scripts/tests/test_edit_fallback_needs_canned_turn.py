import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_edit_fallback_needs_canned_turn.py - X2-A-2 (adopted from the X2 cross-validation, fakes only): the plan_edit
# fallback counts as a stop only when Gemini's canned turn was seen to finish. With a drifted `취소` label (the optional
# cancel locator finds nothing) and a plan_edit that has no effect, the countdown may still run: the step must fail
# closed with COUNTDOWN_NOT_CANCELLED instead of reporting {"cancel": "edit_fallback"}.
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import steps  # noqa: E402
from test_plan_steps import BOUND, AutoTree, cfg, load, locs, rename, set_auto  # noqa: E402


class EditFallbackVerificationTests(unittest.TestCase):
    def test_ineffective_edit_fallback_with_drifted_cancel_fails_closed(self):
        spec = load("plan_flow_ko.json")
        # Cancel button label drifted (optional locator misses it) while countdown is running.
        rename(spec, "취소", "자동 시작 취소")
        spec["state"] = "bound"
        # plan_edit click has no effect (no canned turn is ever produced).
        spec["transitions"] = [t for t in spec["transitions"] if t.get("from") != "card"]
        # Countdown lasts longer than turn_timeout_s + cancel_verify_s.
        set_auto(spec, "card", "researching", 10000)
        tree = AutoTree(spec)
        with self.assertRaises(steps.StepError) as cm:
            steps.wait_plan_and_cancel(tree, locs(), cfg(turn_timeout_s=3), BOUND, 0)
        self.assertEqual(cm.exception.code, "COUNTDOWN_NOT_CANCELLED")
        self.assertEqual(cm.exception.details["cancel"], "edit_fallback")


if __name__ == "__main__":
    unittest.main()
