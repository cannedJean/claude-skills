"""run_deep_research.py - Gemini Deep Research driver (one step per run) for the relay (relay_step.py).

Runs one step on the Gemini desktop app through Windows UI Automation on the tool's hidden desktop
(gemini_host.Host for the instance, uia_backend.UiaTree for the tree, steps.py for the step logic):

  plan    new chat -> model / thinking level -> Deep Research -> prompt -> send; prints `[CONVERSATION] {...}` once
          the chat's URL binds, then cancels the plan card's countdown and prints the
          `=== [PLAN_REVIEW_HOOK_START] ===` block {"event", "status", "url", "plan", "plan_count" (plan-control turns),
          "cancel" (how the countdown was stopped)}.
  edit    on --resume-url: `연구 계획 수정` -> feedback -> send -> the revised card (countdown cancelled) -> the same block
          (event on_plan_revised). The previous step's cancel result comes from <job>/relay/driver_state.json.
  probe   read-only; prints one JSON line {"start_enabled": bool, "plan_cards": int, "research_started": bool,
          "url": str} (an active start button on any plan card, the number of plan-control turns, i.e. turns holding
          any plan control, a startless one included - the same count as `plan_count` above -, whether a research
          signal (status, thought title or done phrase) follows the newest plan-control turn, the bound
          conversation's URL).
  approve on --resume-url, only with this job's reviewed driver state for that URL (relay/driver_state.json from the
          plan/edit step; else PLAN_CARD_STALE before anything is touched): `[CONVERSATION]`, then steps.approve with
          expect_cards = the reviewed plan-control turn count, printing `Clicking '연구 시작'` right before its single
          plan_start Invoke and `Deep Research is running in the background` once a progress signal is seen; then
          the research path below.
  collect on --resume-url: `[CONVERSATION]`, then the research path. Never invokes anything but the stall recovery.
  auto    the plan path (prints the `--- [Research Plan] ---` block, no PLAN_REVIEW_HOOK block, saves the driver
          state), then approve with expect_cards = the plan's count, then the research path. The plan_start Invoke
          lives in steps.approve only.
  research path (approve / collect / auto): steps.wait_research with `[Ns] Progress: <text>` lines and
          steps.recover_conversation as its one stall recovery; when the wait ended, one `[RESEARCH_META] {json}` line
          {host_mode, switches (allowed switch NAMES on the running browser's command line, never a value),
          longest_no_change_s, recoveries, research_completion_verified (False on D1, else True only when the wait
          completed), report_warnings (structural_check, success only)} - also before the error record when the wait
          or the extraction failed. Then steps.extract_report (re-binds the job URL exactly; CONVERSATION_MISMATCH /
          REPORT_EMPTY print and write nothing), the scrubbed Markdown to --output (atomic), the META line,
          `[REPORT_PROVENANCE] {conversation_id, url, report_title}` as the last line before
          `=== DEEP RESEARCH REPORT START ===`, the report, `=== DEEP RESEARCH REPORT END ===`.

Every step holds the host lock (HOST_BUSY when another step holds it) and touches host.json after success. A failure
prints one JSON line {"status": "error", "code", "message"?, "details"?} on stdout and the same record, with
"exit_code", after `[DRIVER_ERROR] ` on stderr (the relay maps it); exit 2 = the job / caller decides, 3 = environment
or UI drift (exit_code_for). Everything printed passes privacy.scrub.
"""
import argparse
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gemini_host  # noqa: E402
import locators  # noqa: E402
import privacy  # noqa: E402
import relay_step  # noqa: E402  (shared constants only: deadline, error-record prefix)
import steps  # noqa: E402
import uia_backend  # noqa: E402  (imports no comtypes: load_com() does, after the desktop switch)

DRIVER_NOT_IMPLEMENTED = {"status": "error", "code": "UIA_DRIVER_NOT_IMPLEMENTED"}   # a step without a handler
PROVENANCE_PREFIX = "[REPORT_PROVENANCE] "
CONVERSATION_PREFIX = "[CONVERSATION] "
HOOK_START = "=== [PLAN_REVIEW_HOOK_START] ==="
HOOK_END = "=== [PLAN_REVIEW_HOOK_END] ==="
PLAN_BLOCK_START = "--- [Research Plan] ---"
PLAN_BLOCK_END = "-----------------------"
LINE_PROMPT_SENT = "Prompt submitted."               # relay: prompt_sent (the request acted on the app)
LINE_EDIT_CLICKED = "Clicking '계획 수정' (edit-button)..."  # relay: edit_button_clicked
LINE_CONFIRM = relay_step.LINE_CONFIRM            # relay: confirm_clicked (printed right before the plan_start Invoke)
LINE_MONITOR = relay_step.LINE_MONITOR            # relay: monitoring (only after LINE_CONFIRM, else its guard kills us)
META_PREFIX = relay_step.RESEARCH_META_PREFIX
REPORT_START = relay_step.REPORT_START
REPORT_END = relay_step.REPORT_END
STATE_FILE = os.path.join("relay", "driver_state.json")
DRIVER_ERROR_PREFIX = relay_step.DRIVER_ERROR_PREFIX   # stderr: the record relay_step.classify reads
DEADLINE_ENV = relay_step.STEP_DEADLINE_ENV       # the relay's deadline for this run (seconds)
RELAY_PLAN_DEADLINE = relay_step.PLAN_DEADLINE    # single source: the relay's default plan/edit deadline
RELAY_AUTO_PLAN_DEADLINE = relay_step.AUTO_PLAN_DEADLINE   # relay: auto deadline = timeout + this
RELAY_RESEARCH_MARGIN = relay_step.RESEARCH_DEADLINE_MARGIN   # relay: approve/collect deadline = timeout + this
DEFAULT_TIMEOUT_S = relay_step.REPORT_TIMEOUT   # --timeout default (4200)
SETUP_MARGIN_S = 60    # host ensure, menus and typing before the timed waits of a plan/edit step
MIN_CARD_WAIT_S = 60   # measured: a plan card appears about 21 s after the send
EXTRACT_MARGIN_S = 60  # extraction, the output file and the report block after the research wait
RECOVERY_MARGIN_S = steps.recovery_budget_s(steps.StepConfig())  # worst case of one spec 11-12 recovery (205 s)
MIN_RESEARCH_WAIT_S = 60  # less is not a research wait (an already complete research is held complete_hold_s)
RESEARCH_STEPS = ("approve", "collect", "auto")
DEFAULT_MODEL = "Pro"

