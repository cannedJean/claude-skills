import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_driver_research.py - run_deep_research.py drives approve / collect / auto on the UI Automation backend, and the
# relay (relay_step.py) and orchestrator (deep_research.py) carry their research meta. Everything runs on fakes:
# FakeTree research fixtures (TimelineTree from test_steps_research, AutoTree-style plan flow from test_plan_steps),
# a real gemini_host.Host over the in-memory FakeOS of test_gemini_host_win32. No real desktop, window, process or
# COM object is touched; the real driver factory refuses inside the sandbox.
import copy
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

import gemini_host as gh  # noqa: E402
import relay_step  # noqa: E402
import run_deep_research as rdr  # noqa: E402
import steps  # noqa: E402
from test_conversation_identity import (A_ID, A_URL, B_ID, B_URL, FAKE_DRIVER_SRC, TITLE_B, driver_stdout,  # noqa: E402
                                        make_run)
from test_driver_uia import DriverHarness  # noqa: E402  (no test methods of its own)
from test_gemini_host_win32 import APP, OURS, PROFILE, UDD  # noqa: E402
from test_plan_steps import KO_PLAN, KO_PROMPT  # noqa: E402
from test_steps_research import (BOUND, EMAIL, OTHER, START, Clock, FlakyTree, TimelineTree, load,  # noqa: E402
                                 locs, node, remove, set_timeline, walk)

FRESH = steps.FRESH_URL
BOUND_ID = BOUND.rsplit("/", 1)[1]
REPORT_H1 = "SQL 표준 주요 버전 역사 (SQL-86 ~ SQL:2011)"
SIDEBAR_TITLES = ("테스트 대화 제목", "다른 테스트 대화")
META_KEYS = {"host_mode", "switches", "longest_no_change_s", "recoveries", "research_completion_verified",
             "report_warnings"}
FLAGS = ("--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
         "--disable-features=CalculateNativeWinOcclusion")


def rcfg(clock, **kw):
    return steps.StepConfig(sleep=clock.sleep, clock=clock, **kw)


def lines_of(out):
    return out.splitlines()


def metas(out):
    p = relay_step.RESEARCH_META_PREFIX
    return [json.loads(ln[len(p):]) for ln in lines_of(out) if ln.startswith(p)]


def index_of(lines, pred):
    return next((i for i, ln in enumerate(lines) if pred(ln)), None)


def acts(tree):
    return [a for a in tree.actions if a[0] == "act"]


def research(state=None, frozen=False):
    spec = load("research_flow_ko.json")
    if state is not None:
        spec["state"] = state
    if frozen:
        set_timeline(spec, spec["state"])   # the hidden window stops updating here
    return spec


def add_state(spec, name, base, mutate=None, value=None):
    st = copy.deepcopy(spec["states"][base])
    if value is not None:
        for d in st["documents"]:
            if d["id"] == "doc":
                d["value"] = value
    spec["states"][name] = st
    if mutate is not None:
        mutate(st)
    return st


def find(st, nid):
    for root in st["documents"] + ([st["desktop"]] if st.get("desktop") else []):
        for d in walk(root):
            if d["id"] == nid:
                return d
    raise KeyError(nid)


def newer_card_running(spec, name="newer"):
    """complete_chip plus a newer, approved plan card whose research still runs: the old report panel stays."""
    def mutate(st):
        conv = find(st, "conv")
        conv["children"] += [
            {"id": "uq3", "ct": "Group", "name": "", "automation_id": "user-query-content-3",
             "children": [{"id": "uq3_t", "ct": "Text", "name": "범위를 넓혀 다시 조사해 주세요."}]},
            {"id": "turn_c2", "ct": "Group", "name": "", "automation_id": "model-response-message-content-c2",
             "children": [{"id": "c2_h", "ct": "Text", "name": "SQL 표준 확장 조사", "role": "heading", "heading": 3},
                          {"id": "plan2_edit", "ct": "Button", "name": "연구 계획 수정", "patterns": ["invoke"]},
                          {"id": "plan2_start", "ct": "Button", "name": "연구 시작", "patterns": ["invoke"],
                           "enabled": False}]},
            {"id": "turn_r3", "ct": "Group", "name": "", "automation_id": "model-response-message-content-r3",
             "children": [{"id": "r3_status", "ct": "Text", "name": "조사 시작 중..."}]},
        ]
        find(st, "composer")["children"].append(
            {"id": "b_stop", "ct": "Button", "name": "대답 생성 중지", "patterns": ["invoke"]})
    add_state(spec, name, "complete_chip", mutate)
    spec["state"] = name
    spec["timeline"] = []
    return spec


# -- recovery fixture (spec 11-12): app menu -> View -> Reload -> /app -> sidebar -> return link -> job URL --------
MENU = {"id": "desk", "ct": "Pane", "name": "", "children": [
    {"id": "pm", "ct": "Menu", "name": "", "children": [
        {"id": "pm_file", "ct": "MenuItem", "name": "파일", "patterns": ["expand", "invoke"]},
        {"id": "pm_view", "ct": "MenuItem", "name": "보기", "patterns": ["expand", "invoke"]}]}]}
RELOAD = {"id": "pm_reload", "ct": "MenuItem", "name": "새로고침 Ctrl+R", "patterns": ["invoke"]}
SB_OPEN = {"id": "sb_open", "ct": "Button", "name": "사이드바 열기", "patterns": ["expand", "collapse"]}


