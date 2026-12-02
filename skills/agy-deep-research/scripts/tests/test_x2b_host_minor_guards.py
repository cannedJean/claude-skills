"""Small X2-B (group B, M3) fixes. Fakes only (FakeOS from test_gemini_host_win32; no real process, desktop or
Win32 call).
  B-9:  an exception while polling our launch clears host.json's pending_launch and releases held desktops.
  B-10: relay/driver_state.json's browser_pid counts only for a process created no later than the state's `at`.
  B-14: host.json writes retry a transient PermissionError (fg_tracer may hold it open); _clear_state compares the
        browser's creation time too.
  B-15: collect --detach --no-wait records the worker on the job; the NO_RELAY_RESULT exits save the settled
        tracer record.
  B-17: _act_any never invokes a pattern the node does not advertise (the real backend refuses those anyway)."""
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
import gemini_host as gh  # noqa: E402
from test_gemini_host_win32 import APP, PROFILE, STUB, T0, FakeOS  # noqa: E402


def make_host(tmp, fake):
    cfg = gh.HostConfig(stub=STUB, profile_dir=PROFILE, lock_path=os.path.join(tmp, "host.lock"),
                        state_path=os.path.join(tmp, "host.json"), clock=fake.clock, sleep=fake.sleep,
                        environ={"PATH": "x"})
    return gh.Host(fake, cfg)


class LaunchPollExceptionCleanupTest(unittest.TestCase):
    """B-9 (adopted from agy's test)."""

    def check(self, mode):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake = FakeOS()
        host = make_host(tmp.name, fake)
        launched = {"flag": False}
        orig_processes = fake.processes

        def flaky_processes():
            if launched["flag"]:
                raise OSError("transient process snapshot failure")
            return orig_processes()

        fake.on_launch = lambda _cmd, _desk: launched.update(flag=True)
        fake.processes = flaky_processes
        with self.assertRaises(OSError):
            host.ensure(mode)
        state = host.load_state() or {}
        self.assertIsNone(state.get("pending_launch"), f"stale pending_launch left in host.json: {state}")
        self.assertIn(("release_desktops",), fake.calls, "desktop handles were not released")

    def test_d2_poll_exception_clears_pending_launch_and_releases_desktop(self):
        self.check(None)

    def test_d1_poll_exception_clears_pending_launch_and_releases_desktop(self):
        self.check("D1")


class DriverStatePidReuseTest(unittest.TestCase):
    """B-10 (adopted from agy's test)."""

    def test_process_created_after_driver_state_at_is_rejected(self):
        fake = FakeOS()
        saved_at = T0 + 25.0
        # our browser exited after saving driver_state.json; a default-profile Gemini reused pid 8000 1.5 s later
        fake.add_proc(8000, 50, '"%s"' % APP, created=saved_at + 1.5)
        rec = {"host_mode": "D1", "browser_pid": 8000, "at": saved_at}
        self.assertEqual(ft._session_record_pids(rec, dict(fake.procs), PROFILE, require_created=False), [])

    def test_process_created_before_at_still_counts(self):
        fake = FakeOS()
        saved_at = T0 + 25.0
        fake.add_proc(8000, 50, '"%s"' % APP, created=saved_at - 10.0)
        rec = {"host_mode": "D1", "browser_pid": 8000, "at": saved_at}
        self.assertIn(8000, ft._session_record_pids(rec, dict(fake.procs), PROFILE, require_created=False))


