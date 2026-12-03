import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_recovery_reentry.py - after the reload of steps.recover_conversation:
# B1: a 취소 is clicked only when it is a running plan countdown (the newest card, its plan_start enabled, no user turn
#     after it); a running research is never cancelled.
# B3: an earlier research's open report panel (recognised or not) or a visible stop_response never hides a countdown.
# B2: one failed read or act while the page is being replaced never ends the recovery on the new-chat page.
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import run_deep_research as rdr  # noqa: E402
import steps  # noqa: E402
from test_driver_research import add_state, find, newer_card_running, rcfg, recovery_spec  # noqa: E402
from test_steps_research import BOUND, Clock, TimelineTree, acts, locs  # noqa: E402
from test_surface_stop_paths import with_crash  # noqa: E402

CANCEL = {"id": "x_cancel", "ct": "Button", "name": "취소", "patterns": ["invoke"]}
CLICK = ("act", "x_cancel", "invoke")


class FlakyPage(TimelineTree):
    """Once per (state, call) in `fail`, raises OSError; `landed`: the act takes effect and then raises."""

    def __init__(self, spec, clock, fail=(), landed=False):
        super().__init__(spec, clock)
        self.fail, self.landed = set(fail), landed

    def _hit(self, what):
        if (self.state, what) in self.fail:
            self.fail.discard((self.state, what))
            return True
        return False

    def documents(self):
        if self._hit("documents"):
            raise OSError("COM")
        return super().documents()

    def snapshot(self, doc_id):
        if self._hit("snapshot"):
            raise OSError("COM")
        return super().snapshot(doc_id)

    def act(self, node_id, pattern):
        if self._hit(node_id):
            if self.landed:
                super().act(node_id, pattern)
            raise OSError("COM")
        return super().act(node_id, pattern)


def recover(spec, fail=(), landed=False):
    clock = Clock()
    tree = FlakyPage(spec, clock, fail, landed)
    return steps.recover_conversation(tree, locs(), rcfg(clock), BOUND), tree


class RunningResearchIsNeverCancelledTests(unittest.TestCase):
    def spec(self, where, start_enabled):
        spec = recovery_spec()           # re-enters r10: the research runs
        st = spec["states"]["r10"]
        find(st, "plan1_start")["enabled"] = start_enabled
        find(st, where)["children"].append(dict(CANCEL))
        return spec

    def test_cancel_button_during_a_research_is_not_clicked(self):
        for where in ("c1_bar", "turn_r1"):
            for enabled in (False, True):
                with self.subTest(where=where, start_enabled=enabled):
                    ok, tree = recover(self.spec(where, enabled))
                    self.assertNotIn(CLICK, acts(tree))
                    self.assertIs(ok, True)

    def test_surface_after_the_reentry_does_not_cancel_the_research_either(self):
        tree = FlakyPage(with_crash(self.spec("c1_bar", False), "r10"), clock := Clock())
        with self.assertRaises(steps.StepError) as cm:
            steps.recover_conversation(tree, locs(), rcfg(clock), BOUND)
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertNotIn(CLICK, acts(tree))

    def test_disabled_start_without_a_research_signal_is_not_clicked(self):
        spec = recovery_spec(back="card")
        find(spec["states"]["card"], "plan1_start")["enabled"] = False
        find(spec["states"]["card"], "c1_bar")["children"].append(dict(CANCEL))
        _ok, tree = recover(spec)
        self.assertNotIn(CLICK, acts(tree))


STOP = {"id": "b_stop", "ct": "Button", "name": "대답 생성 중지", "patterns": ["invoke"]}


