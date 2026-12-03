import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_fg_tracer.py - the R6 foreground tracer (fg_tracer.py) and its deep_research.py / relay_step.py wiring,
# on a fake FgOS only. No real window, process or tracer process is touched: Popen is mocked/injected, and the
# real Win32FgOS refuses in the sandbox.
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
from fake_venv import make_fake_venv  # noqa: E402

import deep_research as dr  # noqa: E402
import fg_tracer as ft  # noqa: E402
import gemini_host as gh  # noqa: E402
import relay_step  # noqa: E402
from test_gemini_host_win32 import (APP, OURS as OURS_DESKTOP, PROFILE, UDD, FakeOS,  # noqa: E402
                                    add_user_instance, make_host)

USER_GEMINI = 100      # the user's own Gemini on the default desktop
OURS = 7000            # our verified instance (hidden desktop)
EXPLORER = 50
SECRET_TITLE = "비밀 대화 제목 test@example.invalid"
CONFINED = {"confinement": {"enabled": True}}   # what agy_task.py reports after a confined run
VALID_REPORT_MD = "# Report Title\n\n" + ("Detailed research finding with empirical benchmarks. " * 15) + "\n"


class FakeFg:
    """In-memory FgOS. `foreground` / `windows` are what the default desktop shows right now."""

    def __init__(self):
        self.fg = (500, EXPLORER)
        self.images = {EXPLORER: "explorer.exe", USER_GEMINI: "Gemini.exe", OURS: "Gemini.exe", 60: "chrome.exe"}
        self.windows = []
        self.alive = set()
        self.calls = 0

    def foreground(self):
        self.calls += 1
        return self.fg

    def image(self, pid):
        return self.images.get(pid, "")

    def top_windows(self):
        return list(self.windows)

    def pid_alive(self, pid):
        return pid in self.alive


def window(pid, visible=True, hwnd=None):
    w = ft.FgWindow(hwnd or pid * 10, pid, visible)
    w.title = SECRET_TITLE   # a fake carries a title; the tracer must never read or write it
    return w


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.hooks = []   # (at, fn)

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s
        due = [h for h in self.hooks if h[0] <= self.now]
        self.hooks = [h for h in self.hooks if h[0] > self.now]
        for _, fn in due:
            fn()


def tracer(fake, pids=(OURS,), clock=None, **kw):
    clock = clock or Clock()
    return ft.FgTracer(fake, our_pids=lambda: list(pids), clock=clock, **kw), clock


class FgTracerTests(unittest.TestCase):
    def test_result_shape(self):
        t, _ = tracer(FakeFg())
        t.sample()
        res = t.result()
        for key in ("gemini_foreground_events", "ours", "visible_windows", "samples", "started_at", "ended_at",
                    "violated", "foreground_changes"):
            self.assertIn(key, res)
        self.assertEqual(set(res["ours"]) >= {"foreground_events", "visible_window_samples"}, True)
        self.assertEqual(res["period_s"], 0.02)

    def test_user_gemini_foreground_and_window_never_count_as_ours(self):
        fake = FakeFg()
        fake.windows = [window(USER_GEMINI), window(EXPLORER)]
        t, clock = tracer(fake)
        t.sample()
        fake.fg = (1000, USER_GEMINI)
        for _ in range(25):
            clock.sleep(0.02)
            t.sample()
        fake.fg = (500, EXPLORER)
        t.sample()
        res = t.result()
        self.assertEqual(res["gemini_foreground_events"], 1)
        self.assertGreater(res["visible_windows"], 0)
        self.assertEqual((res["ours"]["foreground_events"], res["ours"]["visible_window_samples"]), (0, 0))
        self.assertFalse(res["violated"])

    def test_our_instance_in_the_foreground_is_a_violation(self):
        fake = FakeFg()
        t, _ = tracer(fake)
        t.sample()
        fake.fg = (7777, OURS)
        t.sample()
        res = t.result()
        self.assertEqual(res["ours"]["foreground_events"], 1)
        self.assertTrue(res["violated"])

    def test_our_window_visible_but_not_foreground_is_a_violation(self):
        fake = FakeFg()
        fake.windows = [window(OURS)]
        t, _ = tracer(fake)
        t.sample()   # sample 0 looks at the windows
        res = t.result()
        self.assertEqual(res["ours"]["foreground_events"], 0)
        self.assertEqual(res["ours"]["visible_window_samples"], 1)
        self.assertTrue(res["violated"])

    def test_our_invisible_window_is_no_violation(self):
        fake = FakeFg()
        fake.windows = [window(OURS, visible=False)]
        t, _ = tracer(fake)
        t.sample()
        self.assertFalse(t.result()["violated"])

    def test_ours_is_decided_by_pid_not_by_image(self):
        fake = FakeFg()
        fake.images[OURS] = ""   # image unreadable: still ours by pid
        t, _ = tracer(fake)
        t.sample()
        fake.fg = (7777, OURS)
        t.sample()
        self.assertTrue(t.result()["violated"])

    def test_pids_learned_later_reclassify_earlier_events(self):
        fake = FakeFg()
        known = []
        clock = Clock()
        t = ft.FgTracer(fake, our_pids=lambda: list(known), clock=clock, refresh_s=1.0)
        t.sample()
        fake.fg = (7777, OURS)   # our instance shows up before the inventory lists it
        clock.sleep(0.02)
        t.sample()
        fake.fg = (500, EXPLORER)
        clock.sleep(0.02)
        t.sample()
        self.assertFalse(t.result()["violated"])
        known.append(OURS)
        clock.sleep(1.5)
        t.sample()   # refresh due
        res = t.result()
        self.assertTrue(res["violated"])
        self.assertEqual(res["ours"]["foreground_events"], 1)

    def test_pid_source_failure_is_counted_and_keeps_known_pids(self):
        fake = FakeFg()
        clock = Clock()
        calls = []

        def pids():
            calls.append(1)
            if len(calls) > 1:
                raise OSError("inventory failed")
            return [OURS]

        t = ft.FgTracer(fake, our_pids=pids, clock=clock, refresh_s=0.5)
        t.sample()
        clock.sleep(1.0)
        t.sample()
        fake.fg = (7777, OURS)
        t.sample()
        res = t.result()
        self.assertEqual(res["ours"]["pid_refresh_errors"], 1)
        self.assertTrue(res["violated"])

    def test_window_check_every_n_samples(self):
        fake = FakeFg()
        t, _ = tracer(fake, window_every=10)
        for _ in range(25):
            t.sample()
        self.assertEqual((t.samples, t.window_samples), (25, 3))

    def test_records_hold_basenames_and_booleans_only(self):
        fake = FakeFg()
        fake.images[60] = "C:\\Users\\someone\\AppData\\chrome.exe"
        recs = []
        t, _ = tracer(fake, on_record=recs.append)
        fake.windows = [window(USER_GEMINI)]
        t.sample()
        fake.fg = (600, 60)
        t.sample()
        fg = [r for r in recs if r["event"] == "foreground"]
        self.assertEqual([r["image"] for r in fg], ["<other>", "<other>"])   # never which program the user opened
        for r in recs:
            for v in r.values():
                self.assertIsInstance(v, (str, bool, int, float))
            self.assertNotIn("someone", json.dumps(r))

    def test_thread_start_stop(self):
        fake = FakeFg()
        fake.fg = (7777, OURS)
        t = ft.FgTracer(fake, period_s=0.005, our_pids=lambda: [OURS])
        t.start()
        res = t.stop()
        self.assertGreaterEqual(res["samples"], 1)
        self.assertTrue(res["violated"])
        self.assertFalse(t._thread.is_alive())

    def test_stop_takes_a_final_sample_with_windows(self):
        fake = FakeFg()
        t = ft.FgTracer(fake, period_s=10, our_pids=lambda: [OURS])
        t.start()
        fake.windows = [window(OURS)]
        res = t.stop()
        self.assertTrue(res["violated"])


