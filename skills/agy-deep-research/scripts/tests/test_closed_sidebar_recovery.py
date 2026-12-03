import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_closed_sidebar_recovery.py - G4 fix 8 (live 2026-12-03, app 1.21.1, research running in the hidden window): the
# sidebar was closed, so no conversation link was in the tree, and the button '사이드바 열기' has the UIA patterns
# expand/collapse only (no invoke). sidebar_open missed and the stalled wait ended as RECOVERY_UNAVAILABLE. The
# recovery decision now expands a closed sidebar once before it rules the return link out.
# The opened toggle ('사이드바 닫기') is unmeasured live; it is modelled here as the same expand/collapse button.
import copy
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import privacy  # noqa: E402
import steps  # noqa: E402
import test_plan_reload_recovery as plan_reload  # noqa: E402
from locators import LocatorContext, resolve  # noqa: E402
from test_driver_research import SIDEBAR_TITLES, add_state, find, rcfg, recovery_spec  # noqa: E402
from test_plan_steps import AutoTree, cfg, load  # noqa: E402
from test_steps_research import BOUND, Clock, TimelineTree, acts, locs, set_timeline  # noqa: E402
from uitree import FakeTree  # noqa: E402

TOGGLE = ["expand", "collapse"]   # live patterns of '사이드바 열기'
SB_OPEN = {"id": "sb_open", "ct": "Button", "name": "사이드바 열기", "patterns": TOGGLE}
SB_CLOSE = {"id": "sb_close", "ct": "Button", "name": "사이드바 닫기", "patterns": TOGGLE}
EXPAND, COLLAPSE = ("act", "sb_open", "expand"), ("act", "sb_close", "collapse")
RELOAD = ("act", "pm_reload", "invoke")


def set_nav(st, toggle, link=None):
    """The sidebar of one state: the new-chat link, the toggle, and (open only) the conversation links."""
    nav = find(st, "nav1")
    keep = [c for c in nav["children"] if c["id"] == "newchat" or (link and c["id"] not in ("sb_open", "sb_close"))]
    nav["children"] = keep + ([copy.deepcopy(toggle)] if toggle else [])
    if link is False:
        nav["children"].append({"id": "chat_other", "ct": "Hyperlink", "name": SIDEBAR_TITLES[1],
                                "patterns": ["invoke"], "value": BOUND + "0"})


def research_spec(link=True, toggle=True):
    """recovery_spec stuck in r06 with the sidebar closed; `link`: the return link shows up once it is expanded."""
    spec = recovery_spec()
    add_state(spec, "r06_open", "r06", lambda st: set_nav(st, SB_CLOSE, link))
    set_nav(spec["states"]["r06"], SB_OPEN if toggle else None)
    for t in spec["transitions"]:
        if t["from"] == "r06" and t["on"][1] == "tb_menu":
            t["from"] = "r06_open"
    for name in ("menu", "view"):
        set_nav(spec["states"][name], SB_CLOSE, link)
    spec["transitions"] += [{"from": "r06", "on": list(EXPAND), "to": "r06_open", "after_snapshots": 2},
                            {"from": "r06_open", "on": list(COLLAPSE), "to": "r06"}]
    return spec


class LiveToggleLocatorTests(unittest.TestCase):
    def test_sidebar_open_resolves_with_the_live_patterns(self):
        spec = research_spec()
        tree = FakeTree(spec)
        doc = tree.snapshot("doc")
        ctx = LocatorContext(tree, doc, locs(), privacy.allowed_ids(doc))
        self.assertEqual([n.id for n in resolve("sidebar_open", ctx)], ["sb_open"])


