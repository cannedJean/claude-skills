"""X2-B-2 (relay and orchestrator side; the hook side is in agy-delegate's test_confine.py): a report file planted at
the relay output path (relay/report_<seq>.md) before the driver starts never becomes the step's report.
  * relay_step moves a file already at req["output"] out of the way (relay/preexisting_<seq>.report.md, kept as
    evidence) before it starts the driver, so only what this run's driver writes or prints can be accepted;
  * approve and collect unlink staged_report_path(job_dir, seq) before agy runs (auto already did).
Fakes only: probe_page / run_driver / invoke_agy_relay are mocked; no process starts."""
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
import relay_step as rs  # noqa: E402
from test_conversation_identity import (A_URL, FAKE_DRIVER_SRC, REPORT_MD, driver_stdout,  # noqa: E402
                                        make_run)

FORGED_MD = "# Forged report\n\n" + "planted by agy " * 60 + "\n"


class RelayIgnoresPlantedReportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.job = self._tmp.name
        self.relay_dir = os.path.join(self.job, "relay")
        os.makedirs(self.relay_dir)
        self.result_path = os.path.join(self.relay_dir, "result.json")
        self.driver = os.path.join(self.job, "run_deep_research.py")
        with open(self.driver, "w", encoding="utf-8") as f:
            f.write(FAKE_DRIVER_SRC)
        self.output = os.path.join(self.relay_dir, "report_3.md")
        with open(self.output, "w", encoding="utf-8") as f:
            f.write(FORGED_MD)   # planted before the relay ran

    def req(self, step):
        r = {"relay_version": 2, "step": step, "seq": 3, "driver": self.driver, "output": self.output, "timeout": 60}
        if step == "auto":
            prompt = os.path.join(self.job, "prompt.md")
            with open(prompt, "w", encoding="utf-8") as f:
                f.write("<research_objective>x</research_objective>\n")
            r["prompt_file"] = prompt
        else:
            r["resume_url"] = A_URL
        return r

    def do(self, step, run):
        probe = {"url": A_URL, "url_before": A_URL, "navigated": False, "active_confirm": 0, "active_edit": 1,
                 "plan_cards": 1, "responses": 2, "report_len": 0, "error": None}
        seen = {}

        def fake_run_driver(*_a, **_kw):
            seen["output_at_start"] = os.path.exists(self.output)
            return run

        with mock.patch.object(rs, "probe_page", return_value=probe), \
                mock.patch.object(rs, "run_driver", side_effect=fake_run_driver):
            res, code = rs.do_step(self.job, self.req(step), self.relay_dir, self.result_path)
        return res, code, seen

    def test_planted_report_is_never_the_accepted_report(self):
        for step in ("collect", "auto"):
            with self.subTest(step=step):
                with open(self.output, "w", encoding="utf-8") as f:
                    f.write(FORGED_MD)
                res, code, seen = self.do(step, make_run(driver_stdout()))
                self.assertFalse(seen["output_at_start"], "the planted file was still there when the driver started")
                self.assertEqual((res["status"], code), ("completed", 0), res)
                with open(self.output, encoding="utf-8") as f:
                    text = f.read()
                self.assertNotIn("planted by agy", text)
                self.assertIn(REPORT_MD.strip()[:40], text)
                aside = os.path.join(self.relay_dir, "preexisting_3.report.md")
                self.assertTrue(os.path.isfile(aside))   # kept as evidence, out of the way
                os.unlink(aside)

    def test_planted_report_with_an_empty_driver_report_is_report_empty(self):
        out = driver_stdout(report="")
        res, code, _ = self.do("collect", make_run(out))
        self.assertEqual((res.get("code"), code), ("REPORT_EMPTY", 2), res)

    def test_an_output_that_cannot_be_cleared_fails_closed(self):
        with mock.patch.object(rs, "set_aside", return_value=None), \
                mock.patch.object(rs.os, "remove", side_effect=PermissionError("in use")):
            res, code, seen = self.do("collect", make_run(driver_stdout()))
        self.assertEqual((res.get("code"), code), ("OUTPUT_NOT_CLEARED", 3), res)
        self.assertNotIn("output_at_start", seen)   # the driver never started


class OrchestratorUnlinksStagedReportTest(unittest.TestCase):
    def setUp(self):
        assert os.environ.get("AGY_DR_TEST_SANDBOX") == "1"
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.jobs = Path(self._tmp.name) / "jobs"
        self.jobs.mkdir()
        self.job_dir = self.jobs / "j1"
        (self.job_dir / "relay").mkdir(parents=True)
        (self.job_dir / "prompt.md").write_text("Analyze distributed consensus protocols.\n", encoding="utf-8")
        (self.job_dir / "goal.md").write_text("Compare Raft and Paxos throughput and latency.\n", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"AGY_DR_JOBS": str(self.jobs), "AGY_DR_POLL_INTERVAL": "0.01",
                                           "AGY_DR_VENV": make_fake_venv(self._tmp.name)})
        env.start()
        self.addCleanup(env.stop)

    def write_job(self, **fields):
        job = {
            "job_id": "j1", "job_dir": str(self.job_dir), "status": "plan_ready",
            "created_at": "2026-11-27T10:00:00", "updated_at": "2026-11-27T10:00:00", "seq": 1, "plan_iterations": 1,
            "raw_prompt": True, "warnings": [], "architecture_warnings": [], "xml_structured": False,
            "present_xml_tags": [], "missing_xml_tags": [], "out_path": str(self.job_dir / "report.md"),
            "url": "https://gemini.google.com/app/abc123", "latest_plan": "1. Investigate Raft", "plan_count": 1,
            "approval_reason": None, "worker_pid": None, "progress_highlights": [], "agy_model": "flash 3.8",
            "agy_effort": "high", "gemini_model": "Pro", "gemini_thinking": "high", "host": "uia",
        }
        job.update(fields)
        (self.job_dir / "job.json").write_text(json.dumps(job, indent=2), encoding="utf-8")

    def run_step(self, argv):
        staged = dr.staged_report_path(self.job_dir, 2)
        staged.write_text(FORGED_MD, encoding="utf-8")
        seen = {}

        def relay(job_dir, step, seq, *_a, **_kw):
            seen[step] = dr.staged_report_path(Path(job_dir), seq).exists()
            return 3, {}, None

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(dr, "invoke_agy_relay", side_effect=relay):
            with contextlib.suppress(SystemExit):
                dr.main(argv)   # in the sandbox: no tracer process is started
        return seen

    def test_approve_unlinks_the_staged_report_before_agy_runs(self):
        self.write_job()
        seen = self.run_step(["approve", "--job", "j1", "--reason", "Plan covers Raft and Paxos throughput.",
                              "--timeout", "1"])
        self.assertEqual(seen, {"approve": False})

    def test_collect_unlinks_the_staged_report_before_agy_runs(self):
        self.write_job(status="error", approval_reason="Plan covers Raft and Paxos throughput.")
        for detach in ([], ["--detach"]):
            with self.subTest(detach=bool(detach)):
                self.write_job(status="error", seq=1, approval_reason="Plan covers Raft and Paxos throughput.")
                seen = self.run_step(["collect", "--job", "j1"] + detach)
                self.assertEqual(seen, {"collect": False})


if __name__ == "__main__":
    unittest.main()