class CountdownBesideAnEarlierResearchTests(unittest.TestCase):
    """The re-entered page: an earlier research's report panel is open and a newer plan card counts down."""

    def spec(self, start_enabled=True, stop=False, takes_effect=True):
        spec = recovery_spec()
        timeline = spec["timeline"]
        newer_card_running(spec)                    # complete_chip (report panel open) + turn_c2, its start disabled
        spec["state"], spec["timeline"] = "r06", timeline     # the helper changes both

        def card(cancel):
            def mutate(st):
                conv = find(st, "conv")
                conv["children"] = [c for c in conv["children"] if c["id"] != "turn_r3"]   # no research status
                find(st, "plan2_start")["enabled"] = start_enabled
                composer = find(st, "composer")
                composer["children"] = [c for c in composer["children"] if c["id"] != "b_stop"]
                if stop:
                    composer["children"].append(dict(STOP))
                if cancel:
                    find(st, "turn_c2")["children"].append(dict(CANCEL))
            return mutate
        add_state(spec, "counting", "newer", card(True))
        add_state(spec, "quiet", "newer", card(False))
        for t in spec["transitions"]:
            if t["from"] == "fresh_links":
                t["to"] = "counting"
        if takes_effect:
            spec["transitions"].append({"from": "counting", "on": list(CLICK), "to": "quiet"})
        return spec

    def test_countdown_is_cancelled_while_an_earlier_report_panel_is_open(self):
        ok, tree = recover(self.spec())
        self.assertEqual(acts(tree).count(CLICK), 1)
        self.assertIs(ok, True)

    def test_countdown_is_cancelled_beside_a_report_panel_that_is_not_recognised(self):
        def second_h1(st):
            find(st, "rep_body2")["children"].append(
                {"id": "rep_h1b", "ct": "Text", "name": "부록", "role": "heading", "heading": 1})

        def no_controls(st):
            for parent in ("report_panel", "rep_body2"):
                node = find(st, parent)
                node["children"] = [c for c in node["children"] if c["id"] not in ("rep_toc", "rep_share", "rep_sources")]

        for variant in (second_h1, no_controls):
            for takes_effect in (True, False):
                with self.subTest(variant=variant.__name__, takes_effect=takes_effect):
                    spec = self.spec(takes_effect=takes_effect)
                    for name in ("counting", "quiet"):
                        variant(spec["states"][name])
                    ok, tree = recover(spec)
                    self.assertEqual(acts(tree).count(CLICK), 1)
                    self.assertIs(ok, takes_effect)

    def test_countdown_that_stays_is_never_a_successful_recovery(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                ok, tree = recover(self.spec(stop=stop, takes_effect=False))
                self.assertIs(ok, False)
                self.assertEqual(acts(tree).count(CLICK), 1)

    def test_countdown_is_cancelled_while_stop_response_shows(self):
        ok, tree = recover(self.spec(stop=True))
        self.assertEqual(acts(tree).count(CLICK), 1)
        self.assertNotIn(("act", "b_stop", "invoke"), acts(tree))
        self.assertIs(ok, True)

    def test_a_running_research_with_a_disabled_start_is_never_cancelled(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                ok, tree = recover(self.spec(start_enabled=False, stop=stop))
                self.assertNotIn(CLICK, acts(tree))
                self.assertIs(ok, True)


class TransientErrorsAfterTheReloadTests(unittest.TestCase):
    def test_one_failed_read_is_retried(self):
        for state in ("fresh", "fresh_open", "fresh_links", "r10"):
            for call in ("documents", "snapshot"):
                with self.subTest(state=state, call=call):
                    ok, tree = recover(recovery_spec(links_after_s=2), {(state, call)})
                    self.assertEqual(tree.fail, set())       # it did fail once
                    self.assertIs(ok, True)

    def test_failed_reads_during_the_countdown_watch_are_retried(self):
        class EveryOther(TimelineTree):
            n = 0

            def documents(self):
                if self.state == "r10":
                    self.n += 1
                    if self.n % 2:
                        raise OSError("COM")
                return super().documents()

        clock = Clock()
        tree = EveryOther(recovery_spec(), clock)
        self.assertIs(steps.recover_conversation(tree, locs(), rcfg(clock), BOUND), True)
        self.assertGreater(tree.n, 4)

    def test_one_failed_act_is_retried(self):
        for hit in (("fresh", "sb_open"), ("fresh_links", "conv_link")):
            with self.subTest(hit=hit):
                ok, tree = recover(recovery_spec(), {hit})
                self.assertIs(ok, True)

    def test_an_act_that_landed_but_raised_is_followed(self):
        for hit in (("view", "pm_reload"), ("fresh", "sb_open"), ("fresh_links", "conv_link")):
            with self.subTest(hit=hit):
                ok, tree = recover(recovery_spec(), {hit}, landed=True)
                self.assertIs(ok, True)

    def test_open_sidebar_whose_toggle_refuses_while_the_list_loads(self):
        spec = recovery_spec(links_after_s=None)
        spec["timeline"].append({"from": "fresh", "to": "fresh_links", "after_s": 5})

        class Refusing(TimelineTree):
            def act(self, node_id, pattern):
                if node_id == "sb_open":
                    raise OSError("already expanded")
                return super().act(node_id, pattern)

        clock = Clock()
        self.assertIs(steps.recover_conversation(Refusing(spec, clock), locs(), rcfg(clock), BOUND), True)


class RecoveryMarginTests(unittest.TestCase):
    def test_the_driver_reserves_the_worst_case_of_a_recovery(self):
        c = steps.StepConfig()
        worst = 4 * c.ui_timeout_s + 2 * c.bind_timeout_s + steps.RETURN_LINK_WAIT_S + 2 * c.cancel_verify_s
        self.assertGreaterEqual(rdr.RECOVERY_MARGIN_S, worst)
        cfg = rdr.default_step_config("collect", None, None)
        self.assertGreater(cfg.max_wait_s, cfg.stall_s)      # the default timeout still has room for a recovery


if __name__ == "__main__":
    unittest.main()
