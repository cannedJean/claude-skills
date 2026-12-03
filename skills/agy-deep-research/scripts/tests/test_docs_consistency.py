#!/usr/bin/env python3
"""test_docs_consistency.py - keeps the documentation in step with deep_research.py.

Covers:
  - SKILL.md stays within its line budget and links every reference file (and every link resolves)
  - numbers the docs quote equal the constants in the code; values that were once wrong never come back
  - example commands in the docs parse with the real argparse parser and name jobs by bare id (isolated jobs root)
  - every error code the scripts emit is documented in gates-and-exit-codes.md, and every code-like name the
    caller docs quote exists in the scripts
  - the host facts the docs state match the code: the four allowed app switches, the tool folder's file names,
    every subcommand, the research meta fields, the agy-side protected relay files
  - no removed browser / app-patch instruction and no personal data (local user paths, conversation ids, e-mail)
"""
from __future__ import annotations

import sandbox  # noqa: F401  (must stay the first import: blocks real-app access)
import argparse
import contextlib
import io
import re
import shlex
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent
SKILL_DIR = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))
import deep_research as dr  # noqa: E402
import gemini_host  # noqa: E402
import relay_step  # noqa: E402
import run_deep_research as rdr  # noqa: E402
import steps  # noqa: E402

SKILL_MD = SKILL_DIR / "SKILL.md"
AGY_SIDE_SKILL = SKILL_DIR / "references" / "SKILL.md"   # body of the agy-side skill, written for the agy agent
GATES_MD = SKILL_DIR / "references" / "gates-and-exit-codes.md"
CLI_MD = SKILL_DIR / "references" / "cli.md"
HOST_MD = SKILL_DIR / "references" / "app-mode.md"
DELEGATE_DIR = SKILL_DIR.parent / "agy-delegate"
DELEGATE_DOCS = [DELEGATE_DIR / "README.md", DELEGATE_DIR / "SKILL.md"]
SKILL_MD_MAX_LINES = 150
ALL_DOCS = sorted([SKILL_MD, SKILL_DIR / "README.md", *(SKILL_DIR / "references").glob("*.md"),
                   *(SKILL_DIR / "prompts").glob("*.md")])
CALLER_DOCS = [p for p in ALL_DOCS if p != AGY_SIDE_SKILL]
SCRIPT_SOURCES = "".join((SCRIPTS_DIR / n).read_text(encoding="utf-8") for n in
                         ("deep_research.py", "relay_step.py", "run_deep_research.py"))
ALL_SCRIPT_SOURCES = "".join(p.read_text(encoding="utf-8") for p in sorted(SCRIPTS_DIR.glob("*.py")))
# the modules whose error records reach the caller (deep_research.py, the relay, the driver and what it imports)
CODE_MODULES = ("deep_research.py", "relay_step.py", "run_deep_research.py", "steps.py", "gemini_host.py", "locators.py")
_CODE = r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+"
CODE_PATTERNS = (
    rf'code="({_CODE})"',                                     # die(..., code="X")
    rf'"code":\s*"({_CODE})"',                                # {"code": "X"}
    rf'(?:HostError|StepError|Fail)\(\s*"({_CODE})"',         # raised errors
    rf'codes\.append\("({_CODE})"\)',                         # preflight codes
    rf'Decision\(None,\s*"({_CODE})"',                        # gemini_host.decide_mode refusals
    rf'\bor\s+"({_CODE})"',                                   # fallback codes (`res.get("code") or "X"`)
    rf'\breturn\s+"({_CODE})",',                              # run_deep_research._describe
)
# values earlier revisions of the docs stated wrongly
STALE = ("420s", "600s", "--deadline 600", "11 tests", "5 deterministic", "Gemini 2.0", "ratusan", "35%",
         "Python 3.10", "2% weekly")
# instructions of the removed browser / app-patch design; none may come back in any doc
REMOVED_DESIGN = ("playwright", "remote-debugging", "patch_gemini_app", "chrome_launcher", "app.asar", "9222", "9223",
                  "9224", "--browser chrome", "--browser app", "chrome-profile", "patch_state", "GEMINI_CDP_PORT")


