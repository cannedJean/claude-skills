"""X2-B-5: approve / auto whose relay wrote neither relay/started.json nor relay/result.json (agy failed: crash,
quota, refusal) started no worker. With or without --no-wait the step stops and enforces its tracer at once and fails
with RELAY_NO_WORKER (exit 2) instead of polling until STREAM_TIMEOUT with the tracer left running.

Fakes only: fg_popen is injected (FakeProc), invoke_agy_relay is mocked, so no real process starts; the tracer stop
path and `_kill_tracer_pid` return before any Win32 call while AGY_DR_TEST_SANDBOX=1."""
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
from fake_venv import make_fake_venv  # noqa: E402

import deep_research as dr  # noqa: E402
from test_fg_tracer import FakeProc  # noqa: E402

REASON = "Plan covers Raft and Paxos throughput and latency."
AUTO = ["auto", "--job", "j1", "--prompt", "Analyze distributed consensus protocols.",
        "--goal", "Compare Raft and Paxos throughput and latency."]


class RelayNoWorkerTest(unittest.TestCase):
    def setUp(self):
        assert os.environ.get("AGY_DR_TEST_SANDBOX") == "1"
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.jobs = Path(self._tmp.name) / "jobs"
        self.jobs.mkdir()
        self.job_dir = self.jobs / "j1"
        self.relay = self.job_dir / "relay"
        self.relay.mkdir(parents=True)
        (self.job_dir / "prompt.md").write_text("Analyze distributed consensus protocols.\n", encoding="utf-8")
        (self.job_dir / "goal.md").write_text("Compare Raft and Paxos throughput and latency.\n", encoding="utf-8")
        self.write_plan_ready()
        env = mock.patch.dict(os.environ, {"AGY_DR_JOBS": str(self.jobs), "AGY_DR_POLL_INTERVAL": "0.01",
                                           "AGY_DR_VENV": make_fake_venv(self._tmp.name)})
        env.start()
        self.addCleanup(env.stop)
        kill = mock.patch.object(dr, "_kill_tracer_pid", return_value=False)
        kill.start()
        self.addCleanup(kill.stop)

    def write_plan_ready(self):
        job = {
            "job_id": "j1", "job_dir": str(self.job_dir), "status": "plan_ready",
            "created_at": "2026-11-27T10:00:00", "updated_at": "2026-11-27T10:00:00", "seq": 1, "plan_iterations": 1,
            "raw_prompt": True, "warnings": [], "architecture_warnings": [], "xml_structured": False,
            "present_xml_tags": [], "missing_xml_tags": [], "out_path": str(self.job_dir / "report.md"),
            "url": "https://gemini.google.com/app/abc123", "latest_plan": "1. Investigate Raft\n2. Compare Paxos",
            "plan_count": 1, "approval_reason": None, "worker_pid": None, "progress_highlights": [],
            "agy_model": "flash 3.8", "agy_effort": "high", "gemini_model": "Pro", "gemini_thinking": "high",
            "host": "uia",
        }
        (self.job_dir / "job.json").write_text(json.dumps(job, indent=2), encoding="utf-8")

    def popen(self, violated):
        procs = []

        def popen(argv, **_kw):
            run_id = argv[argv.index("--run-id") + 1]
            with open(self.relay / dr.FG_JSONL, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"event": "start", "run": run_id}) + "\n")
                fh.write(json.dumps({
                    "event": "end", "run": run_id, "reason": "stop_file", "violated": violated, "samples": 5,
                    "sample_errors": 0, "ours": {"foreground_events": int(violated), "visible_window_samples": 0,
                                                 "pid_refreshes": 2, "pid_refresh_errors": 0},
                }) + "\n")
            procs.append(FakeProc())
            return procs[-1]
        return popen, procs

    def run_dr(self, argv, violated=False):
        popen, procs = self.popen(violated)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(dr, "invoke_agy_relay", return_value=(3, {}, None)), \
                mock.patch.object(dr, "stream_progress_and_finalize",
                                  side_effect=AssertionError("no worker: nothing to stream")):
            try:
                rc = dr.main(argv, platform="win32", sandbox=False, fg_popen=popen)
            except SystemExit as exc:
                rc = exc.code if isinstance(exc.code, int) else 1
        return rc, json.loads(out.getvalue()), procs

    def job(self):
        return json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))

    # adopted from agy's X2-B-5 test
    def test_approve_wait_stops_tracer_and_enforces_violation_when_no_worker_starts(self):
        rc, res, procs = self.run_dr(["approve", "--job", "j1", "--reason", REASON, "--timeout", "1"], violated=True)
        self.assertEqual(len(procs), 1)
        self.assertGreaterEqual(getattr(procs[0], "waited", 0), 1, "detached tracer was never stopped")
        self.assertEqual((rc, res.get("code")), (2, "FOREGROUND_INVARIANT_VIOLATED"), res)

    def test_no_worker_fails_with_relay_no_worker(self):
        cases = (
            ("approve wait", ["approve", "--job", "j1", "--reason", REASON, "--timeout", "1"]),
            ("approve no-wait", ["approve", "--job", "j1", "--reason", REASON, "--no-wait"]),
            ("auto wait", AUTO + ["--timeout", "1"]),
            ("auto no-wait", AUTO + ["--no-wait"]),
        )
        for name, argv in cases:
            with self.subTest(name):
                self.write_plan_ready()
                rc, res, procs = self.run_dr(argv)
                self.assertEqual((rc, res.get("code"), res.get("exit_code")), (2, "RELAY_NO_WORKER", 2), res)
                self.assertEqual(res.get("agy_rc"), 3)
                self.assertTrue(res.get("hint"))
                self.assertEqual(len(procs), 1)
                self.assertGreaterEqual(getattr(procs[0], "waited", 0), 1, "tracer not stopped")
                self.assertTrue(res["foreground_invariant"]["measured"], res)
                job = self.job()
                self.assertTrue(job["fg_tracer"]["settled"])
                self.assertEqual((job["status"], job["error_code"]), ("error", "RELAY_NO_WORKER"))
                self.assertNotEqual(job["status"], "running")
                self.assertIsNone(job.get("worker_pid"))

    def run_dr_with_log(self, argv, step, stale=False):
        """agy fails (rc 3) after the relay created its worker log but before started.json; `stale` plants a log
        from an earlier run that the step must clear before agy runs."""
        log_file = self.relay / f"{step}_worker.log"
        seen = {}
        if stale:
            log_file.write_text("old", encoding="utf-8")

        def fake_agy(*_a, **_kw):
            seen["log_before_agy"] = log_file.exists()
            log_file.write_text("worker spawned", encoding="utf-8")
            return 3, {}, None
        popen, procs = self.popen(False)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),                 mock.patch.object(dr, "invoke_agy_relay", side_effect=fake_agy),                 mock.patch.object(dr, "stream_progress_and_finalize",
                                  side_effect=AssertionError("no worker pid: nothing to stream")):
            try:
                rc = dr.main(argv, platform="win32", sandbox=False, fg_popen=popen)
            except SystemExit as exc:
                rc = exc.code if isinstance(exc.code, int) else 1
        return rc, json.loads(out.getvalue()), procs, seen

    def test_r6_worker_log_without_started_json_may_run_a_worker(self):
        cases = (
            ("approve", ["approve", "--job", "j1", "--reason", REASON, "--timeout", "1"]),
            ("approve", ["approve", "--job", "j1", "--reason", REASON, "--no-wait"]),
            ("auto", AUTO + ["--timeout", "1"]),
            ("auto", AUTO + ["--no-wait"]),
        )
        for step, argv in cases:
            for stale in (False, True):
                with self.subTest(argv=argv[-1], stale=stale):
                    self.write_plan_ready()
                    rc, res, procs, seen = self.run_dr_with_log(argv, step, stale=stale)
                    self.assertFalse(seen["log_before_agy"], "stale worker log not cleared before agy")
                    self.assertEqual((rc, res.get("code")), (2, "JOB_WORKER_RUNNING"), res)
                    self.assertIsNone(res.get("worker_pid"))
                    self.assertEqual(len(procs), 1)
                    self.assertEqual(getattr(procs[0], "waited", 0), 0, "tracer must keep running")
                    job = self.job()
                    self.assertEqual(job["status"], "running")
                    self.assertIsNone(job.get("worker_pid"))
                    self.assertFalse(job["fg_tracer"].get("settled"))
                    self.assertNotEqual(job.get("error_code"), "RELAY_NO_WORKER")

    def test_hint_is_listed(self):
        self.assertEqual(dr.failure_hint({}, "RELAY_NO_WORKER"), getattr(dr, "RELAY_NO_WORKER_HINT", None))
        self.assertTrue(dr.failure_hint({}, "RELAY_NO_WORKER"))


if __name__ == "__main__":
    unittest.main()