class HostPidClassificationTests(unittest.TestCase):
    """host_pids_source catches our D1 and D2 instances even when they land on the Default desktop."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.job = self._tmp.name
        os.makedirs(os.path.join(self.job, "relay"), exist_ok=True)
        self.os = FakeOS()
        self.host = make_host(self.os)

    def test_d1_instance_on_default_desktop_from_host_json_is_a_violation(self):
        add_user_instance(self.os)  # user's Gemini pids 100, 101 on Default
        # Our D1 instance (no --user-data-dir) ended up on Default instead of our hidden desktop
        self.os.add_proc(8000, 4242, '"%s"' % APP)
        self.os.add_proc(8001, 8000, '"%s" renderer' % APP)
        self.os.add_window("Default", 8000)
        # Host.instances() alone misses a D1 instance on Default
        self.assertEqual(self.host.instances(), [])
        # host.json recorded our D1 session
        self.host._save_state(gh.HostSession("D1", OURS_DESKTOP, 8000), self.os.procs[8000])

        fg = FakeFg()
        fg.images.update({8000: "Gemini.exe", 8001: "Gemini.exe"})
        clock = Clock()
        t = ft.FgTracer(fg, our_pids=ft.host_pids_source(self.host, job=self.job), clock=clock)
        # First, user's Gemini on Default is NOT a violation
        fg.fg = (1000, USER_GEMINI)
        fg.windows = [window(USER_GEMINI)]
        t.sample(windows=True)
        self.assertFalse(t.result()["violated"])
        # Now our D1 renderer on Default becomes foreground -> violation
        fg.fg = (80010, 8001)
        fg.windows = [window(USER_GEMINI), window(8000)]
        t.sample(windows=True)
        res = t.result()
        self.assertTrue(res["violated"])
        self.assertEqual(res["ours"]["foreground_events"], 1)
        self.assertEqual(res["ours"]["visible_window_samples"], 1)

    def test_d1_instance_on_default_desktop_from_driver_state_is_a_violation(self):
        add_user_instance(self.os)
        self.os.add_proc(8100, 4242, '"%s"' % APP)
        self.os.add_proc(8101, 8100, '"%s" renderer' % APP)
        self.os.add_window("Default", 8100)
        self.assertEqual(self.host.instances(), [])
        state = {"step": "plan", "url": "https://gemini.google.com/app/abc123", "cancel": "cancel_button",
                 "cards": 1, "host_mode": "D1", "browser_pid": 8100, "at": self.os.now}
        with open(os.path.join(self.job, "relay", "driver_state.json"), "w", encoding="utf-8") as fh:
            json.dump(state, fh)

        fg = FakeFg()
        fg.images.update({8100: "Gemini.exe", 8101: "Gemini.exe"})
        t = ft.FgTracer(fg, our_pids=ft.host_pids_source(self.host, job=self.job), clock=Clock())
        fg.fg = (81000, 8100)
        t.sample()
        res = t.result()
        self.assertTrue(res["violated"])
        self.assertEqual(res["ours"]["foreground_events"], 1)

    def test_d2_instance_on_default_desktop_without_state_file_is_a_violation(self):
        add_user_instance(self.os)
        self.os.add_proc(7000, 4242, '"%s" %s' % (APP, UDD))
        self.os.add_proc(7001, 7000, '"%s" %s renderer' % (APP, UDD))
        self.os.add_window("Default", 7000)

        fg = FakeFg()
        fg.images.update({7000: "Gemini.exe", 7001: "Gemini.exe"})
        t = ft.FgTracer(fg, our_pids=ft.host_pids_source(self.host, job=self.job), clock=Clock())
        fg.windows = [window(USER_GEMINI), window(7000)]
        t.sample(windows=True)
        res = t.result()
        self.assertTrue(res["violated"])
        self.assertEqual(res["ours"]["visible_window_samples"], 1)

    def test_late_start_of_instance_after_tracer_started(self):
        add_user_instance(self.os)
        fg = FakeFg()
        fg.images.update({7200: "Gemini.exe", 7201: "Gemini.exe"})
        clock = Clock()
        t = ft.FgTracer(fg, our_pids=ft.host_pids_source(self.host, job=self.job), clock=clock, refresh_s=1.0)
        # Tracer starts before our instance exists
        t.sample()
        self.assertFalse(t.result()["ours"]["pids_known"])
        # Our instance launches AFTER tracer started, briefly takes foreground on Default, then returns to Explorer
        clock.sleep(0.1)
        self.os.add_proc(7200, 4242, '"%s" %s' % (APP, UDD))
        self.os.add_proc(7201, 7200, '"%s" %s renderer' % (APP, UDD))
        self.os.add_window("Default", 7200)
        fg.fg = (72000, 7200)
        t.sample()
        clock.sleep(0.02)
        fg.fg = (500, EXPLORER)
        t.sample()
        # Next refresh tick discovers the late-starting instance and re-classifies the early foreground event
        clock.sleep(1.2)
        t.sample()
        res = t.result()
        self.assertTrue(res["ours"]["pids_known"])
        self.assertTrue(res["violated"])
        self.assertEqual(res["ours"]["foreground_events"], 1)


class PendingLaunchPidTests(unittest.TestCase):
    """B5 fix 2 ruling 9: while host.json carries a young pending_launch, every Gemini process created at/after
    `at` - LAUNCH_SLACK_S that matches the pending mode (and its tree) is ours."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.job = self._tmp.name
        os.makedirs(os.path.join(self.job, "relay"), exist_ok=True)
        self.os = FakeOS()
        self.host = make_host(self.os)
        add_user_instance(self.os)           # the user's Gemini (pids 100, 101), created an hour ago

    def pending(self, mode, at=None):
        gh._write_json_atomic(self.host.cfg.state_path,
                              {"pending_launch": {"at": self.os.now if at is None else at, "mode": mode,
                                                  "desktop": OURS_DESKTOP}})

    def pids(self):
        return set(ft.host_pids_source(self.host, job=self.job)())

    def test_d1_launch_landing_on_default_desktop_is_ours(self):
        self.pending("D1")
        self.os.sleep(1.0)
        self.os.add_proc(8000, 4343, '"%s"' % APP)
        self.os.add_proc(8001, 8000, '"%s" renderer' % APP)
        self.os.add_window("Default", 8000)
        got = self.pids()
        self.assertTrue({8000, 8001} <= got, got)
        self.assertFalse({100, 101} & got, got)

    def test_d1_pending_within_launch_slack_counts(self):
        self.pending("D1", at=self.os.now + 1.0)   # created 1 s before `at`: inside LAUNCH_SLACK_S
        self.os.add_proc(8000, 4343, '"%s"' % APP)
        self.assertIn(8000, self.pids())

    def test_processes_created_before_the_launch_are_not_ours(self):
        self.pending("D1", at=self.os.now + gh.LAUNCH_SLACK_S + 5)
        self.os.add_proc(8000, 4343, '"%s"' % APP)
        self.assertNotIn(8000, self.pids())

    def test_mode_must_match(self):
        self.pending("D2")
        self.os.sleep(1.0)
        self.os.add_proc(8000, 4343, '"%s"' % APP)            # a default-profile (D1-looking) process
        self.assertNotIn(8000, self.pids())
        self.pending("D1")
        other = UDD.replace("gemini-profile", "someone-else")
        self.os.add_proc(8100, 4343, '"%s" %s' % (APP, other))
        self.assertNotIn(8100, self.pids())

    def test_old_pending_launch_is_ignored(self):
        self.pending("D1")
        self.os.sleep(gh.START_TIMEOUT_S + 5)
        self.os.add_proc(8000, 4343, '"%s"' % APP)
        self.assertNotIn(8000, self.pids())

    def test_malformed_pending_launch_is_ignored(self):
        self.os.sleep(1.0)
        self.os.add_proc(8000, 4343, '"%s"' % APP)
        for pl in ({"at": "now", "mode": "D1"}, {"at": True, "mode": "D1"}, {"mode": "D1"},
                   {"at": self.os.now - 1, "mode": "d1"}, {"at": self.os.now - 1}, "D1", ["D1"]):
            with self.subTest(pl=pl):
                gh._write_json_atomic(self.host.cfg.state_path, {"pending_launch": pl})
                self.assertNotIn(8000, self.pids())

    def test_a_new_child_of_the_users_old_browser_is_not_ours(self):
        self.pending("D1")
        self.os.sleep(1.0)
        self.os.add_proc(102, 100, '"%s" renderer' % APP)    # the user's browser spawns a renderer now
        got = self.pids()
        self.assertFalse({100, 101} & got, got)

    def test_tracer_flags_the_pending_d1_window_on_default(self):
        self.pending("D1")
        self.os.sleep(1.0)
        self.os.add_proc(8000, 4343, '"%s"' % APP)
        self.os.add_window("Default", 8000)
        fg = FakeFg()
        fg.images[8000] = "Gemini.exe"
        t = ft.FgTracer(fg, our_pids=ft.host_pids_source(self.host, job=self.job), clock=Clock())
        fg.fg = (80000, 8000)
        t.sample()
        self.assertTrue(t.result()["violated"])


class StrictSessionRecordTests(unittest.TestCase):
    """B5 fix 2 ruling 11: a host.json / driver_state.json record yields pids only when every field checks out."""

    def setUp(self):
        self.os = FakeOS()
        self.os.add_proc(8000, 4343, '"%s"' % APP)
        self.os.add_proc(8001, 8000, '"%s" renderer' % APP)
        self.os.add_proc(7000, 4242, '"%s" %s' % (APP, UDD))
        self.byid = dict(self.os.procs)

    def host_rec(self, **kw):
        rec = {"mode": "D1", "browser_pid": 8000, "browser_created": self.os.procs[8000].created}
        rec.update(kw)
        return {k: v for k, v in rec.items() if v is not ...}

    def ds_rec(self, **kw):
        rec = {"host_mode": "D1", "browser_pid": 8000, "at": self.os.now + 10}
        rec.update(kw)
        return {k: v for k, v in rec.items() if v is not ...}

    def host_pids(self, rec):
        return ft._session_record_pids(rec, self.byid, PROFILE, require_created=True)

    def ds_pids(self, rec):
        return ft._session_record_pids(rec, self.byid, PROFILE, require_created=False)

    def test_valid_records_yield_the_tree(self):
        self.assertEqual(sorted(self.host_pids(self.host_rec())), [8000, 8001])
        self.assertEqual(sorted(self.ds_pids(self.ds_rec())), [8000, 8001])
        created7 = self.os.procs[7000].created
        self.assertEqual(self.host_pids(self.host_rec(mode="D2", browser_pid=7000, browser_created=created7)), [7000])
        self.assertEqual(self.ds_pids(self.ds_rec(host_mode="D2", browser_pid=7000)), [7000])

    def test_mode_must_be_exactly_d1_or_d2(self):
        for mode in (..., None, "", "d1", "D3", "D1 ", 1, True):
            with self.subTest(mode=mode):
                self.assertEqual(self.host_pids(self.host_rec(mode=mode)), [])
                self.assertEqual(self.ds_pids(self.ds_rec(host_mode=mode)), [])

    def test_browser_pid_must_be_a_positive_int(self):
        for pid in (..., None, 0, -8000, "8000", 8000.0, True):
            with self.subTest(pid=pid):
                self.assertEqual(self.host_pids(self.host_rec(browser_pid=pid)), [])
                self.assertEqual(self.ds_pids(self.ds_rec(browser_pid=pid)), [])

    def test_host_json_needs_the_created_time(self):
        for created in (..., None, "x", self.os.procs[8000].created + 5):
            with self.subTest(created=created):
                self.assertEqual(self.host_pids(self.host_rec(browser_created=created)), [])

    def test_driver_state_needs_a_numeric_at_not_before_the_process(self):
        for at in (..., None, "now", True, self.os.procs[8000].created - gh.LAUNCH_SLACK_S - 1):
            with self.subTest(at=at):
                self.assertEqual(self.ds_pids(self.ds_rec(at=at)), [])

    def test_command_line_must_match_the_mode(self):
        self.assertEqual(self.host_pids(self.host_rec(mode="D2")), [])               # 8000 has no --user-data-dir
        created7 = self.os.procs[7000].created
        self.assertEqual(self.host_pids(self.host_rec(mode="D1", browser_pid=7000, browser_created=created7)), [])
        self.assertEqual(self.ds_pids(self.ds_rec(host_mode="D2")), [])
        self.assertEqual(self.ds_pids(self.ds_rec(host_mode="D1", browser_pid=7000)), [])

    def test_driver_state_reads_host_mode_not_mode(self):
        rec = self.ds_rec(host_mode=...)
        rec["mode"] = "D1"
        self.assertEqual(self.ds_pids(rec), [])


class Win32FgOSSandboxTests(unittest.TestCase):
    def test_every_call_is_refused_in_the_sandbox(self):
        self.assertEqual(os.environ.get("AGY_DR_TEST_SANDBOX"), "1")
        w = ft.Win32FgOS()
        for call in (w.foreground, lambda: w.image(1), w.top_windows, lambda: w.pid_alive(1)):
            with self.assertRaises(gh.HostRefused) as cm:
                call()
            self.assertEqual(cm.exception.reason, "sandbox")
        self.assertIsNone(w._w)   # no Win32 library was loaded

    def test_default_parts_refused(self):
        with self.assertRaises(gh.HostRefused):
            ft.default_parts()

    def test_tracer_thread_stops_on_refusal(self):
        t = ft.FgTracer(ft.Win32FgOS(), period_s=0.001)
        t.start()
        t._thread.join(2)
        self.assertFalse(t._thread.is_alive())
        self.assertEqual(t.stop()["samples"], 0)


