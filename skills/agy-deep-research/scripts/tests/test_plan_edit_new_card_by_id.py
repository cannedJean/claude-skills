import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_plan_edit_new_card_by_id.py - X2-A-1 / X2-A-5 (adopted from the X2 cross-validation, fakes only).
# A-1: the edit's plan wait identifies the revised card by turn id, not by the count of start-holding turns: when the
#      older card loses its plan_start in the same snapshot the new card renders, the count does not grow, and a
#      count-based wait never saw the new card (its countdown fired).
# A-5: edit acts only on the newest plan-control turn and only when its plan_start is present and enabled; it never
#      falls back to an older card's plan_edit.
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import locators  # noqa: E402
import steps  # noqa: E402
from test_plan_steps import BOUND, KO_PLAN2, AutoTree, acts, cfg, load, locs, nodes  # noqa: E402


class EditStartlessOlderCardTests(unittest.TestCase):
    def test_edit_cancels_new_card_when_older_card_loses_start(self):
        spec = load("plan_flow_edit_two_cards.json")
        # Once card 2 renders, card 1 loses plan1_start (keeping plan1_edit / plan1_retry).
        for st_name in ("edit_card", "edit_cancelled", "edit_researching"):
            for d in nodes({"states": {st_name: spec["states"][st_name]}}):
                if "children" in d:
                    d["children"] = [c for c in d["children"] if c.get("id") != "plan1_start"]
        tree = AutoTree(spec)
        res = steps.edit_plan(tree, locs(), cfg(), BOUND, "2번 단계를 빼 주세요.")
        self.assertEqual(res, {"cancel": "cancel_button", "plan_text": KO_PLAN2, "cards": 2})
        self.assertEqual(
            acts(tree),
            [
                ("act", "plan1_edit", "invoke"),
                ("act", "b_send", "invoke"),
                ("act", "plan2_cancel", "invoke"),
            ],
        )
        self.assertNotIn("edit_researching", tree.seen)
        self.assertEqual(tree.state, "edit_cancelled")


class EditOlderCardGuardTests(unittest.TestCase):
    def test_edit_never_acts_on_older_card_when_newest_card_has_no_start(self):
        spec = load("plan_flow_edit_two_cards.json")
        spec["state"] = "edit_cancelled"  # turn_c1 (older, disabled start) + turn_c2 (newer)
        # Remove plan2_start from the newest card turn_c2 (leaving plan2_edit / plan2_retry).
        for d in nodes({"states": {"s": spec["states"]["edit_cancelled"]}}):
            if "children" in d:
                d["children"] = [c for c in d["children"] if c.get("id") != "plan2_start"]
        tree = AutoTree(spec)
        with self.assertRaises(locators.LocatorMiss) as cm:
            steps.edit_plan(tree, locs(), cfg(turn_timeout_s=1), BOUND, "2번 단계를 빼 주세요.")
        self.assertEqual(acts(tree), [])
        self.assertEqual(cm.exception.payload["locator"], "plan_edit")
        self.assertEqual(cm.exception.payload["hint"], locators.NO_ENABLED_START_HINT)


if __name__ == "__main__":
    unittest.main()
