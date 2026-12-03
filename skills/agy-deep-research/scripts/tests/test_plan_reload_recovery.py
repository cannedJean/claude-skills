import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_plan_reload_recovery.py - G4 fix 7 (live 2026-12-02/03, app 1.21.1, hidden desktop D2): in 3 of 4 plan sends the
# newest reply turn stayed an EMPTY container for the whole card wait (PLAN_TIMEOUT); one spec 11-12 reload recovery
# then showed the real reply. A reloaded card has no countdown and an enabled start. The plan/edit card wait now does
# at most one recovery (steps.recover_conversation, faked here) when the reply is not rendered for render_stall_s.
import copy
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import run_deep_research as rdr  # noqa: E402
import steps  # noqa: E402
from test_plan_steps import BOUND, KO_PLAN, KO_PLAN2, AutoTree, Clock, acts, cfg, load, locs  # noqa: E402

RETURN_LINK = {"id": "ret", "ct": "Hyperlink", "name": "대화 제목", "patterns": ["invoke"], "aria": {"href": BOUND}}


def walk(d):
    yield d
    for c in d.get("children") or ():
        yield from walk(c)


def doc_of(state):
    return state["documents"][0]


def find(state, nid):
    return next(n for n in walk(doc_of(state)) if n.get("id") == nid)


def drop(state, *ids):
    for n in walk(doc_of(state)):
        if "children" in n:
            n["children"] = [c for c in n["children"] if c.get("id") not in ids]


def with_link(state):
    find(state, "nav1")["children"].append(copy.deepcopy(RETURN_LINK))
    return state


def renamed(state, suffix="_x", keep_doc=False):
    """Every node id changes after a reload (UIA runtime ids); `keep_doc`: the document keeps its id."""
    for n in walk(doc_of(state)):
        if keep_doc and n is doc_of(state):
            continue
        n["id"] = n["id"] + suffix
    return state


def plan_spec(link=True, stop=False, reloaded="card"):
    spec = load("plan_flow_ko.json")
    stall = copy.deepcopy(spec["states"]["bound"])
    find(stall, "turn_r1")["children"] = []      # the empty reply container measured live
    if not stop:
        drop(stall, "b_stop")
    if link:
        with_link(stall)
    spec["states"]["stall"] = stall
    if reloaded is not None:
        st = copy.deepcopy(spec["states"][reloaded])
        drop(st, "plan1_cancel")                  # a reloaded card has no countdown
        spec["states"]["reloaded"] = renamed(with_link(st))
    spec["state"] = "stall"
    spec["auto"] = []
    return spec


class FakeRecover:
    def __init__(self, tree, to="reloaded", result=True):
        self.tree, self.to, self.result, self.calls = tree, to, result, []

    def __call__(self, tree, locs_, cfg_, url):
        self.calls.append(url)
        if self.result and self.to:
            self.tree.state = self.to
            self.tree._pending = None
        return self.result


def run_plan(spec, result=True, to="reloaded", **kw):
    tree = AutoTree(spec)
    rec = FakeRecover(tree, to, result)
    c = cfg(Clock(), **dict(dict(card_timeout_s=710, poll_min_s=1.0, stop_timeout_s=5), **kw))
    with mock.patch.object(steps, "recover_conversation", rec):
        try:
            return steps.wait_plan_and_cancel(tree, locs(), c, BOUND, 0), tree, rec, None
        except steps.StepError as exc:
            return None, tree, rec, exc


