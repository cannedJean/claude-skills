import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_wait_recovery_bookkeeping.py - the research wait's recovery and absence rules.
# X2-C-7: an error leaving wait_research (here CONVERSATION_MISMATCH from the recovery's re-entry, after the reload
#         already happened) still carries longest_no_change_s and the recovery entry, so the driver's
#         [RESEARCH_META] records the action it took on the user's app (spec 11-12: every recovery is recorded).
# X2-C-10: a return link that cannot be invoked is no way back: nothing is refreshed (RECOVERY_UNAVAILABLE).
# X2-C-11: a composer-scoped button's absence proves nothing while the composer scope itself does not resolve.
# Fakes only (TimelineTree / FakeTree, a fake clock).
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import privacy  # noqa: E402
import steps  # noqa: E402
from locators import LocatorContext  # noqa: E402
from test_driver_research import (OTHER, ResearchHarness, add_state, metas, rcfg, recovery_spec, research,  # noqa: E402
                                  walk)
from test_steps_research import set_timeline  # noqa: E402
from test_steps_research import BOUND, Clock, TimelineTree, locs  # noqa: E402
from uitree import FakeTree  # noqa: E402


class RecoveryMismatchKeepsBookkeepingTests(ResearchHarness):
    def test_recovery_reentry_mismatch_preserves_recoveries_and_longest_no_change(self):
        tree = self.tree(recovery_spec(back_url=OTHER))
        rc, out, err = self.step("collect", tree, step_config=rcfg(self.clock, stall_s=600, max_wait_s=4 * 3600))
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"]), (2, "CONVERSATION_MISMATCH"))
        meta = metas(out)
        self.assertEqual(len(meta), 1, out)
        self.assertEqual(len(meta[0]["recoveries"]), 1, meta[0])
        self.assertIs(meta[0]["recoveries"][0]["ok"], False, meta[0])
        self.assertEqual(meta[0]["recoveries"][0]["error"], "CONVERSATION_MISMATCH")
        self.assertIsNotNone(meta[0]["longest_no_change_s"], meta[0])
        self.assertGreaterEqual(meta[0]["longest_no_change_s"], 600, meta[0])
        # the error record's details carry the same bookkeeping (module doc: wait errors carry it)
        self.assertEqual(len(rec["details"]["recoveries"]), 1)
        self.assertGreaterEqual(rec["details"]["longest_no_change_s"], 600)
        self.assertEqual(rec["details"]["reason"], "reentry")   # the original details are kept


    def test_label_drift_mid_wait_keeps_the_wait_bookkeeping(self):
        spec = research("r03", frozen=True)
        add_state(spec, "drift", "r03", lambda st: [c["children"].remove(p) for c in walk(st["documents"][0])
                                                    for p in list(c.get("children") or ()) if p["id"] == "prompt"])
        set_timeline(spec, "r03", "drift", 300)
        tree = self.tree(spec)
        rc, out, err = self.step("collect", tree, step_config=rcfg(self.clock, stall_s=3600, max_wait_s=4 * 3600))
        self.assertEqual((rc, self.stderr_record(err)["code"]), (3, "UI_LOCATOR_MISS"))
        meta = metas(out)
        self.assertEqual(len(meta), 1, out)
        self.assertGreaterEqual(meta[0]["longest_no_change_s"], 295, meta[0])   # not null: the wait ran ~300 s
        self.assertEqual(meta[0]["recoveries"], [])


class ReturnLinkNeedsInvokeTests(unittest.TestCase):
    def test_a_return_link_without_invoke_refreshes_nothing(self):
        spec = recovery_spec()
        for st in spec["states"].values():
            for d in (d for doc in st["documents"] for d in walk(doc)):
                if d["id"] == "conv_link":
                    d["patterns"] = []
        clock = Clock()
        tree = TimelineTree(spec, clock)
        calls = []

        def recover(u):
            calls.append(u)
            return steps.recover_conversation(tree, locs(), rcfg(clock), u)

        with self.assertRaises(steps.StepError) as cm:
            steps.wait_research(tree, locs(), rcfg(clock, stall_s=600, max_wait_s=4 * 3600), BOUND, None, recover)
        self.assertEqual((cm.exception.code, cm.exception.details["reason"]),
                         ("RECOVERY_UNAVAILABLE", "return_link_not_visible"))
        self.assertEqual(calls, [])
        self.assertEqual([a for a in tree.actions if a[0] == "act"], [])   # the app menu was never opened

    def test_recover_conversation_never_reloads_without_an_invokable_link(self):
        spec = recovery_spec()
        for st in spec["states"].values():
            for d in (d for doc in st["documents"] for d in walk(doc)):
                if d["id"] == "conv_link":
                    d["patterns"] = []
        clock = Clock()
        tree = TimelineTree(spec, clock)
        self.assertIs(steps.recover_conversation(tree, locs(), rcfg(clock), BOUND), False)
        self.assertEqual([a for a in tree.actions if a[0] == "act"], [])


def _tiny(buttons):
    """A conversation document whose only buttons are `buttons` (fewer than the composer's min_buttons)."""
    doc = {"id": "doc", "ct": "Document", "name": "", "value": BOUND, "children": [
        {"id": "main", "ct": "Group", "name": "", "role": "main", "children": [
            {"id": "composer", "ct": "Group", "name": "", "children": [
                {"id": "prompt", "ct": "Edit", "name": "Gemini 프롬프트 입력"}] + buttons}]}]}
    return FakeTree({"state": "s", "states": {"s": {"documents": [doc]}}})


class ComposerScopeUnresolvedTests(unittest.TestCase):
    def ctx(self, tree):
        doc = tree.snapshot("doc")
        return LocatorContext(tree, doc, locs(), privacy.allowed_ids(doc))

    def test_absence_is_unknown_without_a_composer_root(self):
        tree = _tiny([{"id": "b_mic", "ct": "Button", "name": "마이크", "patterns": ["invoke"]}])
        ctx = self.ctx(tree)
        self.assertIsNone(steps._absent(ctx, "stop_response", "prompt_input"))
        self.assertIsNone(steps._signals(ctx).stop_absent)
        self.assertFalse(steps._signals(ctx).complete)

    def test_absence_still_holds_with_a_composer_root(self):
        tree = _tiny([{"id": "b%d" % i, "ct": "Button", "name": "b%d" % i, "patterns": ["invoke"]} for i in range(3)])
        self.assertIs(steps._absent(self.ctx(tree), "stop_response", "prompt_input"), True)
        tree = _tiny([{"id": "b%d" % i, "ct": "Button", "name": "b%d" % i, "patterns": ["invoke"]} for i in range(2)]
                     + [{"id": "b_stop", "ct": "Button", "name": "대답 생성 중지", "patterns": ["invoke"]}])
        self.assertIs(steps._absent(self.ctx(tree), "stop_response", "prompt_input"), False)


if __name__ == "__main__":
    unittest.main()
