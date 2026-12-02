"""X2-B-3: `init --job <existing>` runs the prior-generation guards auto runs (violated job refused, live detached
worker refused, unsettled tracer stopped and recorded on the new job). Deferred minor: a detached-worker tracer
record whose job says a worker may run, with no worker pid anywhere (relay/started.json missing or malformed,
job.worker_pid unset), is refused with JOB_WORKER_RUNNING instead of being stopped blind.

Fakes only: main(..., sandbox=False) reaches no tracer start (init starts none); the prior tracer stop uses the
mocked pid_alive, and `_kill_tracer_pid` / `_fg_proc_created` return before any Win32 call while
AGY_DR_TEST_SANDBOX=1 (set by `sandbox`)."""
from __future__ import annotations

import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from fake_venv import make_fake_venv  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
import fg_tracer as ft  # noqa: E402

INIT = ["init", "--job", "j1", "--prompt", "Analyze distributed consensus protocols.",
        "--goal", "Compare Raft and Paxos throughput and latency."]


class PriorGenerationBase(unittest.TestCase):
    def setUp(self):
        assert os.environ.get("AGY_DR_TEST_SANDBOX") == "1"
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.jobs = Path(self._tmp.name) / "jobs"
        self.jobs.mkdir()
        self.job_dir = self.jobs / "j1"
        self.relay = self.job_dir / "relay"
        self.relay.mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"AGY_DR_JOBS": str(self.jobs), "AGY_DR_VENV": make_fake_venv(self._tmp.name)})
        env.start()
        self.addCleanup(env.stop)
        self.kill = mock.patch.object(dr, "_kill_tracer_pid", return_value=False)
        self.kill.start()
        self.addCleanup(self.kill.stop)

    def write_job(self, **fields):
        base = {
            "job_id": "j1", "job_dir": str(self.job_dir), "status": "initialized",
            "created_at": "2026-11-27T10:00:00", "updated_at": "2026-11-27T10:00:00", "seq": 1,
            "plan_iterations": 0, "raw_prompt": True, "warnings": [], "architecture_warnings": [],
            "xml_structured": False, "present_xml_tags": [], "missing_xml_tags": [],
            "out_path": str(self.job_dir / "report.md"), "url": None, "latest_plan": None, "plan_count": 0,
            "approval_reason": None, "worker_pid": None, "progress_highlights": [], "agy_model": "flash 3.8",
            "agy_effort": "high", "gemini_model": "Pro", "gemini_thinking": "high", "host": "uia",
        }
        base.update(fields)
        (self.job_dir / "job.json").write_text(json.dumps(base, indent=2), encoding="utf-8")

    def tracer_rec(self, run_id, pid, seq=1):
        stop = os.path.join(ft.tool_fg_dir(), f"stop_{run_id}")
        self.addCleanup(lambda: os.path.exists(stop) and os.unlink(stop))
        return {"seq": seq, "run_id": run_id, "path": str(self.relay / dr.FG_JSONL), "pid": pid, "created": 5,
                "detached_worker": True, "stop_file": stop, "started": True, "reason": None}

    def run_dr(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = dr.main(argv, platform="win32", sandbox=False)
            except SystemExit as exc:
                rc = exc.code if isinstance(exc.code, int) else 1
        text = out.getvalue()
        return rc, (json.loads(text) if text.strip() else None)

    def job(self):
        return json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))


