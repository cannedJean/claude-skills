import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_collect_research_started.py - X2-C-1: the relay's collect gate (COLLECT_WOULD_START) must not rest on the
# plan card's start button alone. The driver probe reports `research_started` (research statuses, thought titles or
# the done phrase after the newest plan-control turn), and collect refuses only a pending plan: start enabled AND no
# research signal. The research fixture models `연구 시작` as still enabled during and after the research; the live
# enabled state after the Invoke is unmeasured (the S8 dump only shows the button is still present), so the gate must
# not depend on it. Fakes only: the probe runs the real driver in-process on a FakeTree, run_driver is mocked.
import contextlib
import io
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import relay_step  # noqa: E402
import run_deep_research as rdr  # noqa: E402
from test_conversation_identity import FAKE_DRIVER_SRC, driver_stdout, make_run  # noqa: E402
from test_driver_research import BOUND, BOUND_ID, REPORT_H1, ResearchHarness, research  # noqa: E402


def acts(tree):
    return [a for a in tree.actions if a[0] == "act"]


class CollectGateResearchStartedTests(ResearchHarness):
    """The fixture models plan_start as enabled while the research runs and after it finished (unmeasured live)."""

    def setUp(self):
        super().setUp()
        self.driver = os.path.join(self.job_dir, "run_deep_research.py")
        with open(self.driver, "w", encoding="utf-8") as fh:
            fh.write(FAKE_DRIVER_SRC + '# "--job-dir"\n')
        self.relay_dir = os.path.join(self.job_dir, "relay")
        self.result_path = os.path.join(self.relay_dir, "result.json")

    def collect(self, state, seq):
        if os.path.exists(self.result_path):
            os.remove(self.result_path)
        tree = self.tree(research(state))
        factory = self.factory_for(tree)
        probes = []

        def inproc_probe(argv, **_kw):
            i = argv.index(self.driver) + 1   # <python> -I -X utf8 <driver> --step probe ...
            self.assertEqual(argv[1:i - 1], list(relay_step.ISOLATION_FLAGS))
            self.assertEqual(argv[i:i + 2], ["--step", "probe"])
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = rdr.main(argv[i:], driver_factory=factory)
            probes.append(out.getvalue())
            return subprocess.CompletedProcess(argv, rc, out.getvalue(), err.getvalue())

        req = {"relay_version": 2, "step": "collect", "seq": seq, "driver": self.driver, "resume_url": BOUND,
               "output": self.out_path, "timeout": 1200}
        fake_run = make_run(driver_stdout(provenance_id=BOUND_ID, title=REPORT_H1))
        with mock.patch.object(relay_step.subprocess, "run", side_effect=inproc_probe), \
                mock.patch.object(relay_step, "run_driver", return_value=fake_run) as p_run:
            res, code = relay_step.do_step(self.job_dir, req, self.relay_dir, self.result_path)
        self.assertEqual(acts(tree), [])   # the probe is read-only
        return res, code, p_run, probes

    def test_collect_proceeds_on_a_running_or_completed_research_with_an_enabled_start(self):
        for seq, state in ((2, "r05"), (3, "complete_chip")):
            with self.subTest(state=state):
                res, code, p_run, _ = self.collect(state, seq)
                self.assertNotEqual(res.get("code"), "COLLECT_WOULD_START", res)
                self.assertEqual((res["status"], code), ("completed", 0), res)
                p_run.assert_called_once()
                self.assertIs(res["probe"]["research_started"], True)

    def test_a_pending_card_without_a_research_signal_is_still_refused(self):
        res, code, p_run, probes = self.collect("card", 4)
        self.assertEqual((res["status"], res["code"], code), ("error", "COLLECT_WOULD_START", 2), res)
        p_run.assert_not_called()
        self.assertIs(res["probe"]["research_started"], False)
        self.assertIn('"research_started": false', probes[0])


class ProbePageContractTests(unittest.TestCase):
    URL = "https://gemini.google.com/app/abc"

    def probe(self, stdout):
        req = {"resume_url": self.URL, "driver": rdr.__file__}
        done = subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")
        with mock.patch.object(relay_step.subprocess, "run", return_value=done):
            return relay_step.probe_page(req, sys.executable)

    def test_research_started_must_be_a_bool_when_present(self):
        for bad in ('"yes"', "1", "null"):
            with self.subTest(value=bad):
                info = self.probe('{"start_enabled": true, "plan_cards": 1, "research_started": %s, "url": "%s"}\n'
                                  % (bad, self.URL))
                self.assertIn("error", info)
                self.assertIn("research_started", info["error"])

    def test_a_driver_without_the_field_reads_as_not_started(self):
        info = self.probe('{"start_enabled": true, "plan_cards": 1, "url": "%s"}\n' % self.URL)
        self.assertNotIn("error", info)
        self.assertIs(info["research_started"], False)
        self.assertEqual(info["active_confirm"], 1)

    def test_collect_gate_uses_both_fields(self):
        cases = ((True, False, True), (True, True, False), (False, False, False), (False, True, False))
        for start, started, refused in cases:
            with self.subTest(start_enabled=start, research_started=started):
                info = {"start_enabled": start, "research_started": started}
                self.assertIs(relay_step.collect_would_start(info), refused)


if __name__ == "__main__":
    unittest.main()
