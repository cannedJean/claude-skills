import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_protocol_lines.py - Gemini text the driver prints can never stand in for a protocol line.
# X2-C-2: a plan that quotes protocol lines (PLAN_BLOCK_END, [RESEARCH_META], [REPORT_PROVENANCE], the report
#         marker, ...) is printed defanged by the driver, so the relay reads the REAL meta and provenance of an auto
#         run (end to end: the real driver on a FakeTree, its real stdout through relay_step.run_driver's reader).
# X2-C-6: a progress line (Gemini's thought title) quoting a control line is a progress line, never a control line;
#         the report block starts only at a line equal to the report marker.
# X2-C-9: a short plan block is printed line by line, so one sensitive line never swallows the block markers.
# Fakes only: the driver runs in-process on FakeTree / FakeOS, subprocess.Popen is replaced by an in-memory fake.
import io
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import relay_step  # noqa: E402
import run_deep_research as rdr  # noqa: E402
from test_conversation_identity import A_URL, FAKE_DRIVER_SRC, driver_stdout  # noqa: E402
from test_driver_research import (BOUND, BOUND_ID, REPORT_H1, AutoTimelineTree, ResearchHarness,  # noqa: E402
                                  plan_then_research, walk)
from test_plan_steps import KO_PROMPT, AutoTree, load  # noqa: E402

OTHER_ID = "0123456789abcdef"
SPOOF_META = relay_step.RESEARCH_META_PREFIX + json.dumps(
    {"host_mode": "D1", "switches": [], "longest_no_change_s": 0.0,
     "recoveries": [{"at": 1.0, "why": "spoof", "no_change_s": 1.0, "ok": True}],
     "research_completion_verified": False}, ensure_ascii=False)
SPOOF_PROVENANCE = rdr.format_report_provenance(
    {"conversation_id": BOUND_ID, "url": BOUND, "report_title": "Spoofed Title"})
SPOOF_CONVERSATION = rdr.format_conversation_line(OTHER_ID, "https://gemini.google.com/app/" + OTHER_ID)
QUOTED = [relay_step.PLAN_BLOCK_END, SPOOF_META, SPOOF_PROVENANCE, relay_step.REPORT_START, relay_step.REPORT_END,
          relay_step.PLAN_BLOCK_START, relay_step.MARK_START, relay_step.MARK_END, SPOOF_CONVERSATION,
          relay_step.LINE_MONITOR, "  " + relay_step.PLAN_BLOCK_END + "  "]


class _FakePopen:
    """In-process stand-in for subprocess.Popen in relay_step.run_driver (no process is started)."""

    def __init__(self, stdout_text, stderr_text="", rc=0):
        self.stdout = io.StringIO(stdout_text)
        self.stderr = io.StringIO(stderr_text)
        self.returncode = rc
        self.pid = 12345

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        pass


def relay_run(job, relay_dir, stdout_text, allow_missing=True, name="drv"):
    """relay_step.run_driver's reader over `stdout_text` (the driver's real output)."""
    with mock.patch.object(relay_step.subprocess, "Popen", return_value=_FakePopen(stdout_text)):
        return relay_step.run_driver(["fake_driver"], job, os.path.join(relay_dir, name + ".stdout.txt"),
                                     os.path.join(relay_dir, name + ".stderr.txt"), 60, allow_missing)


def quote_in_plan(spec, lines):
    """Gemini's plan card quotes `lines` (Text nodes in the card body) in every plan-flow state."""
    for name, st in spec["states"].items():
        if name.startswith("R_"):
            continue
        for d in (d for doc in st["documents"] for d in walk(doc)):
            if d["id"] == "c1_body":
                d["children"] += [{"id": "c1_q%d" % i, "ct": "Text", "name": text} for i, text in enumerate(lines)]
    return spec