class PlanReloadTests(unittest.TestCase):
    def test_one_recovery_then_reloaded_card_is_accepted_without_acts(self):
        res, tree, rec, exc = run_plan(plan_spec())
        self.assertIsNone(exc)
        self.assertEqual(len(rec.calls), 1)
        self.assertEqual(res["cancel"], "reloaded")
        self.assertEqual(res["plan_text"], KO_PLAN)
        self.assertEqual(res["cards"], 1)
        self.assertEqual(len(res["recoveries"]), 1)
        entry = res["recoveries"][0]
        self.assertEqual((entry["why"], entry["ok"]), ("reply_not_rendered", True))
        self.assertGreaterEqual(entry["at"], 90)
        self.assertNotIn("url", entry)
        self.assertEqual(acts(tree), [])          # never plan_edit, never plan_start

    def test_no_return_link_no_reload_plan_timeout(self):
        res, tree, rec, exc = run_plan(plan_spec(link=False), card_timeout_s=300)
        self.assertEqual(exc.code, "PLAN_TIMEOUT")
        self.assertEqual(rec.calls, [])
        self.assertNotIn("recoveries", exc.details)

    def test_never_reloads_while_gemini_is_writing(self):
        res, tree, rec, exc = run_plan(plan_spec(stop=True), card_timeout_s=300)
        self.assertEqual(exc.code, "PLAN_TIMEOUT")
        self.assertEqual(rec.calls, [])

    def test_failed_recovery_is_not_repeated(self):
        res, tree, rec, exc = run_plan(plan_spec(), result=False, card_timeout_s=400)
        self.assertEqual(exc.code, "PLAN_TIMEOUT")
        self.assertEqual(len(rec.calls), 1)
        self.assertEqual([(e["why"], e["ok"]) for e in exc.details["recoveries"]], [("reply_not_rendered", False)])

    def test_no_reload_when_the_recovery_would_not_fit_in_the_card_wait(self):
        res, tree, rec, exc = run_plan(plan_spec(), card_timeout_s=200)
        self.assertEqual(exc.code, "PLAN_TIMEOUT")
        self.assertEqual(rec.calls, [])

    def test_no_reload_before_render_stall_s(self):
        spec = plan_spec()
        spec["auto"] = [{"from": "stall", "to": "card", "after_snapshots": 30}]
        res, tree, rec, exc = run_plan(spec)
        self.assertIsNone(exc)
        self.assertEqual(rec.calls, [])
        self.assertEqual(res["cancel"], "cancel_button")
        self.assertNotIn("recoveries", res)

    def test_error_reply_after_the_reload(self):
        res, tree, rec, exc = run_plan(plan_spec(reloaded="error"))
        self.assertEqual(exc.code, "GEMINI_ERROR_RESPONSE")
        self.assertEqual(len(rec.calls), 1)
        self.assertEqual(exc.details["recoveries"][0]["ok"], True)

    def test_reloaded_card_with_start_disabled_is_unreviewed(self):
        spec = plan_spec()
        find(spec["states"]["reloaded"], "plan1_start_x")["enabled"] = False
        res, tree, rec, exc = run_plan(spec)
        self.assertEqual(exc.code, "UNREVIEWED_START")
        self.assertEqual(acts(tree), [])

    def test_reloaded_card_with_research_progress_is_unreviewed(self):
        spec = plan_spec()
        st = spec["states"]["reloaded"]
        find(st, "conv_x")["children"].append({"id": "turn_rs", "ct": "Group", "name": "",
                                               "automation_id": "model-response-message-content-rs",
                                               "children": [{"id": "rs_t", "ct": "Text",
                                                             "name": "웹사이트 12개 조사 중..."}]})
        res, tree, rec, exc = run_plan(spec)
        self.assertEqual(exc.code, "UNREVIEWED_START")
        self.assertNotIn(("act", "plan1_edit_x", "invoke"), tree.actions)


class LateCountdownTests(unittest.TestCase):
    def test_countdown_that_renders_during_the_reloaded_verify_is_cancelled_at_once(self):
        spec = plan_spec()
        late = copy.deepcopy(spec["states"]["card"])
        spec["states"]["late"] = renamed(with_link(late))                 # the countdown (plan1_cancel_x) appears
        done = copy.deepcopy(spec["states"]["cancelled"])
        spec["states"]["late_done"] = renamed(with_link(done))
        spec["auto"] = [{"from": "reloaded", "to": "late", "after_snapshots": 1}]
        spec["transitions"].append({"from": "late", "on": ["act", "plan1_cancel_x", "invoke"], "to": "late_done"})
        clock = Clock()
        tree = AutoTree(spec)
        rec = FakeRecover(tree)
        at = {}
        real_act = tree.act

        def act(node_id, pattern):
            at.setdefault(node_id, clock.t)
            return real_act(node_id, pattern)

        tree.act = act
        c = cfg(clock, card_timeout_s=710, poll_min_s=1.0, cancel_verify_s=30)
        with mock.patch.object(steps, "recover_conversation", rec):
            res = steps.wait_plan_and_cancel(tree, locs(), c, BOUND, 0)
        self.assertEqual(res["cancel"], "cancel_button")
        self.assertEqual(acts(tree), [("act", "plan1_cancel_x", "invoke")])
        first_seen = res["recoveries"][0]["at"]
        self.assertLess(at["plan1_cancel_x"] - first_seen, 5)          # not after the 30 s verify


