import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
# test_store_python.py - the Microsoft Store Python redirects files it creates under %LOCALAPPDATA% into its package's
# private folder, so nothing it writes there is visible to other processes.
# * deep_research.py recognises it, reports it in preflight and refuses every command that writes tool state.
# * the interpreter agy is told to run the relay with is never a Store Python while a better one is known, is the same
#   in both texts agy receives, and passes confine_hook.py's own decision function.
# Fakes only: no agy, driver, venv or app is started (agy_task.py runs with --dry-run, in this process).
import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

import deep_research as dr  # noqa: E402
from test_cli_uia import CliHarness  # noqa: E402

STORE_ALIAS = r"C:\Users\<name>\AppData\Local\Microsoft\WindowsApps\python.exe"
STORE_BASE = r"C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0"
DELEGATE = dr.DEFAULT_AGY_TASK.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, DELEGATE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class HelperTests(unittest.TestCase):
    def test_recognises_the_alias_the_real_path_and_a_venv_made_from_one(self):
        self.assertTrue(dr.is_store_python(STORE_ALIAS, STORE_ALIAS, STORE_BASE))
        self.assertTrue(dr.is_store_python(r"D:\v\Scripts\python.exe", r"D:\v\Scripts\python.exe", STORE_BASE))
        self.assertTrue(dr.is_store_python("c:/program files/windowsapps/x/python.exe"))
        self.assertTrue(dr.is_store_python("home = " + os.path.dirname(STORE_ALIAS) + "\nversion = 3.12.10\n"))

    def test_other_pythons_are_fine(self):
        for p in (r"C:\Python312\python.exe", r"D:\anaconda3\python.exe", r"D:\MyWindowsApps\python.exe", "", None):
            with self.subTest(p=p):
                self.assertFalse(dr.is_store_python(p, p, p))