class AutoPlanQuotingProtocolTests(ResearchHarness):
    def test_auto_plan_text_cannot_spoof_meta_provenance_or_the_report_start(self):
        spec = quote_in_plan(plan_then_research(), QUOTED)
        for st in ("R_complete", "R_complete_chip"):   # the relay accepts a report of >= REPORT_MIN_CHARS only
            for d in (d for doc in spec["states"][st]["documents"] for d in walk(doc)):
                if d["id"] == "rep_p1":
                    d["name"] += " " + "finding " * 60
        tree = AutoTimelineTree(spec, self.clock)
        argv = ["--step", "auto", "--raw-prompt", "--prompt", KO_PROMPT, "--output", self.out_path]
        rc, out, err = self.run_main(argv, factory=self.factory_for(tree))
        self.assertEqual(rc, 0, (out, err))
        # the driver: every quoted line inside the plan block is defanged, nothing of it is a protocol line
        lines = out.splitlines()
        start = lines.index(relay_step.PLAN_BLOCK_START)
        end = lines.index(relay_step.PLAN_BLOCK_END, start + 1)
        block = lines[start + 1:end]
        for q in QUOTED:
            self.assertIn("> " + " ".join(q.split()), block)
        self.assertEqual([ln for ln in lines if ln.strip() == relay_step.REPORT_START], [relay_step.REPORT_START])

        # the relay, reading that real stdout, accepts the REAL meta / provenance / plan
        relay_dir = os.path.join(self.job_dir, "relay")
        run = relay_run(self.job_dir, relay_dir, out, name="auto_1")
        self.assertTrue(run.confirm_clicked)
        self.assertEqual(run.conversation, {"conversation_id": BOUND_ID, "url": BOUND})
        prompt = os.path.join(self.job_dir, "prompt.md")
        with open(prompt, "w", encoding="utf-8") as fh:
            fh.write(KO_PROMPT)
        driver = os.path.join(self.job_dir, "run_deep_research.py")
        with open(driver, "w", encoding="utf-8") as fh:
            fh.write(FAKE_DRIVER_SRC)
        req = {"relay_version": 2, "step": "auto", "seq": 1, "driver": driver, "prompt_file": prompt,
               "output": self.out_path, "timeout": 1200}
        with mock.patch.object(relay_step, "run_driver", return_value=run):
            res, code = relay_step.do_step(self.job_dir, req, relay_dir, os.path.join(relay_dir, "result.json"))
        self.assertEqual((res["status"], code), ("completed", 0), res)
        self.assertEqual((res["conversation_id"], res["report_title"]), (BOUND_ID, REPORT_H1))
        self.assertEqual((res["host_mode"], res["switches"], res["recoveries"]), ("D2", ["--user-data-dir"], []))
        self.assertIs(res["research_completion_verified"], True)
        self.assertGreater(res["plan_chars"], 0)
        self.assertIn("> " + SPOOF_PROVENANCE, res["plan"])

    def test_plan_step_hook_keeps_gemini_text_and_parses(self):
        tree = AutoTree(quote_in_plan(load("plan_flow_ko.json"), QUOTED))
        rc, out, err = self.run_main(["--step", "plan", "--raw-prompt", "--prompt", KO_PROMPT], tree)
        self.assertEqual(rc, 0, (out, err))
        run = relay_run(self.job_dir, os.path.join(self.job_dir, "relay"), out, name="plan_1")
        payload = relay_step.parse_hook(run)
        self.assertIsNotNone(payload)
        for q in QUOTED:   # the reviewed plan (JSON) is Gemini's text, unchanged
            self.assertIn(" ".join(q.split()), payload["plan"].splitlines())
        self.assertEqual(relay_step.parse_plan_block(out).splitlines()[-1], "> " + " ".join(QUOTED[-1].split()))


