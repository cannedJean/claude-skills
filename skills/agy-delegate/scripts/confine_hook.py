#!/usr/bin/env python3
"""confine_hook.py - agy PreToolUse hook that confines every tool call to one directory (the work dir).

agy_task.py installs it as <workdir>/.agents/hooks.json for the duration of a run. agy runs hook commands
with the working directory set to the folder holding hooks.json and pipes the tool call as JSON on stdin;
the hook answers with {"decision": ...} on stdout:

  deny  a hard block: any path argument resolving outside the root, UNC / device / drive-relative paths,
        file: URLs outside the root, hard-linked files (their data may live outside; realpath cannot tell),
        traversal look-alikes such as ".. " or "...", writes into the root's .agents/ or .agy_task/, every shell tool
        (a program agy starts could read any file, which no argument check can see), browser and MCP tools.
        The log entry names the rule that fired: shell, tool, path, hard_link, protected, inlined or error.
  ask   no objection: agy's own permission rules decide as usual (measured: it never grants more than
        agy would without the hook; an empty or unreadable answer counts as deny, so this hook fails closed).

In deep-research mode (AGY_CONFINE_MODE="deep-research"):
  - Every tool that is not named here (READ_TOOLS, WRITE_TOOLS, run_command, DR_OTHER_TOOLS) is denied with rule "tool":
    these runs pass --dangerously-skip-permissions, so "ask" means allow. Question tools are refused with guidance.
  - READ_TOOLS are permitted inside <workdir> and AGY_CONFINE_DR_DIR.
  - Write tools are permitted only inside <workdir>, and caller control files (prompt.md, goal.md, feedback_*.md,
    job.json, and EVERY path under relay/: relay/request.json, relay/result.json, relay/started.json,
    relay/foreground.jsonl, relay/fg_* (R6 foreground tracer files), relay/driver_state.json, the staged reports
    relay/report_<seq>.md, the conversation pin relay/conversation.json, relay/progress.jsonl; relay_step.py's own
    writes come from its child processes, which this hook never sees) and every *.py file are denied with rule
    "protected".
  - Also denied there with rule "protected": files with an executable/script extension (.bat .cmd .com .exe .ps1
    .psm1 .vbs .vbe .js .jse .wsf .wsh .lnk .pif .scr .msc .hta .cpl), Python artefacts (.py .pyw .pyc .pyo .pyz
    .pth), anything under __pycache__, and files named python/python3/py with any extension.
  - run_command must match exactly INTERP [FLAGS] SCRIPT --job JOB (also --job=JOB; no trailing --worker or any
    other argument: relay_step.py starts its own worker, on Windows through WMI first and Popen as the fallback;
    agy never does) (no ' ^ % ! & | < > ( ) ; ` $ or
    newline anywhere; only ASCII space/tab between tokens; tokens fully double-quoted or unquoted; paths compared
    literally, ASCII A-Z case and separator folded only, non-ASCII case look-alikes refused): INTERP a bare python / python3 / py (optionally .exe) or the literal sys.executable, FLAGS from
    -u -B -E -s -S -O -OO, SCRIPT the canonical
    <AGY_CONFINE_DR_DIR>/scripts/relay_step.py --job <workdir> without shell chaining / redirections; any other
    script (a relay_step.py in the work dir included) and all other shell commands are denied with rule "shell".

Environment (set by agy_task.py): AGY_CONFINE_ROOT (the root; default: the parent of the cwd),
AGY_CONFINE_LOG (JSON-lines decision log), AGY_CONFINE_INLINED (JSON list of root-relative files whose full text
the prompt already holds), AGY_CONFINE_MODE, AGY_CONFINE_DR_DIR. Python 3.9+, stdlib only.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shlex
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

IS_WINDOWS = sys.platform == "win32"
PROTECTED = (".agents", ".agy_task")  # hook config and launcher metadata: readable, never writable
READ_TOOLS = {"view_file", "view_file_outline", "view_code_item", "view_content_chunk", "list_dir", "grep_search",
              "find_by_name", "codebase_search", "search_in_file", "read_file", "read_notebook"}
VIEW_TOOLS = {"view_file", "view_file_outline", "view_code_item", "view_content_chunk", "read_file"}
# deep-research mode runs agy with --dangerously-skip-permissions, where `ask` is allow: only tools named here pass
WRITE_TOOLS = {"write_to_file", "write_file", "replace_file_content", "multi_replace_file_content"}
DR_OTHER_TOOLS = {"finish", "manage_task"}   # agy's own bookkeeping, seen in live runs
SHELL_TOOLS = {"run_command", "send_command_input", "read_terminal", "command_status"}
# file contents and prose, never a path: skipped when scanning arguments (anything else that looks like a path
# - absolute, rooted, ~, file:, or with a .. segment - is checked whatever its key, e.g. a glob Pattern)
TEXT_KEYS = {"codecontent", "replacementcontent", "targetcontent", "instruction", "description", "toolaction",
             "toolsummary", "query", "searchquery", "commandline", "input", "prompt", "message", "content", "text",
             "explanation", "summary", "title", "question", "questions", "options", "option", "choices", "choice",
             "header", "label", "answer", "rationale", "placeholder"}
# /teamwork in the default mode: the team's coordination files live in <workdir>/.agents/teamwork/ (writable; the rest
# of .agents/ stays protected), in agy's scratch folder for the run's conversation and in
# brain/<id>/teamwork_prompt_<conversation>.md. The first conversation the run touches there is pinned (a state file
# next to AGY_CONFINE_LOG); any other conversation stays denied. agy's own plugin skills are readable, never writable.
TEAMWORK_DIR = (".agents", "teamwork")
CONVERSATION_ID = re.compile(r"^[0-9a-f][0-9a-f-]{7,63}$", re.I)
BRAIN_PROMPT = re.compile(r"^teamwork_prompt_([0-9a-f][0-9a-f-]{7,63})\.md$", re.I)
QUESTION_TOOLS = {"ask_question", "ask_user", "ask_followup_question"}
HEADLESS_QUESTION = ("this is a headless run and nobody can answer questions: do not ask. Proceed with reasonable "
                     "defaults and state the assumptions you made in your result.")
PATH_KEY = re.compile(r"(path|paths|file|files|dir|dirs|directory|directories|folder|cwd|uri|url|location|root|target)$",
                      re.I)
URL_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]+)://", re.I)
DOTDOT = re.compile(r"(^|[\\/])\.\.([\\/]|$)")

# Metacharacters for shell chaining and redirection
SHELL_META_RE = re.compile(r"""[&|;`><\r\n]|\$\(""")
# token 0: a bare interpreter name (no path: never a copy agy could have planted) or exactly sys.executable
PYTHON_EXE_RE = re.compile(r"^(python3?|py)(\.exe)?\Z", re.I | re.A)  # re.A: no Unicode case look-alikes
# deep-research: nothing agy writes in the work dir may be runnable (Windows executables/scripts) or importable
EXEC_EXTS = (".bat", ".cmd", ".com", ".exe", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".lnk",
             ".pif", ".scr", ".msc", ".hta", ".cpl", ".py", ".pyw", ".pyc", ".pyo", ".pyz", ".pth",
             ".dll", ".pyd", ".msi", ".reg", ".url", ".sct", ".jar")
PROTECTED_NAMES = ("pyvenv.cfg",)  # a pyvenv.cfg next to a copied interpreter redirects its sys.prefix
# cmd.exe looks in the current directory before PATH: no python/python3/py with any extension either
INTERPRETER_STEMS = ("python", "python3", "py")
ALLOWED_PYTHON_FLAGS = frozenset({"-u", "-B", "-E", "-s", "-S", "-O", "-OO"})


def canon(p: str) -> str:
    return os.path.normcase(os.path.realpath(p))


def inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # different drives
        return False


def to_fs_path(value: str, root: str):
    """(canonical path, None) or (None, reason to deny) for one argument naming a file or directory."""
    v = value.strip()
    if v.lower().startswith("file:"):
        u = urlparse(v)
        if u.netloc and u.netloc.lower() != "localhost":
            return None, "file URL with a host"
        try:
            v = url2pathname(unquote(u.path)) if IS_WINDOWS else unquote(u.path)
        except Exception:
            return None, "malformed file URL"
    else:
        m = URL_RE.match(v)
        if m and len(m.group(1)) > 1:
            return None, None  # http(s) and friends: not a local file, agy's permission rules decide
    if v.startswith("~"):
        v = os.path.expanduser(v)
    for part in re.split(r"[\\/]", v):  # "... ", ".. ", ". ." : traversal look-alikes, never a real name
        if part and part not in (".", "..") and not part.strip(" ."):
            return None, "malformed path component " + repr(part)
    if IS_WINDOWS:
        v = v.replace("/", "\\")
        if v.startswith("\\\\?\\") and re.match(r"^\\\\\?\\[A-Za-z]:\\", v):
            v = v[4:]  # \\?\C:\x is C:\x
        if v.startswith("\\\\") or v.startswith("\\??\\"):
            return None, "UNC, device or NT object path"
        if re.match(r"^[A-Za-z]:(?![\\])", v):
            return None, "drive-relative path"
    test_path = v[2:] if re.match(r"^[A-Za-z]:", v) else v
    if ":" in test_path:
        return None, "alternate data stream or illegal colon in path"
    path = v if os.path.isabs(v) else os.path.join(root, v)
    return canon(path), None


def hard_linked(path: str) -> bool:
    try:
        st = os.stat(path)
    except OSError:
        return False
    return not os.path.isdir(path) and st.st_nlink > 1


def looks_like_path(value: str) -> bool:
    v = value.strip()
    return bool(
        re.match(r"^([A-Za-z]:|[\\/~])", v)
        or v.lower().startswith("file:")
        or DOTDOT.search(v)
        or "::" in v
        or re.search(r":[^/\\:]", v)
    )


def scan(args, root: str, key: str = ""):
    """Yield (key, raw value, canonical path or None, deny reason or None) for every path in the arguments."""
    if isinstance(args, dict):
        for k, v in args.items():
            yield from scan(v, root, str(k))
    elif isinstance(args, list):
        for v in args:
            yield from scan(v, root, key)
    elif isinstance(args, str) and args.strip():
        k = key.lower()
        if k in TEXT_KEYS:
            return
        if PATH_KEY.search(k) or looks_like_path(args):
            path, reason = to_fs_path(args, root)
            if path is not None or reason:
                yield key, args, path, reason


def agy_home() -> str:
    return canon(os.environ.get("AGY_CONFINE_AGY_HOME") or os.path.join(os.path.expanduser("~"), ".gemini"))


def pin_teamwork_conversation(cid: str) -> bool:
    """True when cid is the run's teamwork conversation: the first one seen is recorded atomically next to the run's
    log; without a log there is nowhere to pin it, so nothing outside the root is allowed (fail closed)."""
    log = os.environ.get("AGY_CONFINE_LOG")
    if not log:
        return False
    state = os.path.join(os.path.dirname(os.path.abspath(log)), "teamwork_conversation")
    cid = cid.lower()
    try:
        fd = os.open(state, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(cid)
        return True
    except FileExistsError:
        try:
            with open(state, encoding="utf-8") as f:
                return f.read().strip() == cid
        except OSError:
            return False
    except OSError:
        return False


def agy_area_allowed(path: str, name: str) -> bool:
    """Paths outside the root that /teamwork legitimately uses (see TEAMWORK_DIR)."""
    home = agy_home()
    plugins = os.path.join(home, "config", "plugins")
    if inside(path, plugins):
        return name in READ_TOOLS
    scratch = os.path.join(home, "antigravity-cli", "scratch", "teamwork")
    if inside(path, scratch) and path != scratch:
        cid = os.path.relpath(path, scratch).split(os.sep)[0]
        return bool(CONVERSATION_ID.match(cid)) and pin_teamwork_conversation(cid)
    brain = os.path.join(home, "antigravity-cli", "brain")
    if inside(path, brain):
        parts = os.path.relpath(path, brain).split(os.sep)
        m = BRAIN_PROMPT.match(parts[-1]) if len(parts) == 2 else None
        return bool(m) and pin_teamwork_conversation(m.group(1))
    return False


def is_protected_file(rel: str, mode: str = "default") -> bool:
    rel_clean = rel.replace("\\", "/")
    base_rel = rel_clean.split(":")[0]
    parts = base_rel.split("/")
    first_part = parts[0]
    if mode != "deep-research" and tuple(p.lower() for p in parts[:2]) == TEAMWORK_DIR and len(parts) > 2:
        return False   # /teamwork's own coordination files (BRIEFING, DISPATCH, ORIGINAL_REQUEST, ...)
    if first_part in PROTECTED:
        return True
    if mode == "deep-research":
        rel_lower = base_rel.lower()
        if rel_lower in (
            "relay/request.json",
            "prompt.md",
            "goal.md",
            "relay/result.json",
            "relay/started.json",
            "relay/foreground.jsonl",
            "relay/driver_state.json",
            "job.json",
        ):
            return True
        if re.match(r"^feedback_[^/]+\.md$", rel_lower):
            return True
        # X2-B-2: relay/ belongs to the caller and relay_step's own processes (whose writes are not hooked): agy
        # never writes there. This covers the R6 tracer files (relay/foreground.jsonl, relay/fg_*), the staged
        # reports (relay/report_<seq>.md), the conversation pin (relay/conversation.json) and relay/progress.jsonl
        if parts[0].lower() == "relay":
            return True
        # nothing agy writes in the work dir may be run or imported: executable/script extensions, Python artefacts,
        # __pycache__, and any file named like the interpreter (cmd.exe searches the current dir first)
        # every path part, not only the last: a folder named python.exe/ or x.bat/ is refused too
        for name in (x.lower().rstrip(". ") for x in parts):
            if (name == "__pycache__" or name.endswith(EXEC_EXTS) or name in PROTECTED_NAMES
                    or name.split(".", 1)[0] in INTERPRETER_STEMS):
                return True
    return False


def split_command_line(cmd: str) -> list[str]:
    """Tokenizes command line on whitespace while respecting single and double quotes.
    Handles mid-token quotes like --job="C:\\work dir".
    """
    tokens = []
    current = []
    in_quote = None
    for char in cmd:
        if in_quote:
            if char == in_quote:
                in_quote = None
            else:
                current.append(char)
        elif char in ('"', "'"):
            in_quote = char
        elif char.isspace():
            if current:
                tokens.append("".join(current))
                current = []
        else:
            current.append(char)
    if in_quote:
        raise ValueError(f"unclosed quote: {in_quote}")
    if current:
        tokens.append("".join(current))
    return tokens


# Exact relay shape (round 3; --worker removed in B5 fix 2): INTERP [FLAGS] SCRIPT --job JOB. No shell parsing is trusted: characters a
# shell or CreateProcess could read differently are refused outright, and every path is compared literally (case and
# separator folded only, no . / .. collapsing), so the program and script that run are exactly the ones checked.
DR_FORBIDDEN_CHARS = set("'^%!&|<>();`\r\n$")


def _dr_tokens(cmd: str):
    """[(text, quoted)] for a command line, or None: a token is either "..." (an outer pair, no other quote) or has no
    quote at all; `--job="..."` is the one exception."""
    out, i, n = [], 0, len(cmd)
    while i < n:
        if cmd[i] in " \t":
            i += 1
            continue
        if cmd[i] == '"':
            j = cmd.find('"', i + 1)
            if j < 0 or (j + 1 < n and cmd[j + 1] not in " \t"):
                return None
            out.append((cmd[i + 1:j], True))
            i = j + 1
            continue
        j = i
        while j < n and cmd[j] not in " \t":
            j += 1
        tok = cmd[i:j]
        if tok.startswith('--job="'):
            k = cmd.find('"', i + 7)
            if k < 0 or (k + 1 < n and cmd[k + 1] not in " \t"):
                return None
            out.append(("--job=" + cmd[i + 7:k], True))
            i = k + 1
            continue
        if '"' in tok:
            return None
        out.append((tok, False))
        i = j
    return out


_ASCII_FOLD = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _lit(path: str) -> str:
    return path.replace("/", "\\").translate(_ASCII_FOLD)  # ASCII A-Z only: no Unicode case mapping


def _case_lookalike(tok: str) -> bool:
    """A non-ASCII character that str.lower() would change (U+212A KELVIN SIGN -> k, U+212B, U+2126, U+0130 ...)."""
    return any(ord(c) > 127 and c.lower() != c for c in tok)


def _literal_path_ok(tok: str, wanted) -> bool:
    """tok names one of `wanted` literally: ASCII case and / vs \\ folded, nothing else (no . / .. components)."""
    if _case_lookalike(tok) or any(part in (".", "..") for part in _lit(tok).split("\\")):
        return False
    return _lit(tok) in {_lit(w) for w in wanted if w}


def _odd_whitespace(text: str) -> list:
    return sorted({c for c in text if c.isspace() and c not in " \t"})


def relay_path_problem(path: str):
    """Why validate_deep_research_command refuses every command line that names `path` (the job or the skill folder),
    else None. deep_research.py asks before it starts anything."""
    bad = _odd_whitespace(path) or sorted(DR_FORBIDDEN_CHARS.intersection(path))
    if bad:
        return "forbidden character(s) %r" % "".join(bad)
    return "a non-ASCII upper-case letter" if _case_lookalike(path) else None


def validate_deep_research_command(cmd: str, root: str, dr_dir: str, cwd: str = ""):
    """Deep-research run_command: allowed only in the exact shape INTERP [FLAGS] SCRIPT --job JOB (or --job=JOB).
    Returns (decision, reason, rule)."""
    def deny(why):
        return "deny", why + " (deep-research mode runs only: python [-u -B -E -s -S -O -OO] " \
                             "\"<dr_dir>\\scripts\\relay_step.py\" --job \"<workdir>\")", "shell"

    if not isinstance(cmd, str) or not cmd.strip():
        return deny("empty command line")
    raw = cmd.strip(" \t")
    odd_ws = _odd_whitespace(raw)
    if odd_ws or raw != raw.strip():
        return deny("only ASCII space and tab may separate tokens (found %r)" % "".join(odd_ws or raw))
    if _case_lookalike(raw.split(None, 1)[0] if raw.split() else ""):
        return deny("non-ASCII case look-alike in the interpreter")
    bad = sorted(DR_FORBIDDEN_CHARS.intersection(raw))
    if bad:
        return deny("forbidden character(s) %r in the command line" % "".join(bad))
    toks = _dr_tokens(raw)
    if not toks:
        return deny("malformed quoting: a token must be fully double-quoted or carry no quote")
    if not dr_dir:
        return deny("no deep-research skill dir (AGY_CONFINE_DR_DIR) is set")

    interp, quoted = toks[0]
    exe_ok = (not quoted and bool(PYTHON_EXE_RE.match(interp))) or _literal_path_ok(
        interp, (sys.executable, os.path.realpath(sys.executable)))
    if not exe_ok:
        return deny("interpreter %r is not a bare python/python3/py or the literal sys.executable" % interp)
    i = 1
    while i < len(toks) and not toks[i][1] and toks[i][0] in ALLOWED_PYTHON_FLAGS:
        i += 1
    if i >= len(toks):
        return deny("no script")
    expected = canon(os.path.join(dr_dir, "scripts", "relay_step.py"))
    script = toks[i][0]
    if not _literal_path_ok(script, (os.path.join(dr_dir, "scripts", "relay_step.py"), expected)):
        return deny("script %r is not literally %s" % (script, expected))
    rest = [t for t, _ in toks[i + 1:]]
    if rest[:1] == ["--job"] and len(rest) >= 2:
        job, tail = rest[1], rest[2:]
    elif rest[:1] and rest[0].startswith("--job="):
        job, tail = rest[0][len("--job="):], rest[1:]
    else:
        return deny("--job <workdir> must follow the script")
    if tail:   # nothing after the job dir (a trailing --worker included: relay_step.py spawns its worker itself)
        return deny("unexpected arguments %r" % tail)
    if not _literal_path_ok(job, (root, canon(root))):
        return deny("--job %r is not literally the work dir %s" % (job, root))
    if inside(expected, canon(root)):
        return deny("the deep-research skill's relay_step.py resolves inside the work dir")
    if hard_linked(expected):
        return "deny", f"{expected} is a hard link (it shares its data with another path); not allowed", "hard_link"
    return "ask", "", ""


def decide(payload: dict, root: str, inlined=frozenset(), mode: str = "default", dr_dir: str = ""):
    """(decision, reason, path hits, rule). inlined: canonical paths of files whose full text is in the prompt
    (view tools on them are denied). rule names why a call was denied - shell, tool, path (unreadable or outside the
    root), hard_link, protected, inlined or error - so a caller can tell an attempt to get out from a token-saving refusal."""
    root = canon(root)
    if dr_dir:
        dr_dir = canon(dr_dir)

    tc = payload.get("toolCall") or {}
    name = str(tc.get("name") or "").lower()
    args = tc.get("args") or {}

    # Browser and MCP tools are unconditionally denied
    if name.startswith("browser") or "mcp" in name:
        return "deny", f"tool {name} is disabled: this session may only touch files inside " + root, [], "tool"
    # Nobody answers in a headless run: refuse with guidance instead of letting the model invent the answers
    if name in QUESTION_TOOLS:
        return "deny", HEADLESS_QUESTION, [], "tool"

    # Shell tools handling
    if mode == "deep-research":
        if name in SHELL_TOOLS:
            if name != "run_command":
                return "deny", f"shell tool {name} is disabled in deep-research mode", [], "shell"
            cmd = args.get("CommandLine", "")
            cwd_arg = args.get("Cwd")
            cmd_cwd = root
            if cwd_arg:
                cwd_path, cwd_reason = to_fs_path(cwd_arg, root)
                if cwd_reason or not inside(cwd_path, root):
                    return "deny", f"Cwd={cwd_arg!r} is outside {root}; only paths inside it are allowed", [], "path"
                cmd_cwd = cwd_path

            dec, reason, rule = validate_deep_research_command(cmd, root, dr_dir, cmd_cwd)
            if dec != "ask":
                return dec, reason, [], rule
            return "ask", "", [], ""
    else:
        if name in SHELL_TOOLS:
            return "deny", "shell commands are disabled: this session may only touch files inside " + root, [], "shell"

    # Filesystem tools path scanning
    hits = list(scan(args, root))
    for key, raw, path, reason in hits:
        if reason:
            return "deny", f"{key}={raw!r}: {reason}; only paths inside {root} are allowed", hits, "path"

        # Boundary checks
        if mode == "deep-research" and name in READ_TOOLS:
            if not (inside(path, root) or (bool(dr_dir) and inside(path, dr_dir))):
                return "deny", f"{key}={raw!r} is outside {root} and {dr_dir}; only paths inside them are allowed", hits, "path"
        else:
            # For write tools, or default mode: must be inside root (default mode: plus /teamwork's agy areas)
            if not inside(path, root) and not (mode != "deep-research" and agy_area_allowed(path, name)):
                return "deny", f"{key}={raw!r} is outside {root}; only paths inside it are allowed", hits, "path"

        if hard_linked(path):
            return ("deny", f"{key}={raw!r} is a hard link (it shares its data with another path); not allowed",
                    hits, "hard_link")

        # Protected files check inside root for write tools
        if inside(path, root):
            rel = os.path.relpath(path, root)
            if name not in READ_TOOLS and is_protected_file(rel, mode):
                rel = rel.replace("\\", "/")
                return "deny", f"{rel} is read-only in this session", hits, "protected"

    # last, after every argument passed the checks above: a token-saving refusal must never hide an attempt to get
    # out made in the same call (that one has to be logged and counted under its own rule)
    if name in VIEW_TOOLS:
        for key, raw, path, _ in hits:
            if path in inlined:
                rel = os.path.relpath(path, root).replace("\\", "/")
                return "deny", (f"the full text of {rel} is already in your prompt: read it there instead of "
                                f"opening the file"), hits, "inlined"

    if mode == "deep-research" and name not in READ_TOOLS | WRITE_TOOLS | DR_OTHER_TOOLS:
        return "deny", f"tool {name} is disabled in deep-research mode", hits, "tool"
    return "ask", "", hits, ""


def inlined_paths(root: str) -> frozenset:
    rels = json.loads(os.environ.get("AGY_CONFINE_INLINED") or "[]")
    return frozenset(canon(os.path.join(root, r)) for r in rels if isinstance(r, str) and r)


def audit(entry: dict) -> None:
    log = os.environ.get("AGY_CONFINE_LOG")
    if not log:
        return
    try:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def main() -> int:
    entry = {"at": _dt.datetime.now().isoformat(timespec="seconds")}
    try:
        root = canon(os.environ.get("AGY_CONFINE_ROOT") or str(Path.cwd().parent))
        mode = (os.environ.get("AGY_CONFINE_MODE") or "default").strip()
        dr_dir_env = (os.environ.get("AGY_CONFINE_DR_DIR") or "").strip()
        dr_dir = canon(dr_dir_env) if dr_dir_env else ""
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        tc = payload.get("toolCall") or {}
        decision, reason, hits, rule = decide(payload, root, inlined_paths(root), mode=mode, dr_dir=dr_dir)
        entry.update(tool=tc.get("name"), decision=decision, reason=reason,
                     paths=[{"key": k, "value": v} for k, v, _, _ in hits][:8])
        if rule:
            entry["rule"] = rule
        if tc.get("name") in SHELL_TOOLS:
            entry["command"] = str((tc.get("args") or {}).get("CommandLine", ""))[:300]
    except Exception as e:  # fail closed
        decision, reason = "deny", f"confinement hook error: {type(e).__name__}: {e}"
        entry.update(decision=decision, reason=reason, rule="error")
    audit(entry)
    out = {"decision": decision}
    if reason:
        out["reason"] = reason
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
