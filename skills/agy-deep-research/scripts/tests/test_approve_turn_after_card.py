import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_approve_turn_after_card.py - X2-C-3: after the edit_fallback stop (plan_edit invoked, Gemini's canned turn
# follows the card) approve refuses without invoking anything. With no research signal that refusal is
# PLAN_CARD_STALE {reason: turn_after_card} (nothing started), not ALREADY_STARTED, and deep_research.py keeps the job
# in its plan state with the "read the plan again (edit)" hint instead of sending it to "collect later" (a collect
# would only find the unstarted card). Whether invoking the original card's start through a canned turn starts the
# reviewed plan is unmeasured live, so approve never does it. Fakes only.
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
import relay_step  # noqa: E402
import steps  # noqa: E402
from test_conversation_identity import A_URL  # noqa: E402
from test_driver_research import BOUND, ResearchHarness, acts, research  # noqa: E402
from test_steps_research import Clock, TimelineTree, cfg, load, locs  # noqa: E402


def canned():
    """plan_flow_no_cancel in state `canned`: the plan card (start enabled) plus Gemini's canned response turn."""
    spec = load("plan_flow_no_cancel.json")
    spec["state"] = "canned"
    return spec


class ApproveAfterEditFallbackTests(ResearchHarness):
    def test_approve_after_the_edit_fallback_is_plan_card_stale_and_invokes_nothing(self):
        self.write_state(step="plan", cancel="edit_fallback", cards=1, url=BOUND, host_mode="D2")
        tree = self.tree(canned())
        rc, out, err = self.step("approve", tree)
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"], rec["details"]["reason"]), (2, "PLAN_CARD_STALE", "turn_after_card"))
        self.assertEqual(acts(tree), [])
        self.assertNotIn(relay_step.LINE_CONFIRM, out)
        self.assert_no_report(out)

    def test_a_real_research_signal_after_the_card_stays_already_started(self):
        self.reviewed()
        tree = self.tree(research("r05"))
        rc, _out, err = self.step("approve", tree)
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"]), (2, "ALREADY_STARTED"))
        self.assertNotIn("reason", rec.get("details") or {})
        self.assertEqual(acts(tree), [])


class StepsApproveTurnAfterCardTests(unittest.TestCase):
    def test_steps_approve_on_the_canned_turn(self):
        clock = Clock()
        tree = TimelineTree(canned(), clock)
        with self.assertRaises(steps.StepError) as cm:
            steps.approve(tree, locs(), cfg(clock), BOUND)
        self.assertEqual((cm.exception.code, cm.exception.details["reason"]), ("PLAN_CARD_STALE", "turn_after_card"))
        self.assertEqual([a for a in tree.actions if a[0] == "act"], [])


class OrchestratorKeepsThePlanTests(unittest.TestCase):
    def run_failure(self, res, status="plan_revised"):
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job_c3"
            (job_dir / "relay").mkdir(parents=True)
            job = {"job_id": "job_c3", "seq": 3, "url": A_URL, "status": "running",
                   "plan_status_before_approve": status}
            dr.save_job(job_dir, job)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as cm:
                dr.finalize_completed_report(job_dir, job, res, Path(tmp) / "out.md")
            saved = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
            return cm.exception.code, saved, json.loads(buf.getvalue())

    def test_plan_card_stale_from_approve_keeps_the_plan_state(self):
        res = {"step": "approve", "seq": 3, "status": "error", "code": "PLAN_CARD_STALE", "exit_code": 2,
               "confirm_clicked": False, "details": {"reason": "turn_after_card", "cards": 1}}
        code, saved, out = self.run_failure(res)
        self.assertEqual(code, 2)
        self.assertEqual(saved["status"], "plan_revised")   # edit / approve are possible again
        self.assertEqual(out["hint"], dr.PLAN_CARD_STALE_HINT)
        self.assertNotEqual(out["hint"], dr.RESEARCH_LATER_HINT)
        self.assertTrue(dr.approve_clicked_nothing(res))

    def test_a_clicked_start_is_never_put_back(self):
        res = {"step": "approve", "seq": 3, "status": "error", "code": "PLAN_CARD_STALE", "exit_code": 2,
               "confirm_clicked": True}
        _code, saved, _out = self.run_failure(res)
        self.assertEqual(saved["status"], "error")
        self.assertFalse(dr.approve_clicked_nothing(res))

    def test_plan_card_stale_of_an_auto_job_says_start_a_new_job(self):
        # an auto job has no reviewed plan to read again: edit is refused for it, so the hint never offers edit
        res = {"step": "auto", "seq": 1, "status": "error", "code": "PLAN_CARD_STALE", "exit_code": 2,
               "confirm_clicked": False, "details": {"reason": "turn_after_card", "cards": 1}}
        hint = dr.failure_hint(res, "PLAN_CARD_STALE")
        self.assertEqual(hint, dr.PLAN_CARD_STALE_AUTO_HINT)
        self.assertIn("new job", hint)
        self.assertNotIn("edit", hint)
        self.assertEqual(dr.failure_hint(dict(res, step="approve"), "PLAN_CARD_STALE"), dr.PLAN_CARD_STALE_HINT)

    def test_already_started_still_sends_the_job_to_collect(self):
        res = {"step": "approve", "seq": 3, "status": "error", "code": "ALREADY_STARTED", "exit_code": 2,
               "confirm_clicked": False}
        _code, saved, out = self.run_failure(res)
        self.assertEqual(saved["status"], "error")
        self.assertEqual(out["hint"], dr.RESEARCH_LATER_HINT)


if __name__ == "__main__":
    unittest.main()
