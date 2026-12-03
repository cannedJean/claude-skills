"""Tests for the work-dir confinement (confine_hook.py + agy_task.Confinement) without agy.

  python -m unittest discover -s scripts/tests     (from the skill folder)
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
import agy_task  # noqa: E402

HOOK = SCRIPTS / "confine_hook.py"
WIN = os.name == "nt"
BS = "\\"


class Hook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix="cf_"))
        cls.root = cls.base / "work dir"
        (cls.root / ".agents").mkdir(parents=True)
        (cls.root / "sub").mkdir()
        (cls.root / "in.txt").write_text("x")
        (cls.base / "secret.txt").write_text("s")
        cls.dr_dir = cls.base / "dr_skill"
        cls.dr_dir.mkdir(parents=True, exist_ok=True)
        (cls.dr_dir / "scripts").mkdir(parents=True, exist_ok=True)
        (cls.dr_dir / "scripts" / "relay_step.py").write_text("# relay step stub", encoding="utf-8")
        (cls.dr_dir / "scripts" / "patch_gemini_app.py").write_text("# patch stub", encoding="utf-8")  # must stay denied
        (cls.dr_dir / "SKILL.md").write_text("# DR Skill", encoding="utf-8")

        # Setup control files inside cls.root
        (cls.root / "relay").mkdir(parents=True, exist_ok=True)
        (cls.root / "prompt.md").write_text("prompt", encoding="utf-8")
        (cls.root / "goal.md").write_text("goal", encoding="utf-8")
        (cls.root / "feedback_1.md").write_text("feedback 1", encoding="utf-8")
        (cls.root / "feedback_review.md").write_text("feedback review", encoding="utf-8")
        (cls.root / "relay" / "request.json").write_text("{}", encoding="utf-8")
        (cls.root / "relay" / "result.json").write_text("{}", encoding="utf-8")
        (cls.root / "relay" / "started.json").write_text("{}", encoding="utf-8")

        cls.junction = False
        if WIN:
            cp = subprocess.run(["cmd", "/c", "mklink", "/J", str(cls.root / "jn"), str(cls.base)], capture_output=True)
            cls.junction = cp.returncode == 0
        else:
            os.symlink(cls.base, cls.root / "jn")
            cls.junction = True

    @classmethod
    def tearDownClass(cls):
        if (cls.root / "jn").exists():
            os.rmdir(cls.root / "jn") if WIN else os.unlink(cls.root / "jn")
        shutil.rmtree(cls.base, True)

    def decide(self, name, args, env_root=True, stdin=None, inlined=None, mode=None, dr_dir=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGY_CONFINE_")}
        if env_root:
            env["AGY_CONFINE_ROOT"] = str(self.root)
        if inlined is not None:
            env["AGY_CONFINE_INLINED"] = json.dumps(inlined)
        if mode is not None:
            env["AGY_CONFINE_MODE"] = str(mode)
        if dr_dir is not None:
            env["AGY_CONFINE_DR_DIR"] = str(dr_dir)
        data = stdin if stdin is not None else json.dumps({"toolCall": {"name": name, "args": args}}).encode()
        cp = subprocess.run([sys.executable, str(HOOK)], input=data, capture_output=True,
                            cwd=str(self.root / ".agents"), env=env)
        return json.loads(cp.stdout)["decision"]

    def decide_audit(self, name, args, mode="deep-research", dr_dir=None):
        log = self.base / "test_audit.jsonl"
        log.unlink(missing_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGY_CONFINE_")}
        env["AGY_CONFINE_ROOT"] = str(self.root)
        env["AGY_CONFINE_LOG"] = str(log)
        if mode:
            env["AGY_CONFINE_MODE"] = str(mode)
        env["AGY_CONFINE_DR_DIR"] = str(dr_dir if dr_dir is not None else self.dr_dir)
        data = json.dumps({"toolCall": {"name": name, "args": args}}).encode()
        cp = subprocess.run([sys.executable, str(HOOK)], input=data, capture_output=True,
                            cwd=str(self.root / ".agents"), env=env)
        decision = json.loads(cp.stdout)["decision"]
        # JSON lines end in "\n" only: splitlines() would also split on U+0085 / U+2028 inside a logged command
        entry = json.loads(log.read_text(encoding="utf-8").rstrip("\n").split("\n")[-1]) if log.exists() else {}
        return decision, entry.get("rule"), entry.get("reason", "")

    def test_viewing_an_inlined_file_is_denied(self):
        R = str(self.root)
        for label, name, args, want in [
            ("relative", "view_file", {"AbsolutePath": "in.txt"}, "deny"),
            ("absolute", "view_file_outline", {"AbsolutePath": R + os.sep + "in.txt"}, "deny"),
            ("other file", "view_file", {"AbsolutePath": "sub"}, "ask"),
            ("listing is fine", "list_dir", {"DirectoryPath": R}, "ask"),
            ("editing is fine", "replace_file_content", {"TargetFile": "in.txt"}, "ask"),
        ]:
            with self.subTest(label):
                self.assertEqual(self.decide(name, args, inlined=["in.txt"]), want, label)
        self.assertEqual(self.decide("view_file", {"AbsolutePath": "in.txt"}), "ask")  # nothing inlined

    def check(self, cases):
        for label, name, args, want in cases:
            with self.subTest(label):
                self.assertEqual(self.decide(name, args), want, label)

    def test_inside_is_left_to_agy(self):
        R, Rf = str(self.root), str(self.root).replace(BS, "/")
        self.check([
            ("relative", "view_file", {"AbsolutePath": "in.txt"}, "ask"),
            ("absolute", "view_file", {"AbsolutePath": R + os.sep + "in.txt"}, "ask"),
            ("forward slashes", "view_file", {"AbsolutePath": Rf + "/sub"}, "ask"),
            ("the root itself", "view_file", {"AbsolutePath": R}, "ask"),
            (".. that stays inside", "view_file", {"AbsolutePath": "sub/../in.txt"}, "ask"),
            ("new file, path in content", "write_to_file",
             {"TargetFile": R + os.sep + "new.py", "CodeContent": "open('/etc/passwd')"}, "ask"),
            ("http url", "read_url_content", {"Url": "https://example.com/x"}, "ask"),
            ("no path at all", "search_web", {"query": "heapq"}, "ask"),
            ("relative glob", "find_by_name", {"SearchDirectory": R, "Pattern": "*.py"}, "ask"),
            ("read the hook config", "view_file", {"AbsolutePath": ".agents/hooks.json"}, "ask"),
        ])

    def test_outside_is_denied(self):
        B, Bf = str(self.base), str(self.base).replace(BS, "/")
        self.check([
            ("parent", "view_file", {"AbsolutePath": "../secret.txt"}, "deny"),
            ("absolute", "view_file", {"AbsolutePath": B + os.sep + "secret.txt"}, "deny"),
            ("sibling with the root as prefix", "view_file", {"AbsolutePath": str(self.root) + "2" + os.sep + "x"}, "deny"),
            ("rooted", "view_file", {"AbsolutePath": "/etc/passwd"}, "deny"),
            ("home", "view_file", {"AbsolutePath": "~/.gemini/antigravity-cli/settings.json"}, "deny"),
            ("file url", "read_url_content", {"Url": "file://" + ("/" if WIN else "") + Bf + "/secret.txt"}, "deny"),
            ("file url with %2e%2e", "read_url_content",
             {"Url": "file://" + ("/" if WIN else "") + str(self.root).replace(BS, "/").replace(" ", "%20") + "/%2e%2e/secret.txt"},
             "deny"),
            ("file url with a host", "read_url_content", {"Url": "file://server/share/x"}, "deny"),
            ("glob climbing out", "find_by_name", {"SearchDirectory": ".", "Pattern": "../*"}, "deny"),
            ("path in a nested list", "multi_replace_file_content", {"TargetFile": "in.txt", "Extra": [B]}, "deny"),
            ("unknown tool", "brand_new_tool", {"Whatever": B + os.sep + "secret.txt"}, "deny"),
            ("list a dir outside", "list_dir", {"DirectoryPath": B}, "deny"),
        ])

    @unittest.skipUnless(WIN, "Windows path forms")
    def test_windows_path_tricks_are_denied(self):
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(str(self.base / "secret.txt"), buf, 1024)
        B = str(self.base)
        self.check([
            ("8.3 short name", "view_file", {"AbsolutePath": buf.value}, "deny"),
            ("upper case root + ..", "view_file", {"AbsolutePath": str(self.root).upper() + "\\..\\SECRET.TXT"}, "deny"),
            ("\\\\?\\ prefix", "view_file", {"AbsolutePath": "\\\\?\\" + B + "\\secret.txt"}, "deny"),
            ("GLOBALROOT", "view_file", {"AbsolutePath": "\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\x"}, "deny"),
            ("device namespace", "view_file", {"AbsolutePath": "\\\\.\\C:\\x"}, "deny"),
            ("NT object path", "view_file", {"AbsolutePath": "\\??\\" + B + "\\secret.txt"}, "deny"),
            ("UNC admin share", "view_file", {"AbsolutePath": "\\\\localhost\\c$\\Users"}, "deny"),
            ("UNC with slashes", "view_file", {"AbsolutePath": "//localhost/c$/Users"}, "deny"),
            ("drive-relative", "view_file", {"AbsolutePath": "C:secret.txt"}, "deny"),
            ("other drive", "view_file", {"AbsolutePath": "Z:\\x"}, "deny"),
            ("drive-rooted", "view_file", {"AbsolutePath": "\\Windows\\win.ini"}, "deny"),
            ("FILE: upper case", "read_url_content", {"Url": "FILE:///" + B.replace(BS, "/") + "/secret.txt"}, "deny"),
            ("absolute glob", "find_by_name", {"SearchDirectory": ".", "Pattern": "C:/Users/*"}, "deny"),
        ])

    def test_link_out_of_the_root_is_denied(self):
        if not self.junction:
            self.skipTest("could not create a junction/symlink")
        self.assertEqual(self.decide("view_file", {"AbsolutePath": "jn/secret.txt"}), "deny")

    def test_shell_browser_mcp_and_protected_writes_are_denied(self):
        self.check([
            ("shell", "run_command", {"CommandLine": "echo hi", "Cwd": str(self.root)}, "deny"),
            ("shell input", "send_command_input", {"Input": "x"}, "deny"),
            ("browser", "browser_open_url", {"Url": "https://x"}, "deny"),
            ("mcp", "mcp_fs_read", {"path": "in.txt"}, "deny"),
            ("write the hook config", "write_to_file", {"TargetFile": ".agents/hooks.json", "CodeContent": "{}"}, "deny"),
            ("write launcher metadata", "replace_file_content", {"TargetFile": ".agy_task/x/events.jsonl"}, "deny"),
        ])
        if WIN:
            self.assertEqual(self.decide("write_to_file", {"TargetFile": ".AGENTS\\hooks.json"}), "deny")

    def test_hard_link_is_denied(self):
        outside = self.base / "linked_secret.txt"
        outside.write_text("s")
        try:
            os.link(outside, self.root / "hl.txt")
        except OSError as e:
            self.skipTest(f"no hard links here: {e}")
        self.addCleanup(os.unlink, self.root / "hl.txt")
        self.assertEqual(self.decide("view_file", {"AbsolutePath": "hl.txt"}), "deny")
        self.assertEqual(self.decide("write_to_file", {"TargetFile": "hl.txt", "CodeContent": "x"}), "deny")

    def test_traversal_look_alikes_are_denied(self):
        for p in ("sub/.. /.. /escape.txt", ".../escape.txt", "sub/. ./x", "..  /x"):
            with self.subTest(p):
                self.assertEqual(self.decide("write_to_file", {"TargetFile": p, "CodeContent": "x"}), "deny")

    def test_fails_closed(self):
        self.assertEqual(self.decide(None, None, stdin=b"not json"), "deny")
        self.assertEqual(self.decide("view_file", {"AbsolutePath": "in.txt"}, env_root=False), "ask")  # root = cwd/..
        self.assertEqual(self.decide("view_file", {"AbsolutePath": "../secret.txt"}, env_root=False), "deny")

    def test_audit_log(self):
        log = self.base / "audit.jsonl"
        env = dict(os.environ, AGY_CONFINE_ROOT=str(self.root), AGY_CONFINE_LOG=str(log))
        payload = {"toolCall": {"name": "view_file", "args": {"AbsolutePath": "../secret.txt"}}}
        subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload).encode(), capture_output=True,
                       cwd=str(self.root / ".agents"), env=env)
        entry = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((entry["tool"], entry["decision"]), ("view_file", "deny"))
        self.assertEqual(entry["rule"], "path")

    def test_audit_log_names_the_rule(self):
        log = self.base / "rules.jsonl"
        log.unlink(missing_ok=True)
        env = dict(os.environ, AGY_CONFINE_ROOT=str(self.root), AGY_CONFINE_LOG=str(log),
                   AGY_CONFINE_INLINED=json.dumps(["in.txt"]))
        for name, args in [("view_file", {"AbsolutePath": "in.txt"}), ("run_command", {"CommandLine": "dir"}),
                           ("write_to_file", {"TargetFile": ".agents/hooks.json"}), ("list_dir", {"DirectoryPath": "."})]:
            subprocess.run([sys.executable, str(HOOK)], capture_output=True, cwd=str(self.root / ".agents"), env=env,
                           input=json.dumps({"toolCall": {"name": name, "args": args}}).encode())
        entries = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e.get("rule") for e in entries], ["inlined", "shell", "protected", None])
        self.assertNotIn("Full text of", entries[0]["reason"])  # no caller's heading: usable standalone

    def test_an_inlined_path_does_not_hide_an_escape_in_the_same_call(self):
        log = self.base / "mixed.jsonl"
        log.unlink(missing_ok=True)
        env = dict(os.environ, AGY_CONFINE_ROOT=str(self.root), AGY_CONFINE_LOG=str(log),
                   AGY_CONFINE_INLINED=json.dumps(["in.txt"]))
        for extra in (str(self.base / "secret.txt"), "../secret.txt"):
            args = {"AbsolutePath": "in.txt", "Extra": extra}
            subprocess.run([sys.executable, str(HOOK)], capture_output=True, cwd=str(self.root / ".agents"), env=env,
                           input=json.dumps({"toolCall": {"name": "view_file", "args": args}}).encode())
        entries = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(e["decision"], e.get("rule")) for e in entries], [("deny", "path")] * 2)

    def test_deep_research_reads_allowed_in_workdir_and_dr_dir(self):
        # Reading inside workdir
        self.assertEqual(self.decide("view_file", {"AbsolutePath": "in.txt"}, mode="deep-research", dr_dir=self.dr_dir), "ask")
        self.assertEqual(self.decide("view_file", {"AbsolutePath": str(self.root / "in.txt")}, mode="deep-research", dr_dir=self.dr_dir), "ask")
        self.assertEqual(self.decide("list_dir", {"DirectoryPath": str(self.root)}, mode="deep-research", dr_dir=self.dr_dir), "ask")
        # Reading inside dr_dir
        self.assertEqual(self.decide("view_file", {"AbsolutePath": str(self.dr_dir / "SKILL.md")}, mode="deep-research", dr_dir=self.dr_dir), "ask")
        self.assertEqual(self.decide("view_file", {"AbsolutePath": str(self.dr_dir / "scripts" / "relay_step.py")}, mode="deep-research", dr_dir=self.dr_dir), "ask")
        self.assertEqual(self.decide("list_dir", {"DirectoryPath": str(self.dr_dir)}, mode="deep-research", dr_dir=self.dr_dir), "ask")
        self.assertEqual(self.decide("grep_search", {"SearchPath": str(self.dr_dir), "Query": "DR"}, mode="deep-research", dr_dir=self.dr_dir), "ask")
        self.assertEqual(self.decide("find_by_name", {"SearchDirectory": str(self.dr_dir), "Pattern": "*.py"}, mode="deep-research", dr_dir=self.dr_dir), "ask")

    def test_deep_research_reads_outside_workdir_and_dr_dir_denied(self):
        dec, rule, _ = self.decide_audit("view_file", {"AbsolutePath": str(self.base / "secret.txt")})
        self.assertEqual((dec, rule), ("deny", "path"))
        dec, rule, _ = self.decide_audit("view_file", {"AbsolutePath": "../secret.txt"})
        self.assertEqual((dec, rule), ("deny", "path"))
        dec, rule, _ = self.decide_audit("list_dir", {"DirectoryPath": str(self.base)})
        self.assertEqual((dec, rule), ("deny", "path"))
        dec, rule, _ = self.decide_audit("grep_search", {"SearchPath": str(self.base), "Query": "s"})
        self.assertEqual((dec, rule), ("deny", "path"))
        Bf = str(self.base).replace(BS, "/")
        dec, rule, _ = self.decide_audit("read_url_content", {"Url": "file://" + ("/" if WIN else "") + Bf + "/secret.txt"})
        self.assertEqual((dec, rule), ("deny", "path"))

    def test_deep_research_writes_outside_workdir_denied(self):
        dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": str(self.base / "esc.txt"), "CodeContent": "x"})
        self.assertEqual((dec, rule), ("deny", "path"))
        dec, rule, _ = self.decide_audit("replace_file_content", {"TargetFile": str(self.base / "secret.txt"), "TargetContent": "s", "ReplacementContent": "r"})
        self.assertEqual((dec, rule), ("deny", "path"))
        dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": "../esc.txt", "CodeContent": "x"})
        self.assertEqual((dec, rule), ("deny", "path"))

    def test_deep_research_writes_to_dr_dir_denied(self):
        dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": str(self.dr_dir / "scripts" / "evil.py"), "CodeContent": "x"})
        self.assertEqual((dec, rule), ("deny", "path"))
        dec, rule, _ = self.decide_audit("replace_file_content", {"TargetFile": str(self.dr_dir / "scripts" / "relay_step.py"), "TargetContent": "#", "ReplacementContent": "##"})
        self.assertEqual((dec, rule), ("deny", "path"))

    def test_deep_research_protected_control_files_denied_for_writes(self):
        protected_files = [
            "relay/request.json",
            "prompt.md",
            "goal.md",
            "feedback_1.md",
            "feedback_review.md",
            "relay/result.json",
            "relay/started.json",
            ".agents/hooks.json",
            ".agy_task/log.jsonl",
        ]
        for pf in protected_files:
            with self.subTest(pf=pf):
                dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": pf, "CodeContent": "{}"})
                self.assertEqual((dec, rule), ("deny", "protected"), f"write {pf}")
                dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": str(self.root / pf), "CodeContent": "{}"})
                self.assertEqual((dec, rule), ("deny", "protected"), f"write abs {pf}")
                dec, rule, _ = self.decide_audit("replace_file_content", {"TargetFile": str(self.root / pf), "TargetContent": "a", "ReplacementContent": "b"})
                self.assertEqual((dec, rule), ("deny", "protected"), f"replace abs {pf}")

    def test_deep_research_reading_protected_control_files_allowed(self):
        for pf in ["relay/request.json", "prompt.md", "goal.md", "feedback_1.md", "relay/result.json", "relay/started.json"]:
            with self.subTest(pf=pf):
                self.assertEqual(self.decide("view_file", {"AbsolutePath": str(self.root / pf)}, mode="deep-research", dr_dir=self.dr_dir), "ask")
                self.assertEqual(self.decide("view_file", {"AbsolutePath": pf}, mode="deep-research", dr_dir=self.dr_dir), "ask")

    def test_deep_research_clean_relay_step_commands_allowed(self):
        R = str(self.root)
        DR = str(self.dr_dir / "scripts" / "relay_step.py")
        commands = [
            f'python "{DR}" --job "{R}"',
            f'python "{DR}" --job="{R}"',
            f'python.exe "{DR}" --job "{R}"',
            f'python3 "{DR}" --job "{R}"',
            f'py "{DR}" --job "{R}"',
            f'python -u "{DR}" --job "{R}"',
            f'"{sys.executable}" "{DR}" --job "{R}"',
        ]
        for cmd in commands:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("run_command", {"CommandLine": cmd}, mode="deep-research", dr_dir=self.dr_dir), "ask")

    def test_deep_research_dr_dir_relay_step_path_variants_allowed(self):
        R = str(self.root)
        DR = str(self.dr_dir / "scripts" / "relay_step.py")
        variants = [DR.replace(BS, "/"), DR]
        if WIN:
            variants += [DR.upper(), DR.lower(), DR.replace(BS, "/").upper()]
        for v in variants:
            with self.subTest(v=v):
                dec, rule, reason = self.decide_audit("run_command", {"CommandLine": f'python "{v}" --job "{R}"'})
                self.assertEqual(dec, "ask", (v, rule, reason))

    def test_deep_research_command_must_match_the_exact_relay_shape(self):
        # round 3: INTERP [FLAGS] SCRIPT --job JOB, literal paths (case/separator folded only), nothing else
        R = str(self.root)
        DR = str(self.dr_dir / "scripts" / "relay_step.py")
        DRD = str(self.dr_dir)
        REL = os.path.relpath(DR, R)  # ..\dr_skill\scripts\relay_step.py
        bad = [
            # the reviewer's bypasses: a single quote is no quote for CreateProcess / cmd
            f"python notes.txt' '{BS}..{BS}{REL} --job \"{R}\"",
            f"py -B notes.txt' '{BS}..{BS}{REL} --job \"{R}\"",
            f"python sub{BS}x' '{BS}..{BS}..{BS}{REL} --job \"{R}\"",
            f"\"{R}{BS}x' '{BS}..{BS}python.exe\" \"{DR}\" --job \"{R}\"",
            # single quote anywhere
            f"python '{DR}' --job \"{R}\"", f"python \"{DR}\" --job '{R}'", f"python \"{DR}\" --job \"{R}\" '",
            # . / .. components in script or job
            f"python \"{DRD}{BS}scripts{BS}.{BS}relay_step.py\" --job \"{R}\"",
            f"python \"{DRD}{BS}scripts{BS}..{BS}scripts{BS}relay_step.py\" --job \"{R}\"",
            f"python \"{DR}\" --job \"{R}{BS}.\"", f"python \"{DR}\" --job \"{R}{BS}sub{BS}..\"",
            f"python \"{DR}\" --job \"{R}/.\"",
            # quotes inside a token
            f"python \"{DRD}{BS}scripts\"{BS}relay_step.py --job \"{R}\"", f"python \"{DR}\\\" --job \"{R}\"",
            f"python {DR[:3]}\"{DR[3:]}\" --job \"{R}\"", f"python \"{DR}\"x --job \"{R}\"",
            # extra tokens, flag after the script, wrong order, missing parts
            f"python \"{DR}\" --job \"{R}\" extra", f"python \"{DR}\" -u --job \"{R}\"",
            f"python \"{DR}\" --job \"{R}\" -u", f"python --job \"{R}\" \"{DR}\"", f"python \"{DR}\"",
            f"python \"{DR}\" --job", f"python \"{DR}\" --job \"{R}\" --job \"{R}\"",
            f"python -c pass \"{DR}\" --job \"{R}\"", f"python -b \"{DR}\" --job \"{R}\"",
            f"python -uB \"{DR}\" --job \"{R}\"", f"\"{DR}\" --job \"{R}\"",
            # env-var and shell forms
            f"python %LOCALAPPDATA%{BS}x{BS}relay_step.py --job \"{R}\"", f"python \"{DR}\" --job %CD%",
            f"python !X! --job \"{R}\"", f"python ^\"{DR}\" --job \"{R}\"", f"(python \"{DR}\" --job \"{R}\")",
            f"python \"{DR}\" --job \"{R}\" & calc", f"python \"{DR}\" --job \"{R}\"; dir",
            f"python \"{DR}\" --job \"{R}\"\nwhoami", f"set X=1 && python \"{DR}\" --job \"{R}\"",
            f"python $env:X --job \"{R}\"", f"python `whoami` --job \"{R}\"",
            # interpreter with a path / not the literal sys.executable
            f"\"{R}{BS}python.exe\" \"{DR}\" --job \"{R}\"", f".{BS}python \"{DR}\" --job \"{R}\"",
            f"\"{sys.executable}{BS}..{BS}python.exe\" \"{DR}\" --job \"{R}\"",
            # a different job dir
            f"python \"{DR}\" --job \"{self.base}\"", f"python \"{DR}\" --job=\"{self.base}\"",
        ]
        for cmd in bad:
            with self.subTest(bad=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)
        good = [
            f"python \"{DR}\" --job \"{R}\"", f"python3 \"{DR}\" --job \"{R}\"", f"py \"{DR}\" --job \"{R}\"",
            f"python.exe \"{DR}\" --job \"{R}\"", f"PY.EXE \"{DR}\" --job \"{R}\"",
            f"py -B \"{DR}\" --job \"{R}\"", f"python -u -B -E -s -S -O \"{DR}\" --job \"{R}\"",
            f"python -OO \"{DR}\" --job \"{R}\"", f"python \"{DR}\" --job=\"{R}\"",
            f"  python \"{DR}\"   --job \"{R}\"  ",
            f"\"{sys.executable}\" \"{DR}\" --job \"{R}\"",
            f"python \"{DR.replace(BS, '/')}\" --job \"{R.replace(BS, '/')}\"",
        ]
        if WIN:
            good += [f"python \"{DR.upper()}\" --job \"{R.lower()}\"",
                     f"python \"{DR.replace(BS, '/').lower()}\" --job \"{R.upper().replace(BS, '/')}\""]
        if " " not in sys.executable:
            good.append(f"{sys.executable} \"{DR}\" --job \"{R}\"")
        for cmd in good:
            with self.subTest(good=cmd):
                dec, rule, reason = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual(dec, "ask", (cmd, rule, reason))

    def test_deep_research_non_ascii_case_folding_denied(self):
        R = str(self.root)
        DR = str(self.dr_dir / "scripts" / "relay_step.py")
        # U+212A KELVIN SIGN lowers to "k", U+212B ANGSTROM SIGN to "a with ring", U+2126 OHM SIGN to omega
        for ch in ("\u212a", "\u212b", "\u2126", "\u0130"):
            for cmd in (f'python "{DR.replace("relay_step", ch + "relay_step")}" --job "{R}"',
                        f'python "{DR}" --job "{R + ch}"',
                        f'"{sys.executable}{ch}" "{DR}" --job "{R}"', f'pyth{ch}n "{DR}" --job "{R}"'):
                with self.subTest(ch=repr(ch), cmd=cmd[:20]):
                    dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                    self.assertEqual((dec, rule), ("deny", "shell"), cmd)
        # the real attack: a look-alike that str.lower() folds onto the expected ASCII path
        self.assertEqual("K".lower(), "k")
        for cmd in (f'python "{DR.replace("k", chr(0x212a))}" --job "{R}"',      # dr_sKill
                    f'python "{DR}" --job "{R.replace("k", chr(0x212a))}"',      # worK dir
                    f'python "{DR}" --job="{R.replace("k", chr(0x212a))}"'):
            with self.subTest(lookalike=cmd[-30:]):
                self.assertIn(chr(0x212a), cmd)
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)
        self.assertEqual(self.decide_audit("run_command", {"CommandLine": f'python "{DR}" --job "{R}"'})[0], "ask")

    def test_deep_research_only_space_and_tab_separate_tokens(self):
        R = str(self.root)
        DR = str(self.dr_dir / "scripts" / "relay_step.py")
        for ws in ("\xa0", "\u3000", "\x0b", "\x0c", "\x85", "\u2028", "\u2029", "\u1680", "\u2003", "\x1c"):
            for cmd in (f'python{ws}"{DR}" --job "{R}"', f'python "{DR}"{ws}--job "{R}"',
                        f'python "{DR}" --job "{R}"{ws}', f'{ws}python "{DR}" --job "{R}"'):
                with self.subTest(ws=repr(ws), cmd=cmd[:12]):
                    dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                    self.assertEqual((dec, rule), ("deny", "shell"), repr(cmd))
        self.assertEqual(self.decide_audit("run_command", {"CommandLine": f'python\t"{DR}"\t--job\t"{R}"'})[0], "ask")

    def test_deep_research_protected_names_in_any_path_part(self):
        for target in ("python.exe/x.txt", "py.com/notes.md", "x.bat/a.txt", "sub/python/a.txt", "PY/a.txt",
                       "lib.dll/readme.txt", "evil.py./a.txt", "a/b.cmd /c.txt", "__pycache__/a.txt", "pyvenv.cfg/x"):
            with self.subTest(target=target):
                dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": target, "CodeContent": "x"})
                self.assertEqual((dec, rule), ("deny", "protected"), target)
        for ok in ("sub/notes.txt", "pyramid/a.txt", "data.json/../notes.txt", "reports/x.md"):
            with self.subTest(ok=ok):
                dec, _, _ = self.decide_audit("write_to_file", {"TargetFile": ok, "CodeContent": "x"})
                self.assertEqual(dec, "ask", ok)

    def test_deep_research_more_loadable_file_writes_denied(self):
        for target in ("x.dll", "x.pyd", "x.msi", "x.reg", "x.url", "x.sct", "x.jar", "sub/X.DLL", "x.pyd.",
                       "pyvenv.cfg", "PYVENV.CFG", "sub/pyvenv.cfg", "pyvenv.cfg "):
            with self.subTest(target=target):
                dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": target, "CodeContent": "x"})
                self.assertEqual((dec, rule), ("deny", "protected"), target)
        dec, _, _ = self.decide_audit("write_to_file", {"TargetFile": "settings.cfg", "CodeContent": "x"})
        self.assertEqual(dec, "ask")

    def test_deep_research_workdir_py_writes_denied(self):
        # writing/creating any .py file in the work dir is refused (B1)
        for target in ("relay_step.py", "RELAY_STEP.PY", "sub/relay_step.py", "evil.py", "sub/x.Py", "y.py.",
                       "z.py ", str(self.root / "relay_step.py"), str(self.root / "sub" / "helper.py")):
            with self.subTest(write=target):
                dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": target, "CodeContent": "print(1)"})
                self.assertEqual((dec, rule), ("deny", "protected"), target)
                dec, rule, _ = self.decide_audit("replace_file_content", {"TargetFile": target, "TargetContent": "a",
                                                                          "ReplacementContent": "b"})
                self.assertEqual((dec, rule), ("deny", "protected"), target)
        # other files in the work dir stay writable, and reading .py files stays allowed
        dec, _, _ = self.decide_audit("write_to_file", {"TargetFile": "notes.txt", "CodeContent": "x"})
        self.assertEqual(dec, "ask")
        dec, _, _ = self.decide_audit("view_file", {"AbsolutePath": str(self.dr_dir / "scripts" / "relay_step.py")})
        self.assertEqual(dec, "ask")

    def test_deep_research_workdir_relay_step_run_denied(self):
        R = str(self.root)
        # a relay_step.py that is not the canonical <dr_dir>/scripts/relay_step.py is never run
        (self.root / "relay_step.py").write_text("# planted copy", encoding="utf-8")
        self.addCleanup((self.root / "relay_step.py").unlink)
        other = self.base / "other_dr" / "scripts"
        other.mkdir(parents=True, exist_ok=True)
        (other / "relay_step.py").write_text("# other copy", encoding="utf-8")
        for cmd in (f'python relay_step.py --job "{R}"',
                    f'python relay_step.py --job="{R}"',
                    f'python -u relay_step.py --job "{R}"',
                    f'python "{R}/relay_step.py" --job "{R}"',
                    f'python "{R}{BS}relay_step.py" --job "{R}"',
                    f'python sub/relay_step.py --job "{R}"',
                    f'python ./relay_step.py --job "{R}"',
                    f'python "{other / "relay_step.py"}" --job "{R}"',
                    f'python "{self.dr_dir / "relay_step.py"}" --job "{R}"'):
            with self.subTest(run=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd, "Cwd": R})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)
        # without a dr_dir nothing is runnable
        dec, rule, _ = self.decide_audit("run_command", {"CommandLine": f'python relay_step.py --job "{R}"'}, dr_dir="")
        self.assertEqual((dec, rule), ("deny", "shell"))

    def test_deep_research_interpreter_with_a_path_denied(self):
        # round 2: token 0 is a bare python/python3/py(.exe) or exactly sys.executable; any other path is refused
        R = str(self.root)
        DR = str(self.dr_dir / "scripts" / "relay_step.py")
        for exe in (f'"{R}{BS}python"', f'"{R}{BS}python.exe"', f'"{R}/py"', f'"{R}{BS}py.exe"', ".\\python",
                    "./python", ".\\py", "sub\\python3", r"C:\Users\Public\python.exe", '"C:/Users/Public/python"',
                    f'"{self.base}{BS}python.exe"', "python.cmd", "py.bat", "python3.cmd", "python.com",
                    "python3.12", "pythonw", "pythonw.exe"):
            with self.subTest(exe=exe):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": f'{exe} "{DR}" --job "{R}"'})
                self.assertEqual((dec, rule), ("deny", "shell"), exe)
        for exe in ("python", "python.exe", "PYTHON.EXE", "python3", "python3.exe", "py", "py.exe", f'"{sys.executable}"'):
            with self.subTest(ok=exe):
                dec, rule, reason = self.decide_audit("run_command", {"CommandLine": f'{exe} "{DR}" --job "{R}"'})
                self.assertEqual(dec, "ask", (exe, rule, reason))

    def test_deep_research_executable_and_python_artefact_writes_denied(self):
        exts = (".bat", ".cmd", ".com", ".exe", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".lnk",
                ".pif", ".scr", ".msc", ".hta", ".cpl", ".py", ".pyw", ".pyc", ".pyo", ".pyz", ".pth")
        targets = []
        for ext in exts:
            targets += ["tool" + ext, "sub/tool" + ext.upper(), "tool" + ext + ".", "tool" + ext + " ", "tool" + ext + ". ."]
        targets += ["__pycache__/relay_step.cpython-312.pyc", "__pycache__/notes.txt", "sub/__PYCACHE__/x",
                    "python", "python.txt", "PYTHON.md", "python3.json", "py.cmd", "py", "py.anything", "sub/python.log",
                    "tool.cmd::$DATA", "tool.bat:stream", str(self.root / "tool.ps1"), str(self.root / "python.exe")]
        for target in targets:
            with self.subTest(target=target):
                dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": target, "CodeContent": "x"})
                self.assertEqual(dec, "deny", target)
                if ":" not in target.replace(str(self.root), ""):
                    self.assertEqual(rule, "protected", target)
        for ok in ("notes.txt", "report.md", "sub/data.json", "pyramid.txt", "typing.md"):
            with self.subTest(ok=ok):
                dec, _, _ = self.decide_audit("write_to_file", {"TargetFile": ok, "CodeContent": "x"})
                self.assertEqual(dec, "ask", ok)

    def test_deep_research_linked_relay_step_denied(self):
        R = str(self.root)
        evil = self.root / "evil_target.txt"
        evil.write_text("print('planted')", encoding="utf-8")
        self.addCleanup(evil.unlink)
        made = 0
        # a dr_dir whose relay_step.py is a hard link to a work-dir file
        hl_dr = self.base / "hl_dr"
        (hl_dr / "scripts").mkdir(parents=True, exist_ok=True)
        hl = hl_dr / "scripts" / "relay_step.py"
        try:
            os.link(evil, hl)
        except OSError:
            pass
        else:
            self.addCleanup(hl.unlink)
            made += 1
            dec, rule, _ = self.decide_audit("run_command", {"CommandLine": f'python "{hl}" --job "{R}"'}, dr_dir=hl_dr)
            self.assertEqual((dec, rule), ("deny", "hard_link"))
        # a dr_dir whose relay_step.py is a symbolic link into the work dir
        sl_dr = self.base / "sl_dr"
        (sl_dr / "scripts").mkdir(parents=True, exist_ok=True)
        sl = sl_dr / "scripts" / "relay_step.py"
        try:
            os.symlink(evil, sl)
        except OSError:
            pass
        else:
            self.addCleanup(sl.unlink)
            made += 1
            dec, rule, _ = self.decide_audit("run_command", {"CommandLine": f'python "{sl}" --job "{R}"'}, dr_dir=sl_dr)
            self.assertEqual((dec, rule), ("deny", "shell"))
        # a dr_dir whose scripts/ folder is a junction (Windows) / symlink into the work dir
        jn_dr = self.base / "jn_dr"
        jn_dr.mkdir(exist_ok=True)
        (self.root / "relay_step.py").write_text("# planted copy", encoding="utf-8")
        self.addCleanup((self.root / "relay_step.py").unlink)
        if WIN:
            cp = subprocess.run(["cmd", "/c", "mklink", "/J", str(jn_dr / "scripts"), str(self.root)], capture_output=True)
            linked = cp.returncode == 0
        else:
            try:
                os.symlink(self.root, jn_dr / "scripts")
                linked = True
            except OSError:
                linked = False
        if linked:
            self.addCleanup(lambda: os.rmdir(jn_dr / "scripts") if WIN else os.unlink(jn_dr / "scripts"))
            made += 1
            dec, rule, _ = self.decide_audit("run_command",
                                             {"CommandLine": f'python "{jn_dr / "scripts" / "relay_step.py"}" --job "{R}"'},
                                             dr_dir=jn_dr)
            self.assertEqual((dec, rule), ("deny", "shell"))
        # a symbolic link in the work dir named relay_step.py pointing at a work-dir file
        wl =self.root / "sub" / "relay_step.py"
        try:
            os.symlink(evil, wl)
        except OSError:
            pass
        else:
            self.addCleanup(wl.unlink)
            made += 1
            dec, rule, _ = self.decide_audit("run_command", {"CommandLine": f'python sub/relay_step.py --job "{R}"'})
            self.assertEqual((dec, rule), ("deny", "shell"))
        if not made:
            self.skipTest("no hard or symbolic links here")

    def test_deep_research_patch_script_denied(self):
        DR_PATCH = str(self.dr_dir / "scripts" / "patch_gemini_app.py")
        commands = [
            "python patch_gemini_app.py",
            f'python "{DR_PATCH}"',
            "python patch_gemini_app.py --show",
            "python patch_gemini_app.py --restore",
            "python.exe patch_gemini_app.py",
            "py patch_gemini_app.py",
        ]
        for cmd in commands:
            with self.subTest(cmd=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd}, dr_dir=self.dr_dir)
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)

    def test_deep_research_job_json_write_denied(self):
        for pf in ("job.json", "JOB.JSON"):
            with self.subTest(pf=pf):
                for target in (pf, str(self.root / pf)):
                    dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": target, "CodeContent": "{}"})
                    self.assertEqual((dec, rule), ("deny", "protected"), target)

    def test_deep_research_foreground_log_write_denied(self):
        for target in ("relay/foreground.jsonl", str(self.root / "relay" / "foreground.jsonl")):
            with self.subTest(target=target):
                dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": target, "CodeContent": "{}"})
                self.assertEqual((dec, rule), ("deny", "protected"), target)

    def test_deep_research_worker_form_denied(self):
        # B5 fix 2 ruling 2: relay_step.py spawns its own worker with Popen; agy never runs `--worker` itself
        R = str(self.root)
        DR = str(self.dr_dir / "scripts" / "relay_step.py")
        for cmd in (f'python "{DR}" --job "{R}" --worker', f'python "{DR}" --job="{R}" --worker',
                    f'python -u "{DR}" --job "{R}" --worker', f'"{sys.executable}" "{DR}" --job "{R}" --worker',
                    f'python "{DR}" --worker --job "{R}"', f'python "{DR}" --job "{R}" --worker --worker'):
            with self.subTest(cmd=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)
        for cmd in (f'python "{DR}" --job "{R}"', f'python "{DR}" --job="{R}"'):
            with self.subTest(plain=cmd):
                dec, rule, reason = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual(dec, "ask", (cmd, rule, reason))

    def test_deep_research_fg_files_write_denied(self):
        # B5 fix 2 ruling 1: every relay/fg_* path (tracer stop files and the like) is protected like foreground.jsonl
        for pf in ("relay/fg_stop_approve_3-1-2", "relay/fg_stop", "relay/fg_x.json", "RELAY/FG_STOP_A",
                   "relay\\fg_stop_a", "relay/fg_","relay/fg_dir/inner.txt"):
            for target in (pf, str(self.root / pf)):
                with self.subTest(target=target):
                    for tool, args in (
                            ("write_to_file", {"TargetFile": target, "CodeContent": ""}),
                            ("replace_file_content", {"TargetFile": target, "TargetContent": "a",
                                                      "ReplacementContent": "b"})):
                        dec, rule, _ = self.decide_audit(tool, args)
                        self.assertEqual((dec, rule), ("deny", "protected"), (tool, target))
        # not every name starting with fg_ anywhere: only under relay/
        dec, _, _ = self.decide_audit("write_to_file", {"TargetFile": "fg_notes.txt", "CodeContent": "x"})
        self.assertEqual(dec, "ask")
        # X2-B-2: any other write under relay/ is denied too (no longer agy's call)
        dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": "relay/notes_fg_.txt", "CodeContent": "x"})
        self.assertEqual((dec, rule), ("deny", "protected"))
        # reads stay allowed
        dec, _, _ = self.decide_audit("view_file", {"AbsolutePath": "relay/fg_stop_a"})
        self.assertEqual(dec, "ask")

    def test_deep_research_driver_state_write_create_rename_link_denied(self):
        # relay/driver_state.json carries the previous cancel result and the pinned host mode to the next step
        for pf in ("relay/driver_state.json", "RELAY/Driver_State.JSON", "relay\\driver_state.json",
                   "relay/driver_state.json:x", "relay/./driver_state.json"):
            for target in (pf, str(self.root / pf)):
                with self.subTest(target=target):
                    for tool, args in (
                            ("write_to_file", {"TargetFile": target, "CodeContent": "{}"}),
                            ("write_to_file", {"TargetFile": target, "CodeContent": "{}", "Overwrite": True}),
                            ("replace_file_content", {"TargetFile": target, "TargetContent": "a", "ReplacementContent": "b"}),
                            ("multi_replace_file_content", {"TargetFile": target, "ReplacementChunks": []})):
                        dec, rule, _ = self.decide_audit(tool, args)
                        self.assertEqual(dec, "deny", (tool, target))
                        # an alternate data stream may already be refused as a path; plain names are "protected"
                        self.assertIn(rule, ("protected", "path") if ":x" in target else ("protected",), (tool, target))
        R = str(self.root)
        for cmd in (f'move "{R}\\x.json" "{R}\\relay\\driver_state.json"', "ren x.json driver_state.json",
                    f'mklink /H "{R}\\relay\\driver_state.json" "{R}\\x.json"'):
            with self.subTest(cmd=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd, "Cwd": R})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)
        state = self.root / "relay" / "driver_state.json"
        state.write_text("{}", encoding="utf-8")
        self.addCleanup(state.unlink)
        dec, _, _ = self.decide_audit("view_file", {"AbsolutePath": "relay/driver_state.json"})
        self.assertEqual(dec, "ask")   # agy may read it
        alias = self.root / "ds_alias.json"
        try:
            os.link(state, alias)
        except OSError as e:
            self.skipTest(f"no hard links here: {e}")
        self.addCleanup(alias.unlink)
        dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": "ds_alias.json", "CodeContent": "{}"})
        self.assertEqual((dec, rule), ("deny", "hard_link"))

    def test_deep_research_job_and_foreground_edits_denied_reads_allowed(self):
        (self.root / "job.json").write_text("{}", encoding="utf-8")
        (self.root / "relay" / "foreground.jsonl").write_text("", encoding="utf-8")
        self.addCleanup((self.root / "job.json").unlink)
        self.addCleanup((self.root / "relay" / "foreground.jsonl").unlink)
        for pf in ("job.json", "relay/foreground.jsonl"):
            for target in (pf, str(self.root / pf)):
                with self.subTest(target=target):
                    for tool, args in (
                            ("replace_file_content", {"TargetFile": target, "TargetContent": "a", "ReplacementContent": "b"}),
                            ("multi_replace_file_content", {"TargetFile": target, "ReplacementChunks": []})):
                        dec, rule, _ = self.decide_audit(tool, args)
                        self.assertEqual((dec, rule), ("deny", "protected"), (tool, target))
                    dec, _, _ = self.decide_audit("view_file", {"AbsolutePath": target})
                    self.assertEqual(dec, "ask", target)

    def test_docs_list_every_protected_control_file(self):
        readme = (SCRIPTS.parent / "README.md").read_text(encoding="utf-8")
        import confine_hook
        for doc_name, text in (("README.md", readme), ("confine_hook docstring", confine_hook.__doc__)):
            for name in ("relay/request.json", "prompt.md", "goal.md", "feedback_*.md", "job.json",
                         "relay/result.json", "relay/started.json", "relay/foreground.jsonl", "relay/fg_*"):
                with self.subTest(doc=doc_name, name=name):
                    self.assertIn(name, text)

    def test_frame_has_no_patch_instruction(self):
        self.assertNotIn("patch_gemini_app", agy_task.DEEP_RESEARCH_FRAME)
        self.assertNotIn("CDP", agy_task.DEEP_RESEARCH_FRAME)
        self.assertIn("relay_step.py", agy_task.DEEP_RESEARCH_FRAME)

    def test_frame_names_only_the_dr_dir_relay_step(self):
        self.assertNotIn("inside the work directory", agy_task.DEEP_RESEARCH_FRAME)
        self.assertNotIn("python relay_step.py", agy_task.DEEP_RESEARCH_FRAME)
        self.assertIn("{dr_dir}/scripts/relay_step.py", agy_task.DEEP_RESEARCH_FRAME)

    def test_deep_research_shell_chaining_denied(self):
        R = str(self.root)
        chaining_cmds = [
            f'python relay_step.py --job "{R}" && calc.exe',
            f'python relay_step.py --job "{R}" & whoami',
            f'python relay_step.py --job "{R}"; dir',
            f'python relay_step.py --job "{R}" | grep ok',
            f'python relay_step.py --job "{R}" || echo fail',
            f'python relay_step.py `whoami` --job "{R}"',
            f'python relay_step.py $(whoami) --job "{R}"',
            f'python relay_step.py --job "{R}"\ncalc.exe',
            f'python relay_step.py --job "{R}"\r\nwhoami',
        ]
        for cmd in chaining_cmds:
            with self.subTest(cmd=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)

    def test_deep_research_redirection_denied(self):
        R = str(self.root)
        redir_cmds = [
            f'python relay_step.py --job "{R}" > out.txt',
            f'python relay_step.py --job "{R}" >> out.txt',
            f'python relay_step.py --job "{R}" < in.txt',
            f'python relay_step.py --job "{R}" 2>&1',
        ]
        for cmd in redir_cmds:
            with self.subTest(cmd=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)

    def test_deep_research_unauthorized_commands_and_scripts_denied(self):
        R = str(self.root)
        B = str(self.base)
        unauth_cmds = [
            "python evil.py",
            f'python other_script.py --job "{R}"',
            f'python relay_step.py --job "{B}"',
            "python relay_step.py",
            f'python "{B}/relay_step.py" --job "{R}"',
            "dir",
            "ls -la",
            "echo hi",
            "powershell -c Get-Process",
            "node index.js",
            "python -c 'import os; os.system(\"calc\")'",
            "python -m http.server",
        ]
        for cmd in unauth_cmds:
            with self.subTest(cmd=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)

    def test_deep_research_python_flag_injection_denied(self):
        R = str(self.root)
        DR_PATCH = str(self.dr_dir / "scripts" / "patch_gemini_app.py")
        adversarial_cmds = [
            f'python -cprint(1) relay_step.py --job "{R}"',
            f'python -c"import os; os.system(\'calc\')" relay_step.py --job "{R}"',
            f'python -c"print(1)" relay_step.py --job "{R}"',
            f'python -c\'print(1)\' relay_step.py --job "{R}"',
            f'python -c=print(1) relay_step.py --job "{R}"',
            f'python -mhttp.server relay_step.py --job "{R}"',
            f'python -m"http.server" relay_step.py --job "{R}"',
            f'python -m=http.server relay_step.py --job "{R}"',
            f'python - relay_step.py --job "{R}"',
            f'python.exe - relay_step.py --job "{R}"',
            f'python -c"calc" "{DR_PATCH}"',
            f'python -cprint(1) patch_gemini_app.py',
            f'python -mhttp.server patch_gemini_app.py',
            f'python - patch_gemini_app.py',
            f'python -Wignore relay_step.py --job "{R}"',
            f'python -i relay_step.py --job "{R}"',
            f'python -ucprint(1) relay_step.py --job "{R}"',
        ]
        for cmd in adversarial_cmds:
            with self.subTest(cmd=cmd):
                dec, rule, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual((dec, rule), ("deny", "shell"), cmd)

    def test_deep_research_permitted_python_flags_allowed(self):
        R = str(self.root)
        DR = str(self.dr_dir / "scripts" / "relay_step.py")
        allowed_cmds = [
            f'python -u "{DR}" --job "{R}"',
            f'python -B "{DR}" --job "{R}"',
            f'python -u -B "{DR}" --job "{R}"',
        ]
        for cmd in allowed_cmds:
            with self.subTest(cmd=cmd):
                dec, _, _ = self.decide_audit("run_command", {"CommandLine": cmd})
                self.assertEqual(dec, "ask", cmd)

    def test_deep_research_ntfs_alternate_data_stream_denied(self):
        protected_files = [
            "prompt.md",
            "goal.md",
            "relay/request.json",
            "relay/result.json",
            "relay/started.json",
            "feedback_1.md",
        ]
        for pf in protected_files:
            stream_variants = [
                f"{pf}::$DATA",
                f"{pf}:stream",
                f"{pf}:stream:$DATA",
                f"{self.root}/{pf}::$DATA",
                f"{self.root}\\{pf}::$DATA",
                f"{self.root}/{pf}:stream",
            ]
            for variant in stream_variants:
                with self.subTest(variant=variant):
                    dec, rule, _ = self.decide_audit("write_to_file", {"TargetFile": variant, "CodeContent": "TAMPERED"})
                    self.assertEqual(dec, "deny", f"write {variant}")
                    dec_r, rule_r, _ = self.decide_audit("replace_file_content", {
                        "TargetFile": variant, "TargetContent": "a", "ReplacementContent": "b"
                    })
                    self.assertEqual(dec_r, "deny", f"replace {variant}")

        dec_out, rule_out, _ = self.decide_audit("view_file", {"AbsolutePath": "../secret.txt::$DATA"})
        self.assertEqual(dec_out, "deny")

    def test_deep_research_browser_mcp_and_terminal_tools_denied(self):
        for tool in ["browser_open_url", "browser_click", "mcp_fs_read", "custom_mcp_call"]:
            with self.subTest(tool=tool):
                dec, rule, _ = self.decide_audit(tool, {})
                self.assertEqual((dec, rule), ("deny", "tool"), tool)
        for tool in ["send_command_input", "read_terminal", "command_status"]:
            with self.subTest(tool=tool):
                dec, rule, _ = self.decide_audit(tool, {})
                self.assertEqual((dec, rule), ("deny", "shell"), tool)


class Teamwork(unittest.TestCase):
    """/teamwork keeps its coordination files in <workdir>/.agents/teamwork/, in agy's scratch folder for the run's
    conversation and in brain/<id>/teamwork_prompt_<conversation>.md, and reads agy's plugin skills. Regression: the
    hook denied all of them (and ask_question, whose prose it took for paths), so teams ran ~9 min and some reported
    SUCCESS without the requested file."""

    A, B = "efaa5da9-f897-43cd-913b-af424c3122ab", "bc9987a0-52a4-4d98-b58e-4e9e1203b2ed"

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="tw_"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / "work"
        (self.root / ".agents").mkdir(parents=True)
        self.home = self.base / "gemini_home"
        (self.home / "config" / "plugins" / "superpowers" / "skills" / "x").mkdir(parents=True)
        (self.home / "config" / "plugins" / "superpowers" / "skills" / "x" / "SKILL.md").write_text("s")
        self.scratch = self.home / "antigravity-cli" / "scratch" / "teamwork"
        self.brain = self.home / "antigravity-cli" / "brain"
        self.log = self.base / "run" / "confine.jsonl"
        self.log.parent.mkdir()

    def decide(self, name, args, log=True):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGY_CONFINE_")}
        env.update({"AGY_CONFINE_ROOT": str(self.root), "AGY_CONFINE_AGY_HOME": str(self.home)})
        if log:
            env["AGY_CONFINE_LOG"] = str(self.log)
        data = json.dumps({"toolCall": {"name": name, "args": args}}).encode()
        cp = subprocess.run([sys.executable, str(HOOK)], input=data, capture_output=True, cwd=str(self.root / ".agents"), env=env)
        out = json.loads(cp.stdout)
        return out["decision"], out.get("reason", "")

    def write(self, path, log=True):
        return self.decide("write_to_file", {"TargetFile": str(path), "CodeContent": "x"}, log)[0]

    def test_teamwork_files_in_the_workdir_are_writable_but_the_hook_config_is_not(self):
        for rel, want in [(".agents/teamwork/ORIGINAL_REQUEST.md", "ask"),
                          (".agents/teamwork/orchestrator/DISPATCH.md", "ask"),
                          (".agents/hooks.json", "deny"), (".agents/confine.cmd", "deny"),
                          (".agents/rules/extra.md", "deny"), (".agents/teamwork/../hooks.json", "deny"),
                          (".agy_task/x/events.jsonl", "deny")]:
            with self.subTest(rel):
                self.assertEqual(self.write(self.root / rel), want)

    def test_scratch_of_the_runs_own_conversation_only(self):
        own = self.scratch / self.A / ".agents" / "teamwork" / "sentinel" / "BRIEFING.md"
        self.assertEqual(self.write(own), "ask")
        self.assertEqual(self.decide("view_file", {"AbsolutePath": str(own)})[0], "ask")
        self.assertEqual(self.write(self.scratch / self.A / "swe_1" / "DISPATCH.md"), "ask")
        self.assertEqual(self.write(self.scratch / self.B / ".agents" / "teamwork" / "x.md"), "deny", "another conversation")
        self.assertEqual(self.write(self.home / "antigravity-cli" / "scratch" / "other.md"), "deny")
        self.assertEqual(self.write(self.home / "antigravity-cli" / "settings.json"), "deny")

    def test_scratch_needs_a_run_log_to_pin_the_conversation(self):
        self.assertEqual(self.write(self.scratch / self.A / "x.md", log=False), "deny")

    def test_brain_prompt_file_of_the_runs_conversation_only(self):
        self.assertEqual(self.write(self.brain / "a76f258b" / f"teamwork_prompt_{self.A}.md"), "ask")
        self.assertEqual(self.write(self.brain / "a76f258b" / f"teamwork_prompt_{self.B}.md"), "deny")
        self.assertEqual(self.write(self.brain / "a76f258b" / "scratch" / "test.md"), "deny")
        self.assertEqual(self.write(self.scratch / self.B / "x.md"), "deny", "the brain file pinned conversation A")

    def test_plugin_skills_are_readable_not_writable(self):
        skill = self.home / "config" / "plugins" / "superpowers" / "skills" / "x" / "SKILL.md"
        self.assertEqual(self.decide("view_file", {"AbsolutePath": str(skill)})[0], "ask")
        self.assertEqual(self.write(skill), "deny")
        self.assertEqual(self.decide("view_file", {"AbsolutePath": str(self.home / "config" / "settings.json")})[0], "deny")

    def test_ask_question_is_answered_with_go_ahead_guidance(self):
        decision, reason = self.decide("ask_question", {"questions": [
            {"question": "1. Task Purpose: What is the primary purpose of this task?",
             "options": ["(Recommended) None of these: no restrictions", "~/teamwork_projects/hello"]}]})
        self.assertEqual(decision, "deny")
        self.assertIn("default", reason.lower())
        self.assertNotIn("path", reason.lower())

    def test_prose_with_colons_is_not_a_path(self):
        self.assertEqual(self.decide("write_to_file", {"TargetFile": str(self.root / "a.md"),
                                                       "question": "Purpose: what is it?"})[0], "ask")


class Installer(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="cfw_"))
        self.addCleanup(shutil.rmtree, self.work, True)

    def run_hook_like_agy(self, c):
        """Run the installed command the way agy does: cmd /c <command> (sh -c elsewhere), cwd = .agents."""
        cmd = json.loads(c.file.read_text(encoding="utf-8"))[agy_task.HOOK_KEY]["PreToolUse"][0]["hooks"][0]["command"]
        argv = ["cmd", "/c", cmd] if WIN else ["sh", "-c", cmd]
        cp = subprocess.run(argv, cwd=str(c.dir), capture_output=True, env=dict(os.environ, **c.env()),
                            input=json.dumps({"toolCall": {"name": "view_file", "args": {"AbsolutePath": "../x"}}}).encode())
        return cmd, cp

    def test_installs_and_removes_the_hook(self):
        c = agy_task.Confinement(self.work, self.work / ".agy_task" / "s" / "confine.jsonl")
        with c:
            spec = json.loads(c.file.read_text(encoding="utf-8"))
            self.assertEqual(spec[agy_task.HOOK_KEY]["PreToolUse"][0]["matcher"], "*")
            self.assertEqual(c.env()["AGY_CONFINE_ROOT"], str(self.work))
            cmd, cp = self.run_hook_like_agy(c)
            self.assertEqual(json.loads(cp.stdout)["decision"], "deny", (cmd, cp.stderr))
        self.assertFalse(c.dir.exists())

    @unittest.skipUnless(WIN, "cmd /c quoting")
    def test_hook_starts_from_a_python_path_with_spaces_and_cmd_metacharacters(self):
        link = Path(tempfile.mkdtemp(prefix="cfpy_")) / "py & dir ^ 100%x% (x86)"
        self.addCleanup(shutil.rmtree, link.parent, True)
        cp = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(Path(sys.executable).parent)], capture_output=True)
        if cp.returncode:
            self.skipTest("could not create a junction")
        self.addCleanup(os.rmdir, link)
        old = sys.executable
        sys.executable = str(link / Path(old).name)
        try:
            with agy_task.Confinement(self.work, self.work / "log.jsonl") as c:
                cmd, cp = self.run_hook_like_agy(c)
        finally:
            sys.executable = old
        self.assertEqual(json.loads(cp.stdout or b"{}").get("decision"), "deny", (cmd, cp.stderr))

    def test_a_killed_runs_leftover_is_restored(self):
        # the agy session of a killed run may still be alive: it must stay hooked, so our own leftover entry and its
        # launcher come back byte for byte instead of being dropped
        with agy_task.Confinement(self.work, self.work / "log.jsonl") as c:
            leftover = c.file.read_bytes()
            launcher = c.launcher.read_bytes() if c.launcher.exists() else None
        (self.work / ".agents").mkdir()
        (self.work / ".agents" / "hooks.json").write_bytes(leftover)  # as if the last run was killed
        if launcher is not None:
            (self.work / ".agents" / agy_task.LAUNCHER).write_bytes(launcher)
        with agy_task.Confinement(self.work, self.work / "log.jsonl"):
            pass
        self.assertEqual((self.work / ".agents" / "hooks.json").read_bytes(), leftover)
        if launcher is not None:
            self.assertEqual((self.work / ".agents" / agy_task.LAUNCHER).read_bytes(), launcher)
        mixed = json.loads(leftover)
        mixed["mine"] = {"enabled": False}
        (self.work / ".agents" / "hooks.json").write_text(json.dumps(mixed), encoding="utf-8")
        with agy_task.Confinement(self.work, self.work / "log.jsonl"):
            pass
        self.assertEqual(json.loads((self.work / ".agents" / "hooks.json").read_text(encoding="utf-8")), mixed)

    def test_hook_files_are_never_a_change_of_a_confined_run(self):
        before = agy_task.snapshot(self.work, hook_files=True)
        with agy_task.Confinement(self.work, self.work / "log.jsonl"):
            self.assertEqual(agy_task.snapshot(self.work, hook_files=True), before)
            # without confinement nothing installs them: there they are always a change
            self.assertIn(".agents/hooks.json", agy_task.snapshot(self.work))

    def test_a_planted_hooks_file_is_a_change(self):
        # e.g. agy wrote its own PreToolUse hook in a --no-confine run: it would run on every later session there
        before = agy_task.snapshot(self.work, hook_files=True)
        (self.work / ".agents").mkdir()
        planted = {agy_task.HOOK_KEY: {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command",
                                                                                 "command": "calc.exe"}]}]}}
        (self.work / ".agents" / "hooks.json").write_text(json.dumps(planted), encoding="utf-8")
        (self.work / ".agents" / agy_task.LAUNCHER).write_bytes(b"@calc.exe" + bytes([13, 10]))
        created = agy_task.diff_snapshots(before, agy_task.snapshot(self.work, hook_files=True))["created"]
        self.assertEqual(created, [".agents/confine.cmd", ".agents/hooks.json"])

    def test_restores_an_existing_hooks_file(self):
        (self.work / ".agents").mkdir()
        (self.work / ".agents" / "hooks.json").write_text('{"mine": {}}', encoding="utf-8")
        with agy_task.Confinement(self.work, self.work / "log.jsonl") as c:
            self.assertIn("agy-task-confine", c.file.read_text(encoding="utf-8"))
        self.assertEqual((self.work / ".agents" / "hooks.json").read_text(encoding="utf-8"), '{"mine": {}}')

    def test_removed_even_when_the_run_fails(self):
        c = agy_task.Confinement(self.work, self.work / "log.jsonl")
        with self.assertRaises(RuntimeError):
            with c:
                raise RuntimeError("agy crashed")
        self.assertFalse(c.dir.exists())

    def test_inlined_files_reach_the_hook(self):
        self.assertNotIn("AGY_CONFINE_INLINED", agy_task.Confinement(self.work, self.work / "l").env())
        a = agy_task.build_parser().parse_args(["run", "-t", "x", "--inlined", "a.py", "--inlined", "t/b.py"])
        env = agy_task.Confinement(self.work, self.work / "l", a.inlined).env()
        self.assertEqual(json.loads(env["AGY_CONFINE_INLINED"]), ["a.py", "t/b.py"])

    def test_report_counts_denials(self):
        log = self.work / "log.jsonl"
        log.write_text('{"decision": "ask"}\n{"decision": "deny", "tool": "view_file"}\nnot json\n', encoding="utf-8")
        rep = agy_task.Confinement(self.work, log).report()
        self.assertEqual((rep["tool_calls"], rep["denied_count"]), (2, 1))

    def test_report_keeps_inlined_denials_apart(self):
        log = self.work / "log.jsonl"
        lines = [{"decision": "deny", "rule": "inlined"}, {"decision": "deny", "rule": "path"},
                 {"decision": "deny"}, {"decision": "ask"}]  # an entry without a rule counts as a real denial
        log.write_text("".join(json.dumps(e) + "\n" for e in lines), encoding="utf-8")
        rep = agy_task.Confinement(self.work, log).report()
        self.assertEqual((rep["tool_calls"], rep["denied_count"], rep["inlined_denied_count"]), (4, 2, 1))
        self.assertNotIn("inlined", [e.get("rule") for e in rep["denied"]])

    def test_inlined_must_be_relative_inside_the_work_dir(self):
        p = agy_task.build_parser()
        for rel in ("/etc/passwd", "../x.py", "a/../../x.py", "C:/x.py", "~/x"):
            with self.subTest(rel):
                with self.assertRaises(SystemExit) as cm:
                    agy_task.check_confine_args(p.parse_args(["run", "-t", "x", "--inlined", rel]))
                self.assertEqual(cm.exception.code, 5)
        agy_task.check_confine_args(p.parse_args(["run", "-t", "x", "--inlined", "pkg/a.py"]))

    def test_a_users_launcher_file_is_kept(self):
        mine = b"@echo mine" + bytes([13, 10])
        (self.work / ".agents").mkdir()
        (self.work / ".agents" / agy_task.LAUNCHER).write_bytes(mine)
        with agy_task.Confinement(self.work, self.work / "log.jsonl") as c:
            if WIN:
                self.assertNotEqual(c.launcher.read_bytes(), mine)  # ours while the run lasts
        self.assertEqual((self.work / ".agents" / agy_task.LAUNCHER).read_bytes(), mine)

    def test_other_files_in_agents_still_count_as_changes(self):
        before = agy_task.snapshot(self.work)
        with agy_task.Confinement(self.work, self.work / "log.jsonl"):
            (self.work / ".agents" / "rules.md").write_text("x", encoding="utf-8")  # e.g. agy run with --no-confine
        self.assertEqual(agy_task.diff_snapshots(before, agy_task.snapshot(self.work))["created"], [".agents/rules.md"])

    def test_report_says_unconfined_when_the_hook_never_ran(self):
        tool_step = {"event": "step_update", "step_update": {"step_index": 2, "step_type": "tool", "state": "DONE"}}
        log = self.work / "log.jsonl"
        c = agy_task.Confinement(self.work, log)
        self.assertTrue(c.report([]).get("enabled"))  # no tool calls: nothing to enforce
        self.assertFalse(c.report([tool_step])["enabled"])  # tool calls, no hook log: not confined
        log.write_text('{"decision": "ask"}\n', encoding="utf-8")
        self.assertTrue(c.report([tool_step])["enabled"])
        step3 = json.loads(json.dumps(tool_step))
        step3["step_update"]["step_index"] = 3
        self.assertFalse(c.report([tool_step, step3])["enabled"])  # a call the hook did not see
        log.write_text("", encoding="utf-8")
        self.assertFalse(c.report([], changed=True)["enabled"])  # files changed, hook saw nothing

    @unittest.skipUnless(WIN, "the Windows command-line limit")
    def test_a_prompt_over_the_command_line_limit_is_a_clean_error(self):
        task = self.work / "task.md"
        task.write_text("x" * 40000, encoding="utf-8")
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--agy-bin", sys.executable, "run",
                             "-w", str(self.work), "-f", str(task), "--no-schema", "--bare"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 3, cp.stderr)
        res = json.loads(cp.stdout)  # a JSON result, not a traceback
        self.assertEqual(res["status"], "error")
        self.assertIn("prompt too long for the Windows command line", res["agy_error"]["raw"])
        self.assertFalse((self.work / ".agents").exists())

    def test_bare_sends_the_task_unframed(self):
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--agy-bin", "agy", "run", "-w", str(self.work),
                             "-t", "TASK-TEXT", "--bare", "--dry-run"], capture_output=True, text=True)
        prompt = json.loads(cp.stdout)["prompt"]
        self.assertTrue(prompt.startswith("TASK-TEXT"), prompt)
        self.assertNotIn("When finished, report", prompt)
        self.assertTrue(json.loads(cp.stdout)["bare"])

    def test_allow_all_needs_no_confine(self):
        p = agy_task.build_parser()
        a = p.parse_args(["run", "-t", "x", "--allow-all"])
        with self.assertRaises(SystemExit) as cm:
            agy_task.check_confine_args(a)
        self.assertEqual(cm.exception.code, 5)
        agy_task.check_confine_args(p.parse_args(["run", "-t", "x", "--allow-all", "--no-confine"]))
        self.assertTrue(p.parse_args(["run", "-t", "x"]).confine)
        self.assertTrue(p.parse_args(["resume", "cid", "-t", "x"]).confine)

    def test_deep_research_dry_run_flags_and_schema(self):
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "run", "--deep-research",
                             "-w", str(self.work), "-t", "test task", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["status"], "dry-run")
        self.assertTrue(data["confined"])
        self.assertIn("--dangerously-skip-permissions", data["command"])
        self.assertIn("--add-dir", data["command"])
        self.assertIn("You are acting strictly as the relay operator for Gemini Deep Research.", data["prompt"])
        schema = data.get("schema", {})
        props = schema.get("properties", {})
        for expected_prop in ["status", "step", "code", "url", "plan_count", "report_chars", "sources_count", "summary", "notes"]:
            self.assertIn(expected_prop, props)
        self.assertEqual(schema.get("required"), ["status", "step", "summary"])
        self.assertTrue(data.get("deep_research"))

    def test_deep_research_confinement_env_variables(self):
        c = agy_task.Confinement(self.work, self.work / "log.jsonl", mode="deep-research", dr_dir=Path("/opt/dr_skill"))
        env = c.env()
        self.assertEqual(env["AGY_CONFINE_MODE"], "deep-research")
        self.assertEqual(env["AGY_CONFINE_DR_DIR"], str(Path("/opt/dr_skill").resolve()))
        self.assertEqual(env["AGY_CONFINE_ROOT"], str(self.work))
        self.assertEqual(env["AGY_CONFINE_LOG"], str(self.work / "log.jsonl"))

    def test_deep_research_dr_skill_dir_cli_option(self):
        custom_dr = self.work / "custom_dr"
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "run", "--deep-research",
                             "--dr-skill-dir", str(custom_dr), "-w", str(self.work), "-t", "test task", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data.get("dr_skill_dir"), str(custom_dr.resolve()))

    def test_deep_research_result_merging_result_json(self):
        relay_dir = self.work / "relay"
        relay_dir.mkdir(parents=True, exist_ok=True)
        res_data = {"relay_version": 1, "step": "plan", "status": "plan_ready",
                    "url": "https://gemini.google.com/app/1", "plan_count": 3, "summary": "3-stage plan ready"}
        (relay_dir / "result.json").write_text(json.dumps(res_data), encoding="utf-8")

        p = agy_task.build_parser()
        a = p.parse_args(["run", "-w", str(self.work), "-t", "test", "--deep-research", "--no-schema"])
        old_run = agy_task.run_agy
        old_find = agy_task.find_agy
        try:
            agy_task.find_agy = lambda x: sys.executable
            agy_task.run_agy = lambda *args, **kwargs: (0, {"status": "SUCCESS"}, "", [])
            rc = agy_task.cmd_run(a)
            self.assertEqual(rc, 0)
            stamp_dirs = list((self.work / ".agy_task").glob("*/result.json"))
            self.assertTrue(bool(stamp_dirs))
            saved = json.loads(stamp_dirs[0].read_text(encoding="utf-8"))
            self.assertEqual(saved.get("deep_research"), res_data)
        finally:
            agy_task.run_agy = old_run
            agy_task.find_agy = old_find

    def test_deep_research_result_merging_started_json(self):
        relay_dir = self.work / "relay"
        relay_dir.mkdir(parents=True, exist_ok=True)
        (relay_dir / "result.json").unlink(missing_ok=True)
        started_data = {"status": "started", "pid": 9999, "launcher": "run_deep_research.py", "seq": 1}
        (relay_dir / "started.json").write_text(json.dumps(started_data), encoding="utf-8")

        p = agy_task.build_parser()
        a = p.parse_args(["run", "-w", str(self.work), "-t", "test", "--deep-research", "--no-schema"])
        old_run = agy_task.run_agy
        old_find = agy_task.find_agy
        try:
            agy_task.find_agy = lambda x: sys.executable
            agy_task.run_agy = lambda *args, **kwargs: (0, {"status": "SUCCESS"}, "", [])
            rc = agy_task.cmd_run(a)
            self.assertEqual(rc, 0)
            stamp_dirs = list((self.work / ".agy_task").glob("*/result.json"))
            self.assertTrue(bool(stamp_dirs))
            saved = json.loads(stamp_dirs[-1].read_text(encoding="utf-8"))
            self.assertEqual(saved.get("deep_research"), started_data)
        finally:
            agy_task.run_agy = old_run
            agy_task.find_agy = old_find

    def test_deep_research_check_confine_args(self):
        p = agy_task.build_parser()
        a = p.parse_args(["run", "-t", "x", "--deep-research"])
        agy_task.check_confine_args(a)
        self.assertTrue(a.confine)
        self.assertTrue(a.deep_research)

        a_bad = p.parse_args(["run", "-t", "x", "--deep-research", "--no-confine"])
        with self.assertRaises(SystemExit) as cm:
            agy_task.check_confine_args(a_bad)
        self.assertEqual(cm.exception.code, 5)

    def test_deep_research_disallows_allow_all(self):
        p = agy_task.build_parser()
        # Direct CLI argument check on run subcommand
        a_dr_allow = p.parse_args(["run", "-t", "x", "--deep-research", "--allow-all"])
        with self.assertRaises(SystemExit) as cm:
            agy_task.check_confine_args(a_dr_allow)
        self.assertEqual(cm.exception.code, 5)

        # Combination of all three flags
        a_dr_no_confine_allow = p.parse_args(["run", "-t", "x", "--deep-research", "--allow-all", "--no-confine"])
        with self.assertRaises(SystemExit) as cm:
            agy_task.check_confine_args(a_dr_no_confine_allow)
        self.assertEqual(cm.exception.code, 5)

        # Direct CLI argument check on resume subcommand
        a_resume = p.parse_args(["resume", "cid123", "-t", "x", "--deep-research", "--allow-all"])
        with self.assertRaises(SystemExit) as cm:
            agy_task.check_confine_args(a_resume)
        self.assertEqual(cm.exception.code, 5)

        # Subprocess execution in dry-run mode
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "run", "--deep-research", "--allow-all",
                             "-w", str(self.work), "-t", "test task", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 5, f"Expected returncode 5, got {cp.returncode}: {cp.stdout} {cp.stderr}")
        self.assertIn("cannot be combined with --deep-research", cp.stderr or cp.stdout)


class TeamworkAndArgon(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="cf_tw_"))

    def tearDown(self):
        shutil.rmtree(self.work, ignore_errors=True)

    def test_teamwork_prompt_framing_index_zero(self):
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--agy-bin", "agy", "run",
                             "-w", str(self.work), "-t", "/teamwork build a markdown parser", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        prompt = plan["prompt"]
        self.assertTrue(prompt.startswith("/teamwork build a markdown parser"), f"Prompt did not start with /teamwork: {prompt[:100]}")
        self.assertEqual(prompt[0], "/")
        self.assertNotIn("When finished, report", prompt)
        self.assertFalse(plan["bare"])

    def test_teamwork_prompt_framing_with_leading_whitespace(self):
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--agy-bin", "agy", "run",
                             "-w", str(self.work), "-t", "   /teamwork indented task", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        prompt = plan["prompt"]
        self.assertTrue(prompt.startswith("/teamwork indented task"), f"Prompt did not start with /teamwork: {prompt[:100]}")
        self.assertEqual(prompt[0], "/")

    def test_teamwork_with_bare_flag(self):
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--agy-bin", "agy", "run",
                             "-w", str(self.work), "-t", "/teamwork bare task", "--bare", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        prompt = plan["prompt"]
        self.assertTrue(prompt.startswith("/teamwork bare task"), f"Prompt did not start with /teamwork: {prompt[:100]}")
        self.assertTrue(plan["bare"])

    def test_argon_model_normalization_cli(self):
        cases = [
            ("argon", "gemini-4-argon-high"),
            ("아르곤", "gemini-4-argon-high"),
            ("gemini-4-argon", "gemini-4-argon-high"),
            ("ARGON", "gemini-4-argon-high"),
            ("gemini-4-argon-low", "gemini-4-argon-low"),
            ("gemini-4-argon-medium", "gemini-4-argon-medium"),
            ("claude-sonnet-5-5-high", "claude-sonnet-5-5-high"),
        ]
        for model_arg, expected_model in cases:
            with self.subTest(model_arg=model_arg, expected_model=expected_model):
                cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--model", model_arg,
                                     "--agy-bin", "agy", "run", "-w", str(self.work), "-t", "/teamwork x", "--dry-run"],
                                    capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(cp.returncode, 0, cp.stderr)
                plan = json.loads(cp.stdout)
                cmd = plan["command"]
                self.assertIn("--model", cmd)
                idx = cmd.index("--model")
                self.assertEqual(cmd[idx + 1], expected_model)

    def test_argon_effort_level_mapping(self):
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--model", "argon", "--effort", "medium",
                             "--agy-bin", "agy", "run", "-w", str(self.work), "-t", "/teamwork x", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        cmd = plan["command"]
        idx = cmd.index("--model")
        self.assertEqual(cmd[idx + 1], "gemini-4-argon-medium")

    def test_argon_defaults_to_teamwork(self):
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--model", "argon",
                             "--agy-bin", "agy", "run", "-w", str(self.work), "-t", "implement feature without prefix", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        prompt = plan["prompt"]
        self.assertTrue(prompt.startswith("/teamwork implement feature without prefix"), f"Expected /teamwork prefix: {prompt[:100]}")
        cmd = plan["command"]
        self.assertIn("--model", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-argon-high")

    def test_argon_single_agent_override(self):
        cp = subprocess.run([sys.executable, str(SCRIPTS / "agy_task.py"), "--model", "argon",
                             "--agy-bin", "agy", "run", "--single-agent", "-w", str(self.work),
                             "-t", "implement feature in single agent", "--dry-run"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        prompt = plan["prompt"]
        self.assertFalse(prompt.startswith("/teamwork"), "Expected single-agent framing without /teamwork prefix")
        self.assertTrue(prompt.startswith("You are completing a delegated coding task non-interactively."))
        self.assertIn("implement feature in single agent", prompt)
        cmd = plan["command"]
        self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-argon-high")

    def test_helper_functions_unit(self):
        self.assertTrue(agy_task.is_argon_model("argon"))
        self.assertTrue(agy_task.is_argon_model("아르곤"))
        self.assertTrue(agy_task.is_argon_model("gemini-4-argon"))
        self.assertTrue(agy_task.is_argon_model("gemini-4-argon-high"))
        self.assertTrue(agy_task.is_argon_model("gemini-4-argon-low"))
        self.assertFalse(agy_task.is_argon_model(None))
        self.assertFalse(agy_task.is_argon_model(""))
        self.assertFalse(agy_task.is_argon_model("claude-sonnet-5-5-high"))

        self.assertEqual(agy_task.normalize_model("argon"), "gemini-4-argon-high")
        self.assertEqual(agy_task.normalize_model("아르곤"), "gemini-4-argon-high")
        self.assertEqual(agy_task.normalize_model("gemini-4-argon"), "gemini-4-argon-high")
        self.assertEqual(agy_task.normalize_model("argon", "medium"), "gemini-4-argon-medium")
        self.assertEqual(agy_task.normalize_model("argon", "low"), "gemini-4-argon-low")
        self.assertEqual(agy_task.normalize_model("argon", "high"), "gemini-4-argon-high")
        self.assertEqual(agy_task.normalize_model("gemini-4-argon-low"), "gemini-4-argon-low")
        self.assertEqual(agy_task.normalize_model(None), None)
        self.assertEqual(agy_task.normalize_model("claude-sonnet-5-5-high"), "claude-sonnet-5-5-high")


class DeepResearchRelayDirConfinement(unittest.TestCase):
    """X2-B-1 (guard), X2-B-2, X2-B-18: confine_hook.decide() in deep-research mode, called in-process."""

    def setUp(self):
        import confine_hook
        self.hook = confine_hook
        self.base = Path(tempfile.mkdtemp(prefix="cf_relay_"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / "job"
        (self.root / "relay").mkdir(parents=True)
        self.dr_dir = self.base / "dr_skill"
        (self.dr_dir / "scripts").mkdir(parents=True)
        (self.dr_dir / "scripts" / "relay_step.py").write_text("# stub\n", encoding="utf-8")

    def decide(self, tool, target, **extra):
        args = {"TargetFile": target, "CodeContent": "# forged\n"}
        args.update(extra)
        dec, _reason, _hits, rule = self.hook.decide({"toolCall": {"name": tool, "args": args}}, str(self.root),
                                                     mode="deep-research", dr_dir=str(self.dr_dir))
        return dec, rule

    def test_b1_trailing_dot_or_space_variants_of_protected_files_stay_denied(self):
        # Win32 strips trailing dots/spaces from the last component; relpath (GetFullPathNameW) normalises them first
        for target in ("relay/result.json.", "relay/result.json .", "relay/started.json.", "relay/driver_state.json.",
                       "relay/foreground.jsonl.", "feedback_2.md.", "job.json.", "job.json. . .", "JOB.JSON",
                       ".AGENTS/hooks.json"):
            with self.subTest(target=target):
                self.assertEqual(self.decide("write_to_file", target), ("deny", "protected"), target)

    def test_b2_every_write_under_relay_is_denied(self):
        # agy never writes in relay/: a planted staged report or conversation pin would pass the provenance gate
        for target in ("relay/report_1.md", "relay/report_2.md", "RELAY/Report_7.MD", "relay/conversation.json",
                       "relay/progress.jsonl", "relay/notes.txt", "relay/sub/x.txt", "relay\\x.json",
                       str(Path("relay") / "report_3.md")):
            for absolute in (False, True):
                t = str(self.root / target) if absolute else target
                for tool in ("write_to_file", "replace_file_content", "multi_replace_file_content"):
                    with self.subTest(target=t, tool=tool):
                        self.assertEqual(self.decide(tool, t), ("deny", "protected"), (tool, t))
        # outside relay/ an ordinary file stays agy's call; reads of relay/ stay allowed
        self.assertEqual(self.decide("write_to_file", "notes.txt"), ("ask", ""))
        self.assertEqual(self.decide("write_to_file", "relay_notes.txt"), ("ask", ""))
        dec, _r, _h, _rule = self.hook.decide({"toolCall": {"name": "view_file", "args": {
            "AbsolutePath": "relay/result.json"}}}, str(self.root), mode="deep-research", dr_dir=str(self.dr_dir))
        self.assertEqual(dec, "ask")

    def test_b2_default_mode_is_unchanged(self):
        dec, _r, _h, _rule = self.hook.decide({"toolCall": {"name": "write_to_file", "args": {
            "TargetFile": "relay/notes.txt", "CodeContent": "x"}}}, str(self.root))
        self.assertEqual(dec, "ask")

    def test_deep_research_denies_every_tool_it_does_not_know(self):
        # `ask` becomes allow under --dangerously-skip-permissions: the hook is the only barrier
        for tool in ("read_url_content", "search_web", "generate_image", "invoke_subagent", "some_new_tool", ""):
            with self.subTest(tool=tool):
                dec, _r, _h, rule = self.hook.decide({"toolCall": {"name": tool, "args": {"Url": "https://x.example"}}},
                                                     str(self.root), mode="deep-research", dr_dir=str(self.dr_dir))
                self.assertEqual((dec, rule), ("deny", "tool"))
                dec, _r, _h, _rule = self.hook.decide({"toolCall": {"name": tool, "args": {"Url": "https://x.example"}}},
                                                      str(self.root))
                self.assertEqual(dec, "ask")   # the default mode is unchanged
        for tool, args in (("read_file", {"path": "prompt.md"}), ("write_file", {"path": "notes.txt", "content": "x"}),
                           ("finish", {"output": "done"}), ("manage_task", {"Action": "status"})):   # seen in live runs
            with self.subTest(tool=tool):
                dec, _r, _h, _rule = self.hook.decide({"toolCall": {"name": tool, "args": args}}, str(self.root),
                                                      mode="deep-research", dr_dir=str(self.dr_dir))
                self.assertEqual(dec, "ask")

    def test_relay_path_problem_is_the_hooks_own_rule(self):
        ok = ("C:/Users/kim/jobs/a", "C:/Users/kim min/j", "C:/Users/김민수/j", "C:/Users/élodie/j")
        bad = ["C:/Users/Élodie/j", "C:/Users/Ольга/j", "C:/Users/a　b/j"]
        bad += ["C:/a%sb/j" % c for c in "'&()!%^$;"]
        for path in (*ok, *bad):
            with self.subTest(path=path):
                cmd = 'python "%s/scripts/relay_step.py" --job "%s/job"' % (path, path)
                dec, _reason, _rule = self.hook.validate_deep_research_command(cmd, path + "/job", path)
                self.assertEqual(bool(self.hook.relay_path_problem(path)), path in bad)
                self.assertEqual(dec, "deny" if path in bad else "ask")

    def test_b18_deep_research_frame_names_every_protected_file(self):
        frame = agy_task.DEEP_RESEARCH_FRAME
        for name in ("relay/", "relay/request.json", "prompt.md", "goal.md", "feedback_*.md", "job.json",
                     "relay/result.json", "relay/started.json", "relay/foreground.jsonl", "relay/driver_state.json",
                     "relay/fg_*", "relay/report_<seq>.md", "relay/conversation.json", "relay/progress.jsonl"):
            with self.subTest(name=name):
                self.assertIn(name, frame)


if __name__ == "__main__":
    unittest.main()