def recovery_spec(stuck="r06", back="r10", links_after_s=0, back_url=BOUND, countdown=False):
    spec = research(stuck, frozen=True)

    def with_menu(st):
        st["desktop"] = copy.deepcopy(MENU)

    def with_reload(st):
        st["desktop"] = copy.deepcopy(MENU)
        find(st, "pm")["children"].append(copy.deepcopy(RELOAD))

    def fresh(st, sidebar):
        find(st, "conv")["children"] = []
        g = find(st, "main")
        g["children"] = [c for c in g["children"] if c["id"] in ("sidebar", "composer_outer")]
        nav = find(st, "nav1")
        links = [c for c in nav["children"] if c["id"] in ("newchat",)]
        if sidebar == "closed":
            nav["children"] = links
            find(st, "g0")["children"].insert(0, copy.deepcopy(SB_OPEN))
        elif sidebar == "open":
            nav["children"] = links + [{"id": "sb_close", "ct": "Button", "name": "사이드바 닫기", "patterns": ["invoke"]}]
        # "links": the lazily loaded recent list is in (as in the bound states)
        stop = [c for c in find(st, "composer")["children"] if c["id"] == "b_stop"]
        for b in stop:
            find(st, "composer")["children"].remove(b)

    add_state(spec, "menu", stuck, with_menu)
    add_state(spec, "view", stuck, with_reload)
    add_state(spec, "fresh", stuck, lambda st: fresh(st, "closed"), value=FRESH)
    add_state(spec, "fresh_open", stuck, lambda st: fresh(st, "open"), value=FRESH)
    add_state(spec, "fresh_links", stuck, lambda st: fresh(st, "links"), value=FRESH)
    target = back
    if back_url != BOUND:
        add_state(spec, "back_other", back, value=back_url)
        target = "back_other"
    if countdown:
        def with_countdown(st):
            find(st, "c1_bar")["children"].append(
                {"id": "plan1_cancel", "ct": "Button", "name": "취소", "patterns": ["invoke"]})
        add_state(spec, "back_countdown", back, with_countdown)
        spec["transitions"].append({"from": "back_countdown", "on": ["act", "plan1_cancel", "invoke"], "to": back})
        target = "back_countdown"
    spec["transitions"] += [
        {"from": stuck, "on": ["act", "tb_menu", "invoke"], "to": "menu"},
        {"from": "menu", "on": ["act", "pm_view", "expand"], "to": "view"},
        {"from": "view", "on": ["act", "pm_reload", "invoke"], "to": "fresh", "after_snapshots": 1},
        {"from": "fresh", "on": ["act", "sb_open", "expand"], "to": "fresh_open"},
        {"from": "fresh_links", "on": ["act", "conv_link", "invoke"], "to": target, "after_snapshots": 1},
    ]
    if links_after_s is not None:
        spec["timeline"].append({"from": "fresh_open", "to": "fresh_links", "after_s": links_after_s})
    return spec


RECOVERY_ACTS = [("act", "tb_menu", "invoke"), ("act", "pm_view", "expand"), ("act", "pm_reload", "invoke"),
                 ("act", "sb_open", "expand"), ("act", "conv_link", "invoke"), ("act", "sb_close", "invoke")]


class ResearchHarness(DriverHarness):
    """DriverHarness with a research clock, a TimelineTree factory and a staged report path."""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.out_path = os.path.join(self.job_dir, "relay", "staged_1.report.md")

    def factory_for(self, tree, step_config=None, host=None):
        def make(args):
            self.factory_calls.append(args.step)

            def open_tree(session):
                self.opened.append(session)
                return tree
            return rdr.DriverParts(host=host or self.host, open_tree=open_tree, locs=locs(),
                                   step_config=step_config or rcfg(self.clock))
        return make

    def tree(self, spec):
        return TimelineTree(spec, self.clock)

    def reviewed(self, cards=1, url=BOUND, mode="D2"):
        self.write_state(step="plan", cancel="cancel_button", cards=cards, url=url, host_mode=mode)

    def step(self, name, tree, url=BOUND, **kw):
        argv = ["--step", name, "--resume-url", url, "--output", self.out_path, "--timeout", "1200"]
        return self.run_main(argv, factory=self.factory_for(tree, **kw))

    def output_text(self):
        with open(self.out_path, encoding="utf-8") as f:
            return f.read()

    def assert_no_report(self, out):
        self.assertNotIn(relay_step.REPORT_START, out)
        self.assertNotIn(rdr.PROVENANCE_PREFIX, out)
        self.assertIsNone(relay_step.parse_provenance(out))
        self.assertFalse(os.path.exists(self.out_path))

    def classified(self, rc, err, step):
        run = relay_step.Run()
        run.rc, run.err = rc, [err]
        return relay_step.classify(run, step)

    def assert_report_tail(self, out):
        """META, then provenance as the LAST line before the report block, then the report."""
        lines = lines_of(out)
        start = lines.index(relay_step.REPORT_START)
        before = [ln for ln in lines[:start] if ln.strip()]
        self.assertTrue(before[-1].startswith(rdr.PROVENANCE_PREFIX), before[-3:])
        self.assertTrue(before[-2].startswith(relay_step.RESEARCH_META_PREFIX), before[-3:])
        prov = relay_step.parse_provenance(out)
        self.assertEqual(prov, {"conversation_id": BOUND_ID, "url": BOUND, "report_title": REPORT_H1})
        report = relay_step.parse_report(self.run_of(out))
        self.assertTrue(report.startswith("# " + REPORT_H1), report)
        self.assertEqual(self.output_text().strip(), report.strip())
        self.assertEqual(lines.count(relay_step.REPORT_END), 1)
        return report

    def run_of(self, out):
        run = relay_step.Run()
        run.out = [out]
        return run

    def assert_early_meta(self, out):
        """A research step that failed before or during the wait still prints its one META line (fix round 1)."""
        meta = metas(out)
        self.assertEqual(len(meta), 1, out)
        self.assertEqual((meta[0]["host_mode"], meta[0]["switches"]), ("D2", ["--user-data-dir"]))
        self.assertIs(meta[0]["research_completion_verified"], False)
        self.assertNotIn("report_warnings", meta[0])
        self.assertTrue(lines_of(out)[-1].startswith("{"), out)   # the error record stays the last stdout line