class CommandTests(CliHarness):
    def run_store(self, argv, store=True):
        real_main = dr.main
        with mock.patch.object(dr, "main", lambda av, **kw: real_main(av, store_python=store, **kw)):
            return self.run_cli(argv, parts=self.parts(), runner=self.runner)

    def setUp(self):
        super().setUp()
        self.runner = mock.Mock(return_value=0)

    def test_preflight_reports_a_failed_check(self):
        self.make_venv()
        rc, res, _, _ = self.run_store(["preflight"])
        self.assertEqual(rc, 4)
        self.assertIn("STORE_PYTHON_UNSUPPORTED", res["codes"])
        self.assertEqual(res["checks"]["python"], {"ok": False, "code": "STORE_PYTHON_UNSUPPORTED"})
        _, res, _, _ = self.run_store(["preflight"], store=False)
        self.assertEqual(res["checks"]["python"], {"ok": True})
        self.assertNotIn("STORE_PYTHON_UNSUPPORTED", res["codes"])

    def test_state_writing_commands_refuse_before_anything_is_written_or_started(self):
        text = ["--prompt", "p", "--goal", "g"]
        for argv in (["setup", "--with-venv"], ["signin"], ["doctor"], ["app", "status"], ["app", "close"],
                     ["init", "--job", "j", *text], ["auto", "--job", "j", *text], ["plan", "--job", "j"],
                     ["edit", "--job", "j", "--feedback", "Add x"], ["collect", "--job", "j"],
                     ["approve", "--job", "j", "--reason", "r" * 30]):
            with self.subTest(argv=argv):
                out = io.StringIO()
                with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(io.StringIO()):
                    dr.main(argv, platform="win32", parts_factory=lambda a: self.fail("parts used"),
                            runner=self.runner, store_python=True)
                res = json.loads(out.getvalue())
                self.assertEqual((cm.exception.code, res["exit_code"], res["code"]), (3, 3, "STORE_PYTHON_UNSUPPORTED"))
                self.assertIn("python.org", res["hint"])
                self.assertIn("first on PATH", res["hint"])
                self.assertNotIn("full path", res["hint"])
        self.runner.assert_not_called()
        self.assertEqual(list(self.jobs.iterdir()), [])
        self.assertFalse((self.tmp / "target").exists())

    def make_store_venv(self):
        self.make_venv()
        self.assertTrue(dr.uia_check()["ok"])
        (self.venv / "pyvenv.cfg").write_text("home = " + STORE_BASE + "\n", encoding="utf-8")

    def assert_delete_hint(self, res):
        self.assertIn("delete", res["hint"])
        self.assertIn(str(self.venv), res["hint"])
        self.assertIn("setup --with-venv", res["hint"])

    def test_a_driver_venv_made_from_a_store_python_is_not_ok(self):
        self.make_store_venv()
        rc, res, _, _ = self.run_store(["preflight"], store=False)
        self.assertEqual(rc, 4)
        self.assertIn("UIA_UNAVAILABLE", res["codes"])
        self.assertFalse(res["checks"]["uia"]["ok"])
        self.assert_delete_hint(res["checks"]["uia"])
        self.assertTrue(any("delete" in w for w in res["warnings"]))
        out = io.StringIO()   # a job step
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()):
            dr.driver_python()
        res = json.loads(out.getvalue())
        self.assertEqual((cm.exception.code, res["code"]), (3, "UIA_UNAVAILABLE"))
        self.assert_delete_hint(res)

    def test_doctor_and_signin_do_not_rerun_in_such_a_venv(self):
        self.make_store_venv()
        for cmd in ("doctor", "signin"):
            with self.subTest(cmd=cmd), mock.patch.object(dr.gemini_host, "refuse_in_sandbox"), \
                    mock.patch.object(dr, "comtypes_pinned", return_value=False), \
                    mock.patch.object(dr, "default_cli_parts", side_effect=AssertionError("parts used")):
                rc, res, _, _ = self.run_cli([cmd], runner=self.runner)
                self.assertEqual((rc, res["code"]), (3, "UIA_UNAVAILABLE"))
                self.assert_delete_hint(res)
        self.runner.assert_not_called()

    def test_read_only_commands_still_work(self):
        rc, _, _, _ = self.run_store(["compose-prompt", "--objective", "x"])
        self.assertEqual(rc, 0)

    def test_other_platforms_keep_their_own_refusal(self):
        rc = dr.main(["doctor"], platform="linux", store_python=True)
        self.assertEqual(rc, 4)


