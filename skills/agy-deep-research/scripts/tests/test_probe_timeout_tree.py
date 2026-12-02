import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_probe_timeout_tree.py - the 45 s probe bound holds when the interpreter is a redirector (venv python.exe) that
# starts the real interpreter as a child: on timeout the whole tree is killed and probe_page returns promptly.
# Fakes only: subprocess.Popen is a fake, nothing is started.
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import relay_step  # noqa: E402
import run_deep_research as rdr  # noqa: E402


class StubbornPopen:
    """The redirector's child keeps the pipes open until it has been killed `needs` times."""
    instances = []

    def __init__(self, argv, **kw):
        self.argv, self.kw, self.pid, self.kills, self.returncode = argv, kw, 4242, 0, None
        self.needs = 2
        StubbornPopen.instances.append(self)

    def communicate(self, timeout=None):
        if self.kills < self.needs:
            raise subprocess.TimeoutExpired(self.argv, timeout)   # never blocks: the fake only reports the bound
        self.returncode = -9
        return "", ""

    def kill(self):
        self.kills += 1


class ProbeTimeoutKillsTheTreeTests(unittest.TestCase):
    def setUp(self):
        StubbornPopen.instances = []

    def probe(self):
        req = {"resume_url": "https://gemini.google.com/app/abc", "driver": rdr.__file__}
        with mock.patch.object(relay_step.subprocess, "Popen", StubbornPopen), \
                mock.patch.object(relay_step.os, "killpg", create=True), \
                mock.patch.object(relay_step.subprocess, "run") as taskkill:
            t0 = time.time()
            res = relay_step.probe_page(req, sys.executable, timeout=0.01)
        return res, time.time() - t0, taskkill

    def test_timeout_returns_an_error_promptly_after_killing_the_tree_twice(self):
        res, took, _ = self.probe()
        self.assertLess(took, 5)
        self.assertIn("error", res, res)
        proc, = StubbornPopen.instances
        self.assertEqual(proc.kills, 2)   # kill_tree ran again because the child ignored the first kill

    def test_a_clean_timeout_kills_once(self):
        StubbornPopen.needs = 1
        orig = StubbornPopen.__init__

        def init(self, argv, **kw):
            orig(self, argv, **kw)
            self.needs = 1
        with mock.patch.object(StubbornPopen, "__init__", init):
            res, _, _ = self.probe()
        self.assertIn("error", res)
        self.assertEqual(StubbornPopen.instances[0].kills, 1)


if __name__ == "__main__":
    unittest.main()