# -- approve ----------------------------------------------------------------------------------------------------
class ApproveStepTests(ResearchHarness):
    def test_approve_prints_confirm_then_monitor_then_progress_then_the_report(self):
        self.reviewed()
        tree = self.tree(research())
        rc, out, err = self.step("approve", tree)
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(acts(tree), [START])
        lines = lines_of(out)
        conv = index_of(lines, lambda ln: ln.startswith(rdr.CONVERSATION_PREFIX))
        confirm = [i for i, ln in enumerate(lines) if ln == relay_step.LINE_CONFIRM]
        monitor = index_of(lines, lambda ln: relay_step.LINE_MONITOR in ln)
        progress = [i for i, ln in enumerate(lines) if relay_step.PROGRESS_RE.search(ln)]
        self.assertEqual(len(confirm), 1, out)
        self.assertIsNotNone(conv)
        self.assertLess(conv, confirm[0])
        self.assertLess(confirm[0], monitor)
        self.assertGreaterEqual(len(progress), 6, out)
        self.assertLess(monitor, progress[0])
        self.assertIn("조사 시작 중...", lines[progress[0]])
        self.assert_report_tail(out)
        self.assertEqual(err, "")
        # the relay reads the same run as a confirmed, monitored research with a report from this conversation
        run = self.run_of(out)
        self.assertIsNone(relay_step.classify(run, "approve"))

    def test_approve_without_a_reviewed_state_for_this_url_invokes_nothing(self):
        for state in (None, dict(url=OTHER)):
            with self.subTest(state=state):
                path = os.path.join(self.job_dir, "relay", "driver_state.json")
                if os.path.exists(path):
                    os.remove(path)
                if state is not None:
                    self.reviewed(**state)
                tree = self.tree(research())
                rc, out, err = self.step("approve", tree)
                rec = self.stderr_record(err)
                self.assertEqual((rc, rec["code"], rec["details"]["reason"]), (2, "PLAN_CARD_STALE", "no_reviewed_state"))
                self.assertEqual(tree.actions, [])
                self.assertNotIn(relay_step.LINE_CONFIRM, out)
                self.assert_early_meta(out)
                self.assert_no_report(out)

    def test_approve_with_another_card_count_than_reviewed_is_refused(self):
        self.reviewed(cards=2)
        tree = self.tree(research())
        rc, out, err = self.step("approve", tree)
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"], rec["details"]["reason"]), (2, "PLAN_CARD_STALE", "card_count"))
        self.assertEqual(tree.actions, [])
        self.assertNotIn(relay_step.LINE_CONFIRM, out)
        self.assert_early_meta(out)

    def test_approve_on_another_conversation_acts_on_nothing(self):
        self.reviewed(url=OTHER)
        tree = self.tree(research())
        rc, out, err = self.step("approve", tree, url=OTHER)
        self.assertEqual((rc, self.stderr_record(err)["code"]), (2, "CONVERSATION_MISMATCH"))
        self.assertEqual(tree.actions, [])
        self.assertNotIn(relay_step.LINE_CONFIRM, out)
        self.assertNotIn(rdr.CONVERSATION_PREFIX, out)
        self.assert_no_report(out)

    def test_approve_twice_is_already_started(self):
        self.reviewed()
        tree = self.tree(research("r05"))
        rc, out, err = self.step("approve", tree)
        self.assertEqual((rc, self.stderr_record(err)["code"]), (2, "ALREADY_STARTED"))
        self.assertEqual(tree.actions, [])
        self.assertNotIn(relay_step.LINE_CONFIRM, out)
        self.assert_early_meta(out)

    def test_no_progress_after_the_invoke_is_research_not_started_without_monitoring(self):
        self.reviewed()
        spec = research()
        spec["transitions"] = []
        tree = self.tree(spec)
        rc, out, err = self.step("approve", tree)
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"]), (2, "RESEARCH_NOT_STARTED"))
        self.assertEqual(acts(tree), [START])
        self.assertIn(relay_step.LINE_CONFIRM, lines_of(out))
        self.assertNotIn(relay_step.LINE_MONITOR, out)
        self.assert_early_meta(out)
        fail = self.classified(rc, err, "approve")
        self.assertEqual((fail.code, fail.exit_code), ("RESEARCH_NOT_STARTED", 2))


# -- collect ----------------------------------------------------------------------------------------------------
class CollectStepTests(ResearchHarness):
    def test_collect_prints_provenance_immediately_before_the_report(self):
        tree = self.tree(research("complete_chip"))
        rc, out, err = self.step("collect", tree)
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(tree.actions, [])
        self.assertNotIn(relay_step.LINE_CONFIRM, out)
        self.assertNotIn(relay_step.LINE_MONITOR, out)
        self.assert_report_tail(out)
        self.assertGreaterEqual(self.clock.t, 20)   # an already complete research is held complete_hold_s
        self.assertLess(self.clock.t, 40)

    def test_collect_of_a_running_research_waits_and_reports(self):
        tree = self.tree(research("r03"))
        rc, out, err = self.step("collect", tree)
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(tree.actions, [])
        self.assertTrue(any(relay_step.PROGRESS_RE.search(ln) for ln in lines_of(out)))
        self.assert_report_tail(out)

    def test_collect_never_invokes_plan_start_even_when_it_is_enabled(self):
        tree = self.tree(research("card"))
        rc, out, err = self.step("collect", tree, step_config=rcfg(self.clock, max_wait_s=120))
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"]), (2, "RESEARCH_TIMEOUT"))
        self.assertEqual(tree.actions, [])
        self.assertNotIn(relay_step.LINE_CONFIRM, out)
        self.assert_no_report(out)

    def test_collect_on_another_conversation_is_a_mismatch_with_no_report(self):
        tree = self.tree(research("complete_chip"))
        rc, out, err = self.step("collect", tree, url=OTHER)
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"]), (2, "CONVERSATION_MISMATCH"))
        self.assertEqual(tree.actions, [])
        self.assert_no_report(out)

    def test_url_change_between_completion_and_extraction_is_refused(self):
        spec = research("complete_chip")
        add_state(spec, "moved", "complete_chip", value=OTHER)
        tree = self.tree(spec)
        real = steps.wait_research

        def then_move(*a, **kw):
            res = real(*a, **kw)
            tree.jump("moved")
            return res

        with mock.patch.object(rdr.steps, "wait_research", side_effect=then_move):
            rc, out, err = self.step("collect", tree)
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"]), (2, "CONVERSATION_MISMATCH"))
        self.assertEqual(rec["details"]["expected"], BOUND)
        self.assertIn(OTHER, json.dumps(rec["details"]["actual"]))
        self.assert_no_report(out)

    def test_report_panel_without_the_done_phrase_never_counts(self):
        spec = research("complete_chip")
        remove(spec, "r2_done")
        tree = self.tree(spec)
        rc, out, err = self.step("collect", tree, step_config=rcfg(self.clock, max_wait_s=200))
        self.assertEqual((rc, self.stderr_record(err)["code"]), (2, "RESEARCH_TIMEOUT"))
        self.assert_no_report(out)
        # even a wait that (wrongly) reported completion is re-checked right before the extraction
        tree = self.tree(spec)
        done = steps.WaitResult(True, 0.0, [], "", 0.0)
        with mock.patch.object(rdr.steps, "wait_research", return_value=done):
            rc, out, err = self.step("collect", tree)
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"], rec["details"]["reason"]), (2, "REPORT_EMPTY", "not_complete"))
        self.assert_no_report(out)

    def test_panel_of_an_earlier_research_while_a_newer_card_runs_is_rejected(self):
        spec = newer_card_running(research())
        tree = self.tree(spec)
        rc, out, err = self.step("collect", tree, step_config=rcfg(self.clock, max_wait_s=200))
        self.assertEqual((rc, self.stderr_record(err)["code"]), (2, "RESEARCH_TIMEOUT"))
        self.assertEqual(tree.actions, [])
        self.assert_no_report(out)
        done = steps.WaitResult(True, 0.0, [], "", 0.0)
        with mock.patch.object(rdr.steps, "wait_research", return_value=done):
            rc, out, err = self.step("collect", self.tree(spec))
        self.assertEqual(self.stderr_record(err)["code"], "REPORT_EMPTY")
        self.assert_no_report(out)

    def test_no_report_root_is_report_empty(self):
        spec = research("complete_chip")
        node(spec, "complete_chip", "rep_h1")["heading"] = None   # the panel holds no H1: no valid panel
        tree = self.tree(spec)
        done = steps.WaitResult(True, 0.0, [], "", 0.0)
        with mock.patch.object(rdr.steps, "wait_research", return_value=done):
            rc, out, err = self.step("collect", tree)
        rec = self.stderr_record(err)
        self.assertEqual(rec["code"], "REPORT_EMPTY")
        self.assertEqual(rc, 2)
        self.assert_no_report(out)

    def test_transient_backend_read_errors_in_the_wait_are_retried(self):
        tree = FlakyTree(research("r03"), self.clock, [OSError("COM"), KeyError("gone"), None, OSError("COM")],
                         after_snaps=5)
        rc, out, err = self.step("collect", tree)
        self.assertEqual(rc, 0, (out, err))
        self.assert_report_tail(out)

    def test_a_non_backend_error_in_the_wait_still_raises(self):
        tree = FlakyTree(research("r03"), self.clock, [ValueError("bug near " + EMAIL)], after_snaps=5)
        rc, out, err = self.step("collect", tree)
        rec = self.stderr_record(err)
        self.assertEqual((rc, rec["code"]), (3, "DRIVER_ERROR"))
        self.assert_no_report(out)
        self.assertNotIn(EMAIL, out + err)
        self.assertEqual(len(metas(out)), 1)   # the wait ended: its meta comes before the error record