class RelayInterpreterTests(unittest.TestCase):
    """What agy is told to run, checked by the hook that will judge it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(os.path.realpath(tmp.name))
        self.job = self.base / "job"
        self.job.mkdir()
        self.skill = self.base / "skill"
        (self.skill / "scripts").mkdir(parents=True)
        (self.skill / "scripts" / "relay_step.py").write_text("# stub\n", encoding="utf-8")
        env = mock.patch.dict(os.environ, {"AGY_TASK": str(DELEGATE / "agy_task.py")})
        env.start()
        self.addCleanup(env.stop)

    def texts(self, executable, on_path, template=True):
        """(task text of deep_research.py, whole prompt of agy_task.py) with this interpreter and PATH `python`."""
        with mock.patch.object(sys, "executable", executable), mock.patch("shutil.which", return_value=on_path), \
                mock.patch.object(dr, "RELAY_TASK_TEMPLATE", dr.RELAY_TASK_TEMPLATE if template else self.base / "no"):
            task = dr.build_relay_task_prompt("plan", 1, self.job, self.skill, dr.relay_python())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                load("agy_task").main(["--agy-bin", "agy", "run", "--deep-research", "--dr-skill-dir", str(self.skill),
                                       "-w", str(self.job), "-t", task, "--dry-run"])
        return task, json.loads(out.getvalue())["prompt"]

    def commands(self, text):
        return [m.strip(" `") for m in re.findall(r'^.*?((?:"[^"\n]*"|[^\s"`]+) "[^"\n]*relay_step\.py" --job "[^"\n]*")',
                                                  text, re.M)]

    def check(self, executable, on_path, interpreter):
        hook = load("confine_hook")
        for template in (True, False):
            task, prompt = self.texts(executable, on_path, template)
            cmds = self.commands(prompt)
            self.assertEqual(len(cmds), 2, prompt)   # the frame's and the task's
            self.assertEqual(len(set(cmds)), 1, cmds)
            self.assertIn(cmds[0], task)
            self.assertTrue(cmds[0].startswith(interpreter + " "), cmds[0])
            with mock.patch.object(sys, "executable", executable):   # the hook runs under the same interpreter
                dec, reason, _, _ = hook.decide({"toolCall": {"name": "run_command", "args": {
                    "CommandLine": cmds[0], "Cwd": str(self.job)}}}, str(self.job), mode="deep-research",
                    dr_dir=str(self.skill))
            self.assertEqual((dec, reason), ("ask", ""), cmds[0])

    def test_store_or_missing_python_on_path_names_the_literal_interpreter(self):
        for on_path in (STORE_ALIAS, None):
            with self.subTest(on_path=on_path):
                self.check(r"D:\anaconda3\python.exe", on_path, r"D:\anaconda3\python.exe")

    def test_a_normal_python_on_path_keeps_the_bare_name(self):
        self.check(r"D:\anaconda3\python.exe", r"C:\Python312\python.exe", "python")

    def test_a_venv_made_from_a_store_python_counts_as_one(self):
        py = self.base / "venv" / "Scripts" / "python.exe"
        py.parent.mkdir(parents=True)
        py.write_bytes(b"")
        (py.parent.parent / "pyvenv.cfg").write_text("home = " + STORE_BASE + "\nversion = 3.12.10\n", encoding="utf-8")
        self.check(r"D:\anaconda3\python.exe", str(py), r"D:\anaconda3\python.exe")

    def test_a_path_the_hook_refuses_stops_before_agy(self):
        # no shell agy may use runs a quoted path as it stands: whitespace is refused like the hook's characters
        for exe in (r"D:\Program Files\Python312\python.exe", r"D:\Program Files (x86)\Python\python.exe", r"D:\a&b\python.exe", r"D:\É\python.exe", ""):
            with self.subTest(exe=exe), mock.patch.object(sys, "executable", exe), \
                    mock.patch("shutil.which", return_value=STORE_ALIAS):
                for call in (dr.relay_python,
                             lambda: load("agy_task").main(["--agy-bin", "agy", "run", "--deep-research", "-w",
                                                            str(self.job), "-t", "x"])):
                    out = io.StringIO()
                    with self.assertRaises(SystemExit) as cm, contextlib.redirect_stdout(out), \
                            contextlib.redirect_stderr(io.StringIO()):
                        call()
                    res = json.loads(out.getvalue())
                    self.assertEqual((cm.exception.code, res["code"]), (3, "RELAY_PYTHON_UNUSABLE"))
                    self.assertIn("first on PATH", res["hint"])
                    self.assertIn("app execution alias", res["hint"])
        self.assertEqual(list(self.job.iterdir()), [])   # nothing written

    def test_job_steps_check_the_relay_interpreter_before_the_job_is_touched(self):
        ok = {"ok": True, "venv": str(self.base / "venv")}
        with mock.patch.object(dr, "uia_check", return_value=ok), \
                mock.patch.object(dr, "relay_python", side_effect=SystemExit(3)) as rp:
            with self.assertRaises(SystemExit):
                dr.driver_python()
        rp.assert_called_once()

    def test_forbidden_characters_cover_the_hooks(self):
        self.assertLessEqual(load("confine_hook").DR_FORBIDDEN_CHARS, set(load("agy_task").HOOK_FORBIDDEN))


if __name__ == "__main__":
    unittest.main()
