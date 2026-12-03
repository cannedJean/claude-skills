"""What a failed step leaves behind: a failure before anything was typed or clicked keeps the reviewed plan; a job whose
start was clicked is collected, never refused as a pending plan."""
from __future__ import annotations

import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import deep_research as dr  # noqa: E402
import relay_step  # noqa: E402
from test_deep_research import DeepResearchTestBase  # noqa: E402

REASON = "the plan covers every goal item with sources"
URL = "https://gemini.google.com/app/aaaa1111bbbb2222"


def driver_run(code, exit_code, **flags):
    run = relay_step.Run()
    run.rc = exit_code
    run.err = [relay_step.DRIVER_ERROR_PREFIX + json.dumps({"code": code, "exit_code": exit_code}) + "\n"]
    for k, v in flags.items():
        setattr(run, k, v)
    return run


class RelayCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.job = tmp.name
        self.relay = os.path.join(self.job, "relay")
        os.makedirs(self.relay)
        self.result = os.path.join(self.relay, "result.json")
        self.driver = os.path.join(self.job, "run_deep_research.py")
        for name, text in (("run_deep_research.py", '"--step" "--prompt-file"\n'), ("p.md", "Compare A and B.")):
            Path(self.job, name).write_text(text, encoding="utf-8")

    def req(self, step, **extra):
        return dict({"relay_version": 3, "step": step, "seq": 2, "driver": self.driver, "resume_url": URL,
                     "prompt_file": os.path.join(self.job, "p.md"), "output": os.path.join(self.job, "r.md"),
                     "timeout": 60}, **extra)

    def do(self, req, probe=None, run=None):
        probe = probe or {"url": URL, "start_enabled": True, "active_confirm": 1, "plan_cards": 1,
                          "research_started": False}
        with mock.patch.object(relay_step, "probe_page", return_value=probe), \
                mock.patch.object(relay_step, "run_driver", return_value=run) as rd:
            res, rc = relay_step.do_step(self.job, req, self.relay, self.result)
        return res, rc, rd.call_count


class Relay(RelayCase):
    def test_a_drivers_own_error_record_is_marked(self):
        res, _, _ = self.do(self.req("approve"), run=driver_run("HOST_BUSY", 3))
        self.assertIs(res["driver_record"], True)
        os.remove(self.result)
        crash = relay_step.Run()
        crash.rc = 1
        res, _, _ = self.do(self.req("approve"), run=crash)
        self.assertNotIn("driver_record", res)

    def test_collects_gates_say_the_driver_never_ran(self):
        res, _, n = self.do(self.req("collect"), probe={"error": "HOST_BUSY"})
        self.assertEqual((res["code"], res["driver_started"], n), ("COLLECT_PROBE_FAILED", False, 0))

    def test_the_would_start_gate_is_skipped_once_the_start_was_clicked(self):
        res, _, n = self.do(self.req("collect"))
        self.assertEqual((res["code"], n), ("COLLECT_WOULD_START", 0))
        res, _, n = self.do(self.req("collect", start_clicked=True), run=driver_run("RESEARCH_TIMEOUT", 2))
        self.assertEqual((res["code"], n), ("RESEARCH_TIMEOUT", 1))

    def test_a_second_run_of_a_successful_step_returns_its_result(self):
        stored = {"seq": 2, "step": "plan", "status": "plan_ready", "plan": "1. x", "prompt_sent": True}
        relay_step.write_result(self.result, dict(stored))
        res, rc, n = self.do(self.req("plan"))
        self.assertEqual((res, rc, n), (stored, 0, 0))
        self.assertEqual(json.loads(Path(self.result).read_text(encoding="utf-8")), stored)


class StatusAfterFailure(unittest.TestCase):
    FREE = ("HOST_BUSY", "UI_LOCATOR_MISS", "UIA_BACKEND_ERROR", "DEADLINE_TOO_SHORT", "GEMINI_IN_USE")
    STARTED = ("ALREADY_STARTED", "UNREVIEWED_START", "COUNTDOWN_NOT_CANCELLED", "RESEARCH_STALLED", "RESEARCH_TIMEOUT")

    def status(self, res, job=None):
        job = job or {"status": "running", "plan_status_before_approve": "plan_revised"}
        return dr.status_after_failure(job, res, res["code"])

    def test_only_an_untouched_failure_with_the_drivers_record_restores_the_plan(self):
        for code in self.FREE:
            res = {"step": "approve", "code": code, "driver_record": True, "confirm_clicked": False}
            self.assertEqual(self.status(res), "plan_revised", code)
            self.assertEqual(self.status(dict(res, confirm_clicked=True)), "error", code)
            self.assertEqual(self.status({k: v for k, v in res.items() if k != "driver_record"}), "error", code)
        for code in self.STARTED:
            self.assertEqual(self.status({"step": "approve", "code": code, "driver_record": True}), "error", code)
        probe = {"step": "collect", "code": "COLLECT_PROBE_FAILED", "driver_started": False}
        self.assertEqual(self.status(probe, {"status": "plan_ready"}), "plan_ready")
        self.assertEqual(self.status(probe, {"status": "running"}), "error")

    def test_every_failure_after_the_click_says_collect_later(self):
        for step in ("approve", "auto"):
            for code in ("DEADLINE", "UIA_BACKEND_ERROR", "GEMINI_ERROR_RESPONSE", "DRIVER_CRASH"):
                res = {"step": step, "code": code, "confirm_clicked": True}
                self.assertEqual(dr.failure_hint(res, code), dr.RESEARCH_LATER_HINT, (step, code))
        self.assertNotEqual(dr.failure_hint({"step": "approve", "code": "HOST_BUSY"}, "HOST_BUSY"), dr.RESEARCH_LATER_HINT)

    def test_a_recovery_that_left_the_conversation_advises_no_collect(self):
        for step in ("approve", "collect", "auto"):
            res = {"step": step, "code": "RESEARCH_STALLED", "confirm_clicked": True,
                   "details": {"left_conversation": True}}
            hint = dr.failure_hint(res, "RESEARCH_STALLED")
            self.assertNotIn("`collect` later", hint)
            self.assertIn("Gemini history", hint)