# -- stall paths, recovery and meta --------------------------------------------------------------------------------
class StallPathTests(ResearchHarness):
    def cfg(self, **kw):
        kw.setdefault("stall_s", 600)
        kw.setdefault("max_wait_s", 4 * 3600)
        return rcfg(self.clock, **kw)

    def test_stall_paths_map_to_their_codes_and_exit_codes(self):
        def link_gone(spec):
            remove(spec, "conv_link")

        cases = [
            ("RECOVERY_UNAVAILABLE", link_gone, {}),
            ("RESEARCH_STALLED", None, {}),                     # the menu never opens: the recovery fails
            ("RESEARCH_TIMEOUT", None, {"stall_s": 3600, "max_wait_s": 900}),
        ]
        for code, mutate, kw in cases:
            with self.subTest(code=code):
                spec = research("r06", frozen=True)
                if mutate:
                    mutate(spec)
                self.clock = Clock()
                tree = self.tree(spec)
                rc, out, err = self.step("collect", tree, step_config=self.cfg(**kw))
                rec = self.stderr_record(err)
                self.assertEqual((rc, rec["code"], rec["exit_code"]), (2, code, 2))
                fail = self.classified(rc, err, "collect")
                self.assertEqual((fail.code, fail.exit_code), (code, 2))
                meta = metas(out)
                self.assertEqual(len(meta), 1, out)
                self.assertIs(meta[0]["research_completion_verified"], False)
                self.assertEqual(meta[0]["longest_no_change_s"], rec["details"]["longest_no_change_s"])
                self.assert_no_report(out)
                if code == "RECOVERY_UNAVAILABLE":
                    self.assertEqual(tree.actions, [])           # nothing refreshed without a return link
                    self.assertEqual(meta[0]["recoveries"], [])
                if code == "RESEARCH_STALLED":   # the menu is closed again (fix round 1, M5)
                    self.assertEqual(acts(tree), [("act", "tb_menu", "invoke")] * 2)
                    self.assertEqual(len(meta[0]["recoveries"]), 1)
                    self.assertFalse(meta[0]["recoveries"][0]["ok"])

    def test_stall_with_the_return_link_recovers_once_and_completes(self):
        tree = self.tree(recovery_spec())
        rc, out, err = self.step("collect", tree, step_config=self.cfg())
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(acts(tree), RECOVERY_ACTS)
        meta = metas(out)
        self.assertEqual(len(meta), 1)
        self.assertEqual(len(meta[0]["recoveries"]), 1)
        self.assertTrue(meta[0]["recoveries"][0]["ok"])
        self.assertGreaterEqual(meta[0]["longest_no_change_s"], 600)
        self.assert_report_tail(out)
        for title in SIDEBAR_TITLES:
            self.assertNotIn(title, out + err)


class MetaTests(ResearchHarness):
    def test_meta_line_content(self):
        tree = self.tree(research("complete_chip"))
        rc, out, err = self.step("collect", tree)
        self.assertEqual(rc, 0, (out, err))
        meta = metas(out)
        self.assertEqual(len(meta), 1)
        m = meta[0]
        self.assertEqual(set(m), META_KEYS)
        self.assertEqual(m["host_mode"], "D2")
        self.assertIs(m["research_completion_verified"], True)
        self.assertEqual(m["recoveries"], [])
        self.assertIsInstance(m["longest_no_change_s"], (int, float))
        self.assertEqual(m["report_warnings"], [])
        self.assertEqual(m["switches"], ["--user-data-dir"])

    def test_structural_problems_are_warnings_not_failures(self):
        spec = research("complete_chip")
        remove(spec, "rep_l1")   # no cited link left
        rc, out, err = self.step("collect", self.tree(spec))
        self.assertEqual(rc, 0, (out, err))
        self.assertIn("no_links", metas(out)[0]["report_warnings"])

    def test_switches_list_names_only_never_the_profile_path(self):
        self.fake.procs[7000].cmdline = '"%s" %s %s' % (APP, UDD, " ".join(FLAGS))
        rc, out, err = self.step("collect", self.tree(research("complete_chip")))
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(metas(out)[0]["switches"], ["--user-data-dir"] + list(FLAGS))
        for leak in (PROFILE, "C:\\Users", "Users\\\\Me", "gemini-profile"):
            self.assertNotIn(leak, out + err)
        self.assertEqual(self.host.browser_switches(7000), ["--user-data-dir"] + list(FLAGS))
        self.assertIsNone(self.host.browser_switches(4321))   # no such browser process

    def test_unlisted_switches_are_not_reported(self):
        self.fake.procs[7000].cmdline = '"%s" %s --lang=ko --user-data-dir=X:\\other' % (APP, UDD)
        self.assertEqual(self.host.browser_switches(7000), ["--user-data-dir"])

    def test_d1_sets_research_completion_verified_false(self):
        with open(os.path.join(self.job_dir, "job.json"), "w", encoding="utf-8") as f:
            json.dump({"job_id": "j", "host": "uia", "host_mode": "D1"}, f)
        d1 = gh.HostSession("D1", OURS, 7000, "data_dir_switch_ignored")
        with mock.patch.object(self.host, "ensure", return_value=d1):
            rc, out, err = self.step("collect", self.tree(research("complete_chip")))
        self.assertEqual(rc, 0, (out, err))
        m = metas(out)[0]
        self.assertEqual(m["host_mode"], "D1")
        self.assertIs(m["research_completion_verified"], False)
        self.assert_report_tail(out)

    def test_nothing_unscrubbed_reaches_stdout_stderr_or_the_report_file(self):
        spec = research()
        for st in ("complete", "complete_chip"):
            node(spec, st, "rep_p1")["name"] += " 문의: " + EMAIL
        for st in spec["states"].values():
            for d in walk(st["documents"][0]):
                if d["id"] == "r1_status":
                    d["name"] = d["name"] + " " + EMAIL
        self.reviewed()
        rc, out, err = self.step("approve", self.tree(spec))
        self.assertEqual(rc, 0, (out, err))
        report = self.output_text()
        for text in (out, err, report):
            self.assertNotIn(EMAIL, text)
            self.assertNotIn("example.invalid", text)
            for title in SIDEBAR_TITLES:
                self.assertNotIn(title, text)
        self.assertIn("<redacted:", report)