class NewChatTests(unittest.TestCase):
    def test_new_chat_expands_and_collapses_an_expand_only_toggle(self):
        spec = load("plan_flow_ko.json")
        closed, open_ = copy.deepcopy(spec["states"]["start"]), spec["states"]["start"]
        find(closed, "nav1")["children"] = [copy.deepcopy(SB_OPEN)]
        for st in [open_] + [spec["states"]["fresh_hydrogen_std"]]:
            find(st, "sb_close")["patterns"] = TOGGLE
        spec["states"]["start_closed"] = closed
        spec["state"] = "start_closed"
        spec["transitions"].append({"from": "start_closed", "on": list(EXPAND), "to": "start"})
        tree = AutoTree(spec)
        self.assertEqual(steps.ensure_fresh_chat(tree, locs(), cfg()).value, steps.FRESH_URL)
        self.assertEqual(acts(tree), [EXPAND, ("act", "newchat", "invoke"), COLLAPSE])


class WaitTests(unittest.TestCase):
    def wait(self, spec, cls=TimelineTree):
        clock = Clock()
        tree = cls(spec, clock)
        lc, c, calls, lines = locs(), rcfg(clock, stall_s=600, max_wait_s=4 * 3600), [], []

        def recover(u):
            calls.append(u)
            return steps.recover_conversation(tree, lc, c, u)

        try:
            return steps.wait_research(tree, lc, c, BOUND, lines.append, recover), tree, calls, lines
        except steps.StepError as exc:
            return exc, tree, calls, lines

    def test_closed_sidebar_is_expanded_and_the_recovery_proceeds(self):
        res, tree, calls, _ = self.wait(research_spec())
        self.assertIsInstance(res, steps.WaitResult, getattr(res, "details", None))
        self.assertTrue(res.complete)
        self.assertEqual(calls, [BOUND])
        a = acts(tree)
        self.assertEqual(a[0], EXPAND)                       # opened before anything else ...
        self.assertLess(a.index(EXPAND), a.index(RELOAD))
        self.assertEqual(a.count(RELOAD), 1)
        self.assertIn(EXPAND, a[a.index(RELOAD):])           # ... and again on the reloaded page (closed too)
        self.assertIn("sb_close", a[-1][1])                  # the sidebar is put back

    def test_link_still_absent_collapses_again_and_never_reloads(self):
        res, tree, calls, lines = self.wait(research_spec(link=False))
        self.assertEqual((res.code, res.details["reason"]), ("RECOVERY_UNAVAILABLE", "return_link_not_visible"))
        self.assertEqual(calls, [])
        self.assertEqual(acts(tree), [EXPAND, COLLAPSE])
        self.assertEqual(tree.state, "r06")
        said = json.dumps([res.details, lines], ensure_ascii=False)
        for title in SIDEBAR_TITLES:
            self.assertNotIn(title, said)

    def test_no_sidebar_button_is_unchanged(self):
        res, tree, calls, _ = self.wait(research_spec(toggle=False))
        self.assertEqual(res.code, "RECOVERY_UNAVAILABLE")
        self.assertEqual((calls, acts(tree)), ([], []))

    def test_an_expand_that_fails_is_unavailable(self):
        class Refusing(TimelineTree):
            def act(self, node_id, pattern):
                raise OSError("COM")

        res, _tree, calls, _ = self.wait(research_spec(), Refusing)
        self.assertEqual((res.code, calls), ("RECOVERY_UNAVAILABLE", []))

    def test_another_document_while_the_sidebar_opens_fails_closed(self):
        spec = research_spec(link=False)
        add_state(spec, "moved", "r06_open", value=BOUND + "0")
        set_timeline(spec, "r06_open", "moved", 3)
        res, tree, calls, _ = self.wait(spec)
        self.assertEqual((res.code, calls), ("CONVERSATION_MISMATCH", []))
        self.assertEqual(acts(tree), [EXPAND])               # nothing is touched in the other conversation