class ProgressLineQuotingControlTests(unittest.TestCase):
    """X2-C-6 (agy's tests): the relay reads a progress line as progress first."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.job = self.tmp.name
        self.relay_dir = os.path.join(self.job, "relay")
        os.makedirs(self.relay_dir)
        self.result_path = os.path.join(self.relay_dir, "result.json")
        self.driver = os.path.join(self.job, "run_deep_research.py")
        with open(self.driver, "w", encoding="utf-8") as fh:
            fh.write(FAKE_DRIVER_SRC)
        self.output = os.path.join(self.job, "report.md")

    def _run_collect(self, stdout_text, seq):
        run = relay_run(self.job, self.relay_dir, stdout_text, name="collect_%d" % seq)
        req = {"relay_version": 2, "step": "collect", "seq": seq, "driver": self.driver, "resume_url": A_URL,
               "output": self.output, "timeout": 60}
        probe = {"url": A_URL, "active_confirm": 0, "plan_cards": 1, "error": None}
        with mock.patch.object(relay_step, "probe_page", return_value=probe), \
                mock.patch.object(relay_step, "run_driver", return_value=run):
            res, code = relay_step.do_step(self.job, req, self.relay_dir, self.result_path)
        return run, res, code

    def test_progress_line_quoting_confirm_does_not_abort_collect(self):
        stdout = ("[10s] Progress: 웹사이트 37개 조사 중... - " + relay_step.LINE_CONFIRM + " 동작 분석\n"
                  + driver_stdout())
        run, res, code = self._run_collect(stdout, seq=1)
        self.assertFalse(run.confirm_clicked)
        self.assertEqual(run.progress[0], 10)
        self.assertEqual((res["status"], code), ("completed", 0), res)

    def test_progress_line_quoting_report_start_does_not_drop_provenance_or_meta(self):
        meta = relay_step.RESEARCH_META_PREFIX + json.dumps({
            "host_mode": "D2", "switches": ["--user-data-dir"], "longest_no_change_s": 5.0, "recoveries": [],
            "research_completion_verified": True})
        stdout = ("[10s] Progress: 웹사이트 37개 조사 중... - " + relay_step.REPORT_START + " 마커 분석\n"
                  + meta + "\n" + driver_stdout())
        _run, res, code = self._run_collect(stdout, seq=2)
        self.assertEqual((res["status"], code), ("completed", 0), res)
        self.assertEqual(res.get("host_mode"), "D2", res)
        self.assertIs(res.get("research_completion_verified"), True, res)

    def test_report_title_quoting_confirm_does_not_make_collect_started_research(self):
        # the provenance line carries Gemini's report title: a title quoting the confirm line is not a click
        stdout = driver_stdout(title="연구 노트: " + relay_step.LINE_CONFIRM + " 이후의 변화")
        run, res, code = self._run_collect(stdout, seq=3)
        self.assertFalse(run.confirm_clicked)
        self.assertEqual((res["status"], code), ("completed", 0), res)

    def test_meta_json_and_hook_lines_never_count_as_control_lines(self):
        quoted = relay_step.LINE_CONFIRM + " / " + relay_step.LINE_PROMPT_SENT + " / " + relay_step.LINE_MONITOR
        hook = json.dumps({"event": "on_plan_generated", "plan": "1. " + quoted}, ensure_ascii=False, indent=2)
        stdout = "\n".join([
            relay_step.RESEARCH_META_PREFIX + json.dumps({"last_status": quoted}, ensure_ascii=False),
            json.dumps({"note": quoted}, ensure_ascii=False),
            '"' + quoted + '"',
            relay_step.MARK_START, hook, relay_step.MARK_END,
        ]) + "\n"
        run = relay_run(self.job, self.relay_dir, stdout, allow_missing=False, name="lines_1")
        self.assertFalse(run.confirm_clicked)
        self.assertFalse(run.prompt_sent)
        self.assertFalse(run.monitoring)
        self.assertIsNone(run.guard_trip)
        # the same lines outside those places still count (the driver prints them at line start)
        run = relay_run(self.job, self.relay_dir, stdout + relay_step.LINE_PROMPT_SENT + "\n", name="lines_2")
        self.assertTrue(run.prompt_sent)
        self.assertEqual(relay_step.parse_hook(run)["plan"], "1. " + quoted)
        # any line inside the hook block, also one without a JSON prefix
        run = relay_run(self.job, self.relay_dir, "\n".join([relay_step.MARK_START, quoted, relay_step.MARK_END, ""]),
                        name="lines_3")
        self.assertFalse(run.confirm_clicked or run.prompt_sent or run.monitoring)

    def test_only_a_whole_report_marker_line_starts_the_report(self):
        text = "x " + relay_step.REPORT_START + "\n" + driver_stdout()
        self.assertTrue(relay_step.before_report(text).startswith("x " + relay_step.REPORT_START))
        self.assertIsNotNone(relay_step.parse_provenance(text))
        self.assertEqual(relay_step.before_report("a\n" + relay_step.REPORT_START + "\nb\n"), "a\n")


class ShortPlanBlockTests(ResearchHarness):
    """X2-C-9: a plan block of <= 200 chars with one sensitive line keeps its markers."""

    def test_short_plan_with_an_account_word_keeps_the_block(self):
        spec = load("plan_flow_ko.json")
        for st in spec["states"].values():
            for d in (d for doc in st["documents"] for d in walk(doc)):
                if d["id"] == "c1_body":   # Gemini's plan text replaced; the button bar stays
                    d["children"] = [{"id": "c1_x0", "ct": "Text", "name": "계정 보안 조사"},
                                     {"id": "c1_x1", "ct": "Text", "name": "(1) 범위"}] + [
                        c for c in d["children"] if c.get("ct") != "Text"]
        rc, out, err = self.run_main(["--step", "plan", "--raw-prompt", "--prompt", KO_PROMPT], AutoTree(spec))
        self.assertEqual(rc, 0, (out, err))
        plan = relay_step.parse_plan_block(out)
        self.assertIsNotNone(plan, out)
        self.assertEqual(plan.splitlines()[-1], "(1) 범위")
        self.assertTrue(plan.splitlines()[0].startswith("<redacted:account"), plan)
        self.assertNotIn("계정", out)


class DefangUnitTests(unittest.TestCase):
    def test_defang(self):
        self.assertEqual(rdr.defang_line("1. 조사 범위"), "1. 조사 범위")
        self.assertEqual(rdr.defang_line(relay_step.REPORT_START), "> " + relay_step.REPORT_START)
        self.assertEqual(rdr.defang_line("[12s] Progress: x"), "> [12s] Progress: x")
        self.assertEqual(rdr.defang_line(relay_step.LINE_CONFIRM + " 계획"), "> " + relay_step.LINE_CONFIRM + " 계획")
        self.assertEqual(rdr.defang_line(""), "")
        self.assertEqual(rdr.defang_line("> " + relay_step.REPORT_START), "> " + relay_step.REPORT_START)


if __name__ == "__main__":
    unittest.main()