# -- auto -------------------------------------------------------------------------------------------------------
class AutoTimelineTree(TimelineTree):
    """The plan flow's snapshot-driven changes (test_plan_steps.AutoTree `auto`) plus the research timeline."""

    def __init__(self, spec, clock):
        super().__init__(spec, clock)
        self._auto = {a["from"]: (a["to"], a["after_snapshots"]) for a in spec.get("auto", ())}

    def snapshot(self, doc_id):
        if self._pending is None and self.state in self._auto:
            to, delay = self._auto[self.state]
            self._pending = [to, delay]
        return super().snapshot(doc_id)


def plan_then_research():
    """plan_flow_ko up to the cancelled card; its plan_start Invoke leads into the research timeline."""
    plan = load("plan_flow_ko.json")
    res = load("research_flow_ko.json")
    for name, st in res["states"].items():
        plan["states"]["R_" + name] = st
    plan["timeline"] = [{"from": "R_" + t["from"], "to": "R_" + t["to"], "after_s": t["after_s"]}
                        for t in res["timeline"]]
    plan["transitions"].append({"from": "cancelled", "on": ["act", "plan1_start", "invoke"], "to": "R_r00",
                                "after_snapshots": 1})
    return plan


class AutoStepTests(ResearchHarness):
    def test_auto_runs_plan_then_approve_then_the_report_with_one_start_invoke(self):
        tree = AutoTimelineTree(plan_then_research(), self.clock)
        argv = ["--step", "auto", "--raw-prompt", "--prompt", KO_PROMPT, "--output", self.out_path]
        rc, out, err = self.run_main(argv, factory=self.factory_for(tree))
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual([a for a in tree.actions if a[1] == "plan1_start"], [("act", "plan1_start", "invoke")])
        self.assertNotIn(relay_step.MARK_START, out)              # no plan review hook in auto
        self.assertEqual(relay_step.parse_plan_block(relay_step.before_report(out)), KO_PLAN)
        lines = lines_of(out)
        sent = index_of(lines, lambda ln: relay_step.LINE_PROMPT_SENT in ln)
        conv = index_of(lines, lambda ln: ln.startswith(rdr.CONVERSATION_PREFIX))
        plan = index_of(lines, lambda ln: ln.strip() == relay_step.PLAN_BLOCK_START)
        confirm = lines.index(relay_step.LINE_CONFIRM)
        monitor = index_of(lines, lambda ln: relay_step.LINE_MONITOR in ln)
        self.assertTrue(sent < conv < plan < confirm < monitor, (sent, conv, plan, confirm, monitor))
        self.assert_report_tail(out)
        st = self.driver_state()
        self.assertEqual((st["step"], st["cards"], st["url"]), ("plan", 1, BOUND))
        self.assertEqual(len(metas(out)), 1)
        run = self.run_of(out)
        self.assertIsNone(relay_step.classify(run, "auto"))

    def test_auto_requires_a_prompt(self):
        import contextlib
        import io
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            rdr.parse_args(["--step", "auto", "--resume-url", BOUND])

    def test_approve_and_collect_require_a_resume_url(self):
        import contextlib
        import io
        for step in ("approve", "collect"):
            with self.subTest(step=step), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                rdr.parse_args(["--step", step])

    def test_dispatch_table_has_every_step(self):
        for name in ("plan", "edit", "probe", "approve", "collect", "auto"):
            self.assertTrue(callable(rdr.STEP_HANDLERS[name]), name)