# exit codes (relay_step.FAILURES uses the same split): 2 = the job / caller decides, the app state is known;
# anything not listed is 3 (environment, host, UI drift or a driver bug).
EXIT_JOB = 2
EXIT_ENV = 3
JOB_LEVEL_CODES = frozenset({
    "CONVERSATION_MISMATCH", "SAFETY_BLOCKED", "GEMINI_ERROR_RESPONSE", "PLAN_TIMEOUT", "PLAN_CARD_COUNT_MISMATCH",
    "UNREVIEWED_START", "COUNTDOWN_NOT_CANCELLED", "INPUT_NOT_EMPTY", "PROMPT_READBACK_MISMATCH", "NO_PLAN_CARD",
    "MODEL_NOT_AVAILABLE", "MODEL_AMBIGUOUS", "MODEL_NOT_SELECTED", "HOST_MODE_UNAVAILABLE",
    "ALREADY_STARTED", "PLAN_CARD_STALE", "RESEARCH_NOT_STARTED", "RESEARCH_STALLED", "RECOVERY_UNAVAILABLE",
    "RESEARCH_TIMEOUT", "REPORT_EMPTY",
})

# Thinking-level words the menu may show for a requested level (the menu item names are read at run time; a ko
# account shows `높음` for "high"). The requested value itself is always tried first.
THINKING_WORDS = {
    "high": ("high", "높음"),
    "medium": ("medium", "보통", "중간"),
    "standard": ("standard", "표준"),
    "low": ("low", "낮음"),
}


def exit_code_for(code: str) -> int:
    return EXIT_JOB if code in JOB_LEVEL_CODES else EXIT_ENV


def _say(text: str) -> None:
    print(privacy.scrub(str(text)), flush=True)


# Every line the relay (relay_step.py) reads as protocol: block markers, the hook markers, the prefixed records and
# the control lines. A Gemini-derived line printed before the report block whose stripped form equals or starts with
# one of them (or is a progress line) is printed defanged (X2-C-2), so Gemini's text never stands in for the driver's.
PROTOCOL_TOKENS = tuple(t.strip() for t in (
    relay_step.REPORT_START, relay_step.REPORT_END, relay_step.PLAN_BLOCK_START, relay_step.PLAN_BLOCK_END,
    relay_step.MARK_START, relay_step.MARK_END, relay_step.PROVENANCE_PREFIX, relay_step.RESEARCH_META_PREFIX,
    relay_step.CONVERSATION_PREFIX, relay_step.DRIVER_ERROR_PREFIX, relay_step.LINE_CONFIRM, relay_step.LINE_EDIT,
    relay_step.LINE_MONITOR, relay_step.LINE_APP, relay_step.LINE_NAVIGATE, relay_step.LINE_PROMPT_SENT))
DEFANG = "> "


def defang_line(line: str) -> str:
    """`line` with DEFANG in front when its stripped form equals or starts with a protocol token or is a progress
    line; else unchanged."""
    s = (line or "").strip()
    if s and (s.startswith(PROTOCOL_TOKENS) or relay_step.PROGRESS_RE.match(s)):
        return DEFANG + line
    return line


def _plan_block(plan_text: str) -> None:
    """The `--- [Research Plan] ---` block, line by line: every plan line (already scrubbed one by one by
    extract_plan_text) defanged and scrubbed on its own, so a short block with one sensitive line never collapses
    into one redaction token that swallows the markers (X2-C-9)."""
    print("", flush=True)
    print(PLAN_BLOCK_START, flush=True)
    for line in (plan_text or "").split("\n"):
        _say(defang_line(line))
    print(PLAN_BLOCK_END, flush=True)
    print("", flush=True)


def log(msg):
    _say(f"[{time.strftime('%H:%M:%S')}] {msg}")


# --------------------------------------------------------------------------- conversation identity
# The same url parser lives in relay_step.py and deep_research.py (tests/test_conversation_identity.py keeps
# the three in step).
_CONVERSATION_PATH_RE = re.compile(r"(?:^|/)app/([A-Za-z0-9_-]+)(?:/|$)", re.IGNORECASE)
_GEMINI_HOSTS = ("gemini.google.com",)


