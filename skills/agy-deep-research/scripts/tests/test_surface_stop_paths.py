import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_surface_stop_paths.py - fix round 1 for X2-A-8 (the surface check must never leave a countdown running) and
# the edit's stop-first scope. Fakes only (FakeTree / AutoTree / TimelineTree, fake clocks).
# (a) the plan wait right after the send: an unexpected document at its first look still gets the best-effort stop
#     (cancel the newest countdown, stop a running response, details.stop_attempt), never a bare raise.
# (b) send_and_bind: after the send the bind wait does not check surfaces (the URL is bound and reported); the plan wait
#     that follows checks and stops.
# (c) the recovery's re-entry countdown watch: on an unexpected document the newest countdown is still cancelled and the
#     sidebar the recovery opened is closed again before UNEXPECTED_SURFACE propagates.
# M1: a surface appearing while UNREVIEWED_START waits for its stop keeps UNREVIEWED_START (stop_error recorded).
# M3: the edit stops a response only after it acted itself (plan_edit invoked or feedback sent).
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import steps  # noqa: E402
from test_plan_steps import BOUND, AutoTree, acts, cfg, load, locs, set_auto  # noqa: E402

CRASH = "app://bundle/src/crash_reporting_dialog.html"


def crash_doc():
    return {"id": "crash_dlg", "ct": "Document", "role": "RootWebArea", "value": CRASH, "children": []}


def with_crash(spec, *states):
    for name in states:
        spec["states"][name]["documents"].append(crash_doc())
    return spec


class PlanWaitSurfaceStopTests(unittest.TestCase):
    def test_a_surface_at_the_plan_waits_first_look_cancels_the_countdown(self):
        spec = with_crash(load("plan_flow_ko.json"), "card")
        spec["state"] = "card"   # the countdown runs when the plan wait starts
        tree = AutoTree(spec)
        with self.assertRaises(steps.StepError) as cm:
            steps.wait_plan_and_cancel(tree, locs(), cfg(), BOUND, 0)
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertIs(cm.exception.details["stop_attempt"]["cancel_invoked"], True)
        self.assertEqual(acts(tree), [("act", "plan1_cancel", "invoke")])

    def test_b_send_and_bind_binds_through_a_surface_and_the_plan_wait_stops(self):
        spec = with_crash(load("plan_flow_ko.json"), "sent", "bound", "card", "stopped")
        spec["transitions"].append({"from": "bound", "on": ["act", "b_stop", "invoke"], "to": "stopped"})
        spec["state"] = "typed"
        tree = AutoTree(spec)
        lc, c = locs(), cfg()
        doc = steps.bind_conversation(tree, steps.FRESH_URL)
        self.assertEqual(steps.send_and_bind(tree, lc, c, doc), BOUND)   # the URL is bound (and reported)
        with self.assertRaises(steps.StepError) as cm:
            steps.wait_plan_and_cancel(tree, lc, c, BOUND, 0)
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertIn("stop_attempt", cm.exception.details)
        self.assertEqual(acts(tree), [("act", "b_send", "invoke"), ("act", "b_stop", "invoke")])

    def test_m1_surface_during_the_unreviewed_stop_keeps_unreviewed_start(self):
        spec = with_crash(load("plan_flow_ko.json"), "stopped")
        spec["state"] = "bound"
        set_auto(spec, "bound", "card_fired", 3)
        tree = AutoTree(spec)
        with self.assertRaises(steps.StepError) as cm:
            steps.wait_plan_and_cancel(tree, locs(), cfg(), BOUND, 0)
        e = cm.exception
        self.assertEqual(e.code, "UNREVIEWED_START")
        self.assertEqual(e.details["stop_error"], "UNEXPECTED_SURFACE")
        self.assertIs(e.details["stop_invoked"], True)
        self.assertEqual(acts(tree), [("act", "plan1_cancel", "invoke"), ("act", "b_stop", "invoke")])


class RecoverySurfaceTests(unittest.TestCase):
    def test_c_surface_after_the_reentry_still_cancels_the_countdown_and_closes_the_sidebar(self):
        from test_driver_research import Clock, TimelineTree, rcfg, recovery_spec
        clock = Clock()
        spec = with_crash(recovery_spec(countdown=True), "back_countdown", "card")
        tree = TimelineTree(spec, clock)
        with self.assertRaises(steps.StepError) as cm:
            steps.recover_conversation(tree, locs(), rcfg(clock), BOUND)
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertIs(cm.exception.details["countdown_attempt"]["cancel_invoked"], True)
        a = acts(tree)
        self.assertIn(("act", "plan1_cancel", "invoke"), a)
        self.assertEqual(a[-1], ("act", "sb_close", "invoke"))
        self.assertNotIn(("act", "b_stop", "invoke"), a)   # the research itself is never stopped by a recovery


class EditStopsOnlyWhatItStartedTests(unittest.TestCase):
    def _research_spec(self):
        from test_steps_research import load as rload
        spec = rload("research_flow_ko.json")
        spec["state"] = "r06"   # a research runs (stop_response present)
        return spec

    def test_m3_surface_before_the_edit_acted_stops_nothing(self):
        from test_steps_research import Clock, TimelineTree, cfg as rcfg2
        spec = with_crash(self._research_spec(), "r06")
        clock = Clock()
        tree = TimelineTree(spec, clock)
        with self.assertRaises(steps.StepError) as cm:
            steps.edit_plan(tree, locs(), rcfg2(clock, turn_timeout_s=1), BOUND, "피드백")
        self.assertEqual(cm.exception.code, "UNEXPECTED_SURFACE")
        self.assertEqual(acts(tree), [])

    def test_m3_backend_error_before_the_edit_acted_stops_nothing(self):
        from test_steps_research import Clock, TimelineTree, cfg as rcfg2

        class FlakyOnce(TimelineTree):
            failed = False

            def snapshot(self, doc_id):
                if not self.failed:
                    self.failed = True
                    raise OSError("com")
                return super().snapshot(doc_id)

        clock = Clock()
        tree = FlakyOnce(self._research_spec(), clock)
        with self.assertRaises(OSError):
            steps.edit_plan(tree, locs(), rcfg2(clock, turn_timeout_s=1), BOUND, "피드백")
        self.assertEqual(acts(tree), [])


if __name__ == "__main__":
    unittest.main()