# -- recover_conversation (spec 11-12) on FakeTree ----------------------------------------------------------------
class RecoverTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()

    def run_recover(self, spec, **kw):
        tree = TimelineTree(spec, self.clock)
        ok = steps.recover_conversation(tree, locs(), rcfg(self.clock, **kw), BOUND)
        return ok, tree

    def test_recover_reloads_reenters_by_url_and_restores_the_sidebar(self):
        ok, tree = self.run_recover(recovery_spec())
        self.assertIs(ok, True)
        self.assertEqual(acts(tree), RECOVERY_ACTS)
        self.assertEqual([d.value for d in tree.documents() if d.id == "doc"], [BOUND])

    def test_lazily_loaded_link_is_retried_for_15_s(self):
        ok, tree = self.run_recover(recovery_spec(links_after_s=10))
        self.assertIs(ok, True)
        self.assertIn(("act", "conv_link", "invoke"), tree.actions)
        ok, tree = self.run_recover(recovery_spec(links_after_s=None))
        self.assertIs(ok, False)
        self.assertNotIn(("act", "conv_link", "invoke"), tree.actions)

    def test_no_visible_return_link_means_no_reload(self):
        spec = recovery_spec()
        remove(spec, "conv_link", ["r06"])
        ok, tree = self.run_recover(spec)
        self.assertIs(ok, False)
        self.assertEqual(tree.actions, [])

    def test_wrong_url_after_reentry_is_a_mismatch(self):
        with self.assertRaises(steps.StepError) as cm:
            self.run_recover(recovery_spec(back_url=OTHER))
        self.assertEqual(cm.exception.code, "CONVERSATION_MISMATCH")
        self.assertEqual(cm.exception.details["expected"], BOUND)

    def test_countdown_seen_after_reentry_is_cancelled_at_once(self):
        ok, tree = self.run_recover(recovery_spec(countdown=True))
        self.assertIs(ok, True)
        a = acts(tree)
        self.assertIn(("act", "plan1_cancel", "invoke"), a)
        self.assertLess(a.index(("act", "conv_link", "invoke")), a.index(("act", "plan1_cancel", "invoke")))
        self.assertNotIn(START, a)

    def test_backend_error_is_false_never_raised(self):
        class Failing(TimelineTree):
            def act(self, node_id, pattern):
                if node_id == "pm_view":
                    raise OSError("COM")
                return super().act(node_id, pattern)

        tree = Failing(recovery_spec(), self.clock)
        self.assertIs(steps.recover_conversation(tree, locs(), rcfg(self.clock), BOUND), False)

    def test_missing_view_closes_the_app_menu_and_is_false(self):
        spec = recovery_spec()
        spec["transitions"] = [t for t in spec["transitions"] if t["from"] != "r06"]
        ok, tree = self.run_recover(spec)
        self.assertIs(ok, False)
        self.assertEqual(acts(tree), [("act", "tb_menu", "invoke")] * 2)

    def test_missing_reload_closes_the_app_menu_and_is_false(self):
        spec = recovery_spec()
        spec["states"]["view"]["desktop"] = copy.deepcopy(MENU)   # View opened, no Reload item in it
        ok, tree = self.run_recover(spec)
        self.assertIs(ok, False)
        self.assertEqual(acts(tree), [("act", "tb_menu", "invoke"), ("act", "pm_view", "expand"),
                                      ("act", "tb_menu", "invoke")])
        self.assertNotIn(("act", "pm_reload", "invoke"), tree.actions)

    def test_a_cancel_that_does_not_take_is_false_and_never_starts(self):
        spec = recovery_spec(countdown=True)
        spec["transitions"] = [t for t in spec["transitions"] if t["from"] != "back_countdown"]
        ok, tree = self.run_recover(spec)
        self.assertIs(ok, False)
        self.assertIn(("act", "plan1_cancel", "invoke"), tree.actions)
        self.assertNotIn(START, tree.actions)
        self.assertEqual([a for a in acts(tree) if a[1] == "plan1_cancel"], [("act", "plan1_cancel", "invoke")])

    def test_a_countdown_rendered_after_the_reentry_is_cancelled_and_verified(self):
        spec = recovery_spec(countdown=True)
        add_state(spec, "back_quiet", "r10")     # the re-entered page shows no countdown yet ...
        spec["states"]["back_quiet"]["documents"] = copy.deepcopy(spec["states"]["r10"]["documents"])
        for t in spec["transitions"]:
            if t["from"] == "fresh_links":
                t["to"] = "back_quiet"
        spec["timeline"].append({"from": "back_quiet", "to": "back_countdown", "after_s": 1})   # ... then one renders
        clock_before = self.clock.t
        ok, tree = self.run_recover(spec)
        self.assertIs(ok, True)
        a = acts(tree)
        self.assertLess(a.index(("act", "conv_link", "invoke")), a.index(("act", "plan1_cancel", "invoke")))
        self.assertNotIn(START, a)
        self.assertGreaterEqual(self.clock.t - clock_before, 5)   # verified for cancel_verify_s