# the plan-card wait cap the driver uses when GEMINI_DR_PLAN_MAX_WAIT is unset
PLAN_MAX_WAIT_DEFAULT = int(re.search(r'"GEMINI_DR_PLAN_MAX_WAIT", "(\d+)"',
                                      (SCRIPTS_DIR / "run_deep_research.py").read_text(encoding="utf-8")).group(1))


def emitted_codes() -> set:
    """Every error code the scripts can put in a result or an error record (scanned from the source, plus the
    relay's own tables)."""
    found: set = set()
    for name in CODE_MODULES:
        src = (SCRIPTS_DIR / name).read_text(encoding="utf-8")
        for pat in CODE_PATTERNS:
            found |= set(re.findall(pat, src))
        for m in re.finditer(r"\bfail_job\(", src):   # fail_job(job_dir, job, res, "CODE", ...), maybe on a later line
            first = re.search(rf'"({_CODE})"', src[m.end():m.end() + 300])
            if first:
                found.add(first.group(1))
    src = (SCRIPTS_DIR / "deep_research.py").read_text(encoding="utf-8")
    assert 'code=f"EMPTY_{label.upper()}"' in src, "resolve_text_input changed: update the EMPTY_* codes below"
    found |= {"EMPTY_PROMPT", "EMPTY_GOAL", "EMPTY_FEEDBACK"}
    found |= set(relay_step.DRIVER_ERROR_CODES) | {code for _needle, code, _rc, _hint in relay_step.FAILURES}
    found |= set(rdr.JOB_LEVEL_CODES) | set(dr.RESEARCH_LATER_CODES)
    return found


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def rel(path: Path) -> str:
    return path.relative_to(SKILL_DIR).as_posix()


def doc_commands(path: Path) -> list[str]:
    """deep_research.py invocations inside fenced code blocks, continuation lines joined, comments dropped."""
    cmds = []
    for block in re.findall(r"```[a-z]*\n(.*?)```", text(path), re.S):
        joined = re.sub(r"[\\`]\n\s*", " ", block)
        for line in joined.splitlines():
            m = re.match(r"\s*(?:\$DR|python\s+\"?(?:[^\s\"]*[/\\])?deep_research\.py\"?)\s+(.*)", line)
            if m:
                cmds.append(re.sub(r"\s+#\s.*$", "", m.group(1)).strip())
    return cmds