class HostStateWriteTest(unittest.TestCase):
    """B-14."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "host.json")

    def test_a_transient_permission_error_is_retried(self):
        real = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) <= 2:
                raise PermissionError(5, "Access is denied")
            return real(src, dst)

        with mock.patch.object(gh.os, "replace", side_effect=flaky), mock.patch.object(gh.time, "sleep"):
            gh._write_json_atomic(self.path, {"a": 1})
        self.assertEqual(len(calls), 3)
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"a": 1})

    def test_a_persistent_permission_error_still_raises_and_leaves_no_temp_file(self):
        with mock.patch.object(gh.os, "replace", side_effect=PermissionError(5, "Access is denied")), \
                mock.patch.object(gh.time, "sleep"), self.assertRaises(PermissionError):
            gh._write_json_atomic(self.path, {"a": 1})
        self.assertEqual([n for n in os.listdir(self._tmp.name) if n.endswith(".tmp")], [])

    def test_clear_state_needs_the_same_creation_time(self):
        fake = FakeOS()
        host = make_host(self._tmp.name, fake)
        cfg_path = host.cfg.state_path
        gh._write_json_atomic(cfg_path, {"mode": "D2", "browser_pid": 9000, "browser_created": T0 + 1.0})
        host._clear_state(9000, T0 + 99.0)   # a reused pid: another process
        self.assertTrue(os.path.isfile(cfg_path))
        host._clear_state(9000, T0 + 1.0)
        self.assertFalse(os.path.isfile(cfg_path))


class CollectDetachBookkeepingTest(unittest.TestCase):
    """B-15."""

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
        job = {
            "job_id": "j1", "job_dir": str(self.job_dir), "status": "error",
            "created_at": "2026-11-27T10:00:00", "updated_at": "2026-11-27T10:00:00", "seq": 1, "plan_iterations": 1,
            "raw_prompt": True, "warnings": [], "architecture_warnings": [], "xml_structured": False,
            "present_xml_tags": [], "missing_xml_tags": [], "out_path": str(self.job_dir / "report.md"),
            "url": "https://gemini.google.com/app/abc123", "latest_plan": "1. x", "plan_count": 1,
            "approval_reason": "Plan covers Raft and Paxos throughput.", "worker_pid": None, "progress_highlights": [],
            "agy_model": "flash 3.8", "agy_effort": "high", "gemini_model": "Pro", "gemini_thinking": "high",
            "host": "uia",
        }
        (self.job_dir / "job.json").write_text(json.dumps(job, indent=2), encoding="utf-8")
        env = mock.patch.dict(os.environ, {"AGY_DR_JOBS": str(self.jobs), "AGY_DR_POLL_INTERVAL": "0.01",
                                           "AGY_DR_VENV": make_fake_venv(self._tmp.name)})
        env.start()
        self.addCleanup(env.stop)

    def run_collect(self, argv, relay, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(dr, "invoke_agy_relay", side_effect=relay):
            try:
                rc = dr.main(argv, **kw)
            except SystemExit as exc:
                rc = exc.code
        return rc, json.loads(out.getvalue())

    def measured_popen(self):
        """A fake tracer (FakeProc; no process starts) that writes a whole, clean trace."""
        from test_fg_tracer import FakeProc

        def popen(argv, **_kw):
            run_id = argv[argv.index("--run-id") + 1]
            with open(self.relay / dr.FG_JSONL, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"event": "start", "run": run_id}) + "\n")
                fh.write(json.dumps({"event": "end", "run": run_id, "reason": "stop_file", "violated": False,
                                     "samples": 5, "sample_errors": 0,
                                     "ours": {"foreground_events": 0, "visible_window_samples": 0,
                                              "pid_refreshes": 2, "pid_refresh_errors": 0}}) + "\n")
            return FakeProc()
        return popen

    def job(self):
        return json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))

    def test_detach_no_wait_records_the_worker(self):
        def relay(job_dir, step, seq, *_a, **_kw):
            started = {"relay_version": 2, "step": step, "seq": seq, "status": "started", "pid": 4242}
            dr.write_json_atomic(Path(job_dir) / "relay" / "started.json", started)
            dr.write_json_atomic(Path(job_dir) / "relay" / "result.json", started)
            return 0, {}, started

        rc, res = self.run_collect(["collect", "--job", "j1", "--detach", "--no-wait"], relay)
        self.assertEqual((rc, res["status"]), (0, "started"), res)
        job = self.job()
        self.assertEqual((job["status"], job["worker_pid"]), ("running", 4242))

    def test_no_relay_result_saves_the_settled_tracer_record(self):
        for detach in ([], ["--detach"]):
            with self.subTest(detach=bool(detach)):
                def relay(*_a, **_kw):
                    return 3, {}, None
                with mock.patch.object(dr, "_kill_tracer_pid", return_value=False):
                    rc, res = self.run_collect(["collect", "--job", "j1"] + detach, relay, platform="win32",
                                               sandbox=False, fg_popen=self.measured_popen())
                self.assertEqual((rc, res["code"]), (3, "NO_RELAY_RESULT"), res)
                self.assertTrue(self.job()["fg_tracer"].get("settled"), self.job()["fg_tracer"])


class ActAnyAdvertisedOnlyTest(unittest.TestCase):
    """B-17."""

    def test_an_unadvertised_pattern_is_never_invoked(self):
        import uitree

        class PermissiveTree:   # accepts any pattern: only _act_any itself can keep an unadvertised one out
            def __init__(self):
                self.acts = []

            def act(self, node_id, pattern):
                self.acts.append((node_id, pattern))

        tree = PermissiveTree()
        with self.assertRaises(uitree.PatternNotSupported):
            dr._act_any(tree, uitree.Node(id="pm_quit", ct="MenuItem"))
        self.assertEqual(tree.acts, [])
        node = uitree.Node(id="pm_file", ct="MenuItem", patterns=frozenset({"expand"}))
        self.assertEqual(dr._act_any(tree, node), "expand")
        self.assertEqual(tree.acts, [("pm_file", "expand")])


if __name__ == "__main__":
    unittest.main()