class RecoverConversationTests(unittest.TestCase):
    def recover(self, spec):
        clock = Clock()
        tree = TimelineTree(spec, clock)
        return steps.recover_conversation(tree, locs(), rcfg(clock), BOUND), tree

    def test_precheck_expands_a_closed_sidebar(self):
        ok, tree = self.recover(research_spec())
        self.assertIs(ok, True)
        a = acts(tree)
        self.assertEqual((a[0], a.count(RELOAD)), (EXPAND, 1))

    def test_precheck_without_the_link_collapses_and_never_reloads(self):
        ok, tree = self.recover(research_spec(link=False))
        self.assertIs(ok, False)
        self.assertEqual(acts(tree), [EXPAND, COLLAPSE])

    def test_a_failed_menu_puts_the_sidebar_back(self):
        spec = research_spec()
        spec["transitions"] = [t for t in spec["transitions"] if t["on"][1] != "tb_menu"]   # the menu never opens
        ok, tree = self.recover(spec)
        self.assertIs(ok, False)
        self.assertEqual(acts(tree)[-1], COLLAPSE)
        self.assertNotIn(RELOAD, acts(tree))

    def test_a_sidebar_button_that_renders_late_after_the_reload_is_expanded(self):
        spec = recovery_spec()
        add_state(spec, "fresh_bare", "fresh", value=steps.FRESH_URL)
        g0 = find(spec["states"]["fresh_bare"], "g0")
        g0["children"] = [c for c in g0["children"] if c["id"] != "sb_open"]
        for t in spec["transitions"]:
            if t["to"] == "fresh":
                t["to"] = "fresh_bare"
        spec["timeline"].append({"from": "fresh_bare", "to": "fresh", "after_s": 3})
        ok, tree = self.recover(spec)
        self.assertIs(ok, True)
        self.assertIn(EXPAND, acts(tree))


class PlanWaitTests(unittest.TestCase):
    def spec(self, link=True, toggle=True):
        spec = plan_reload.plan_spec(link=False)
        open_ = copy.deepcopy(spec["states"]["stall"])
        set_nav(open_, SB_CLOSE)
        if link:
            plan_reload.with_link(open_)
        spec["states"]["stall_open"] = open_
        set_nav(spec["states"]["stall"], SB_OPEN if toggle else None)
        spec["transitions"] += [{"from": "stall", "on": list(EXPAND), "to": "stall_open", "after_snapshots": 2},
                                {"from": "stall_open", "on": list(COLLAPSE), "to": "stall"}]
        return spec

    def test_closed_sidebar_is_expanded_and_the_recovery_runs(self):
        res, tree, rec, exc = plan_reload.run_plan(self.spec())
        self.assertIsNone(exc)
        self.assertEqual((len(rec.calls), res["cancel"]), (1, "reloaded"))
        self.assertEqual(acts(tree)[0], EXPAND)

    def test_link_still_absent_is_one_toggle_and_no_reload(self):
        res, tree, rec, exc = plan_reload.run_plan(self.spec(link=False))
        self.assertEqual((exc.code, rec.calls), ("PLAN_TIMEOUT", []))
        self.assertEqual(acts(tree), [EXPAND, COLLAPSE])     # once per card wait, not once per poll

    def test_no_sidebar_button_is_unchanged(self):
        res, tree, rec, exc = plan_reload.run_plan(self.spec(toggle=False))
        self.assertEqual((exc.code, rec.calls, acts(tree)), ("PLAN_TIMEOUT", [], []))

    def test_a_card_that_renders_while_the_sidebar_opens_is_cancelled_at_once(self):
        spec = self.spec(link=False)
        spec["states"]["card_open"] = copy.deepcopy(spec["states"]["card"])
        spec["auto"] = [{"from": "stall_open", "to": "card_open", "after_snapshots": 2}]
        spec["transitions"].append({"from": "card_open", "on": ["act", "plan1_cancel", "invoke"], "to": "cancelled"})
        clock = Clock()
        tree = AutoTree(spec)
        at = {}
        real_act = tree.act

        def act(node_id, pattern):
            at.setdefault(node_id, clock.t)
            return real_act(node_id, pattern)

        tree.act = act
        rec = plan_reload.FakeRecover(tree)
        with mock.patch.object(steps, "recover_conversation", rec):
            res = steps.wait_plan_and_cancel(tree, locs(), cfg(clock, card_timeout_s=710, poll_min_s=1.0), BOUND, 0)
        self.assertEqual((res["cancel"], rec.calls), ("cancel_button", []))
        self.assertLess(at["plan1_cancel"] - at["sb_open"], 10)   # not after the ui_timeout_s link wait


if __name__ == "__main__":
    unittest.main()