# -- relay: collect sends collect; [RESEARCH_META] is merged on whitelisted keys --------------------------------------
class RelayResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.job = self.tmp.name
        self.relay_dir = os.path.join(self.job, "relay")
        os.makedirs(self.relay_dir)
        self.result_path = os.path.join(self.relay_dir, "result.json")
        self.driver = os.path.join(self.job, "run_deep_research.py")
        with open(self.driver, "w", encoding="utf-8") as f:
            f.write(FAKE_DRIVER_SRC)
        self.output = os.path.join(self.job, "report.md")

    def req(self, step, **extra):
        r = {"relay_version": 2, "step": step, "seq": 3, "driver": self.driver, "output": self.output,
             "timeout": 60, "resume_url": A_URL}
        r.update(extra)
        return r

    def probe(self, url=A_URL, active_confirm=0):
        return {"url": url, "active_confirm": active_confirm, "plan_cards": 1, "error": None}

    def do(self, req, run, probe=None):
        with mock.patch.object(relay_step, "probe_page", return_value=probe or self.probe()), \
                mock.patch.object(relay_step, "run_driver", return_value=run) as p_run:
            res, code = relay_step.do_step(self.job, req, self.relay_dir, self.result_path)
        return res, code, p_run

    def meta_line(self, **m):
        return relay_step.RESEARCH_META_PREFIX + json.dumps(m, ensure_ascii=False)

    def test_collect_runs_the_driver_collect_step(self):
        _res, _code, p_run = self.do(self.req("collect"), make_run(driver_stdout()))
        argv = p_run.call_args.args[0]
        self.assertEqual(argv[argv.index("--step") + 1], "collect")
        self.assertNotIn("approve", argv)

    def test_meta_is_merged_on_whitelisted_keys_only(self):
        meta = {"host_mode": "D1", "switches": ["--user-data-dir"], "longest_no_change_s": 212.5,
                "recoveries": [{"at": 10.0, "why": "no_change", "no_change_s": 3600.0, "ok": True}],
                "research_completion_verified": False, "report_warnings": ["no_links"],
                "secret": "x", "url": B_URL}
        out = self.meta_line(**meta) + "\n" + driver_stdout()
        res, code, _ = self.do(self.req("collect"), make_run(out))
        self.assertEqual((res["status"], code), ("completed", 0), res)
        for k in META_KEYS:
            self.assertEqual(res[k], meta[k], k)
        self.assertNotIn("secret", res)
        self.assertEqual(res["url"], A_URL)   # the provenance, never a meta value
        with open(self.result_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["research_completion_verified"], False)

    def test_meta_quoted_inside_the_report_does_not_count(self):
        body = "# Report\n\n" + "finding " * 120 + "\n" + self.meta_line(host_mode="D2", research_completion_verified=True)
        out = self.meta_line(host_mode="D1", research_completion_verified=False) + "\n" + driver_stdout(report=body)
        res, _, _ = self.do(self.req("collect"), make_run(out))
        self.assertEqual((res["host_mode"], res["research_completion_verified"]), ("D1", False))
        res, _, _ = self.do(self.req("collect"), make_run(driver_stdout(report=body)))
        self.assertNotIn("host_mode", res)

    def test_the_last_meta_line_wins_and_values_are_scrubbed(self):
        out = (self.meta_line(host_mode="D2") + "\n"
               + self.meta_line(host_mode="D1", report_warnings=["owner " + EMAIL]) + "\n" + driver_stdout())
        res, _, _ = self.do(self.req("collect"), make_run(out))
        self.assertEqual(res["host_mode"], "D1")
        self.assertNotIn(EMAIL, json.dumps(res, ensure_ascii=False))

    def test_meta_is_merged_on_errors_too(self):
        err = rdr.DRIVER_ERROR_PREFIX + json.dumps({"status": "error", "code": "RESEARCH_STALLED", "exit_code": 2,
                                                     "details": {"longest_no_change_s": 3600.0}}) + "\n"
        run = make_run(self.meta_line(host_mode="D2", longest_no_change_s=3600.0, recoveries=[],
                                      research_completion_verified=False) + "\n", rc=2, stderr=err)
        res, code, _ = self.do(self.req("approve", expected_url=A_URL, expected_plan_count=1), run,
                               probe=self.probe(active_confirm=1))
        self.assertEqual((res["code"], code), ("RESEARCH_STALLED", 2), res)
        self.assertEqual((res["host_mode"], res["longest_no_change_s"], res["research_completion_verified"]),
                         ("D2", 3600.0, False))

    def test_meta_inside_the_auto_plan_block_is_not_merged(self):
        spoof = self.meta_line(host_mode="D2", research_completion_verified=True)
        plan = "\n".join([relay_step.PLAN_BLOCK_START, "1. 조사 범위", spoof, relay_step.PLAN_BLOCK_END])
        prompt = os.path.join(self.job, "prompt.md")
        with open(prompt, "w", encoding="utf-8") as f:
            f.write("topic")
        err = rdr.DRIVER_ERROR_PREFIX + json.dumps({"status": "error", "code": "RESEARCH_NOT_STARTED",
                                                     "exit_code": 2}) + "\n"
        req = self.req("auto", prompt_file=prompt)
        res, code, _ = self.do(req, make_run(plan + "\n", rc=2, stderr=err))
        self.assertEqual((res["code"], code), ("RESEARCH_NOT_STARTED", 2))
        for k in META_KEYS:
            self.assertNotIn(k, res)
        real = self.meta_line(host_mode="D1", research_completion_verified=False)
        res, _, _ = self.do(req, make_run(plan + "\n" + real + "\n", rc=2, stderr=err))
        self.assertEqual((res["host_mode"], res["research_completion_verified"]), ("D1", False))

    def test_control_lines_quoted_inside_the_report_never_count(self):
        body = ("# Report\n\n" + "finding " * 120 + "\n" + relay_step.LINE_CONFIRM + "\n" + relay_step.LINE_MONITOR
                + "\n[12s] Progress: quoted\n" + relay_step.LINE_PROMPT_SENT + "\n" + relay_step.LINE_EDIT + "\n")
        text = os.path.join(self.job, "driver_out.txt")
        with open(text, "w", encoding="utf-8") as f:
            f.write(driver_stdout(report=body))
        script = os.path.join(self.job, "fake_driver_report.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write("import sys\nsys.stdout.reconfigure(encoding='utf-8')\n"
                    "sys.stdout.write(open(%r, encoding='utf-8').read())\n" % text)
        run = relay_step.run_driver([sys.executable, script], self.job, os.path.join(self.relay_dir, "o.txt"),
                                    os.path.join(self.relay_dir, "e.txt"), 60, True)   # collect's allow_missing
        self.assertEqual(run.rc, 0)
        self.assertFalse(run.confirm_clicked)
        self.assertFalse(run.prompt_sent)
        self.assertFalse(run.edit_clicked)
        self.assertIsNone(run.progress)
        res, code, _ = self.do(self.req("collect"), run)
        self.assertEqual((res["status"], code), ("completed", 0), res)
        self.assertNotEqual(res.get("code"), "COLLECT_STARTED_RESEARCH")

    def test_provenance_mismatch_names_both_conversations(self):
        res, code, _ = self.do(self.req("collect"), make_run(driver_stdout(provenance_id=B_ID, title=TITLE_B)))
        self.assertEqual((res["code"], code), ("CONVERSATION_MISMATCH", 2))
        self.assertIn(A_ID, res["message"])
        self.assertIn(B_ID, res["message"])
        self.assertEqual(res["report_conversation_id"], B_ID)


class ExitCodeTests(unittest.TestCase):
    NEW = ("ALREADY_STARTED", "PLAN_CARD_STALE", "RESEARCH_NOT_STARTED", "RESEARCH_STALLED", "RECOVERY_UNAVAILABLE",
           "RESEARCH_TIMEOUT", "REPORT_EMPTY")

    def test_research_codes_are_job_level_and_known_to_the_relay(self):
        for code in self.NEW:
            with self.subTest(code=code):
                self.assertEqual(rdr.exit_code_for(code), 2)
                self.assertIn(code, relay_step.DRIVER_ERROR_CODES)
        self.assertEqual(rdr.exit_code_for("UNEXPECTED_SURFACE"), 3)

    def test_driver_record_is_trusted_by_the_relay_with_its_exit_code(self):
        for code in self.NEW + ("UNEXPECTED_SURFACE",):
            rc = rdr.exit_code_for(code)
            run = relay_step.Run()
            run.rc, run.err = rc, [rdr.DRIVER_ERROR_PREFIX + json.dumps({"code": code, "exit_code": rc}) + "\n"]
            fail = relay_step.classify(run, "collect")
            self.assertEqual((fail.code, fail.exit_code), (code, rc))


class ResearchDeadlineTests(unittest.TestCase):
    def test_research_wait_fits_the_relay_deadline(self):
        import deep_research as dr   # read-only: the orchestrator's timeouts
        for timeout in sorted({relay_step.REPORT_TIMEOUT, dr.DEFAULT_TIMEOUT, 1200, 3600, 7200}):
            for step, deadline in (("approve", timeout + 180), ("collect", timeout + 180),
                                   ("auto", timeout + relay_step.PLAN_DEADLINE)):
                with self.subTest(step=step, timeout=timeout), mock.patch.dict(os.environ, {}):
                    os.environ.pop("GEMINI_DR_PLAN_MAX_WAIT", None)
                    c = rdr.default_step_config(step, deadline)
                    self.assertEqual((c.stall_s, c.complete_hold_s), (3600, 20))
                    self.assertGreaterEqual(c.max_wait_s, rdr.MIN_RESEARCH_WAIT_S)
                    self.assertLessEqual(rdr.research_budget_s(c, step) + c.max_wait_s, deadline)
                    if step == "auto":
                        self.assertGreaterEqual(c.card_timeout_s, rdr.MIN_CARD_WAIT_S)

    def test_deadline_comes_from_the_relay_env_or_the_timeout(self):
        with mock.patch.dict(os.environ, {relay_step.STEP_DEADLINE_ENV: "3780"}):
            self.assertGreater(rdr.default_step_config("collect").max_wait_s, 3000)
        with mock.patch.dict(os.environ, {}):
            os.environ.pop(relay_step.STEP_DEADLINE_ENV, None)
            c = rdr.default_step_config("collect", timeout_s=1200)
            self.assertLessEqual(rdr.research_budget_s(c, "collect") + c.max_wait_s, 1200 + 180)
            self.assertGreater(c.max_wait_s, 900)

    def test_too_short_deadline_is_refused(self):
        for step in ("approve", "collect", "auto"):
            with self.subTest(step=step), self.assertRaises(gh.HostError) as cm:
                rdr.default_step_config(step, 150 if step != "auto" else 450)
            self.assertEqual(cm.exception.code, "DEADLINE_TOO_SHORT")