def conversation_id_from_url(url):
    """'https://gemini.google.com/app/<id>' (also /u/<n>/app/<id>, ?query, #fragment, trailing /) -> '<id>', else None.
    Only the Gemini app's own host counts."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or (parts.hostname or "") not in _GEMINI_HOSTS:
        return None
    m = _CONVERSATION_PATH_RE.search(parts.path)
    return m.group(1).lower() if m else None


def format_report_provenance(result):
    """The stdout line the relay turns into result.json provenance; printed right before the report block."""
    return PROVENANCE_PREFIX + json.dumps({k: result.get(k) for k in ("conversation_id", "url", "report_title")}, ensure_ascii=False)


def format_conversation_line(conversation_id, url):
    """The stdout line the relay persists (relay/conversation.json) the moment the step's conversation is bound,
    so a later collect finds the research even when this run fails or dies."""
    return CONVERSATION_PREFIX + json.dumps({"conversation_id": conversation_id, "url": url}, ensure_ascii=False)


REQUIRED_XML_TAGS = (
    "research_objective",
    "context_and_scope",
    "investigation_axes",
    "source_governance",
    "output_format",
)


def has_full_xml_prompt_structure(text: str) -> bool:
    clean = (text or "").strip()
    return all(
        re.search(rf"<{tag}\b[^>]*>.*?</{tag}>", clean, re.S | re.I)
        for tag in REQUIRED_XML_TAGS
    )


def build_structured_xml_prompt(
    objective: str,
    context_scope: str | None = None,
    axes: list[str] | None = None,
    sources_policy: str | None = None,
    output_spec: str | None = None,
    workspace_sources: str | None = None,
) -> str:
    """Wrap a topic/objective into the 5-block XML Deep Research architecture."""
    obj_clean = (objective or "").strip()
    if not re.match(
        r"^(?:compare|analyze|synthesize|evaluate|investigate|conduct|design|benchmark|분석|비교|종합|평가|조사|검증)",
        obj_clean,
        re.I,
    ):
        obj_block = (
            "Conduct a comprehensive, multi-dimensional technical analysis and comparative synthesis on the following topic:\n"
            f"{obj_clean}"
        )
    else:
        obj_block = obj_clean

    ctx_lines = []
    if context_scope and str(context_scope).strip():
        ctx_lines.append(str(context_scope).strip())
    else:
        ctx_lines.append(
            "- Scope: Self-contained multi-source investigation covering 2022–2026 production architectures, peer-reviewed literature, and empirical benchmarks.\n"
            "- Exclusions: Skip introductory textbook definitions and superficial marketing overview pages. Do not ask clarifying questions; execute the investigation directly under these declared scope bounds."
        )
    if workspace_sources and str(workspace_sources).strip():
        ctx_lines.append(
            f"- Google Workspace Data Layer Integration: Cross-reference authenticated Google Workspace entities (Drive documents/folders, Gmail threads, Google Chat) matching: {str(workspace_sources).strip()}"
        )
    ctx_block = "\n".join(ctx_lines)

    if axes:
        axes_items = [str(x).strip() for x in axes if str(x).strip()]
    else:
        axes_items = [
            "1. Core Architecture & Algorithmic Mechanics: Analyze underlying data structures, system invariants, and implementation trade-offs.",
            "2. Empirical Performance & Resource Benchmarks: Compare throughput, tail latency (p50/p95/p99), compute/memory footprint, and scalability limits.",
            "3. Operational Resilience & Edge Cases: Evaluate failure modes, recovery protocols, security/compliance implications, and production bottlenecks.",
        ]
    axes_numbered = []
    for idx, item in enumerate(axes_items, 1):
        if re.match(r"^\d+[\.)]\s+", item):
            axes_numbered.append(item)
        else:
            axes_numbered.append(f"{idx}. {item}")
    axes_numbered.append(
        "Conditional Depth-First Trigger: When primary sources or benchmarks report conflicting quantitative metrics, trace the underlying hardware specifications, dataset distributions, and measurement methodologies in the primary text to explain the discrepancy."
    )
    axes_block = "\n".join(axes_numbered)

    if sources_policy and str(sources_policy).strip():
        custom_src = str(sources_policy).strip()
        if "검증 가능한 공개 근거 불충분" not in custom_src:
            src_block = (
                f"{custom_src}\n"
                "- Epistemic Calibration: Strictly separate confirmed empirical facts from architectural hypotheses. If verified public evidence is unavailable for any metric or claim, explicitly state '검증 가능한 공개 근거 불충분 (Insufficient verified evidence)' rather than extrapolating or fabricating numbers."
            )
        else:
            src_block = custom_src
    else:
        src_block = (
            "- Prioritize Tier-1 primary sources: peer-reviewed papers (with DOI/arXiv links), official engineering specifications, standard bodies, and reproducible benchmark repositories.\n"
            "- Do not rely on unverified secondary blogs or vendor marketing claims as sole evidence.\n"
            "- Provide numbered inline citations with publication/verification dates and direct URLs.\n"
            "- Epistemic Calibration: Strictly separate confirmed empirical facts from architectural hypotheses. If verified public evidence is unavailable for any metric or claim, explicitly state '검증 가능한 공개 근거 불충분 (Insufficient verified evidence)' rather than extrapolating or fabricating numbers."
        )

    if output_spec and str(output_spec).strip():
        out_block = (
            f"{str(output_spec).strip()}\n"
            "- Mandatory Gate Invariant: Output MUST be valid GitHub-Flavored Markdown (GFM) of at least 2,500 characters (strictly >= 400 characters) with explicit top-level `#` and section `##` Markdown headings. If structured JSON is requested, embed it inside a fenced ```json code block under a dedicated `##` Markdown section."
        )
    else:
        out_block = (
            "- Format: Comprehensive GitHub-Flavored Markdown (GFM) technical report (>= 2,500 characters; strictly >= 400 characters).\n"
            "- Mandatory Heading Hierarchy:\n"
            "  # [Report Title]\n"
            "  ## 1. Executive Summary & Architectural Verdict\n"
            "  ## 2. Deep-Dive Technical Analysis by Investigation Axis\n"
            "  ## 3. Quantitative Comparison Matrix (Markdown Table with fixed metric columns)\n"
            "  ## 4. Risk Analysis, Edge Cases & Production Recommendations\n"
            "  ## 참고 출처 (Sources)"
        )

    return (
        f"<research_objective>\n{obj_block}\n</research_objective>\n\n"
        f"<context_and_scope>\n{ctx_block}\n</context_and_scope>\n\n"
        f"<investigation_axes>\n{axes_block}\n</investigation_axes>\n\n"
        f"<source_governance>\n{src_block}\n</source_governance>\n\n"
        f"<output_format>\n{out_block}\n</output_format>"
    )


def validate_edit_instructions(edit_prompt: str, allow_questions: bool = False) -> str:
    clean = (edit_prompt or "").strip()
    if not clean:
        raise ValueError("--edit-prompt cannot be empty.")
    if not allow_questions:
        patterns = (
            re.compile(r"\?\s*$", re.M),
            re.compile(r"^\s*(?:why|how\s+come|what\s+is\s+the\s+reason|can\s+you\s+explain|could\s+you\s+explain)\b", re.I | re.M),
            re.compile(r"(?:왜\s+[^\n]*?(?:인가요|입니까|했나요|선택했나요|포함했나요)|이유가\s+무엇|설명해\s*주세|답변해\s*주세)", re.M),
        )
        for pat in patterns:
            if pat.search(clean):
                raise ValueError(
                    "Edit feedback contains conversational questions (e.g. '?'). Asking questions during plan editing "
                    "causes Gemini to reply with prose instead of generating a revised Research Plan card (PLAN_CHANGED / PLAN_TIMEOUT). "
                    "Use imperative delta instructions only (Add, Remove, Reorder, Pin)."
                )
    return clean


def plan_max_wait_default():
    """Cap (s) for the plan-card wait (steps.StepConfig.card_timeout_s). GEMINI_DR_PLAN_MAX_WAIT, default 900."""
    try:
        return max(1, int(os.environ.get("GEMINI_DR_PLAN_MAX_WAIT", "900")))
    except ValueError:
        return 900


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run one Deep Research step on the local Windows Gemini desktop app "
                                                 "(UI Automation on a hidden desktop).")
    parser.add_argument("--prompt", type=str, help="Research prompt/topic to investigate.")
    parser.add_argument("--prompt-file", type=str, help="Path to a UTF-8 file containing the exact research prompt.")
    parser.add_argument(
        "--raw-prompt",
        action="store_true",
        help="Use the exact prompt string provided at invocation time without any modification.",
    )
    parser.add_argument(
        "--compose-xml",
        action="store_true",
        help="Automatically wrap a plain topic/prompt into the 5-block XML Deep Research architecture (<research_objective>, <context_and_scope>, <investigation_axes>, <source_governance>, <output_format>).",
    )
    parser.add_argument("--context-scope", type=str, help="Custom <context_and_scope> content when --compose-xml is used.")
    parser.add_argument("--axes", action="append", help="Investigation axis item(s) for <investigation_axes> (repeatable).")
    parser.add_argument("--sources-policy", type=str, help="Custom <source_governance> rules when --compose-xml is used.")
    parser.add_argument("--output-spec", type=str, help="Custom <output_format> rules when --compose-xml is used.")
    parser.add_argument("--workspace-sources", type=str, help="Google Workspace (Drive/Gmail/Chat) entities to include in <context_and_scope>.")
    parser.add_argument("--allow-questions", action="store_true", help="Bypass interrogative question check in --edit-prompt.")
    parser.add_argument("--output", type=str, help="Optional file path to save the resulting Markdown (plan step: the plan).")
    parser.add_argument("--review-plan", action="store_true",
                        help="Ignored: the auto step never runs a plan review hook (plan -> approve -> report).")
    parser.add_argument("--plan-hook", type=str,
                        help="Ignored: the auto step never runs a plan review hook (plan -> approve -> report).")
    parser.add_argument(
        "--step",
        choices=["auto", "plan", "edit", "approve", "collect", "probe"],
        default="auto",
        help=(
            "Step-by-step loop control for caller agents: "
            "'plan' (generate plan and return to caller), "
            "'edit' (modify existing plan with --edit-prompt and return revised plan), "
            "'approve' (confirm current plan and execute Deep Research), "
            "'collect' (fetch the report of a running research), "
            "'probe' (read-only look at the conversation: start button state and url), "
            "'auto' (default full flow)."
        ),
    )
    parser.add_argument("--edit-prompt", type=str, help="Modification instructions when using '--step edit'.")
    parser.add_argument("--edit-prompt-file", type=str,
                        help="Path to a UTF-8 file containing modification instructions when using '--step edit'.")
    parser.add_argument("--plan-only", action="store_true", help="Alias for '--step plan'.")
    parser.add_argument("--resume-url", type=str, help="The job's Gemini conversation URL (edit / probe / approve / collect).")
    parser.add_argument("--job-dir", type=str,
                        help="The job directory (default: the current directory, where the relay runs the driver).")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S,
                        help="Research wait budget in seconds when the relay gives no deadline (default: 4200); "
                             "under the relay the wait fits its deadline.")
    parser.add_argument("--show", action="store_true", help="Ignored: plan / edit / probe run on the hidden desktop only.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Validate the arguments and print the step that would run as JSON, without touching Gemini.")
    args = parser.parse_args(argv)

    if args.prompt_file:
        with open(args.prompt_file, "r", encoding="utf-8") as f:
            args.prompt = f.read().strip()

    if args.edit_prompt_file:
        with open(args.edit_prompt_file, "r", encoding="utf-8") as f:
            args.edit_prompt = f.read().strip()

    if args.plan_only:
        args.step = "plan"

    if args.step == "edit" and not args.edit_prompt:
        parser.error("--edit-prompt is required when --step edit is used.")
    if args.step == "edit" and args.edit_prompt:
        try:
            args.edit_prompt = validate_edit_instructions(args.edit_prompt, allow_questions=bool(args.allow_questions))
        except ValueError as e:
            parser.error(str(e))
    if args.step in ("edit", "probe", "approve", "collect") and not args.resume_url:
        parser.error(f"--resume-url (the job's conversation URL) is required when --step {args.step} is used.")
    if args.step in ("plan", "auto") and not args.prompt:
        parser.error(f"--prompt (or --prompt-file) is required when --step {args.step} is used.")
    if args.prompt and args.compose_xml and not args.raw_prompt and not has_full_xml_prompt_structure(args.prompt):
        args.prompt = build_structured_xml_prompt(
            objective=args.prompt,
            context_scope=args.context_scope,
            axes=args.axes,
            sources_policy=args.sources_policy,
            output_spec=args.output_spec,
            workspace_sources=args.workspace_sources,
        )
        log("Composed 5-block XML Deep Research prompt.")
    return args


# --------------------------------------------------------------------------- job files
STATE_KEYS = frozenset({"step", "url", "cancel", "cards", "host_mode", "browser_pid", "at"})


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def valid_state(rec) -> bool:
    """relay/driver_state.json schema: exactly STATE_KEYS with these types (agy cannot write the file, confine_hook
    protects it; anything else is treated as absent)."""
    return (isinstance(rec, dict) and set(rec) == STATE_KEYS
            and rec["step"] in ("plan", "edit")
            and isinstance(rec["url"], str) and bool(steps.CONVERSATION_RE.match(rec["url"]))
            and rec["cancel"] in ("cancel_button", "edit_fallback", "reloaded")
            and _is_int(rec["cards"]) and rec["cards"] >= 1
            and rec["host_mode"] in ("D1", "D2")
            and _is_int(rec["browser_pid"]) and rec["browser_pid"] > 0
            and isinstance(rec["at"], (int, float)) and not isinstance(rec["at"], bool))


class JobFiles:
    """The job directory: job.json (read only) and the driver's own relay/driver_state.json, which carries the
    previous plan/edit result (`cancel`, `cards`, `url`) and the job's pinned host mode to the next step. Nothing is
    written unless the directory holds a job.json (a manual run elsewhere leaves no files behind)."""

    def __init__(self, job_dir: Optional[str]):
        self.dir = os.path.abspath(job_dir or os.getcwd())

    def _read(self, rel: str) -> dict:
        try:
            with open(os.path.join(self.dir, rel), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def is_job(self) -> bool:
        return os.path.isfile(os.path.join(self.dir, "job.json"))

    def job_id(self) -> str:
        jid = self._read("job.json").get("job_id")
        return jid if isinstance(jid, str) and jid.strip() else os.path.basename(self.dir)

    def state_present(self) -> bool:
        return os.path.exists(os.path.join(self.dir, STATE_FILE))

    def state(self) -> dict:
        """The driver state, or {} when it is absent or does not match the schema exactly (valid_state)."""
        rec = self._read(STATE_FILE)
        return rec if valid_state(rec) else {}

    def pinned_mode(self, host_record: Optional[dict]) -> Optional[str]:
        """The mode this job must run on, failing closed (HostError DRIVER_STATE_MISMATCH) when the files disagree.

        - job.json host_mode (written by deep_research.py) wins and must equal the driver state's mode;
        - the driver state's mode must equal host.json's mode when host.json describes the instance the state
          recorded (same browser_pid); a D1 pin that host.json cannot confirm is never trusted;
        - a state file that is present but malformed pins D2 (never a downgrade to D1)."""
        job_mode = self._read("job.json").get("host_mode")
        job_mode = job_mode if job_mode in ("D1", "D2") else None
        st = self.state()
        if st:
            mode = st["host_mode"]
            if job_mode is not None and job_mode != mode:
                raise gemini_host.HostError("DRIVER_STATE_MISMATCH", f"job.json pins {job_mode}, driver state says {mode}")
            same = isinstance(host_record, dict) and host_record.get("browser_pid") == st["browser_pid"]
            if same and host_record.get("mode") != mode:
                raise gemini_host.HostError("DRIVER_STATE_MISMATCH",
                                            f"driver state says {mode}, the instance it recorded runs {host_record.get('mode')}")
            if not same and mode == "D1" and job_mode is None:
                raise gemini_host.HostError("DRIVER_STATE_MISMATCH",
                                            "the driver state pins D1 but no running instance confirms it; start a new job")
            return mode
        if self.state_present():
            return job_mode or "D2"
        return job_mode

    def prev_cancel(self, url: str) -> Optional[str]:
        """The previous plan/edit result's `cancel`, only when that state belongs to `url` (X2-A-14)."""
        st = self.state()
        return st["cancel"] if st and st["url"] == url else None

    def save_state(self, **fields) -> None:
        if not self.is_job():
            return
        rec = dict(self.state())
        rec.update(privacy.scrub(fields))
        rec["at"] = time.time()
        if not valid_state(rec):
            raise ValueError("driver state does not match its schema")
        path = os.path.join(self.dir, STATE_FILE)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, path)