class InitPriorGenerationGuardTest(PriorGenerationBase):
    def test_init_refuses_violated_job_instead_of_clearing_flag(self):
        self.write_job(status="error", foreground_invariant_violated=True)
        rc, res = self.run_dr(INIT)
        self.assertEqual((rc, (res or {}).get("code")), (2, "FOREGROUND_INVARIANT_VIOLATED"), res)
        self.assertTrue(self.job().get("foreground_invariant_violated"))

    def test_init_refuses_while_detached_worker_is_running(self):
        self.write_job(status="running", seq=2, fg_tracer=self.tracer_rec("live", 5151, seq=2))
        dr.write_json_atomic(self.relay / "started.json",
                             {"relay_version": 2, "step": "approve", "seq": 2, "status": "started", "worker_pid": 4242})
        with mock.patch.object(dr, "pid_alive", side_effect=lambda pid: int(pid) in (4242, 5151)):
            rc, res = self.run_dr(INIT)
        self.assertEqual((rc, (res or {}).get("code")), (2, "JOB_WORKER_RUNNING"), res)
        self.assertTrue((self.relay / "started.json").is_file())
        self.assertEqual(self.job()["status"], "running")   # nothing re-initialised

    def test_init_stops_unsettled_prior_generation_tracer_and_records_it(self):
        # the worker (pid 4242, from started.json) is gone; only the prior generation's tracer (4321) still runs
        rec = self.tracer_rec("gen1", 4321)
        self.write_job(status="running", seq=1, fg_tracer=rec)
        dr.write_json_atomic(self.relay / "started.json",
                             {"relay_version": 2, "step": "approve", "seq": 1, "status": "started", "worker_pid": 4242})
        alive = {4321}
        wrote_stop = []

        def fake_alive(pid):
            if os.path.exists(rec["stop_file"]):
                wrote_stop.append(1)
                alive.discard(int(pid))
            return int(pid) in alive

        with mock.patch.object(dr, "pid_alive", side_effect=fake_alive):
            rc, res = self.run_dr(INIT)
        self.assertEqual(rc, 0, res)
        self.assertTrue(wrote_stop, "prior generation's detached fg_tracer was never stopped")
        job = self.job()
        self.assertEqual(job["status"], "initialized")
        self.assertIn("foreground_invariant_previous", job)   # recorded on the new generation, as auto does
        self.assertFalse(job.get("foreground_invariant_violated"))

    def test_init_on_a_violated_prior_tracer_refuses_and_marks_the_old_job(self):
        rec = self.tracer_rec("gen_bad", 4321)
        self.write_job(status="running", seq=1, worker_pid=4242, fg_tracer=rec)
        with open(rec["path"], "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"event": "start", "run": "gen_bad"}) + "\n")
            fh.write(json.dumps({"event": "end", "run": "gen_bad", "reason": "stop_file", "violated": True,
                                 "samples": 5, "ours": {"foreground_events": 1}}) + "\n")
        with mock.patch.object(dr, "pid_alive", return_value=False):
            rc, res = self.run_dr(INIT)
        self.assertEqual((rc, (res or {}).get("code")), (2, "FOREGROUND_INVARIANT_VIOLATED"), res)
        self.assertTrue(self.job().get("foreground_invariant_violated"))


class UnknownWorkerPidRefusedTest(PriorGenerationBase):
    """Deferred minor: `_refuse_if_worker_running` no longer fails open without a worker pid."""

    def check_refused(self, argv):
        self.write_job(status="running", seq=2, worker_pid=None, url="https://gemini.google.com/app/abc123",
                       fg_tracer=self.tracer_rec("nopid", 5151, seq=2))
        with mock.patch.object(dr, "pid_alive", return_value=True):
            rc, res = self.run_dr(argv)
        self.assertEqual((rc, (res or {}).get("code")), (2, "JOB_WORKER_RUNNING"), res)
        self.assertIsNone(res.get("worker_pid"))
        self.assertNotIn("collect --url", res.get("hint") or "")   # a new job could not bind this conversation
        self.assertIn("`collect` on this job", res.get("hint") or "")   # the route that works: a later collect
        self.assertNotIn("http", res.get("hint") or "")
        job = self.job()
        self.assertEqual((job["status"], job["seq"]), ("running", 2))
        self.assertFalse(job["fg_tracer"].get("settled"))
        self.assertFalse(os.path.exists(job["fg_tracer"]["stop_file"]))   # nothing stopped

    def test_missing_started_json_is_refused(self):
        self.check_refused(INIT)

    def test_malformed_started_json_is_refused(self):
        (self.relay / "started.json").write_text("{not json", encoding="utf-8")
        self.check_refused(INIT)

    def test_started_json_without_a_pid_is_refused(self):
        dr.write_json_atomic(self.relay / "started.json", {"relay_version": 2, "step": "approve", "seq": 2})
        self.check_refused(INIT)

    def test_collect_is_refused_too(self):
        self.check_refused(["collect", "--job", "j1"])

    def test_a_job_whose_status_says_no_worker_runs_is_not_refused(self):
        rec = self.tracer_rec("nopid_done", 5151, seq=2)
        self.write_job(status="plan_ready", seq=2, worker_pid=None, fg_tracer=rec)
        with mock.patch.object(dr, "pid_alive", return_value=False):
            dr._refuse_if_worker_running(self.job_dir, self.job(), rec)   # returns: no SystemExit

    def test_unit_timeout_status_with_no_pid_is_refused(self):
        rec = self.tracer_rec("nopid_to", 5151, seq=2)
        self.write_job(status="timeout", seq=2, worker_pid=None, fg_tracer=rec)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            dr._refuse_if_worker_running(self.job_dir, self.job(), rec)
        self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