class DocsConsistencyTestCase(unittest.TestCase):
    def test_skill_md_line_budget(self) -> None:
        self.assertLessEqual(len(text(SKILL_MD).splitlines()), SKILL_MD_MAX_LINES)

    def test_skill_md_links_every_reference_and_links_resolve(self) -> None:
        body = text(SKILL_MD)
        for ref in (SKILL_DIR / "references").glob("*.md"):
            self.assertIn(f"references/{ref.name}", body, f"SKILL.md does not say when to read {ref.name}")
        for doc in CALLER_DOCS:
            for target in re.findall(r"\]\(([^)#]+\.md)\)", text(doc)):
                self.assertTrue((doc.parent / target).is_file(), f"{rel(doc)} links to missing {target}")

    def test_no_stale_values(self) -> None:
        for doc in ALL_DOCS:
            body = text(doc)
            for bad in STALE:
                self.assertNotIn(bad, body, f"{rel(doc)} still contains {bad!r}")

    def test_approval_reason_minimum_matches_constant(self) -> None:
        found = []
        for doc in CALLER_DOCS:
            for line in text(doc).splitlines():
                if "--reason" in line or "APPROVAL_GATE_REASON_TOO_SHORT" in line:
                    found += [int(n) for n in re.findall(r"(\d+)\+? characters", line)]
        self.assertTrue(found, "no doc states the --reason minimum")
        self.assertEqual(set(found), {dr.MIN_REASON_CHARS})

    def test_durations_in_caller_docs_are_code_constants(self) -> None:
        allowed = {dr.DEFAULT_TIMEOUT, dr.DEFAULT_PLAN_DEADLINE, dr.ARGON_TIMEOUT, dr.ARGON_PLAN_DEADLINE,
                   int(steps.StepConfig.stall_s), dr.SIGNIN_TIMEOUT_S, PLAN_MAX_WAIT_DEFAULT}
        for doc in CALLER_DOCS:
            for n in re.findall(r"(?<![\w.])(\d{3,4})\s?s\b", text(doc)):
                self.assertIn(int(n), allowed, f"{rel(doc)} quotes {n}s, which is no timeout constant")

    def test_report_minimum_not_misquoted(self) -> None:
        for doc in ALL_DOCS:
            for n in re.findall(r">=\s*(\d+)\s*char", text(doc)):
                self.assertIn(int(n), {dr.REPORT_MIN_CHARS, dr.MIN_REASON_CHARS, 2500},
                              f"{rel(doc)} quotes a {n}-character threshold")

    def test_listed_sensitive_keywords_are_real(self) -> None:
        for doc in ALL_DOCS:
            for line in text(doc).splitlines():
                if "keyword" not in line.lower():
                    continue
                for word in re.findall(r"`([가-힣]+)`", line):
                    self.assertTrue(any(kw in word for kw in dr.SENSITIVE_KEYWORDS),
                                    f"{rel(doc)} lists {word!r}, which SENSITIVE_KEYWORDS does not match")

    def test_python_version_is_stated_once_consistently(self) -> None:
        versions = set()
        for doc in ALL_DOCS:
            versions |= set(re.findall(r"Python (3\.\d+)(?:\+| or newer)", text(doc)))
        self.assertEqual(versions, {"3.9"})
        self.assertIn("Python 3.9+", dr.__doc__)

    def test_example_commands_parse_and_use_isolated_job_ids(self) -> None:
        parser = dr.build_parser()
        seen = 0
        for doc in CALLER_DOCS:
            for cmd in doc_commands(doc):
                seen += 1
                err = io.StringIO()
                try:
                    with contextlib.redirect_stderr(err):
                        ns = parser.parse_args(shlex.split(cmd))
                except SystemExit:
                    self.fail(f"{rel(doc)}: `{cmd}` does not parse: {err.getvalue().strip().splitlines()[-1:]}")
                job = getattr(ns, "job", None)
                if job:
                    self.assertFalse(job.startswith(".") or "/" in job or "\\" in job,
                                     f"{rel(doc)}: `{cmd}` names the job by path; use a bare id (GIT_REPO_ESCAPE inside a repo)")
        self.assertGreaterEqual(seen, 10, "expected the docs to carry example commands")

    def test_no_control_characters_in_docs_or_scripts(self) -> None:
        files = [*ALL_DOCS, *SCRIPTS_DIR.glob("*.py"), *TESTS_DIR.glob("*.py")]
        for f in files:
            bad = sorted({hex(ord(c)) for c in f.read_text(encoding="utf-8") if ord(c) < 32 and c not in "\n\t\r"})
            self.assertEqual(bad, [], f"{f.name} contains control characters (a mangled escape?)")

    def test_skill_md_shows_every_supervised_step(self) -> None:
        subcommands = [shlex.split(c)[0] for c in doc_commands(SKILL_MD)]
        for step in ("preflight", "setup", "signin", "init", "plan", "edit", "approve", "collect", "auto", "app"):
            self.assertIn(step, subcommands, f"SKILL.md has no example for `{step}`")

    def test_every_emitted_code_is_documented_in_gates(self) -> None:
        body = text(GATES_MD)
        codes = emitted_codes()
        self.assertGreater(len(codes), 80, "the code scan found too little: check CODE_PATTERNS")
        missing = sorted(c for c in codes if f"`{c}`" not in body)
        self.assertEqual(missing, [], "codes the scripts emit but gates-and-exit-codes.md does not document")

    def test_code_names_in_caller_docs_exist_in_the_scripts(self) -> None:
        for doc in CALLER_DOCS:
            for name in set(re.findall(rf"`({_CODE})`", text(doc))):
                self.assertIn(name, ALL_SCRIPT_SOURCES, f"{rel(doc)} names `{name}`, which no script contains")

    def test_no_removed_design_in_any_doc(self) -> None:
        for doc in [*ALL_DOCS, *DELEGATE_DOCS]:
            body = text(doc)
            for bad in REMOVED_DESIGN:
                self.assertNotIn(bad, body, f"{doc.name} still contains {bad!r} (removed browser / app-patch design)")

    def test_no_personal_data_in_docs(self) -> None:
        patterns = (r"[A-Za-z]:\\+Users\\+(?!<)", r"gemini\.google\.com/app/[0-9a-f]{8,}", r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}")
        for doc in [*ALL_DOCS, *DELEGATE_DOCS]:
            for pat in patterns:
                self.assertIsNone(re.search(pat, text(doc)), f"{doc.name} matches {pat}: use a placeholder")

    def test_host_doc_lists_exactly_the_allowed_switches(self) -> None:
        allowed = {"--user-data-dir", *gemini_host.ALLOWED_FLAG_SWITCHES}
        body = text(HOST_MD)
        for sw in allowed:
            self.assertIn(f"`{sw}", body, f"app-mode.md does not list {sw}")
        for doc in ALL_DOCS:
            for sw in re.findall(r"`(--(?:disable|enable|user-data|remote|load|proxy|inspect)[\w-]*(?:=[^`<\s]*)?)", text(doc)):
                self.assertIn(sw.split("=")[0] if sw.startswith("--user-data-dir") else sw, allowed,
                              f"{rel(doc)} names the app switch {sw}, which the host does not allow")

    def test_tool_paths_match_the_code(self) -> None:
        env = {"LOCALAPPDATA": "C:\\LA"}
        profile = gemini_host.default_profile_dir(env)
        state = gemini_host.default_state_path(env)
        tool = profile.rsplit("\\", 1)[0].replace("C:\\LA", "%LOCALAPPDATA%")
        bodies = "".join(text(d) for d in CALLER_DOCS)
        for leaf in (profile.rsplit("\\", 1)[1], "locators.local.json", "venv", state.rsplit("\\", 1)[1]):
            self.assertIn(f"{tool}\\{leaf}", bodies.replace("`", ""), f"no doc names {tool}\\{leaf}")
        self.assertTrue(rdr.locator_override_path().endswith("locators.local.json"))
        self.assertEqual(gemini_host.DESKTOP_NAME, "agy-deep-research")
        self.assertIn(f"`{gemini_host.DESKTOP_NAME}`", text(HOST_MD))

    def test_cli_doc_covers_every_subcommand_and_meta_field(self) -> None:
        body = text(CLI_MD)
        sub = next(a for a in dr.build_parser()._actions if isinstance(a, argparse._SubParsersAction))
        for name in sub.choices:
            self.assertIn(f"| `{name}` |", body, f"cli.md has no row for `{name}`")
        for field in dr.RESEARCH_META_FIELDS:
            self.assertIn(f"`{field}`", body, f"cli.md does not explain `{field}`")

    def test_no_subcommand_accepts_show(self) -> None:
        parser = dr.build_parser()
        for cmd in (["plan", "--job", "x"], ["doctor"], ["signin"], ["collect", "--job", "x"]):
            with self.subTest(cmd=cmd), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    parser.parse_args([*cmd, "--show"])

    def test_delegate_docs_list_the_protected_relay_files(self) -> None:
        hook = (DELEGATE_DIR / "scripts" / "confine_hook.py").read_text(encoding="utf-8")
        self.assertIn('if parts[0].lower() == "relay":', hook, "the hook no longer protects all of relay/: update")
        for doc in DELEGATE_DOCS:
            body = text(doc)
            for name in ("job.json", "prompt.md", "goal.md", "feedback_*.md", "relay/request.json", "relay/result.json",
                         "relay/started.json", "relay/foreground.jsonl", "relay/driver_state.json",
                         "relay/report_<seq>.md", "relay/conversation.json", "relay/progress.jsonl"):
                self.assertIn(name, body, f"agy-delegate {doc.name} does not list {name}")
            self.assertIn("relay_step.py --job <workdir>", body)


if __name__ == "__main__":
    unittest.main()