# -- deep_research.py passes the research meta through -------------------------------------------------------------
class OrchestratorMetaTests(unittest.TestCase):
    def test_completed_result_meta_reaches_job_summary_and_meta_file(self):
        import contextlib
        import io
        import deep_research as dr
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job1"
            (job_dir / "relay").mkdir(parents=True)
            job = {"job_id": "job1", "seq": 2, "url": A_URL, "status": "running"}
            dr.save_job(job_dir, job)
            staged = dr.staged_report_path(job_dir, 2)
            staged.write_text("# Report\n\n" + "finding " * 80 + "\n\n- [src](https://example.org/a)\n",
                              encoding="utf-8")
            res = {"step": "collect", "seq": 2, "status": "completed", "conversation_id": A_ID, "url": A_URL,
                   "report_title": "Report", "host_mode": "D1", "switches": [], "longest_no_change_s": 12.0,
                   "recoveries": [], "research_completion_verified": False, "report_warnings": ["no_links"]}
            out_path = Path(tmp) / "out.md"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                rc = dr.finalize_completed_report(job_dir, job, res, out_path)
            self.assertEqual(rc, 0)
            summary = json.loads(buf.getvalue())
            saved = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
            meta = json.loads(Path(str(out_path) + ".meta.json").read_text(encoding="utf-8"))
            self.assertNotIn("host_mode", saved)   # job.json's own host_mode is the job's pin: never overwritten
            for rec in (summary, saved["research_meta"], meta):
                self.assertEqual(rec["host_mode"], "D1")
                self.assertIs(rec["research_completion_verified"], False)
                self.assertEqual(rec["longest_no_change_s"], 12.0)
                self.assertEqual((rec["switches"], rec["recoveries"]), ([], []))
            for rec in (summary, saved, meta):
                self.assertIn("no_links", rec["report_warnings"])

    def test_failed_result_meta_reaches_job_json(self):
        import contextlib
        import io
        import deep_research as dr
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job2"
            (job_dir / "relay").mkdir(parents=True)
            job = {"job_id": "job2", "seq": 2, "url": A_URL, "status": "running"}
            dr.save_job(job_dir, job)
            res = {"step": "collect", "seq": 2, "status": "error", "code": "RESEARCH_STALLED", "exit_code": 2,
                   "host_mode": "D2", "switches": ["--user-data-dir"], "longest_no_change_s": 3600.0,
                   "recoveries": [{"at": 1.0, "why": "no_change", "no_change_s": 3600.0, "ok": False}],
                   "research_completion_verified": False}
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as cm:
                dr.finalize_completed_report(job_dir, job, res, Path(tmp) / "out.md")
            self.assertEqual(cm.exception.code, 2)
            saved = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["error_code"], "RESEARCH_STALLED")
            self.assertNotIn("host_mode", saved)
            self.assertIn("collect", json.loads(buf.getvalue())["hint"])   # the research may still finish
            rm = saved["research_meta"]
            self.assertEqual((rm["host_mode"], rm["longest_no_change_s"]), ("D2", 3600.0))
            self.assertIs(rm["research_completion_verified"], False)
            self.assertEqual(len(rm["recoveries"]), 1)

    def test_failure_without_research_meta_drops_a_stale_one(self):
        import contextlib
        import io
        import deep_research as dr
        with tempfile.TemporaryDirectory() as tmp:
            job_dir = Path(tmp) / "job3"
            (job_dir / "relay").mkdir(parents=True)
            job = {"job_id": "job3", "seq": 3, "url": A_URL, "status": "running",
                   "research_meta": {"host_mode": "D2", "research_completion_verified": True}}
            dr.save_job(job_dir, job)
            res = {"step": "collect", "seq": 3, "status": "error", "code": "HOST_BUSY", "exit_code": 3}
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit):
                dr.finalize_completed_report(job_dir, job, res, Path(tmp) / "out.md")
            saved = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["error_code"], "HOST_BUSY")
            self.assertNotIn("research_meta", saved)


class OrderingAndFileTests(ResearchHarness):
    def parts_without_config(self, tree):
        def make(args):
            self.factory_calls.append(args.step)

            def open_tree(session):
                self.opened.append(session)
                return tree
            return rdr.DriverParts(host=self.host, open_tree=open_tree, locs=locs(), step_config=None)
        return make

    def test_a_too_short_deadline_never_starts_or_adopts_the_app(self):
        for step, argv in (("collect", ["--step", "collect", "--resume-url", BOUND]),
                           ("approve", ["--step", "approve", "--resume-url", BOUND]),
                           ("auto", ["--step", "auto", "--prompt", KO_PROMPT]),
                           ("plan", ["--step", "plan", "--prompt", KO_PROMPT])):
            with self.subTest(step=step), mock.patch.dict(os.environ, {relay_step.STEP_DEADLINE_ENV: "100"}):
                tree = self.tree(research("complete_chip"))
                rc, out, err = self.run_main(argv, factory=self.parts_without_config(tree))
                rec = self.stderr_record(err)
                self.assertEqual((rc, rec["code"]), (3, "DEADLINE_TOO_SHORT"))
                self.assertEqual(self.fake.calls, [])          # no ensure: nothing started, nothing adopted
                self.assertEqual(self.opened, [])
                self.assertFalse(os.path.exists(self.lock_path))
                self.assertFalse(os.path.exists(self.state_path))
                self.assertEqual(tree.actions, [])

    def test_write_atomic_leaves_no_tmp_file_behind_on_failure(self):
        target = os.path.join(self.job_dir, "relay", "report.md")
        with mock.patch.object(rdr.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            rdr._write_atomic(target, "# Report\n")
        self.assertEqual([n for n in os.listdir(os.path.dirname(target)) if n.endswith(".tmp")], [])
        self.assertFalse(os.path.exists(target))
        with mock.patch("builtins.open", side_effect=OSError("no space")), self.assertRaises(OSError):
            rdr._write_atomic(target, "# Report\n")
        self.assertEqual([n for n in os.listdir(os.path.dirname(target)) if n.endswith(".tmp")], [])


if __name__ == "__main__":
    unittest.main()
