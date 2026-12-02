"""X2-B-4: a tracer whose samples all failed, or whose pid inventory never once succeeded, measured nothing:
stop_fg_tracer reports it `measured: False` (reason sample_errors / no_pid_inventory) unless a violation is
recorded. Fakes only (FakeFg, a fake clock, FakeProc); no real tracer process or Win32 call."""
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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
import fg_tracer as ft  # noqa: E402
from test_fg_tracer import OURS, Clock, FakeFg, FakeProc  # noqa: E402


class BrokenFg(FakeFg):
    def foreground(self):
        raise OSError("GetForegroundWindow failed")


class BlindTracerUnmeasuredTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.job = self._tmp.name

    def stop(self, run_id):
        return dr.stop_fg_tracer({"proc": FakeProc(), "run_id": run_id, "started": True,
                                  "path": ft.jsonl_path(self.job)})

    def write_end(self, run_id, **end):
        os.makedirs(os.path.dirname(ft.jsonl_path(self.job)), exist_ok=True)
        with open(ft.jsonl_path(self.job), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"event": "start", "run": run_id}) + "\n")
            fh.write(json.dumps(dict({"event": "end", "run": run_id, "reason": "stop_file"}, **end)) + "\n")

    def test_all_samples_failing_is_unmeasured(self):
        clock = Clock()
        end = ft.run_detached(self.job, 4242, BrokenFg(), lambda: [OURS],
                              run_id="r_err", max_s=0.1, clock=clock, sleep=clock.sleep)
        self.assertGreater(end["sample_errors"], 0)
        self.assertEqual(end["sample_errors"], end["samples"])
        fg = self.stop("r_err")
        self.assertEqual((fg["measured"], fg["reason"], fg["violated"]), (False, "sample_errors", False), fg)

    def test_all_pid_refreshes_failing_is_unmeasured(self):
        fake = FakeFg()
        fake.fg = (7777, OURS)  # our Gemini instance holds the default desktop's foreground, but is never known

        def broken_pids():
            raise OSError("CreateToolhelp32Snapshot failed")

        clock = Clock()
        end = ft.run_detached(self.job, 4242, fake, broken_pids,
                              run_id="r_piderr", max_s=0.1, clock=clock, sleep=clock.sleep)
        self.assertEqual(end["ours"]["pid_refreshes"], 0)
        self.assertGreater(end["ours"]["pid_refresh_errors"], 0)
        fg = self.stop("r_piderr")
        self.assertEqual((fg["measured"], fg["reason"], fg["violated"]), (False, "no_pid_inventory", False), fg)

    def test_some_failures_still_measure(self):
        self.write_end("r_partial", violated=False, samples=10, sample_errors=3,
                       ours={"foreground_events": 0, "visible_window_samples": 0, "pid_refreshes": 2,
                             "pid_refresh_errors": 5})
        fg = self.stop("r_partial")
        self.assertTrue(fg["measured"], fg)

    def test_a_recorded_violation_is_kept_measured_and_violated(self):
        self.write_end("r_viol", violated=True, samples=4, sample_errors=4,
                       ours={"foreground_events": 1, "visible_window_samples": 0, "pid_refreshes": 0,
                             "pid_refresh_errors": 4})
        fg = self.stop("r_viol")
        self.assertTrue(fg["violated"], fg)
        self.assertNotIn(fg.get("reason"), ("sample_errors", "no_pid_inventory"), fg)

    def test_enforce_fails_closed_outside_the_sandbox(self):
        class A:
            _platform, _sandbox = "win32", False

        cases = (
            ("sample_errors", dict(samples=3, sample_errors=3,
                                   ours={"foreground_events": 0, "visible_window_samples": 0, "pid_refreshes": 1,
                                         "pid_refresh_errors": 0})),
            ("no_pid_inventory", dict(samples=3, sample_errors=0,
                                      ours={"foreground_events": 0, "visible_window_samples": 0,
                                            "pid_refreshes": 0, "pid_refresh_errors": 2})),
        )
        for reason, end in cases:
            with self.subTest(reason):
                job_dir = Path(self.job) / reason
                job_dir.mkdir()
                job = {"job_id": reason, "job_dir": str(job_dir), "status": "running", "seq": 1}
                (job_dir / "job.json").write_text(json.dumps(job), encoding="utf-8")
                self.job = str(job_dir)
                self.write_end("r_" + reason, violated=False, **end)
                fg = self.stop("r_" + reason)
                self.assertEqual(fg["reason"], reason)
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),                         self.assertRaises(SystemExit) as cm:
                    dr._enforce_fg_invariant(job_dir, job, {}, fg, a=A())
                self.assertEqual(cm.exception.code, 2)
                self.assertEqual(json.loads(out.getvalue()).get("code"), "FOREGROUND_UNMEASURED")


if __name__ == "__main__":
    unittest.main()