def read_jsonl(job):
    with open(ft.jsonl_path(job), encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


class DetachedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.job = self._tmp.name

    def test_exits_when_the_watched_pid_ends(self):
        fake = FakeFg()
        fake.alive = {4242}
        clock = Clock()
        clock.hooks.append((clock.now + 2.0, lambda: fake.alive.discard(4242)))
        end = ft.run_detached(self.job, 4242, fake, lambda: [OURS], run_id="r1", max_s=60, clock=clock,
                              sleep=clock.sleep)
        self.assertEqual(end["reason"], "watched_pid_ended")
        self.assertLess(clock.now - 1000.0, 3.5)
        recs = read_jsonl(self.job)
        self.assertEqual(recs[0]["event"], "start")
        self.assertEqual(recs[-1]["event"], "end")
        self.assertTrue(all(r["run"] == "r1" for r in recs))
        self.assertFalse(recs[-1]["violated"])

    def test_exits_after_max_duration(self):
        fake = FakeFg()
        fake.alive = {4242}
        clock = Clock()
        end = ft.run_detached(self.job, 4242, fake, None, run_id="r2", max_s=1.0, clock=clock, sleep=clock.sleep)
        self.assertEqual(end["reason"], "max_duration")

    def test_exits_on_stop_event(self):
        fake = FakeFg()
        fake.alive = {4242}
        clock = Clock()
        ev = threading.Event()
        clock.hooks.append((clock.now + 0.5, ev.set))
        end = ft.run_detached(self.job, 4242, fake, None, run_id="r3", max_s=60, clock=clock, sleep=clock.sleep,
                              stop_event=ev)
        self.assertEqual(end["reason"], "stopped")

    def test_exits_on_stop_file(self):
        fake = FakeFg()
        clock = Clock()
        stop_file = os.path.join(self.job, "relay", "result.json")
        os.makedirs(os.path.dirname(stop_file), exist_ok=True)
        clock.hooks.append((clock.now + 0.4, lambda: Path(stop_file).write_text('{"seq": 1}', encoding="utf-8")))
        end = ft.run_detached(self.job, None, fake, lambda: [OURS], run_id="rsf", max_s=60, clock=clock,
                              sleep=clock.sleep, stop_files=[stop_file], stop_seq=1)
        self.assertEqual(end["reason"], "stop_file")
        self.assertLess(clock.now - 1000.0, 1.0)

    def test_violation_and_no_titles_in_jsonl(self):
        fake = FakeFg()
        fake.alive = {4242}
        fake.images[61] = "test@example.invalid.exe"
        fake.windows = [window(USER_GEMINI), window(OURS)]
        clock = Clock()
        clock.hooks.append((clock.now + 0.1, lambda: setattr(fake, "fg", (610, 61))))
        clock.hooks.append((clock.now + 0.2, lambda: setattr(fake, "fg", (7777, OURS))))
        clock.hooks.append((clock.now + 1.0, lambda: fake.alive.clear()))
        end = ft.run_detached(self.job, 4242, fake, lambda: [OURS], run_id="r4", max_s=60, clock=clock,
                              sleep=clock.sleep)
        self.assertTrue(end["violated"])
        self.assertEqual(end["ours"]["foreground_events"], 1)
        with open(ft.jsonl_path(self.job), encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("비밀", text)
        self.assertNotIn("test@example.invalid", text)
        self.assertNotIn("title", text)
        allowed = {"event", "run", "t", "image", "gemini", "ours", "gemini_windows", "at", "period_s", "max_s"}
        for r in read_jsonl(self.job):
            if r["event"] != "end":
                self.assertLessEqual(set(r), allowed, r)

    def test_appends_to_an_existing_file(self):
        fake = FakeFg()
        clock = Clock()
        ft.run_detached(self.job, 1, fake, None, run_id="a", max_s=1, clock=clock, sleep=clock.sleep)
        ft.run_detached(self.job, 1, fake, None, run_id="b", max_s=1, clock=clock, sleep=clock.sleep)
        runs = {r["run"] for r in read_jsonl(self.job)}
        self.assertEqual(runs, {"a", "b"})

    def test_main_refused_in_the_sandbox(self):
        rc = ft.main(["--job", self.job, "--watch-pid", "4242", "--run-id", "m"])
        self.assertEqual(rc, 3)
        recs = read_jsonl(self.job)
        self.assertEqual((recs[-1]["event"], recs[-1]["reason"], recs[-1]["error"]), ("end", "refused", "sandbox"))

    def test_main_with_injected_parts(self):
        fake = FakeFg()
        rc = ft.main(["--job", self.job, "--watch-pid", "4242", "--run-id", "m2", "--max-s", "5"],
                     parts_factory=lambda: (fake, lambda: [OURS]))
        self.assertEqual(rc, 0)
        self.assertEqual(read_jsonl(self.job)[-1]["reason"], "watched_pid_ended")

    def test_main_bad_arguments(self):
        self.assertEqual(ft.main(["--job", os.path.join(self.job, "missing"), "--watch-pid", "1"]), 5)
        self.assertEqual(ft.main(["--job", self.job, "--watch-pid", "0"]), 5)
        with mock.patch("sys.stderr"):
            self.assertEqual(ft.main(["--job", self.job]), 5)

    def test_jsonl_writer_and_main_refuse_paths_outside_job_dir(self):
        outside = tempfile.mkdtemp(prefix="agy-dr-outside-")
        self.addCleanup(lambda: os.path.isdir(outside) and __import__("shutil").rmtree(outside, ignore_errors=True))
        with self.assertRaises(ValueError):
            ft.JsonlWriter(os.path.join(outside, "foreground.jsonl"), "r", job=self.job)
        with self.assertRaises(ValueError):
            ft.JsonlWriter(os.path.join(self.job, "relay", "..", "..", "escape.jsonl"), "r", job=self.job)
        # A stop file outside --job is refused (exit 5)
        rc = ft.main(["--job", self.job, "--stop-file", os.path.join(outside, "stop"), "--run-id", "esc"],
                     parts_factory=lambda: (FakeFg(), lambda: []))
        self.assertEqual(rc, 5)
        # If relay resolves outside --job (e.g. junction/symlink), jsonl_path and main refuse
        orig_realpath = os.path.realpath

        def fake_realpath(p):
            s = orig_realpath(p)
            if os.path.basename(s) == "relay" or (os.path.basename(os.path.dirname(s)) == "relay"
                                                  and os.path.basename(s) == ft.JSONL_NAME):
                return os.path.join(outside, os.path.basename(s))
            return s

        with mock.patch.object(ft.os.path, "realpath", side_effect=fake_realpath):
            with self.assertRaises(ValueError):
                ft.jsonl_path(self.job)
            self.assertEqual(ft.main(["--job", self.job, "--watch-pid", "1", "--run-id", "esc"],
                                     parts_factory=lambda: (FakeFg(), lambda: [])), 5)


class StopFileRulesTests(unittest.TestCase):
    """B5 fix 2 rulings 1 and 3: stop files live in the tool fg dir (out of agy's reach) or are exactly
    <job>/relay/result.json, which stops the tracer only once it holds this step's seq."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.job = self._tmp.name
        os.makedirs(os.path.join(self.job, "relay"), exist_ok=True)
        self.result = os.path.join(self.job, "relay", "result.json")
        self.fg_dir = ft.tool_fg_dir()

    def test_tool_fg_dir_is_derived_from_localappdata_like_host_json(self):
        self.assertEqual(self.fg_dir, os.path.join(os.path.dirname(gh.default_state_path()), "fg"))
        self.assertIn(os.environ["LOCALAPPDATA"], self.fg_dir)   # the sandbox's redirected LOCALAPPDATA

    def test_main_accepts_only_tool_fg_dir_files_or_the_jobs_result_json(self):
        parts = lambda: (FakeFg(), lambda: [])   # noqa: E731
        bad = [os.path.join(self.job, "relay", "fg_stop_x"),            # inside the job: agy's work dir
               os.path.join(self.job, "stop"),
               self.fg_dir,                                              # the dir itself
               os.path.dirname(self.fg_dir),                             # the tool dir
               os.path.join(os.path.dirname(self.fg_dir), "host.json"),
               os.path.join(self.fg_dir, "..", "host.json"),
               os.path.join(self.job, "relay", "result.json.bak")]
        for sf in bad:
            with self.subTest(sf=sf):
                rc = ft.main(["--job", self.job, "--stop-file", sf, "--stop-seq", "1", "--run-id", "x", "--max-s", "1"],
                             parts_factory=parts)
                self.assertEqual(rc, 5)
        for sf in (os.path.join(self.fg_dir, "stop_ok"), self.result):
            with self.subTest(ok=sf):
                rc = ft.main(["--job", self.job, "--stop-file", sf, "--stop-seq", "1", "--run-id", "ok", "--max-s",
                              "0.05"], parts_factory=parts)
                self.assertEqual(rc, 0)

    def test_run_detached_refuses_a_stop_file_in_the_job_dir(self):
        with self.assertRaises(ValueError):
            ft.run_detached(self.job, None, FakeFg(), None, run_id="r", max_s=1,
                            stop_files=[os.path.join(self.job, "relay", "fg_stop_r")], stop_seq=1)

    def test_tool_fg_dir_is_computed_by_the_tracer_never_from_argv(self):
        other = tempfile.mkdtemp(prefix="agy-dr-otherfg-")
        self.addCleanup(lambda: __import__("shutil").rmtree(other, ignore_errors=True))
        rc = ft.main(["--job", self.job, "--stop-file", os.path.join(other, "fg", "stop"), "--run-id", "x",
                      "--max-s", "1"], parts_factory=lambda: (FakeFg(), lambda: []))
        self.assertEqual(rc, 5)
        opts = [o for act in ft.build_arg_parser()._actions for o in act.option_strings]
        self.assertFalse([o for o in opts if "dir" in o and o != "--job"], opts)

    def test_result_json_without_stop_seq_is_refused(self):
        rc = ft.main(["--job", self.job, "--stop-file", self.result, "--run-id", "x", "--max-s", "1"],
                     parts_factory=lambda: (FakeFg(), lambda: []))
        self.assertEqual(rc, 5)

    def _run(self, stop_seq, write, at=0.3, max_s=5.0):
        clock = Clock()
        clock.hooks.append((clock.now + at, write))
        return ft.run_detached(self.job, None, FakeFg(), lambda: [OURS], run_id="rs", max_s=max_s, clock=clock,
                               sleep=clock.sleep, stop_files=[self.result], stop_seq=stop_seq), clock

    def test_result_json_of_this_seq_stops_the_tracer(self):
        end, clock = self._run(3, lambda: Path(self.result).write_text(json.dumps({"seq": 3, "status": "completed"}),
                                                                         encoding="utf-8"))
        self.assertEqual(end["reason"], "stop_file")
        self.assertLess(clock.now - 1000.0, 1.0)

    def test_stale_or_unparsable_result_json_never_stops_the_tracer(self):
        for label, text in (("earlier seq", json.dumps({"seq": 2, "status": "completed"})),
                            ("mid-write", '{"seq": 3, "stat'), ("not an object", "[3]"), ("no seq", "{}"),
                            ("seq as text", json.dumps({"seq": "3"})), ("seq bool", json.dumps({"seq": True})),
                            ("empty", "")):
            with self.subTest(label):
                end, clock = self._run(3, lambda t=text: Path(self.result).write_text(t, encoding="utf-8"), max_s=2.0)
                self.assertEqual(end["reason"], "max_duration", label)
                os.unlink(self.result)

    def test_stale_result_json_present_at_start_does_not_stop_until_its_seq_arrives(self):
        Path(self.result).write_text(json.dumps({"seq": 1}), encoding="utf-8")
        end, clock = self._run(2, lambda: Path(self.result).write_text(json.dumps({"seq": 2}), encoding="utf-8"),
                               at=1.0)
        self.assertEqual(end["reason"], "stop_file")
        self.assertGreaterEqual(clock.now - 1000.0, 1.0)

    def test_tool_fg_stop_file_stops_the_tracer(self):
        os.makedirs(self.fg_dir, exist_ok=True)
        stop = os.path.join(self.fg_dir, "stop_rt")
        self.addCleanup(lambda: os.path.exists(stop) and os.unlink(stop))
        clock = Clock()
        clock.hooks.append((clock.now + 0.2, lambda: Path(stop).write_text("", encoding="utf-8")))
        end = ft.run_detached(self.job, None, FakeFg(), None, run_id="rt", max_s=5, clock=clock, sleep=clock.sleep,
                              stop_files=[stop])
        self.assertEqual(end["reason"], "stop_file")


class UnseenPidRefreshTests(unittest.TestCase):
    """B5 fix 2 ruling 10: a foreground / visible window of a Gemini-image pid not yet ours refreshes our pids at
    once (not after refresh_s), rate-limited per pid."""

    def test_unseen_gemini_foreground_refreshes_before_classifying(self):
        fake = FakeFg()
        fake.images[7100] = "Gemini.exe"
        known = []
        recs = []
        clock = Clock()
        t = ft.FgTracer(fake, our_pids=lambda: list(known), clock=clock, refresh_s=1000.0, on_record=recs.append)
        t.refresh(force=True)
        t.sample()
        known.append(7100)            # the inventory now knows it, but refresh_s is far away
        fake.fg = (71000, 7100)
        clock.sleep(0.02)
        t.sample()
        fg = [r for r in recs if r["event"] == "foreground"]
        self.assertTrue(fg[-1]["ours"], fg)
        self.assertTrue(t.result()["violated"])

    def test_unseen_gemini_visible_window_refreshes_before_classifying(self):
        fake = FakeFg()
        fake.images[7100] = "Gemini.exe"
        known = []
        recs = []
        clock = Clock()
        t = ft.FgTracer(fake, our_pids=lambda: list(known), clock=clock, refresh_s=1000.0, on_record=recs.append)
        t.refresh(force=True)
        t.sample(windows=True)
        known.append(7100)
        fake.windows = [window(7100)]
        clock.sleep(0.02)
        t.sample(windows=True)
        vis = [r for r in recs if r["event"] == "visible"]
        self.assertTrue(vis[-1]["ours"], vis)

    def test_users_gemini_does_not_refresh_every_sample(self):
        fake = FakeFg()
        fake.windows = [window(USER_GEMINI)]
        calls = []
        clock = Clock()
        t = ft.FgTracer(fake, our_pids=lambda: calls.append(1) or [], clock=clock, refresh_s=1000.0)
        t.refresh(force=True)
        for i in range(200):           # 4 s of 20 ms samples: the user's Gemini flips in and out of the foreground
            fake.fg = (1000, USER_GEMINI) if i % 2 else (500, EXPLORER)
            clock.sleep(0.02)
            t.sample(windows=True)
        self.assertLessEqual(len(calls), 3, len(calls))   # the initial refresh plus at most a couple of per-pid ones
        self.assertGreaterEqual(len(calls), 2)            # but the unseen pid did trigger one
        self.assertFalse(t.result()["violated"])

    def test_non_gemini_foreground_does_not_refresh(self):
        fake = FakeFg()
        calls = []
        clock = Clock()
        t = ft.FgTracer(fake, our_pids=lambda: calls.append(1) or [], clock=clock, refresh_s=1000.0)
        t.refresh(force=True)
        for i in range(20):
            fake.fg = (600, 60) if i % 2 else (500, EXPLORER)
            clock.sleep(0.02)
            t.sample(windows=True)
        self.assertEqual(len(calls), 1)


class FakeProc:
    def __init__(self, hang=False, pid=999, exited=False):
        self.stdin = mock.Mock()
        self.hang, self.killed = hang, False
        self.pid = pid
        self._exited = exited

    def poll(self):
        return 0 if self._exited else None

    def wait(self, timeout=None):
        self.waited = getattr(self, "waited", 0) + 1
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired("fg_tracer", timeout)
        return 0

    def kill(self):
        self.killed = True


class OrchestratorTracerTests(unittest.TestCase):
    """R6 tracer wiring: deep_research.py starts/stops fg_tracer.py on the default desktop; relay_step.py never does."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.jobs = self.tmp / "jobs"
        self.jobs.mkdir()
        self.job_dir = self.jobs / "j1"
        self.relay = self.job_dir / "relay"
        self.relay.mkdir(parents=True)
        self.job = str(self.job_dir)
        self.result = str(self.relay / "result.json")
        (self.job_dir / "prompt.md").write_text("Analyze distributed consensus protocols.\n", encoding="utf-8")
        (self.job_dir / "goal.md").write_text("Compare Raft and Paxos throughput and latency.\n", encoding="utf-8")
        self.write_job(status="initialized", seq=0)
        env = mock.patch.dict(os.environ, {"AGY_DR_JOBS": str(self.jobs), "AGY_DR_POLL_INTERVAL": "0.01",
                                           "AGY_DR_VENV": make_fake_venv(self.tmp)})
        env.start()
        self.addCleanup(env.stop)

    def write_job(self, **fields):
        base = {
            "job_id": "j1",
            "job_dir": str(self.job_dir),
            "status": "initialized",
            "created_at": "2026-11-27T10:00:00",
            "updated_at": "2026-11-27T10:00:00",
            "seq": 0,
            "plan_iterations": 0,
            "raw_prompt": True,
            "warnings": [],
            "architecture_warnings": [],
            "xml_structured": False,
            "present_xml_tags": [],
            "missing_xml_tags": [],
            "out_path": str(self.job_dir / "report.md"),
            "url": None,
            "latest_plan": None,
            "plan_count": 0,
            "approval_reason": None,
            "worker_pid": None,
            "progress_highlights": [],
            "agy_model": "flash 3.8",
            "agy_effort": "high",
            "gemini_model": "Pro",
            "gemini_thinking": "high",
            "host": "uia",
        }
        base.update(fields)
        (self.job_dir / "job.json").write_text(json.dumps(base, indent=2), encoding="utf-8")

    def write_lines(self, recs):
        with open(self.relay / dr.FG_JSONL, "a", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")

    def run_dr(self, argv, **kw):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = dr.main(argv, **kw)
            except SystemExit as exc:
                rc = exc.code if isinstance(exc.code, int) else 1
        text = out.getvalue()
        return rc, (json.loads(text) if text.strip() else None), text, err.getvalue()

    def make_fg_popen(self, records_fn=None, *, write_start=True, hang=False, exited=False):
        calls = []

        def fake_popen(argv, **kw):
            calls.append((list(argv), dict(kw)))
            run_id = argv[argv.index("--run-id") + 1]
            if write_start:
                self.write_lines([{"event": "start", "run": run_id}])
            if records_fn is not None:
                extra = records_fn(run_id, argv, kw)
                if extra:
                    self.write_lines(extra)
            return FakeProc(hang=hang, exited=exited)

        return fake_popen, calls

    # --- pin where the tracer starts ------------------------------------------------------------------------------
    def test_relay_step_never_starts_fg_tracer(self):
        self.assertFalse(hasattr(relay_step, "start_fg_tracer"))
        self.assertFalse(hasattr(relay_step, "stop_fg_tracer"))
        run = relay_step.Run()
        run.rc = 0
        run.out = ["[CONVERSATION] https://gemini.google.com/app/abc123\n", relay_step.MARK_START + "\n",
                   json.dumps({"event": "plan", "url": "https://gemini.google.com/app/abc123", "plan": "1. x",
                               "plan_count": 1}) + "\n", relay_step.MARK_END + "\n"]
        req = {"relay_version": 2, "step": "plan", "seq": 1,
               "driver": os.path.join(HERE, "..", "run_deep_research.py"),
               "prompt_file": str(self.job_dir / "prompt.md")}
        with mock.patch.dict(os.environ, {"AGY_DR_TEST_SANDBOX": "0"}), \
                mock.patch.object(relay_step.os, "name", "nt"), \
                mock.patch.object(relay_step, "run_driver", return_value=run), \
                mock.patch.object(relay_step.subprocess, "Popen") as popen:
            res, code = relay_step.do_step(self.job, req, str(self.relay), self.result)
        popen.assert_not_called()
        self.assertEqual((code, res["status"]), (0, "plan_ready"))
        self.assertNotIn("foreground_invariant", res)

    def test_sandbox_never_starts_a_tracer_process(self):
        with mock.patch.object(dr.subprocess, "Popen") as popen:
            h = dr.start_fg_tracer(self.job, str(self.relay), "x", 100)
        popen.assert_not_called()
        self.assertEqual(h["reason"], "sandbox")
        self.assertEqual(dr.stop_fg_tracer(h), {"measured": False, "reason": "sandbox", "violated": False})

    def test_start_argv_is_isolated_detached_list_with_the_same_interpreter(self):
        self.write_lines([{"event": "start", "run": "r"}])
        with mock.patch.dict(os.environ, {"AGY_DR_TEST_SANDBOX": "0"}), \
                mock.patch.object(dr.os, "name", "nt"), \
                mock.patch.object(dr.subprocess, "Popen", return_value=FakeProc()) as popen:
            h = dr.start_fg_tracer(self.job, str(self.relay), "r", 900)
        self.assertEqual(os.environ.get("AGY_DR_TEST_SANDBOX"), "1")
        argv = popen.call_args.args[0]
        kw = popen.call_args.kwargs
        self.assertIsInstance(argv, list)
        self.assertEqual(argv[:2], [sys.executable, "-I"])
        self.assertEqual(os.path.basename(argv[2]), "fg_tracer.py")
        self.assertEqual(argv[argv.index("--job") + 1], str(self.job_dir.resolve()))
        self.assertEqual(argv[argv.index("--watch-pid") + 1], str(os.getpid()))
        self.assertEqual(argv[argv.index("--run-id") + 1], "r")
        self.assertIn("--stop-on-eof", argv)
        self.assertNotIn("shell", kw)
        self.assertEqual(kw["cwd"], str(self.job_dir.resolve()))
        self.assertEqual(kw["stdin"], subprocess.PIPE)
        self.assertTrue(kw["creationflags"] & 0x00000008)   # DETACHED_PROCESS: no console window
        self.assertTrue(h["started"])

    def test_detached_worker_tracer_uses_stop_files_and_survives_caller_exit(self):
        self.write_lines([{"event": "start", "run": "rd"}])
        popen, calls = self.make_fg_popen(write_start=False)
        h = dr.start_fg_tracer(self.job, str(self.relay), "rd", 1800, seq=4, detached_worker=True,
                               platform="win32", sandbox=False, popen=popen)
        ((argv, kw),) = calls
        self.assertEqual(argv[:2], [sys.executable, "-I"])
        self.assertEqual(os.path.basename(argv[2]), "fg_tracer.py")
        self.assertNotIn("--watch-pid", argv)
        self.assertNotIn("--stop-on-eof", argv)
        self.assertIn("--stop-file", argv)
        self.assertIn(str((self.relay / "result.json").resolve()), argv)
        self.assertEqual(argv[argv.index("--stop-seq") + 1], "4")
        self.assertEqual(kw["stdin"], subprocess.DEVNULL)
        self.assertTrue(kw["creationflags"] & 0x00000008)
        self.assertTrue(h["started"])

    def test_stop_reads_the_end_record_of_this_run_only(self):
        self.write_lines([{"event": "end", "run": "old", "violated": True},
                          {"event": "start", "run": "r"},
                          {"event": "foreground", "run": "r", "image": "Gemini.exe", "gemini": True, "ours": False},
                          {"event": "end", "run": "r", "reason": "stopped", "violated": False,
                           "gemini_foreground_events": 1, "ours": {"foreground_events": 0}}])
        proc = FakeProc()
        fg = dr.stop_fg_tracer({"proc": proc, "run_id": "r", "started": True,
                                "path": str(self.relay / dr.FG_JSONL)})
        proc.stdin.close.assert_called_once()
        self.assertEqual((fg["measured"], fg["violated"], fg["complete"], fg["gemini_foreground_events"]),
                         (True, False, True, 1))

    def test_killed_tracer_summary_is_rebuilt_from_its_records(self):
        self.write_lines([{"event": "start", "run": "r"},
                          {"event": "foreground", "run": "r", "image": "Gemini.exe", "gemini": True, "ours": True}])
        proc = FakeProc(hang=True)
        fg = dr.stop_fg_tracer({"proc": proc, "run_id": "r", "started": True,
                                "path": str(self.relay / dr.FG_JSONL)})
        self.assertTrue(proc.killed)
        # B5 fix 2 ruling 6: no end record = not measured, but the recorded violation still counts
        self.assertEqual((fg["measured"], fg["violated"], fg["complete"], fg["reason"]),
                         (False, True, False, "no_end_record"))

    def test_late_start_flag_when_start_record_arrives_later(self):
        popen, _ = self.make_fg_popen(write_start=False)
        h = dr.start_fg_tracer(self.job, str(self.relay), "late", 60, platform="win32", sandbox=False,
                               popen=popen, start_wait_s=0.0)
        self.assertFalse(h["started"])
        self.write_lines([{"event": "start", "run": "late"},
                          {"event": "end", "run": "late", "reason": "stopped", "violated": True,
                           "samples": 2, "ours": {"foreground_events": 1, "visible_window_samples": 0}}])
        fg = dr.stop_fg_tracer(h)
        self.assertEqual((fg["measured"], fg["late_start"], fg["violated"]), (True, True, True))

    # --- deep_research.py steps -----------------------------------------------------------------------------------
    def _ok_records(self, run_id, _argv, _kw):
        return [{"event": "end", "run": run_id, "reason": "stopped", "violated": False, "samples": 10,
                 "gemini_foreground_events": 3, "ours": {"foreground_events": 0, "visible_window_samples": 0}}]

    def _violated_records(self, run_id, _argv, _kw):
        return [{"event": "end", "run": run_id, "reason": "stopped", "violated": True, "samples": 10,
                 "gemini_foreground_events": 1, "ours": {"foreground_events": 1, "visible_window_samples": 0}}]

    def _fake_plan_relay(self, job_dir, step, seq, *_a, **_kw):
        res = {"relay_version": 2, "step": "plan", "seq": seq, "status": "plan_ready",
               "url": "https://gemini.google.com/app/abc123", "plan": "1. Investigate Raft\n2. Compare Paxos",
               "plan_count": 1}
        dr.write_json_atomic(job_dir / "relay" / "result.json", res)
        return 0, CONFINED, res

    def _fake_edit_relay(self, job_dir, step, seq, *_a, **_kw):
        res = {"relay_version": 2, "step": "edit", "seq": seq, "status": "plan_revised",
               "url": "https://gemini.google.com/app/abc123", "plan": "1. Investigate Raft\n2. Add Zab",
               "plan_count": 2}
        dr.write_json_atomic(job_dir / "relay" / "result.json", res)
        return 0, CONFINED, res

    def _fake_report_relay(self, job_dir, step, seq, *_a, **_kw):
        staged = dr.staged_report_path(job_dir, seq)
        staged.write_text(VALID_REPORT_MD, encoding="utf-8")
        res = {"relay_version": 2, "step": step, "seq": seq, "status": "completed",
               "url": "https://gemini.google.com/app/abc123", "conversation_id": "abc123",
               "conversation_url": "https://gemini.google.com/app/abc123",
               "report_file": str(staged), "report_chars": len(VALID_REPORT_MD),
               "sources_count": 1, "elapsed_s": 5.0}
        if step == "approve":
            st = {"relay_version": 2, "step": step, "seq": seq, "status": "started", "pid": os.getpid()}
            dr.write_json_atomic(job_dir / "relay" / "started.json", st)
        dr.write_json_atomic(job_dir / "relay" / "result.json", res)
        return 0, CONFINED, res

    def test_plan_with_our_instance_in_the_foreground_fails_with_exit_2(self):
        popen, calls = self.make_fg_popen(self._violated_records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_plan_relay):
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual(rc, 2)
        self.assertEqual((res["status"], res["code"], res["exit_code"]), ("error", "FOREGROUND_INVARIANT_VIOLATED", 2))
        self.assertTrue(res["foreground_invariant_violated"])
        self.assertEqual(res["foreground_invariant"]["ours"]["foreground_events"], 1)
        self.assertFalse((self.job_dir / "plan_v1.md").exists())
        self.assertTrue(json.loads((self.relay / "result.json").read_text(encoding="utf-8"))["foreground_invariant_violated"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0][:2], [sys.executable, "-I"])

    def test_plan_without_violation_keeps_the_plan_and_records_the_trace(self):
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_plan_relay):
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["status"]), (0, "plan_ready"), res)
        self.assertFalse(res["foreground_invariant_violated"])
        self.assertEqual(res["foreground_invariant"]["gemini_foreground_events"], 3)
        self.assertEqual(len(calls), 1)

    def test_violation_wins_over_a_driver_error(self):
        def failing_plan(job_dir, step, seq, *_a, **_kw):
            res = {"relay_version": 2, "step": "plan", "seq": seq, "status": "error", "code": "PLAN_TIMEOUT",
                   "exit_code": 2, "message": "plan timed out"}
            dr.write_json_atomic(job_dir / "relay" / "result.json", res)
            return 0, CONFINED, res

        popen, _ = self.make_fg_popen(self._violated_records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=failing_plan):
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["code"], res["driver_code"]), (2, "FOREGROUND_INVARIANT_VIOLATED", "PLAN_TIMEOUT"))

    def test_edit_approve_and_collect_start_tracer_and_enforce_violation(self):
        # 1. edit
        self.write_job(status="plan_ready", seq=1, url="https://gemini.google.com/app/abc123",
                       latest_plan="1. x", plan_count=1, plan_iterations=1)
        popen, calls = self.make_fg_popen(self._violated_records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_edit_relay):
            rc, res, _, _ = self.run_dr(["edit", "--job", "j1", "--feedback", "Add Zab comparison."],
                                        platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_INVARIANT_VIOLATED"))
        self.assertEqual(len(calls), 1)

        # 2. approve (wait)
        self.write_job(status="plan_ready", seq=1, url="https://gemini.google.com/app/abc123",
                       latest_plan="1. x", plan_count=1, plan_iterations=1)
        popen, calls = self.make_fg_popen(self._violated_records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_report_relay):
            rc, res, _, _ = self.run_dr(
                ["approve", "--job", "j1", "--reason", "Plan covers Raft and Paxos throughput and latency."],
                platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_INVARIANT_VIOLATED"))
        self.assertEqual(len(calls), 1)
        self.assertIn("--stop-file", calls[0][0])
        self.assertFalse((self.job_dir / "report.md").exists())

        # 3. collect (wait)
        self.write_job(status="running", seq=2, url="https://gemini.google.com/app/abc123",
                       latest_plan="1. x", plan_count=1, plan_iterations=1)
        (self.relay / "result.json").unlink(missing_ok=True)
        (self.relay / "started.json").unlink(missing_ok=True)
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_report_relay):
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["status"]), (0, "completed"), res)
        self.assertFalse(res["foreground_invariant_violated"])
        self.assertEqual(res["foreground_invariant"]["measured"], True)
        self.assertEqual(len(calls), 1)

    def test_approve_no_wait_then_collect_merges_detached_tracer(self):
        self.write_job(status="plan_ready", seq=1, url="https://gemini.google.com/app/abc123",
                       latest_plan="1. x", plan_count=1, plan_iterations=1)

        def fake_approve_start(job_dir, step, seq, *_a, **_kw):
            st = {"relay_version": 2, "step": step, "seq": seq, "status": "started", "pid": 999999}
            dr.write_json_atomic(job_dir / "relay" / "started.json", st)
            return 0, {}, st

        popen, calls = self.make_fg_popen(write_start=True)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=fake_approve_start):
            rc, start_res, _, _ = self.run_dr(
                ["approve", "--job", "j1", "--reason", "Plan covers Raft and Paxos throughput and latency.",
                 "--no-wait"],
                platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, start_res["status"]), (0, "started"), start_res)
        run_id = start_res["fg_run_id"]
        self.assertEqual(len(calls), 1)

        # Simulate detached worker finishing and detached tracer writing its end record
        staged = dr.staged_report_path(self.job_dir, 2)
        staged.write_text(VALID_REPORT_MD, encoding="utf-8")
        dr.write_json_atomic(self.relay / "result.json", {
            "relay_version": 2, "step": "approve", "seq": 2, "status": "completed",
            "url": "https://gemini.google.com/app/abc123", "conversation_id": "abc123",
            "conversation_url": "https://gemini.google.com/app/abc123",
            "report_file": str(staged), "report_chars": len(VALID_REPORT_MD), "sources_count": 1, "elapsed_s": 4.0,
        })
        self.write_lines([{"event": "end", "run": run_id, "reason": "stop_file", "violated": True, "samples": 5,
                           "ours": {"foreground_events": 1, "visible_window_samples": 0}}])
        with mock.patch.object(dr, "pid_alive", return_value=False):
            rc2, res2, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False)
        self.assertEqual((rc2, res2["code"]), (2, "FOREGROUND_INVARIANT_VIOLATED"))
        self.assertFalse((self.job_dir / "report.md").exists())

    def test_tracer_stopped_when_agy_relay_raises(self):
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=RuntimeError("boom")), \
                mock.patch.object(dr, "start_fg_tracer", return_value={"proc": "h", "started": True, "run_id": "r", "path": "p"}), \
                mock.patch.object(dr, "stop_fg_tracer", return_value={"measured": True, "violated": False}) as stop:
            with self.assertRaises(RuntimeError):
                dr.main(["plan", "--job", "j1"], platform="win32", sandbox=False)
        stop.assert_called_once()

    # --- Ruling item 4: FOREGROUND_UNMEASURED fail closed vs sandbox / visible mode -------------------------------
    def test_foreground_unmeasured_fails_closed_outside_sandbox_when_start_fails(self):
        def broken_popen(*_a, **_kw):
            raise OSError("cannot spawn tracer")

        for step_name, setup, argv in (
            ("plan", lambda: self.write_job(status="initialized", seq=0), ["plan", "--job", "j1"]),
            ("edit", lambda: self.write_job(status="plan_ready", seq=1, url="https://gemini.google.com/app/abc123",
                                            latest_plan="1. x", plan_count=1, plan_iterations=1),
             ["edit", "--job", "j1", "--feedback", "Add Zab comparison."]),
            ("approve", lambda: self.write_job(status="plan_ready", seq=1, url="https://gemini.google.com/app/abc123",
                                               latest_plan="1. x", plan_count=1, plan_iterations=1),
             ["approve", "--job", "j1", "--reason", "Plan covers Raft and Paxos throughput and latency."]),
            ("collect", lambda: self.write_job(status="running", seq=1, url="https://gemini.google.com/app/abc123",
                                               latest_plan="1. x", plan_count=1, plan_iterations=1),
             ["collect", "--job", "j1"]),
        ):
            with self.subTest(step=step_name):
                setup()
                (self.relay / "result.json").unlink(missing_ok=True)
                (self.relay / "started.json").unlink(missing_ok=True)
                with mock.patch.object(dr, "invoke_agy_relay") as relay_mock:
                    rc, res, _, _ = self.run_dr(argv, platform="win32", sandbox=False, fg_popen=broken_popen)
                self.assertEqual((rc, res["code"]), (2, "FOREGROUND_UNMEASURED"), res)
                self.assertFalse(res["foreground_invariant"]["measured"])
                relay_mock.assert_not_called()

    def test_foreground_unmeasured_fails_closed_outside_sandbox_when_no_records_written(self):
        popen, _ = self.make_fg_popen(records_fn=None, write_start=False, exited=True)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_plan_relay):
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_UNMEASURED"), res)
        self.assertEqual(res["foreground_invariant"]["reason"], "no_records")
        self.assertFalse(res["foreground_invariant"]["measured"])
        self.assertFalse((self.job_dir / "plan_v1.md").exists())

    def test_measured_false_allowed_in_sandbox_and_visible_mode(self):
        # 1. Inside sandbox (sandbox=True): allowed without spawning tracer
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_plan_relay), \
                mock.patch.object(dr.subprocess, "Popen") as popen:
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=True)
        popen.assert_not_called()
        self.assertEqual((rc, res["status"]), (0, "plan_ready"), res)
        self.assertEqual(res["foreground_invariant"], {"measured": False, "reason": "sandbox", "violated": False})
        self.assertFalse(res["foreground_invariant_violated"])

        # 2. B5 fix 2 ruling 8: job steps have no visible mode any more (`--show` is for signin / doctor only)
        self.write_job(status="initialized", seq=0)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_plan_relay) as relay, \
                mock.patch.object(dr.subprocess, "Popen") as popen:
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1", "--show"], platform="win32", sandbox=False)
        popen.assert_not_called()
        relay.assert_not_called()
        self.assertEqual(rc, 2)   # argparse: unrecognized argument


    # --- B5 fix 2 ---------------------------------------------------------------------------------------------------
    def _plan_ready(self, seq=1, **kw):
        self.write_job(status="plan_ready", seq=seq, url="https://gemini.google.com/app/abc123", latest_plan="1. x",
                       plan_count=1, plan_iterations=1, **kw)

    APPROVE = ["approve", "--job", "j1", "--reason", "Plan covers Raft and Paxos throughput and latency."]

    def test_r1_detached_stop_file_lives_in_the_tool_fg_dir_never_in_the_job(self):
        popen, calls = self.make_fg_popen(write_start=True)
        h = dr.start_fg_tracer(self.job, str(self.relay), "r1", 100, seq=3, detached_worker=True,
                               platform="win32", sandbox=False, popen=popen)
        ((argv, _),) = calls
        stops = [argv[i + 1] for i, x in enumerate(argv) if x == "--stop-file"]
        fg_dir = ft.tool_fg_dir()
        self.assertEqual(len(stops), 2, argv)
        self.assertIn(str((self.relay / "result.json").resolve()), stops)
        other = [x for x in stops if x != str((self.relay / "result.json").resolve())]
        self.assertTrue(ft._inside_dir(fg_dir, other[0]), other)
        self.assertFalse(ft._inside_dir(self.job, other[0]))
        self.assertEqual(h["stop_file"], other[0])
        # stopping touches the stop file there (and removes it again), nothing under <job>/relay/fg_*
        seen = []
        proc = FakeProc()
        proc.wait = lambda timeout=None: seen.append(os.path.exists(h["stop_file"])) or 0
        h["proc"] = proc
        dr.stop_fg_tracer(h)
        self.assertEqual(seen, [True])
        self.assertFalse(os.path.exists(h["stop_file"]))
        self.assertEqual([n for n in os.listdir(self.relay) if n.lower().startswith("fg_")], [])

    def test_r3_every_detached_step_passes_its_seq(self):
        self._plan_ready(seq=1)

        def started(job_dir, step, seq, *_a, **_kw):
            st = {"relay_version": 2, "step": step, "seq": seq, "status": "started", "pid": 999999}
            dr.write_json_atomic(job_dir / "relay" / "started.json", st)
            return 0, {}, st

        popen, calls = self.make_fg_popen(write_start=True)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=started):
            rc, res, _, _ = self.run_dr(self.APPROVE + ["--no-wait"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual(rc, 0, res)
        argv = calls[-1][0]
        self.assertEqual(argv[argv.index("--stop-seq") + 1], "2")
        self.assertTrue(ft._inside_dir(ft.tool_fg_dir(), json.loads(
            (self.job_dir / "job.json").read_text(encoding="utf-8"))["fg_tracer"]["stop_file"]))

    def test_r5_tracer_without_start_record_fails_every_step_before_the_relay(self):
        steps = (
            ("plan", lambda: self.write_job(status="initialized", seq=0), ["plan", "--job", "j1"]),
            ("edit", self._plan_ready, ["edit", "--job", "j1", "--feedback", "Add Zab comparison."]),
            ("approve", self._plan_ready, self.APPROVE),
            ("collect", lambda: self.write_job(
                status="running", seq=1, url="https://gemini.google.com/app/abc123", latest_plan="1. x",
                plan_count=1, plan_iterations=1), ["collect", "--job", "j1"]),
            ("collect --detach", lambda: self.write_job(
                status="running", seq=1, url="https://gemini.google.com/app/abc123", latest_plan="1. x",
                plan_count=1, plan_iterations=1), ["collect", "--job", "j1", "--detach"]),
            ("auto", lambda: None, ["auto", "--job", "j1", "--prompt", "Analyze distributed consensus protocols.",
                                    "--goal", "Compare Raft and Paxos throughput and latency."]),
        )
        for name, setup, argv in steps:
            with self.subTest(step=name):
                setup()
                (self.relay / "result.json").unlink(missing_ok=True)
                (self.relay / "started.json").unlink(missing_ok=True)
                procs = []

                def popen(argv_, **kw):
                    procs.append(FakeProc())   # alive, never writes its start record
                    return procs[-1]

                with mock.patch.object(dr, "FG_START_WAIT_S", 0.05), \
                        mock.patch.object(dr, "invoke_agy_relay") as relay_mock:
                    rc, res, _, _ = self.run_dr(argv, platform="win32", sandbox=False, fg_popen=popen)
                self.assertEqual((rc, res["code"]), (2, "FOREGROUND_UNMEASURED"), res)
                self.assertFalse(res["foreground_invariant"]["measured"])
                relay_mock.assert_not_called()
                self.assertEqual(len(procs), 1)
                self.assertGreaterEqual(procs[0].waited, 1)   # stopped (stdin closed / stop file) and waited for

    def test_r5_one_shared_start_helper(self):
        import inspect
        for fn in (dr.cmd_plan, dr.cmd_edit, dr.cmd_approve, dr.cmd_collect, dr.run_cmd_auto):
            src = inspect.getsource(fn)
            with self.subTest(fn=fn.__name__):
                self.assertIn("_start_step_fg_tracer(", src)
                self.assertNotIn("start_fg_tracer(\n", src.replace("_start_step_fg_tracer(", ""))
                self.assertNotIn(" start_fg_tracer(", src)

    def test_r6_max_duration_and_no_end_record_are_unmeasured(self):
        self.write_lines([{"event": "start", "run": "md"},
                          {"event": "end", "run": "md", "reason": "max_duration", "violated": False, "samples": 99,
                           "ours": {"foreground_events": 0, "visible_window_samples": 0}},
                          {"event": "start", "run": "mv"},
                          {"event": "end", "run": "mv", "reason": "max_duration", "violated": True, "samples": 99,
                           "ours": {"foreground_events": 1, "visible_window_samples": 0}},
                          {"event": "start", "run": "ne"},
                          {"event": "foreground", "run": "ne", "image": "explorer.exe", "gemini": False,
                           "ours": False}])
        for run, violated, reason in (("md", False, "max_duration"), ("mv", True, "max_duration"),
                                      ("ne", False, "no_end_record")):
            with self.subTest(run=run):
                fg = dr.stop_fg_tracer({"proc": FakeProc(), "run_id": run, "started": True,
                                        "path": str(self.relay / dr.FG_JSONL)})
                self.assertEqual((fg["measured"], fg["violated"], fg["reason"]), (False, violated, reason))

    def test_r6_collect_of_a_max_duration_trace_fails_unmeasured(self):
        self.write_job(status="running", seq=2, url="https://gemini.google.com/app/abc123", latest_plan="1. x",
                       plan_count=1, plan_iterations=1,
                       fg_tracer={"seq": 2, "run_id": "old", "path": str(self.relay / dr.FG_JSONL), "pid": None,
                                  "detached_worker": True, "stop_file": None, "started": True, "reason": None})
        self.write_lines([{"event": "start", "run": "old"},
                          {"event": "end", "run": "old", "reason": "max_duration", "violated": False, "samples": 9,
                           "ours": {"foreground_events": 0, "visible_window_samples": 0}}])
        self._fake_report_relay(self.job_dir, "approve", 2)
        (self.relay / "started.json").unlink(missing_ok=True)
        with mock.patch.object(dr, "pid_alive", return_value=False):
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False)
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_UNMEASURED"), res)
        self.assertFalse((self.job_dir / "report.md").exists())

    def test_r7_auto_tracer_max_s(self):
        popen, calls = self.make_fg_popen(write_start=True)

        def started(job_dir, step, seq, *_a, **_kw):
            st = {"relay_version": 2, "step": step, "seq": seq, "status": "started", "pid": 999999}
            dr.write_json_atomic(job_dir / "relay" / "started.json", st)
            return 0, {}, st

        with mock.patch.object(dr, "invoke_agy_relay", side_effect=started):
            rc, res, _, _ = self.run_dr(["auto", "--job", "j1", "--prompt", "Analyze distributed consensus protocols.",
                                         "--goal", "Compare Raft and Paxos throughput and latency.",
                                         "--timeout", "1000", "--no-wait"],
                                        platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual(rc, 0, res)
        argv = calls[-1][0]
        self.assertEqual(argv[argv.index("--max-s") + 1], str(2 * (1000 + 960) + 600))
        # approve keeps timeout + 600
        self._plan_ready(seq=1)
        popen, calls = self.make_fg_popen(write_start=True)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=started):
            rc, res, _, _ = self.run_dr(self.APPROVE + ["--timeout", "1000", "--no-wait"], platform="win32",
                                        sandbox=False, fg_popen=popen)
        argv = calls[-1][0]
        self.assertEqual(argv[argv.index("--max-s") + 1], str(1000 + 600))

    def test_r8_job_steps_have_no_show_flag(self):
        for argv in (["plan", "--job", "j1", "--show"],
                     ["edit", "--job", "j1", "--feedback", "Add Zab.", "--show"],
                     self.APPROVE + ["--show"],
                     ["auto", "--prompt", "p", "--goal", "g", "--show"],
                     ["collect", "--job", "j1", "--show"]):
            with self.subTest(cmd=argv[0]):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                    dr.build_parser().parse_args(argv)
                self.assertEqual(cm.exception.code, 2)
        # signin keeps its visible window; doctor/signin keep the visible-mode excuse
        self.assertTrue(dr._fg_unmeasured_allowed(visible_mode=True, platform="win32", sandbox=False))
        self.assertFalse(dr._fg_unmeasured_allowed(platform="win32", sandbox=False))

    def test_r8_request_never_carries_show(self):
        popen, _ = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_plan_relay):
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual(rc, 0, res)
        self.assertNotIn("show", json.loads((self.relay / "request.json").read_text(encoding="utf-8")))

    def test_r8_legacy_visible_mode_record_excuses_nothing(self):
        self.write_job(status="running", seq=2, url="https://gemini.google.com/app/abc123", latest_plan="1. x",
                       plan_count=1, plan_iterations=1,
                       fg_tracer={"seq": 2, "run_id": "vis", "path": str(self.relay / dr.FG_JSONL), "pid": None,
                                  "detached_worker": True, "stop_file": None, "started": False,
                                  "reason": "visible_mode", "visible_mode": True})
        self._fake_report_relay(self.job_dir, "approve", 2)
        (self.relay / "started.json").unlink(missing_ok=True)
        with mock.patch.object(dr, "pid_alive", return_value=False):
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False)
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_UNMEASURED"), res)
        self.assertNotIn("visible_mode", res)
        self.assertNotIn("--show", res.get("hint", ""))
        self.assertFalse((self.job_dir / "report.md").exists())

    def _dead_worker_job(self, records, seq=2):
        self.write_job(status="running", seq=seq, url="https://gemini.google.com/app/abc123", latest_plan="1. x",
                       plan_count=1, plan_iterations=1, approval_reason="Plan covers Raft and Paxos.",
                       worker_pid=999999,
                       fg_tracer={"seq": seq, "run_id": "prev", "path": str(self.relay / dr.FG_JSONL), "pid": None,
                                  "detached_worker": True, "stop_file": None, "started": True, "reason": None})
        self.write_lines(records)
        (self.relay / "result.json").unlink(missing_ok=True)
        (self.relay / "started.json").unlink(missing_ok=True)

    # I3: deep_research.py died inside a synchronous plan / edit / collect step
    def _die_in(self, argv, relay, records):
        """Run the step, then put job.json back as it was while the relay ran (what a killed process leaves)."""
        left = {}

        def dying(*a, **kw):
            left["job"] = (self.job_dir / "job.json").read_bytes()
            return relay(*a, **kw)

        popen, _ = self.make_fg_popen(records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=dying):
            self.run_dr(argv, platform="win32", sandbox=False, fg_popen=popen)
        (self.job_dir / "job.json").write_bytes(left["job"])

    def _next_plan(self):
        popen, _ = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", return_value=False),                 mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_plan_relay) as relay:
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        return rc, res, relay.call_count

    def test_i3_a_dead_plans_violation_is_found_by_the_next_step(self):
        self._die_in(["plan", "--job", "j1"], self._fake_plan_relay, self._violated_records)
        rc, res, calls = self._next_plan()
        self.assertEqual((rc, res["code"], calls), (2, "FOREGROUND_INVARIANT_VIOLATED", 0), res)

    def test_i3_a_dead_edits_trace_counts_as_unmeasured_once(self):
        """Its tracer ended with deep_research.py (stdin EOF or the watched pid) while the relay may have gone on."""
        for reason in ("stopped", "watched_pid_ended"):
            with self.subTest(reason=reason):
                self.write_job(status="plan_ready", seq=1, url="https://gemini.google.com/app/abc123",
                               latest_plan="1. x", plan_count=1, plan_iterations=1)
                self._die_in(["edit", "--job", "j1", "--feedback", "Add Zab comparison."], self._fake_edit_relay,
                             lambda run, argv, kw: [dict(self._ok_records(run, argv, kw)[0], reason=reason)])
                rc, res, calls = self._next_plan()
                self.assertEqual((rc, res["code"], calls), (2, "FOREGROUND_UNMEASURED", 0), res)
                self.assertEqual(res["foreground_invariant"]["reason"], "watched_pid_ended")
                self.assertEqual(self._next_plan()[0], 0)

    def test_i3_a_report_of_a_dead_collect_is_fetched_again(self):
        self._plan_ready(seq=1)
        self._die_in(["collect", "--job", "j1"], self._fake_report_relay, self._ok_records)
        popen, _ = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", return_value=False),                 mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_report_relay) as relay:
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
            self.assertEqual((rc, res["code"], relay.call_count), (2, "FOREGROUND_UNMEASURED", 0), res)
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["status"], relay.call_count), (0, "completed", 1), res)

    def test_collect_later_works_after_an_unmeasured_approve(self):
        """Its hint says so: the refused report is never used, a new measured collect step reads it again."""
        self._dead_worker_job([{"event": "start", "run": "prev"}])   # killed: no end record
        self._fake_report_relay(self.job_dir, "approve", 2)
        (self.relay / "started.json").unlink(missing_ok=True)
        dr.write_json_atomic(self.relay / "result.json",
                             dict(json.loads((self.relay / "result.json").read_text(encoding="utf-8")), confirm_clicked=True))
        popen, _ = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", return_value=False),                 mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_report_relay) as relay:
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
            self.assertEqual((rc, res["code"], relay.call_count), (2, "FOREGROUND_UNMEASURED", 0), res)
            self.assertIn("`collect` later", res["hint"])
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["status"], relay.call_count), (0, "completed", 1), res)

    def test_r4_collect_case3_enforces_the_saved_violation_before_a_new_relay(self):
        self._dead_worker_job([{"event": "start", "run": "prev"},
                               {"event": "end", "run": "prev", "reason": "stop_file", "violated": True, "samples": 5,
                                "ours": {"foreground_events": 1, "visible_window_samples": 0}}])
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", return_value=False), \
                mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_report_relay) as relay:
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_INVARIANT_VIOLATED"), res)
        relay.assert_not_called()
        self.assertEqual(calls, [])
        job = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        self.assertTrue(job["foreground_invariant_violated"])
        self.assertEqual(job["seq"], 2)

    def test_r4_collect_case3_enforces_an_unmeasured_saved_trace(self):
        self._dead_worker_job([])   # the detached tracer never wrote a record
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", return_value=False), \
                mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_report_relay) as relay:
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_UNMEASURED"), res)
        relay.assert_not_called()

    def test_r4_a_recorded_violation_is_never_cleared(self):
        # (since review round 1 a violated job also refuses every later step: see the test_i1_* tests)
        job = {"foreground_invariant_violated": True}
        dr._attach_fg(job, {"measured": True, "violated": False})
        self.assertTrue(job["foreground_invariant_violated"])
        out = {}
        dr._attach_fg(out, {"measured": True, "violated": False}, job)
        self.assertTrue(out["foreground_invariant_violated"])
        dr._attach_fg(out := {}, {"measured": True, "violated": False}, {"foreground_invariant_violated": False})
        self.assertFalse(out["foreground_invariant_violated"])

    def test_r12_running_tracer_of_an_earlier_seq_is_stopped_and_recorded(self):
        stop = os.path.join(ft.tool_fg_dir(), "stop_prev")
        self._plan_ready(seq=3, fg_tracer={"seq": 2, "run_id": "prev", "path": str(self.relay / dr.FG_JSONL),
                                           "pid": 4321, "created": 77, "detached_worker": True, "stop_file": stop,
                                           "started": True, "reason": None})
        self.write_lines([{"event": "start", "run": "prev"},
                          {"event": "foreground", "run": "prev", "image": "Gemini.exe", "gemini": True,
                           "ours": True}])
        alive = {4321}
        touched = []

        def fake_alive(pid):
            if os.path.exists(stop):
                touched.append(pid)
            return int(pid) in alive

        def fake_kill(pid, created):
            alive.discard(int(pid))
            return created == 77

        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", side_effect=fake_alive), \
                mock.patch.object(dr, "_kill_tracer_pid", side_effect=fake_kill) as kill, \
                mock.patch.object(dr, "FG_STOP_WAIT_S", 0.1), \
                mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_edit_relay):
            rc, res, _, _ = self.run_dr(["edit", "--job", "j1", "--feedback", "Add Zab comparison."],
                                        platform="win32", sandbox=False, fg_popen=popen)
        self.assertTrue(touched)                       # the stop file was written first
        kill.assert_called_once_with(4321, 77)         # then killed (verified by creation time) after the wait
        self.assertFalse(os.path.exists(stop))
        # an earlier seq's trace is recorded on the job; its violation makes the job spent (review round 1, I1):
        # the step refuses before its own tracer or relay
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_INVARIANT_VIOLATED"), res)
        self.assertEqual(calls, [])
        job = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        self.assertTrue(job["foreground_invariant_violated"])
        self.assertTrue(job["foreground_invariant_previous"]["violated"])
        self.assertTrue(job["fg_tracer"]["settled"])

    def test_r12_running_tracer_of_the_current_seq_is_enforced(self):
        self._plan_ready(seq=2, fg_tracer={"seq": 2, "run_id": "cur", "path": str(self.relay / dr.FG_JSONL),
                                           "pid": None, "detached_worker": True, "stop_file": None,
                                           "started": True, "reason": None})
        self.write_lines([{"event": "start", "run": "cur"},
                          {"event": "end", "run": "cur", "reason": "stop_file", "violated": True, "samples": 3,
                           "ours": {"foreground_events": 1, "visible_window_samples": 0}}])
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_report_relay) as relay:
            rc, res, _, _ = self.run_dr(self.APPROVE, platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual((rc, res["code"]), (2, "FOREGROUND_INVARIANT_VIOLATED"), res)
        relay.assert_not_called()
        self.assertEqual(calls, [])

    def test_r1_without_localappdata_there_is_no_stop_file_and_no_tracer(self):
        fg_path = os.path.join(ft.tool_fg_dir(), "stop_z")
        popen, calls = self.make_fg_popen(write_start=True)
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": ""}):
            h = dr.start_fg_tracer(self.job, str(self.relay), "z", 100, seq=1, detached_worker=True,
                                   platform="win32", sandbox=False, popen=popen)
            self.assertIsNone(ft.stop_file_kind(self.job, fg_path))
        self.assertEqual((h["reason"], calls), ("no_tool_dir", []))
        self.assertEqual(dr.stop_fg_tracer(h)["measured"], False)

    def test_r12_unverifiable_pid_is_never_killed(self):
        self.assertFalse(dr._kill_tracer_pid(4321, None))
        self.assertFalse(dr._kill_tracer_pid(4321, 77))   # the test sandbox never opens a real process
        self.assertIsNone(dr._fg_proc_created(os.getpid()))

    def test_r12_sync_step_exit_paths_stop_the_tracer(self):
        def no_result(job_dir, step, seq, *_a, **_kw):
            return 3, {}, None

        def plan_error(job_dir, step, seq, *_a, **_kw):
            res = {"relay_version": 2, "step": "plan", "seq": seq, "status": "error", "code": "PLAN_TIMEOUT",
                   "exit_code": 2, "message": "plan timed out"}
            dr.write_json_atomic(job_dir / "relay" / "result.json", res)
            return 0, CONFINED, res

        for name, relay in (("die NO_RELAY_RESULT", no_result), ("fail_job PLAN_TIMEOUT", plan_error),
                            ("raise", RuntimeError("boom"))):
            with self.subTest(path=name):
                self.write_job(status="initialized", seq=0)
                procs = []

                def popen(argv_, **kw):
                    run_id = argv_[argv_.index("--run-id") + 1]
                    self.write_lines([{"event": "start", "run": run_id}])
                    procs.append(FakeProc())
                    return procs[-1]

                with mock.patch.object(dr, "invoke_agy_relay", side_effect=relay):
                    try:
                        self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
                    except RuntimeError:
                        pass
                self.assertEqual(len(procs), 1)
                procs[0].stdin.close.assert_called()

    def test_r12_auto_on_a_reused_job_stops_the_earlier_generations_tracer(self):
        stop = os.path.join(ft.tool_fg_dir(), "stop_gen1")
        # the earlier generation's worker (4242) is known and gone (X2-B deferred minor: with no worker pid at all, a
        # "running" job is refused with JOB_WORKER_RUNNING instead)
        self.write_job(status="running", seq=1, worker_pid=4242, fg_tracer={
            "seq": 1, "run_id": "gen1", "path": str(self.relay / dr.FG_JSONL), "pid": 4321, "created": 5,
            "detached_worker": True, "stop_file": stop, "started": True, "reason": None})
        alive = {4321}
        wrote_stop = []

        def fake_alive(pid):
            if os.path.exists(stop):
                wrote_stop.append(1)
                alive.discard(int(pid))   # the tracer sees its stop file and ends
            return int(pid) in alive

        def started(job_dir, step, seq, *_a, **_kw):
            st = {"relay_version": 2, "step": step, "seq": seq, "status": "started", "pid": 999999}
            dr.write_json_atomic(job_dir / "relay" / "started.json", st)
            return 0, {}, st

        popen, calls = self.make_fg_popen(write_start=True)
        with mock.patch.object(dr, "pid_alive", side_effect=fake_alive), \
                mock.patch.object(dr, "invoke_agy_relay", side_effect=started):
            rc, res, _, _ = self.run_dr(["auto", "--job", "j1", "--prompt", "Analyze distributed consensus protocols.",
                                         "--goal", "Compare Raft and Paxos throughput and latency.", "--no-wait"],
                                        platform="win32", sandbox=False, fg_popen=popen)
        self.assertEqual(rc, 0, res)
        self.assertTrue(wrote_stop)
        self.assertEqual(len(calls), 1)

    # --- B5 fix 2, review round 1 ----------------------------------------------------------------------------------
    def _refused(self, res, rc, code="FOREGROUND_INVARIANT_VIOLATED"):
        self.assertEqual((rc, res["code"], res["exit_code"]), (2, code, 2), res)

    def test_i1_second_collect_after_a_case3_violation_is_refused(self):
        self._dead_worker_job([{"event": "start", "run": "prev"},
                               {"event": "end", "run": "prev", "reason": "stop_file", "violated": True, "samples": 5,
                                "ours": {"foreground_events": 1, "visible_window_samples": 0}}])
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", return_value=False), \
                mock.patch.object(dr, "invoke_agy_relay", side_effect=self._fake_report_relay) as relay:
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
            self._refused(res, rc)
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self._refused(res, rc)
        self.assertIn("new job", res["hint"])
        relay.assert_not_called()
        self.assertEqual(calls, [])
        self.assertFalse((self.job_dir / "report.md").exists())
        job = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        self.assertEqual(job["seq"], 2)
        self.assertTrue(job["foreground_invariant_violated"])

    def test_i1_every_step_on_a_violated_job_is_refused_before_relay_and_tracer(self):
        url = "https://gemini.google.com/app/abc123"
        cases = (
            ("plan", dict(status="plan_ready", seq=1), ["plan", "--job", "j1"]),
            ("edit", dict(status="plan_ready", seq=1, url=url, latest_plan="1. x", plan_count=1, plan_iterations=1),
             ["edit", "--job", "j1", "--feedback", "Add Zab comparison."]),
            ("approve", dict(status="plan_ready", seq=1, url=url, latest_plan="1. x", plan_count=1,
                             plan_iterations=1), self.APPROVE),
            ("collect case 3", dict(status="error", seq=2, url=url, latest_plan="1. x", plan_count=1,
                                    plan_iterations=1), ["collect", "--job", "j1"]),
            ("collect case 1", dict(status="running", seq=2, url=url, latest_plan="1. x", plan_count=1,
                                    plan_iterations=1), ["collect", "--job", "j1"]),
            ("auto", dict(status="error", seq=1), ["auto", "--job", "j1", "--prompt",
                                                    "Analyze distributed consensus protocols.", "--goal",
                                                    "Compare Raft and Paxos throughput and latency."]),
        )
        for name, fields, argv in cases:
            with self.subTest(step=name):
                self.write_job(foreground_invariant_violated=True, **fields)
                (self.relay / "result.json").unlink(missing_ok=True)
                (self.relay / "started.json").unlink(missing_ok=True)
                if name == "collect case 1":
                    self._fake_report_relay(self.job_dir, "approve", 2)
                    (self.relay / "started.json").unlink(missing_ok=True)
                popen, calls = self.make_fg_popen(self._ok_records)
                with mock.patch.object(dr, "pid_alive", return_value=False), \
                        mock.patch.object(dr, "invoke_agy_relay") as relay:
                    rc, res, _, _ = self.run_dr(argv, platform="win32", sandbox=False, fg_popen=popen)
                self._refused(res, rc)
                relay.assert_not_called()
                self.assertEqual(calls, [])
                job = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
                self.assertEqual(job["seq"], fields["seq"])
                self.assertTrue(job["foreground_invariant_violated"])
                self.assertFalse((self.job_dir / "report.md").exists())

    def test_i1_violated_job_is_refused_in_the_sandbox_too(self):
        self.write_job(status="initialized", seq=0, foreground_invariant_violated=True)
        with mock.patch.object(dr, "invoke_agy_relay") as relay:
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=True)
        self._refused(res, rc)
        relay.assert_not_called()

    def test_i1_summary_and_meta_carry_the_sticky_flag(self):
        self.write_job(status="running", seq=2, url="https://gemini.google.com/app/abc123", latest_plan="1. x",
                       plan_count=1, plan_iterations=1, foreground_invariant_violated=True)
        job = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        _, _, res = self._fake_report_relay(self.job_dir, "approve", 2)
        clean = {"measured": True, "violated": False, "reason": "stop_file", "samples": 3}
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = dr.finalize_completed_report(self.job_dir, job, res, self.job_dir / "report.md", fg=clean,
                                              a=mock.Mock(_sandbox=True, _platform="win32"))
        self.assertEqual(rc, 0)
        summary = json.loads(out.getvalue())
        self.assertTrue(summary["foreground_invariant_violated"])
        meta = json.loads(Path(summary["meta_file"]).read_text(encoding="utf-8"))
        self.assertTrue(meta["foreground_invariant_violated"])

    def _live_worker_job(self, **fields):
        self.write_job(status="running", seq=2, url="https://gemini.google.com/app/abc123", latest_plan="1. x",
                       plan_count=1, plan_iterations=1, approval_reason="Plan covers Raft and Paxos.",
                       fg_tracer={"seq": 2, "run_id": "live", "path": str(self.relay / dr.FG_JSONL), "pid": 5151,
                                  "created": 9, "detached_worker": True,
                                  "stop_file": os.path.join(ft.tool_fg_dir(), "stop_live"), "started": True,
                                  "reason": None}, **fields)
        dr.write_json_atomic(self.relay / "started.json", {"relay_version": 2, "step": "approve", "seq": 2,
                                                            "status": "started", "worker_pid": 4242})

    def _assert_untouched(self, before, calls, relay, kill):
        self.assertEqual(json.loads((self.job_dir / "job.json").read_text(encoding="utf-8")), before)
        self.assertEqual(calls, [])
        relay.assert_not_called()
        kill.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(ft.tool_fg_dir(), "stop_live")))
        self.assertTrue((self.relay / "started.json").exists())

    def test_i2_plan_while_the_detached_worker_runs_is_refused(self):
        self._live_worker_job()
        before = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", side_effect=lambda pid: int(pid) in (4242, 5151)), \
                mock.patch.object(dr, "_kill_tracer_pid") as kill, \
                mock.patch.object(dr, "invoke_agy_relay") as relay:
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self._refused(res, rc, "JOB_WORKER_RUNNING")
        self.assertIn("collect", res["hint"])
        self._assert_untouched(before, calls, relay, kill)

    def test_i2_worker_pid_falls_back_to_the_job_record(self):
        self._live_worker_job(worker_pid=4343)
        (self.relay / "started.json").unlink()
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", side_effect=lambda pid: int(pid) == 4343), \
                mock.patch.object(dr, "invoke_agy_relay") as relay:
            rc, res, _, _ = self.run_dr(["plan", "--job", "j1"], platform="win32", sandbox=False, fg_popen=popen)
        self._refused(res, rc, "JOB_WORKER_RUNNING")
        relay.assert_not_called()
        self.assertEqual(calls, [])

    def test_i2_auto_on_a_reused_dir_while_its_worker_runs_is_refused(self):
        self._live_worker_job()
        before = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
        popen, calls = self.make_fg_popen(self._ok_records)
        with mock.patch.object(dr, "pid_alive", side_effect=lambda pid: int(pid) in (4242, 5151)), \
                mock.patch.object(dr, "_kill_tracer_pid") as kill, \
                mock.patch.object(dr, "invoke_agy_relay") as relay:
            rc, res, _, _ = self.run_dr(["auto", "--job", "j1", "--prompt", "Analyze distributed consensus protocols.",
                                         "--goal", "Compare Raft and Paxos throughput and latency."],
                                        platform="win32", sandbox=False, fg_popen=popen)
        self._refused(res, rc, "JOB_WORKER_RUNNING")
        self._assert_untouched(before, calls, relay, kill)
        self.assertEqual([n for n in os.listdir(self.job_dir) if n.startswith("relay.prev-")], [])

    def test_i2_collect_still_streams_the_running_worker(self):
        self._live_worker_job()
        alive = {4242, 5151}

        def finish(*_a):
            self._fake_report_relay(self.job_dir, "approve", 2)
            self.write_lines([{"event": "end", "run": "live", "reason": "stop_file", "violated": False,
                               "samples": 5, "ours": {"foreground_events": 0, "visible_window_samples": 0}}])
            alive.clear()

        with mock.patch.object(dr, "pid_alive", side_effect=lambda pid: int(pid) in alive), \
                mock.patch.object(dr.time, "sleep", side_effect=finish):
            rc, res, _, _ = self.run_dr(["collect", "--job", "j1"], platform="win32", sandbox=False)
        self.assertEqual((rc, res["status"]), (0, "completed"), res)

    def test_m1_tool_fg_dir_inside_the_job_dir_is_no_tool_dir(self):
        popen, calls = self.make_fg_popen(write_start=True)
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.job_dir)}):
            fg_dir = ft.tool_fg_dir()
            self.assertTrue(ft._inside_dir(str(self.job_dir), fg_dir))
            h = dr.start_fg_tracer(self.job, str(self.relay), "m1", 100, seq=1, detached_worker=True,
                                   platform="win32", sandbox=False, popen=popen)
            self.assertIsNone(ft.stop_file_kind(self.job, os.path.join(fg_dir, "stop_m1")))
            self.assertEqual(ft.main(["--job", self.job, "--stop-file", os.path.join(fg_dir, "stop_m1"),
                                      "--run-id", "m1", "--max-s", "1"],
                                     parts_factory=lambda: (FakeFg(), lambda: [])), 5)
        self.assertEqual((h["reason"], h["stop_file"], calls), ("no_tool_dir", None, []))
        self.assertFalse(dr.stop_fg_tracer(h)["measured"])

    def test_m2_no_wait_without_worker_or_result_stops_the_detached_tracer(self):
        def nothing(job_dir, step, seq, *_a, **_kw):
            return 3, {}, None

        for name, setup, argv in (
                ("approve", lambda: self._plan_ready(seq=1), self.APPROVE + ["--no-wait"]),
                ("auto", lambda: None, ["auto", "--job", "j1", "--prompt", "Analyze distributed consensus protocols.",
                                        "--goal", "Compare Raft and Paxos throughput and latency.", "--no-wait"])):
            with self.subTest(step=name):
                setup()
                (self.relay / "result.json").unlink(missing_ok=True)
                (self.relay / "started.json").unlink(missing_ok=True)
                procs = []

                def popen(argv_, **kw):
                    run_id = argv_[argv_.index("--run-id") + 1]
                    self.write_lines([{"event": "start", "run": run_id}])
                    procs.append(FakeProc())
                    return procs[-1]

                with mock.patch.object(dr, "invoke_agy_relay", side_effect=nothing):
                    self.run_dr(argv, platform="win32", sandbox=False, fg_popen=popen)
                self.assertEqual(len(procs), 1)
                self.assertGreaterEqual(getattr(procs[0], "waited", 0), 1)
                job = json.loads((self.job_dir / "job.json").read_text(encoding="utf-8"))
                self.assertTrue(job["fg_tracer"]["settled"])

    def test_m3_win32_helper_declares_handle_types(self):
        import ctypes
        import ctypes.wintypes as wt
        fns = {}

        class Fn:
            def __init__(self, name):
                self.name, self.restype, self.argtypes = name, None, None

            def __call__(self, *a):
                return 0   # OpenProcess fails: nothing else is called

        class K32:
            def __getattr__(self, name):
                return fns.setdefault(name, Fn(name))

        with mock.patch.dict(os.environ, {"AGY_DR_TEST_SANDBOX": "0"}), \
                mock.patch.object(dr, "IS_WINDOWS", True), \
                mock.patch.object(ctypes, "WinDLL", return_value=K32()) as windll:
            self.assertIsNone(dr._fg_proc_created(1234))
            self.assertFalse(dr._kill_tracer_pid(1234, 99))
        self.assertEqual(windll.call_args.args[0], "kernel32")
        self.assertTrue(windll.call_args.kwargs.get("use_last_error"))
        self.assertIs(fns["OpenProcess"].restype, wt.HANDLE)
        self.assertEqual(fns["OpenProcess"].argtypes, [wt.DWORD, wt.BOOL, wt.DWORD])
        self.assertEqual(fns["GetProcessTimes"].argtypes[0], wt.HANDLE)
        self.assertEqual(fns["TerminateProcess"].argtypes, [wt.HANDLE, wt.UINT])
        self.assertEqual(fns["CloseHandle"].argtypes, [wt.HANDLE])

if __name__ == "__main__":
    unittest.main()
