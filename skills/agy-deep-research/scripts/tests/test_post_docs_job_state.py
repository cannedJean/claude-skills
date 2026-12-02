import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_post_docs_job_state.py - job bookkeeping fixes found by the docs rewrite (fake agy only).
# * PLAN_CHANGED / CONFIRM_MISSING refused by the relay's approve gate (before the driver ran, nothing clicked) put
#   the plan back up (plan_status_before_approve), as PLAN_CARD_STALE does, so edit / approve work again. The driver's
#   own CONFIRM_MISSING guard (the driver ran and reached the research wait) still leaves the job in error.
# * A late `collect` after `approve --no-wait` (Case 3) records the earlier same-seq error result on the job
#   (`previous_result`) before its new relay step replaces result.json.
import json
import os
import sys
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
from test_deep_research import DeepResearchTestBase  # noqa: E402

REASON = "The plan covers every benchmark and memory metric in goal.md."


class ApproveRelayGateRestoresPlanTests(DeepResearchTestBase):
    def job(self, job_id):
        return json.loads((self.jobs_dir / job_id / "job.json").read_text(encoding="utf-8"))

    def test_relay_gate_refusals_leave_the_plan_awaiting_approval(self):
        for scenario, code in (("plan_changed", "PLAN_CHANGED"), ("confirm_missing", "CONFIRM_MISSING")):
            with self.subTest(code=code):
                job_id = "gate_" + scenario
                self.run_dr(["init", "--job", job_id, "--prompt", "Vector search.", "--goal", "Benchmarks and memory."])
                rc, res, _ = self.run_dr(["plan", "--job", job_id])
                self.assertEqual(rc, 0, res)
                rc, res, _ = self.run_dr(["approve", "--job", job_id, "--reason", REASON], scenario=scenario)
                self.assertEqual((rc, res.get("code")), (2, code), res)
                self.assertEqual(self.job(job_id)["status"], "plan_ready")
                rc, res, _ = self.run_dr(["edit", "--job", job_id, "--feedback", "IVF-PQ 비교 항목을 추가해 주세요."])
                self.assertEqual((rc, res.get("status")), (0, "plan_revised"), res)
                rc, res, _ = self.run_dr(["approve", "--job", job_id, "--reason", REASON])
                self.assertEqual((rc, res.get("status")), (0, "completed"), res)

    def test_only_a_refusal_before_the_driver_counts(self):
        job = {"status": "running", "plan_status_before_approve": "plan_ready"}
        gate = {"step": "approve", "code": "CONFIRM_MISSING", "driver_started": False}
        self.assertEqual(dr.status_after_failure(job, gate, "CONFIRM_MISSING"), "plan_ready")
        self.assertEqual(dr.status_after_failure(job, dict(gate, code="PLAN_CHANGED"), "PLAN_CHANGED"), "plan_ready")
        guard = {"step": "approve", "code": "CONFIRM_MISSING", "rc": None, "confirm_clicked": False}   # driver ran
        self.assertEqual(dr.status_after_failure(job, guard, "CONFIRM_MISSING"), "error")
        clicked = dict(gate, confirm_clicked=True)
        self.assertEqual(dr.status_after_failure(job, clicked, "CONFIRM_MISSING"), "error")


class RelayGateMarksTheDriverNotStartedTests(unittest.TestCase):
    def test_approve_gate_refusals_say_the_driver_never_ran(self):
        import tempfile
        from unittest import mock
        import relay_step
        url = "https://gemini.google.com/app/aaaa1111bbbb2222"
        cases = (("CONFIRM_MISSING", {"url": url, "start_enabled": False, "active_confirm": 0, "plan_cards": 1}),
                 ("PLAN_CHANGED", {"url": url, "start_enabled": True, "active_confirm": 1, "plan_cards": 2}),
                 ("CONVERSATION_MISMATCH", {"url": url.replace("aaaa", "cccc"), "start_enabled": True,
                                            "active_confirm": 1, "plan_cards": 1}))
        with tempfile.TemporaryDirectory() as tmp:
            relay = os.path.join(tmp, "relay")
            os.makedirs(relay)
            drv = os.path.join(tmp, "run_deep_research.py")
            Path(drv).write_text('"--step"\n', encoding="utf-8")
            req = {"relay_version": 2, "step": "approve", "seq": 1, "driver": drv, "resume_url": url,
                   "expected_url": url, "expected_plan_count": 1, "output": os.path.join(tmp, "r.md"), "timeout": 60}
            for code, probe in cases:
                with self.subTest(code=code), mock.patch.object(relay_step, "probe_page", return_value=probe),                         mock.patch.object(relay_step, "run_driver") as rd:
                    res, rc = relay_step.do_step(tmp, req, relay, os.path.join(relay, "result.json"))
                    rd.assert_not_called()
                    self.assertEqual((res["code"], rc, res["driver_started"]), (code, 2, False))


class LateCollectKeepsThePreviousResultTests(DeepResearchTestBase):
    def test_case3_records_the_earlier_error_result(self):
        job_id = "late_collect"
        self.run_dr(["init", "--job", job_id, "--prompt", "Vector search.", "--goal", "Benchmarks and memory."])
        rc, res, _ = self.run_dr(["plan", "--job", job_id])
        self.assertEqual(rc, 0, res)
        job_dir = self.jobs_dir / job_id
        job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        seq = int(job["seq"]) + 1   # an `approve --no-wait` whose worker later failed: no worker runs now
        job.update(seq=seq, status="running", worker_pid=None, plan_status_before_approve="plan_ready",
                   approval_reason=REASON)
        (job_dir / "job.json").write_text(json.dumps(job), encoding="utf-8")
        earlier = {"relay_version": 2, "step": "approve", "seq": seq, "status": "error", "code": "RESEARCH_TIMEOUT",
                   "message": "the research wait reached its cap", "exit_code": 2, "confirm_clicked": True}
        (job_dir / "relay" / "result.json").write_text(json.dumps(earlier), encoding="utf-8")
        (job_dir / "relay" / "started.json").unlink(missing_ok=True)

        rc, res, _ = self.run_dr(["collect", "--job", job_id])
        self.assertEqual((rc, res.get("status")), (0, "completed"), res)
        after = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        prev = after.get("previous_result")
        self.assertIsInstance(prev, dict, after)
        self.assertEqual((prev["seq"], prev["step"], prev["status"], prev["code"]),
                         (seq, "approve", "error", "RESEARCH_TIMEOUT"))
        self.assertEqual(prev["message"], "the research wait reached its cap")
        self.assertEqual(after["seq"], seq + 1)

    def test_case3_without_an_earlier_result_records_nothing(self):
        job_id = "late_collect_none"
        self.run_dr(["init", "--job", job_id, "--prompt", "Vector search.", "--goal", "Benchmarks and memory."])
        self.run_dr(["plan", "--job", job_id])
        (self.jobs_dir / job_id / "relay" / "result.json").unlink()
        rc, res, _ = self.run_dr(["collect", "--job", job_id])
        self.assertEqual(rc, 0, res)
        self.assertNotIn("previous_result", json.loads((self.jobs_dir / job_id / "job.json").read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
