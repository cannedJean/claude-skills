import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_x2a_minor_guards.py - the small X2-A hardening fixes (no agy test was supplied for these). Fakes only.
# A-10: the relay scrubs the plan text (and `details`) it stores, not only the driver.
# A-11: a backend error during the fail-closed stop keeps the original code (stop_error recorded).
# A-12: carbon / 카본 get Argon's longer plan deadline and research timeout (spec 21.1).
# A-13: privacy.region_check fails closed on an empty node id.
# A-14: edit uses the previous plan result's `cancel` only when the driver state belongs to the edited conversation.
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
import privacy  # noqa: E402
import relay_step  # noqa: E402
import run_deep_research as rdr  # noqa: E402
import steps  # noqa: E402
from uitree import Node  # noqa: E402
from test_driver_uia import DriverHarness  # noqa: E402
from test_plan_steps import BOUND, AutoTree, acts, cfg, load, locs, set_auto  # noqa: E402

EMAIL = "someone@example.invalid"


class RelayScrubsPlanTests(unittest.TestCase):
    def test_plan_and_details_are_scrubbed(self):
        res = relay_step.scrub_result({"plan": "연락처 " + EMAIL, "details": {"who": EMAIL}})
        self.assertNotIn(EMAIL, str(res))


class StopErrorKeepsCodeTests(unittest.TestCase):
    def test_backend_error_while_stopping_keeps_plan_timeout(self):
        class BrokenAfterStop(AutoTree):
            stopped = False

            def act(self, node_id, pattern):
                super().act(node_id, pattern)
                if node_id == "b_stop":
                    self.stopped = True

            def snapshot(self, doc_id):
                if self.stopped:
                    raise OSError("com")
                return super().snapshot(doc_id)

        spec = load("plan_flow_ko.json")
        spec["state"] = "bound"
        set_auto(spec, "bound", "researching", 3)  # the card came and went between two polls: a response runs
        tree = BrokenAfterStop(spec)
        with self.assertRaises(steps.StepError) as cm:
            steps.wait_plan_and_cancel(tree, locs(), cfg(card_timeout_s=3), BOUND, 0)
        self.assertEqual(cm.exception.code, "PLAN_TIMEOUT")
        self.assertEqual(cm.exception.details["stop_error"], "OSError")
        self.assertEqual(acts(tree), [("act", "b_stop", "invoke")])


class CarbonDeadlineTests(unittest.TestCase):
    def test_carbon_inherits_argon_deadlines(self):
        for model in ("argon", "Argon", "아르곤", "carbon", "Carbon", "카본"):
            with self.subTest(model=model):
                self.assertEqual(dr.resolve_effective_deadline(None, model), dr.ARGON_PLAN_DEADLINE)
                self.assertEqual(dr.resolve_effective_timeout(None, model), dr.ARGON_TIMEOUT)
        self.assertEqual(dr.resolve_effective_deadline(None, "Pro"), dr.DEFAULT_PLAN_DEADLINE)
        self.assertEqual(dr.resolve_effective_timeout(None, "Pro"), dr.DEFAULT_TIMEOUT)
        self.assertEqual(dr.resolve_effective_timeout(99, "carbon"), 99)


class EmptyIdRegionTests(unittest.TestCase):
    def test_empty_node_id_fails_the_region_check(self):
        doc = Node(id="doc", ct="Document", children=[
            Node(id="main", ct="Group", role="main", children=[Node(id="", ct="Text", name="x")])])
        self.assertEqual(privacy.region_check(doc), (False, "empty_id"))


class EditPrevCancelUrlTests(DriverHarness):
    def test_state_of_another_conversation_is_not_used(self):
        spec = load("plan_flow_no_cancel.json")
        spec["transitions"].append({"from": "card", "on": ["act", "plan1_edit", "invoke"], "to": "canned_gen"})
        tree = AutoTree(spec)
        self.assertEqual(steps.wait_plan_and_cancel(tree, locs(), cfg(), BOUND, 0)["cancel"], "edit_fallback")
        tree.actions.clear()
        self.write_state(step="plan", cancel="edit_fallback", cards=1, url="https://gemini.google.com/app/0123456789abcdef",
                         host_mode="D2")
        with mock.patch.object(rdr.steps, "edit_plan", side_effect=steps.edit_plan) as ep:
            self.edit(tree)
        self.assertIsNone(ep.call_args.kwargs.get("prev_cancel"))
        self.assertEqual(acts(tree)[:1], [("act", "plan1_edit", "invoke")])   # plan_edit is not skipped


class FailureHintTests(unittest.TestCase):
    def test_m4_user_query_after_card_has_its_own_hint(self):
        res = {"step": "approve", "code": "ALREADY_STARTED", "exit_code": 2, "confirm_clicked": False,
               "details": {"signal": "user_query_after_card"}}
        self.assertEqual(dr.failure_hint(res, "ALREADY_STARTED"), dr.USER_QUERY_AFTER_CARD_HINT)
        self.assertIn("new job", dr.USER_QUERY_AFTER_CARD_HINT)
        other = dict(res, details={"signal": "research_status"})
        self.assertEqual(dr.failure_hint(other, "ALREADY_STARTED"), dr.RESEARCH_LATER_HINT)

    def test_m5_surface_ending_a_research_wait_says_collect_later(self):
        for res in ({"step": "collect"}, {"step": "approve", "confirm_clicked": True},
                    {"step": "auto", "confirm_clicked": True}):
            with self.subTest(res=res):
                self.assertEqual(dr.failure_hint(dict(res, code="UNEXPECTED_SURFACE"), "UNEXPECTED_SURFACE"),
                                 dr.SURFACE_RESEARCH_HINT)
        self.assertIn("collect", dr.SURFACE_RESEARCH_HINT)
        self.assertNotEqual(dr.failure_hint({"step": "approve", "confirm_clicked": False}, "UNEXPECTED_SURFACE"),
                            dr.SURFACE_RESEARCH_HINT)   # nothing was clicked: no research to collect
        self.assertEqual(rdr.exit_code_for("UNEXPECTED_SURFACE"), 3)


class PublicLocatorHelperTests(unittest.TestCase):
    def test_m6_public_helpers(self):
        import locators
        self.assertTrue(locators.href_on_host("https://gemini.google.com/app", locators.HREF_HOST))
        for bad in ("http://gemini.google.com/app", "https://evil.example/app", "https://gemini.google.com.evil.example",
                    "", None, "https://[::1"):
            self.assertFalse(locators.href_on_host(bad, locators.HREF_HOST), bad)
        spec = load("plan_flow_ko.json")
        spec["state"] = "cancelled"
        tree = AutoTree(spec)
        doc = tree.snapshot(next(d.id for d in tree.documents() if d.value == BOUND))
        ctx = locators.LocatorContext(tree, doc, locs(), privacy.allowed_ids(doc))
        self.assertEqual(locators.plan_card_root(ctx, "plan_edit").automation_id,
                         "model-response-message-content-c1")
        for d in [n for n, _ in doc.walk() if n.id == "plan1_start"]:
            d.enabled = False
        self.assertIsNone(locators.plan_card_root(ctx, "plan_edit"))


if __name__ == "__main__":
    unittest.main()