class Orchestrator(DeepResearchTestBase):
    def plan(self, job_id="j1") -> Path:
        self.run_dr(["init", "--job", job_id, "--prompt", "Compare A and B", "--goal", "covers A and B"])
        rc, out, _ = self.run_dr(["plan", "--job", job_id])
        self.assertEqual(rc, 0, out)
        return Path(out["job_dir"])

    def test_a_busy_host_keeps_the_reviewed_plan_for_every_step(self):
        self.plan()
        for args in (["edit", "--job", "j1", "--feedback", "Add C."], ["approve", "--job", "j1", "--reason", REASON],
                     ["collect", "--job", "j1"], ["plan", "--job", "j1"]):
            rc, out, _ = self.run_dr(args, scenario="host_busy")
            self.assertEqual((rc, out.get("code")), (3, "HOST_BUSY"), (args, out))
            self.assertEqual(self.run_dr(["status", "--job", "j1"])[1]["status"], "plan_ready", args)
        rc, out, _ = self.run_dr(["approve", "--job", "j1", "--reason", REASON])
        self.assertEqual((rc, out.get("status")), (0, "completed"), out)

    def test_a_failed_second_plan_says_the_app_may_have_left_the_reviewed_plan(self):
        self.plan()
        rc, out, _ = self.run_dr(["edit", "--job", "j1", "--feedback", "Add C."], scenario="host_busy")
        self.assertEqual(out.get("hint"), dr.UNTOUCHED_HINT)
        rc, out, _ = self.run_dr(["plan", "--job", "j1"], scenario="host_busy")   # a plan opens a new chat before it types
        self.assertIn("still shows this job's conversation", out.get("hint") or "")
        self.assertNotIn("still stands", out["hint"])

    def test_a_worker_that_failed_untouched_puts_the_plan_back_at_collect(self):
        job = self.plan()
        self.run_dr(["approve", "--job", "j1", "--reason", REASON, "--no-wait"], scenario="host_busy_worker")
        for _ in range(100):
            if (job / "relay" / "result.json").exists():
                break
            dr.time.sleep(0.05)
        rc, out, _ = self.run_dr(["collect", "--job", "j1"], scenario="host_busy_worker")
        self.assertEqual((rc, out.get("code")), (3, "HOST_BUSY"), out)
        self.assertEqual(self.run_dr(["approve", "--job", "j1", "--reason", REASON])[0], 0)

    def test_collect_after_a_clicked_start_passes_it_on(self):
        job = self.plan()
        rc, out, _ = self.run_dr(["approve", "--job", "j1", "--reason", REASON], scenario="research_not_started")
        self.assertEqual((rc, out.get("code"), out.get("hint")), (2, "RESEARCH_NOT_STARTED", dr.RESEARCH_LATER_HINT))
        rc, out, _ = self.run_dr(["collect", "--job", "j1"], scenario="collect_would_start")
        self.assertEqual((rc, out.get("status")), (0, "completed"), out)
        self.assertIs(json.loads((job / "relay" / "request.json").read_text(encoding="utf-8"))["start_clicked"], True)

    def test_a_worker_that_died_after_the_click_is_collected_too(self):
        job = self.plan()
        rc, out, _ = self.run_dr(["approve", "--job", "j1", "--reason", REASON], scenario="worker_crash")
        self.assertEqual(out.get("code"), "WORKER_DIED", out)
        (job / "relay" / "approve_2.stdout.txt").write_text(relay_step.LINE_CONFIRM + "\n", encoding="utf-8")
        rc, out, _ = self.run_dr(["collect", "--job", "j1"], scenario="collect_would_start")
        self.assertEqual((rc, out.get("status")), (0, "completed"), out)

    def test_the_would_start_hint_is_true_for_the_jobs_state(self):
        self.plan()
        rc, out, _ = self.run_dr(["collect", "--job", "j1"], scenario="collect_would_start")
        self.assertEqual(out["code"], "COLLECT_WOULD_START")
        self.assertIn("approve", out["hint"])
        self.plan("j2")
        self.run_dr(["approve", "--job", "j2", "--reason", REASON], scenario="worker_crash")   # no click logged
        rc, out, _ = self.run_dr(["collect", "--job", "j2"], scenario="collect_would_start")
        self.assertEqual(out["code"], "COLLECT_WOULD_START")
        self.assertNotIn("`edit`", out["hint"])
        self.assertIn("new job", out["hint"])

    def test_a_plan_stopped_through_the_edit_button_says_it_cannot_be_approved(self):
        self.run_dr(["init", "--job", "j1", "--prompt", "Compare A and B", "--goal", "covers A and B"])
        rc, out, _ = self.run_dr(["plan", "--job", "j1"], scenario="edit_fallback")
        self.assertEqual((rc, out.get("cancel")), (0, "edit_fallback"), out)
        self.assertIn("edit", out["note"])
        rc, out, _ = self.run_dr(["edit", "--job", "j1", "--feedback", "Add C."])
        self.assertEqual((rc, out.get("cancel")), (0, "cancel_button"), out)
        self.assertNotIn("note", out)


if __name__ == "__main__":
    unittest.main()