# --------------------------------------------------------------------------- driver parts
@dataclass
class DriverParts:
    """What a step needs. `host`: gemini_host.Host (lock / ensure / touch); `open_tree(session)` -> UiTree for that
    instance (the real one switches this thread onto the hidden desktop first); `locs` / `step_config` default to
    the bundled locators (+ the tool folder's locators.local.json) and default_step_config()."""
    host: Any
    open_tree: Callable[[Any], Any]
    locs: Optional[dict] = None
    step_config: Optional[steps.StepConfig] = None


def step_deadline_s(default: int = RELAY_PLAN_DEADLINE) -> int:
    """The relay's deadline for this driver run (relay_step passes it in DEADLINE_ENV; else `default`)."""
    try:
        value = int(os.environ.get(DEADLINE_ENV, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def step_budget_s(cfg: steps.StepConfig, step: str) -> float:
    """Worst-case wall time of a plan/edit step that ends in a stop: setup, the wait before the card wait (URL
    bind for plan, Gemini's canned turn for edit), the card wait, cancel verify, the edit fallback's canned turn,
    the second verify, and a stop_response wait."""
    before = cfg.bind_timeout_s if step == "plan" else cfg.turn_timeout_s
    return (SETUP_MARGIN_S + before + cfg.card_timeout_s + cfg.cancel_verify_s + cfg.turn_timeout_s
            + cfg.cancel_verify_s + cfg.stop_timeout_s)


def research_budget_s(cfg: steps.StepConfig, step: str) -> float:
    """Worst-case wall time of an approve / collect / auto step outside the research wait (cfg.max_wait_s): setup
    (auto: the whole plan step budget), approve's progress check, the extraction, and one recovery's overrun when
    the wait is long enough for a stall to trigger it."""
    before = step_budget_s(cfg, "plan") if step == "auto" else SETUP_MARGIN_S
    if step in ("approve", "auto"):
        before += cfg.approve_verify_s
    return before + EXTRACT_MARGIN_S + (RECOVERY_MARGIN_S if cfg.max_wait_s > cfg.stall_s else 0)


def default_step_config(step: str = "plan", deadline_s: Optional[int] = None,
                        timeout_s: Optional[int] = None) -> steps.StepConfig:
    """Step timeouts that fit inside the relay's deadline (which kills the driver).

    plan / edit: the plan-card wait gets what is left after every other wait of the step, capped by
    GEMINI_DR_PLAN_MAX_WAIT; DEADLINE_TOO_SHORT when less than MIN_CARD_WAIT_S would remain.
    approve / collect / auto: the research wait (max_wait_s) gets what is left of the deadline (default when the
    relay gives none: `timeout_s` + the relay's margin for that step) after research_budget_s; auto's plan part
    gets the card wait of a plan step under RELAY_AUTO_PLAN_DEADLINE. stall_s and complete_hold_s stay the
    StepConfig defaults. DEADLINE_TOO_SHORT when less than MIN_RESEARCH_WAIT_S would remain."""
    cfg = steps.StepConfig(cancel_verify_s=5, ui_timeout_s=15, bind_timeout_s=60, turn_timeout_s=60,
                           stop_timeout_s=60)
    if step in RESEARCH_STEPS:
        return _research_config(cfg, step, deadline_s, timeout_s)
    if step not in ("plan", "edit"):
        return cfg
    deadline = step_deadline_s() if deadline_s is None else deadline_s
    cfg.card_timeout_s = 0
    left = deadline - step_budget_s(cfg, step)
    if left < MIN_CARD_WAIT_S:
        raise gemini_host.HostError("DEADLINE_TOO_SHORT", f"a {deadline}s relay deadline leaves {left:.0f}s for the plan card")
    cfg.card_timeout_s = min(left, plan_max_wait_default())
    return cfg


def _research_config(cfg: steps.StepConfig, step: str, deadline_s: Optional[int],
                     timeout_s: Optional[int]) -> steps.StepConfig:
    timeout = DEFAULT_TIMEOUT_S if timeout_s is None else timeout_s
    default = timeout + (RELAY_AUTO_PLAN_DEADLINE if step == "auto" else RELAY_RESEARCH_MARGIN)
    deadline = step_deadline_s(default) if deadline_s is None else deadline_s
    if step == "auto":
        cfg.card_timeout_s = 0
        cfg.card_timeout_s = min(max(RELAY_AUTO_PLAN_DEADLINE - step_budget_s(cfg, "plan"), MIN_CARD_WAIT_S),
                                 plan_max_wait_default())
    cfg.max_wait_s = 0
    left = deadline - research_budget_s(cfg, step)
    if left > cfg.stall_s + RECOVERY_MARGIN_S:
        left -= RECOVERY_MARGIN_S          # a recovery may start at stall_s: its overrun must fit too
    elif left > cfg.stall_s:
        left = cfg.stall_s                 # no room for a recovery: the hard cap ends the wait first
    if left < MIN_RESEARCH_WAIT_S:
        raise gemini_host.HostError("DEADLINE_TOO_SHORT", f"a {deadline}s relay deadline leaves {left:.0f}s for the research")
    cfg.max_wait_s = left
    return cfg


def locator_override_path() -> Optional[str]:
    """The one locator override file (spec R4, X2-A-7): `locators.local.json` in the tool folder (the folder of
    host.json, %LOCALAPPDATA%\\agy-deep-research), read by the driver and by doctor alike. The script folder is never
    read: the driver may run from a skill copy that setup made. None without LOCALAPPDATA (no override)."""
    try:
        return os.path.join(os.path.dirname(gemini_host.default_state_path()), "locators.local.json")
    except ValueError:
        return None


def load_bundled_locators() -> dict:
    from pathlib import Path
    override = locator_override_path()
    return locators.load_locators(Path(SCRIPT_DIR) / "locators.json", Path(override) if override else None)


def default_stub(environ=None) -> str:
    """The app's launcher stub (only ever started by gemini_host, never written to)."""
    env = os.environ if environ is None else environ
    base = env.get("LOCALAPPDATA", "")
    if not base or not base.strip():
        raise gemini_host.HostError("APP_NOT_INSTALLED", "LOCALAPPDATA is not set")
    return os.path.join(base, "Google", "Gemini", "Gemini.exe")


_GENERIC_ALL = 0x10000000


def _switch_thread_desktop(name: str) -> None:
    """OpenDesktopW(name) + SetThreadDesktop for the calling thread. Must run before comtypes is imported
    (comtypes creates its hidden STA window on the thread's desktop at import)."""
    gemini_host.refuse_in_sandbox()
    if "comtypes" in sys.modules:
        raise uia_backend.UiaUnavailable("order", "comtypes was imported before the desktop switch")
    import ctypes
    import ctypes.wintypes as wt
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.OpenDesktopW.restype = wt.HANDLE
    u32.OpenDesktopW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.BOOL, wt.DWORD]
    u32.SetThreadDesktop.restype = wt.BOOL
    u32.SetThreadDesktop.argtypes = [wt.HANDLE]
    handle = u32.OpenDesktopW(name, 0, False, _GENERIC_ALL)
    if not handle:
        raise gemini_host.HostError("HOST_DESKTOP_LOST", "the hidden desktop cannot be opened")
    if not u32.SetThreadDesktop(handle):
        raise OSError(ctypes.get_last_error(), "SetThreadDesktop failed")
    # the handle stays open while this thread is on the desktop (the process exits after the step)


def default_driver_factory(args) -> DriverParts:
    """The real host (Win32HostOS) and UIA tree. Refused inside the test sandbox before anything is touched."""
    gemini_host.refuse_in_sandbox()
    if sys.platform != "win32":
        raise uia_backend.UiaUnavailable("platform", "UI Automation is Windows only")
    os_ = gemini_host.Win32HostOS()
    cfg = gemini_host.HostConfig(stub=default_stub(), profile_dir=gemini_host.default_profile_dir())
    host = gemini_host.Host(os_, cfg)

    def open_tree(session):
        _switch_thread_desktop(session.desktop)
        com = uia_backend.load_com()
        inst = [i for i in host.instances() if i.browser_pid == session.browser_pid]
        if len(inst) != 1:
            raise gemini_host.HostError("HOST_DESKTOP_LOST", "our Gemini instance is gone")
        pids = frozenset(inst[0].pids)
        return uia_backend.UiaTree(com, lambda pid: pid in pids)

    return DriverParts(host=host, open_tree=open_tree)


class _WatchedTree:
    """UiTree proxy that prints the relay's action lines BEFORE the act that may change the conversation (fail
    closed: an act that raised may still have happened): the first act after a non-empty set_value is the send
    (`Prompt submitted.`); in an edit step an act before anything is typed is the `연구 계획 수정` click."""

    def __init__(self, tree, step: str):
        self._tree, self._step = tree, step
        self.typed = self.prompt_sent = self.edit_clicked = False

    def documents(self):
        return self._tree.documents()

    def desktop_root(self):
        return self._tree.desktop_root()

    def snapshot(self, doc_id):
        return self._tree.snapshot(doc_id)

    def act(self, node_id, pattern):
        if self.typed and not self.prompt_sent:
            self.prompt_sent = True
            _say(LINE_PROMPT_SENT)
        elif self._step == "edit" and not self.typed and not self.prompt_sent and not self.edit_clicked:
            self.edit_clicked = True
            _say(LINE_EDIT_CLICKED)
        return self._tree.act(node_id, pattern)

    def set_value(self, node_id, text):
        self.typed = bool(text)
        return self._tree.set_value(node_id, text)

    def get_value(self, node_id):
        return self._tree.get_value(node_id)


@dataclass
class StepRun:
    args: Any
    tree: Any
    locs: dict
    cfg: steps.StepConfig
    job: JobFiles
    session: Any
    host: Any = None
    meta_printed: bool = False


def _hook_block(payload: dict) -> None:
    _say(HOOK_START)
    print(json.dumps(privacy.scrub(payload), ensure_ascii=False, indent=2), flush=True)
    _say(HOOK_END)


def _plan_payload(event: str, url: str, res: dict) -> dict:
    return {"event": event, "status": "plan_ready", "url": url, "plan": res["plan_text"], "plan_count": res["cards"],
            "cancel": res["cancel"]}


def _thinking_candidates(wanted: Optional[str]) -> list:
    if wanted is None or not str(wanted).strip():
        return [None]
    w = str(wanted).strip()
    out = [w]
    for words in THINKING_WORDS.values():
        if w.casefold() in (x.casefold() for x in words):
            out += [x for x in words if x.casefold() != w.casefold()]
    return out


def _select_mode(run: StepRun) -> str:
    """The job's model (GEMINI_DR_MODE) and thinking level (GEMINI_DR_THINKING), chosen once in the new chat by the
    names the menu shows now. A thinking word the menu does not show is retried in its other language."""
    model = (os.environ.get("GEMINI_DR_MODE") or "").strip() or DEFAULT_MODEL
    cands = _thinking_candidates(os.environ.get("GEMINI_DR_THINKING"))
    for i, thinking in enumerate(cands):
        try:
            return steps.select_mode(run.tree, run.locs, run.cfg, model, thinking)
        except steps.StepError as exc:
            if exc.code == "MODEL_NOT_AVAILABLE" and exc.details.get("kind") == "thinking" and i + 1 < len(cands):
                continue
            raise
    raise AssertionError("unreachable")


def _new_plan(run: StepRun):
    """The plan path of plan and auto: new chat, mode, Deep Research, prompt, send, `[CONVERSATION]`, the plan card
    with its countdown cancelled, the driver state, the `--- [Research Plan] ---` block. -> (url, result)."""
    tree, locs, cfg = run.tree, run.locs, run.cfg
    doc = steps.ensure_fresh_chat(tree, locs, cfg)
    mode = _select_mode(run)
    log(f"Mode: {mode}")
    steps.enable_deep_research(tree, locs, cfg)
    steps.enter_prompt(tree, locs, cfg, doc, run.args.prompt)
    url = steps.send_and_bind(tree, locs, cfg, doc)
    _say(format_conversation_line(conversation_id_from_url(url), url))   # only now: the URL is bound
    res = steps.wait_plan_and_cancel(tree, locs, cfg, url, 0)
    run.job.save_state(step="plan", url=url, cancel=res["cancel"], cards=res["cards"], host_mode=run.session.mode,
                       browser_pid=run.session.browser_pid)
    _plan_block(res["plan_text"])
    return url, res


def step_plan(run: StepRun) -> None:
    url, res = _new_plan(run)
    _hook_block(_plan_payload("on_plan_generated", url, res))
    if run.args.output:
        out = os.path.abspath(run.args.output)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(privacy.scrub(f"# Research Plan\n\nURL: {url}\n\n{res['plan_text']}\n"))


def step_edit(run: StepRun) -> None:
    url = run.args.resume_url
    steps.bind_conversation(run.tree, url, run.locs)   # nothing is acted on before the job's conversation is bound
    _say(format_conversation_line(conversation_id_from_url(url), url))
    prev = run.job.prev_cancel(url)
    res = steps.edit_plan(run.tree, run.locs, run.cfg, url, run.args.edit_prompt, prev_cancel=prev)
    run.job.save_state(step="edit", url=url, cancel=res["cancel"], cards=res["cards"], host_mode=run.session.mode,
                       browser_pid=run.session.browser_pid)
    _hook_block(_plan_payload("on_plan_revised", url, res))


def step_probe(run: StepRun) -> None:
    info = steps.probe_conversation(run.tree, run.locs, run.cfg, run.args.resume_url)
    _say(json.dumps({"start_enabled": bool(info["start_enabled"]), "plan_cards": int(info["plan_cards"]),
                     "research_started": bool(info["research_started"]), "url": info["url"]}, ensure_ascii=False))


# -- approve / collect / auto: one path after the start (spec 11-9/10/12, 21.1, 23) -----------------------------
def _write_atomic(path: str, text: str) -> None:
    out = os.path.abspath(path)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = "%s.%d.tmp" % (out, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, out)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _switches(run: StepRun) -> Optional[list]:
    """Allowed switch names on our browser's command line (gemini_host.Host.browser_switches); None if unreadable."""
    try:
        return run.host.browser_switches(run.session.browser_pid) if run.host is not None else None
    except Exception:  # noqa: BLE001 - bookkeeping only, never fails the step
        return None


def _print_meta(run: StepRun, complete: bool, longest, recoveries, warnings: Optional[list] = None) -> None:
    run.meta_printed = True
    meta = {"host_mode": run.session.mode, "switches": _switches(run), "longest_no_change_s": longest,
            "recoveries": list(recoveries or []),
            # spec 23.2: the D1 fallback (no switches) is "research completion not verified"
            "research_completion_verified": bool(complete) and run.session.mode != "D1"}
    if warnings is not None:
        meta["report_warnings"] = list(warnings)
    print(META_PREFIX + json.dumps(privacy.scrub(meta), ensure_ascii=False), flush=True)


def _progress(line: str) -> None:
    """A wait progress line `[Ns] Progress: <text>` (steps scrubbed the text); the text is scrubbed again on its
    own so the relay's PROGRESS_RE still matches the line."""
    m = relay_step.PROGRESS_RE.search(line)
    if m is None:
        _say(line)
        return
    print("[%ss] Progress: %s" % (m.group(1), privacy.scrub(m.group(2))), flush=True)


def _research_to_report(run: StepRun, url: str) -> None:
    """Wait (never acts but for the one stall recovery), then extract and print the report of `url` only."""
    tree, locs, cfg = run.tree, run.locs, run.cfg

    def recover(u: str) -> bool:
        return steps.recover_conversation(tree, locs, cfg, u)

    try:
        wait = steps.wait_research(tree, locs, cfg, url, _progress, recover)
    except Exception as exc:
        # wait_research puts its bookkeeping on every error it lets out (StepError details, else `wait_info`)
        d = exc.details if isinstance(exc, steps.StepError) else (getattr(exc, "wait_info", None) or {})
        _print_meta(run, False, d.get("longest_no_change_s"), d.get("recoveries"))
        raise
    try:
        rep = steps.extract_report(tree, locs, cfg, url)
        if run.args.output:
            _write_atomic(run.args.output, rep["markdown"] + "\n")
    except Exception:
        _print_meta(run, wait.complete, wait.longest_no_change_s, wait.recoveries)
        raise
    log(f"Deep Research report complete ({len(rep['markdown'])} chars, {rep['stats'].get('headings', 0)} headings, "
        f"{rep['stats'].get('links', 0)} links)")
    _print_meta(run, wait.complete, wait.longest_no_change_s, wait.recoveries, rep["warnings"])
    print(format_report_provenance(privacy.scrub({"conversation_id": conversation_id_from_url(url), "url": url,
                                                  "report_title": rep["title"]})), flush=True)
    print(REPORT_START, flush=True)
    print(rep["markdown"], flush=True)   # scrubbed by extract_report (the --output file holds the same text)
    print(REPORT_END, flush=True)


def _approve_and_report(run: StepRun, url: str, expect_cards: int) -> None:
    res = steps.approve(run.tree, run.locs, run.cfg, url, expect_cards=expect_cards,
                        before_invoke=lambda: _say(LINE_CONFIRM))
    _say(f"{LINE_MONITOR} (signal: {res.signal}, {res.waited_s}s after the start)")
    _research_to_report(run, url)


def _research_step(fn):
    """approve / collect / auto print their one `[RESEARCH_META]` line on every exit: a failure before the wait
    (PLAN_CARD_STALE, ALREADY_STARTED, RESEARCH_NOT_STARTED, a plan error of auto, ...) prints the fields known
    by then (host_mode, switches) with research_completion_verified false, before the error record."""
    def step(run: StepRun) -> None:
        try:
            fn(run)
        except Exception:
            if not run.meta_printed:
                _print_meta(run, False, None, None)
            raise
    step.__name__ = fn.__name__
    step.__doc__ = fn.__doc__
    return step


@_research_step
def step_approve(run: StepRun) -> None:
    url = run.args.resume_url
    st = run.job.state()
    if not st or st["url"] != url:   # only the plan this job reviewed (its plan/edit step's driver state)
        raise steps.StepError("PLAN_CARD_STALE", {"reason": "no_reviewed_state"})
    steps.bind_conversation(run.tree, url, run.locs)   # nothing is acted on before the job's conversation is bound
    _say(format_conversation_line(conversation_id_from_url(url), url))
    _approve_and_report(run, url, st["cards"])


@_research_step
def step_collect(run: StepRun) -> None:
    url = run.args.resume_url
    steps.bind_conversation(run.tree, url, run.locs)
    _say(format_conversation_line(conversation_id_from_url(url), url))
    _research_to_report(run, url)


@_research_step
def step_auto(run: StepRun) -> None:
    url, res = _new_plan(run)   # no plan review hook: auto approves the plan it just made (spec 21.1)
    _approve_and_report(run, url, res["cards"])


# step name -> handler (a missing one is UIA_DRIVER_NOT_IMPLEMENTED, exit 3, nothing touched)
STEP_HANDLERS = {
    "plan": step_plan,
    "edit": step_edit,
    "probe": step_probe,
    "approve": step_approve,
    "collect": step_collect,
    "auto": step_auto,
}


def _error(code: str, message: str = "", details: Any = None, stdout_record: Optional[dict] = None) -> int:
    rc = exit_code_for(code)
    rec = {"status": "error", "code": code}
    if message:
        rec["message"] = message
    if details:
        rec["details"] = details
    rec = privacy.scrub(rec)
    print(json.dumps(stdout_record if stdout_record is not None else rec, ensure_ascii=False), flush=True)
    print(DRIVER_ERROR_PREFIX + json.dumps(dict(rec, exit_code=rc), ensure_ascii=False), file=sys.stderr, flush=True)
    return rc


def _describe(exc: BaseException):
    """-> (code, message, details) of a failed step; messages and details are scrubbed by _error."""
    if isinstance(exc, steps.StepError):
        return exc.code, "", exc.details
    if isinstance(exc, locators.LocatorMiss):
        return exc.payload.get("code") or "UI_LOCATOR_MISS", "", exc.payload
    if isinstance(exc, gemini_host.HostError):
        return exc.code, exc.message, None
    if isinstance(exc, gemini_host.HostRefused):
        return "HOST_REFUSED", f"refused: {exc.reason}", None
    if isinstance(exc, uia_backend.UiaUnavailable):
        return "UIA_UNAVAILABLE", exc.hint, {"reason": exc.reason, "detail": exc.detail}
    if isinstance(exc, locators.LocatorConfigError):
        return "LOCATOR_CONFIG_ERROR", str(exc)[:300], None
    if isinstance(exc, steps.BackendError):
        return "UIA_BACKEND_ERROR", type(exc).__name__, getattr(exc, "stop_attempt", None)
    return "DRIVER_ERROR", type(exc).__name__, None


def main(argv=None, driver_factory=None):
    args = parse_args(argv)
    if args.dry_run:
        print(json.dumps({"status": "dry_run", "step": args.step, "resume_url": args.resume_url,
                          "prompt_chars": len(args.prompt or ""), "edit_prompt_chars": len(args.edit_prompt or "")},
                         ensure_ascii=False), flush=True)
        return 0
    handler = STEP_HANDLERS.get(args.step)
    if handler is None:
        log(f"ERROR: the {args.step} step is not written for the UI Automation driver yet; nothing was run")
        return _error("UIA_DRIVER_NOT_IMPLEMENTED", f"step {args.step}", stdout_record=DRIVER_NOT_IMPLEMENTED)
    if args.show:
        log("Notice: --show is ignored; this step runs on the hidden desktop only")
    try:
        parts = (driver_factory or default_driver_factory)(args)
        # the timeouts first: a deadline too short for this step (DEADLINE_TOO_SHORT) never starts or adopts the app
        cfg = parts.step_config if parts.step_config is not None else default_step_config(args.step,
                                                                                          timeout_s=args.timeout)
        job = JobFiles(args.job_dir)
        with parts.host.lock():
            session = parts.host.ensure(job.pinned_mode(parts.host.load_state()))
            log(f"Gemini host ready: mode={session.mode} reason={session.reason or '-'}")
            tree = _WatchedTree(parts.open_tree(session), args.step)
            run = StepRun(args, tree, parts.locs if parts.locs is not None else load_bundled_locators(),
                          cfg, job, session, parts.host)
            handler(run)
            try:   # bookkeeping only: the step already acted and printed its result
                parts.host.touch(job.job_id())
            except Exception as exc:  # noqa: BLE001
                log(f"Warning: host.json was not updated after the step ({type(exc).__name__})")
        return 0
    except Exception as exc:  # noqa: BLE001 - every failure becomes one scrubbed error record
        code, message, details = _describe(exc)
        return _error(code, message, details)


if __name__ == "__main__":
    sys.exit(main())