class EditReloadTests(unittest.TestCase):
    def spec(self):
        spec = load("plan_flow_edit_two_cards.json")
        stall = copy.deepcopy(spec["states"]["edit_sent"])
        find(stall, "turn_r3")["children"] = []
        drop(stall, "b_stop")
        spec["states"]["edit_stall"] = with_link(stall)
        st = copy.deepcopy(spec["states"]["edit_card"])      # older card: start disabled; newest: start enabled
        drop(st, "plan1_cancel", "plan2_cancel")
        spec["states"]["reloaded"] = renamed(with_link(st))
        for tr in spec["transitions"]:
            if tr["from"] == "canned_typed":
                tr["to"] = "edit_stall"
        spec["auto"] = [a for a in spec["auto"] if a["from"] != "edit_sent"]
        return spec

    def test_new_card_by_position_after_reload(self):
        tree = AutoTree(self.spec())
        rec = FakeRecover(tree)
        with mock.patch.object(steps, "recover_conversation", rec):
            res = steps.edit_plan(tree, locs(), cfg(Clock(), card_timeout_s=710, poll_min_s=1.0), BOUND,
                                  "2번 단계를 빼 주세요.")
        self.assertEqual(len(rec.calls), 1)
        self.assertEqual(res["cancel"], "reloaded")
        self.assertEqual(res["plan_text"], KO_PLAN2)
        self.assertEqual(res["cards"], 2)
        self.assertEqual(acts(tree), [("act", "plan1_edit", "invoke"), ("act", "b_send", "invoke")])

    def test_failed_recovery_same_document_renamed_cards_old_card_is_not_new(self):
        spec = self.spec()
        st = copy.deepcopy(spec["states"]["edit_card"])
        drop(st, "plan1_cancel", "turn_c2")              # only the reviewed card, its start disabled after the reload
        spec["states"]["reloaded"] = renamed(with_link(st), keep_doc=True)
        tree = AutoTree(spec)
        rec = FakeRecover(tree, result=False)

        def fake(tree_, locs_, cfg_, url):
            rec.calls.append(url)
            tree.state, tree._pending = "reloaded", None   # it did reload, then failed
            return False

        with mock.patch.object(steps, "recover_conversation", fake):
            with self.assertRaises(steps.StepError) as cm:
                steps.edit_plan(tree, locs(), cfg(Clock(), card_timeout_s=400, poll_min_s=1.0, stop_timeout_s=5),
                                BOUND, "2번 단계를 빼 주세요.")
        self.assertEqual(cm.exception.code, "PLAN_TIMEOUT")
        self.assertEqual(len(rec.calls), 1)
        self.assertEqual(acts(tree), [("act", "plan1_edit", "invoke"), ("act", "b_send", "invoke")])

    def test_edit_after_a_reloaded_plan_invokes_plan_edit(self):
        tree = AutoTree(load("plan_flow_edit_two_cards.json"))
        res = steps.edit_plan(tree, locs(), cfg(), BOUND, "2번 단계를 빼 주세요.", prev_cancel="reloaded")
        self.assertEqual(acts(tree)[0], ("act", "plan1_edit", "invoke"))
        self.assertEqual(res["cancel"], "cancel_button")


class DriverStateTests(unittest.TestCase):
    def test_valid_state_accepts_reloaded(self):
        rec = {"step": "plan", "url": BOUND, "cancel": "reloaded", "cards": 1, "host_mode": "D2",
               "browser_pid": 42, "at": 1.0}
        self.assertTrue(rdr.valid_state(rec))
        self.assertFalse(rdr.valid_state(dict(rec, cancel="bogus")))


if __name__ == "__main__":
    unittest.main()
