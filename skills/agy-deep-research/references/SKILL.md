---
name: local-gemini-deep-research
description: >-
  Use this skill when the user asks to run Gemini Deep Research (딥리서치), perform
  exhaustive web research using their Google Gemini subscription without API keys,
  or automate the locally installed Windows Gemini desktop app (`Gemini.exe`).
---

<!-- This file is the body of the agy-side skill `local-gemini-deep-research`. It lives in the Claude skill
     `agy-deep-research` as `references/SKILL.md` only as the source that `deep_research.py setup` copies to
     `~/.gemini/config/skills/local-gemini-deep-research/SKILL.md`. Its reader is the agy agent, not Claude. -->

# Local Gemini App Deep Research Skill

This skill runs **Gemini Deep Research** in the locally installed **Google Gemini Windows Desktop App** using the user's logged-in Google account, without an API key. The page driver (`run_deep_research.py`) is being replaced by a Windows UI Automation driver: until it ships, every driver step fails with `UIA_DRIVER_NOT_IMPLEMENTED`. On any error code, report it without retrying.

## Compatibility & Prerequisites

- **Supported Operating Systems**: Windows 11 / Windows 10 (x64).
- **Google Gemini Desktop App**: installed for the current Windows user. Never modify, patch, restart or launch it yourself.
- **Python Runtime**: Python 3.9+ (developed and tested on Python 3.12).
- **Google Account Authentication**: The user must be signed in to their Google account in the Gemini desktop app. The automation inherits the user's logged-in session, active Gemini Advanced / Google AI Pro subscription, and connected Google Workspace connectors (Google Drive, Gmail, Docs) without requiring external API keys.

---

## Architecture & How It Works

The previous automation (a patched app with a debugging port, or a separate browser window) has been removed. The driver is being replaced by a UI Automation driver; on any error code, report it without retrying. Never run, recreate or look for the removed patcher or launcher scripts.

---

## Prompt & Plan Review Options

| Option | Behavior |
| :--- | :--- |
| `--raw-prompt` | **Exact Prompt Preservation**: Enters the exact prompt string provided at invocation time without any agent rewriting, expansion, or modification. When the user or calling agent requests exact prompt execution, **DO NOT alter the prompt text** and pass `--raw-prompt`. |
| `--compose-xml` | **5-Block XML Prompt Composition**: Automatically wraps an unstructured plain-text prompt into the required 5-block XML architecture (`<research_objective>`, `<context_and_scope>`, `<investigation_axes>`, `<source_governance>`, `<output_format>`) using `--context-scope`, `--axes`, `--sources-policy`, `--output-spec`, and `--workspace-sources`. |
| `--review-plan` | **Interactive Stdin Plan Review Hook Loop**: Pauses when the plan is generated, emits `[PLAN_REVIEW_HOOK_START] ... [PLAN_REVIEW_HOOK_END]`, and waits on stdin for the calling agent to send `EDIT: <modification instructions>` (loops until satisfied) or `APPROVE` (starts research). |
| `--step plan \| edit \| approve` | **Step-by-Step Agent Loop Control**: Stateless CLI commands for calling agents to generate a plan (`--step plan`), iteratively modify and re-verify the plan (`--step edit --edit-prompt "..."`), and finally approve and execute Deep Research (`--step approve`). |
| `--plan-hook <cmd>` | **External Hook Script Loop**: Executes `<cmd>` whenever a plan is generated/revised, passing the plan JSON on `stdin` and reading `APPROVE` or `EDIT: <instructions>` from `stdout`. |
| `--allow-questions` | Bypass interrogative feedback validation in `--step edit` when a literal question mark is intentionally required. |

---

## Deep Research Prompt Engineering Architecture (5-Block XML Specification)

Unless the user explicitly requires `--raw-prompt` verbatim preservation, **always structure Deep Research prompts using the 5-Block XML Architecture** (either manually or by passing `--compose-xml` to `run_deep_research.py`). This prevents conversational fallback (`PLAN_TIMEOUT`), hallucinated fills, and structure gate failures.

### 1. The 5 Required XML Blocks

```xml
<research_objective>
Compare, analyze, and synthesize [core subject] across [dimensions] to determine [decision/outcome].
</research_objective>

<context_and_scope>
- Temporal Anchor: Prioritize primary evidence from 2025-2026; flag pre-2025 sources as legacy context.
- System / Code Context (Inline): [Paste relevant local schemas, structs, or architectural constraints directly here. Never reference local file paths like ./src/foo.rs because Gemini.exe cannot read the local filesystem.]
- Google Workspace Context (if applicable): Search connected Google Drive folders/documents (e.g., '[Folder/Doc Name]') and Gmail threads using the logged-in Google Workspace account permissions, and cross-reference against external web sources.
- Scope Exclusions: Exclude introductory tutorials and generic marketing overviews.
</context_and_scope>

<investigation_axes>
1. [Axis 1]: Quantitative benchmarks, architecture internals, and trade-offs.
2. [Axis 2]: Edge cases, failure modes, and security/operational bottlenecks.
3. Conditional Depth-First Trigger: If empirical data on [X] shows [condition Y], expand a dedicated sub-investigation into [root cause Z]; otherwise summarize standard baselines.
</investigation_axes>

<source_governance>
- Preferred Sources: Peer-reviewed papers (arXiv, ACM, IEEE), official engineering docs, RFCs, primary GitHub repositories, and authorized Google Workspace documents.
- Excluded Sources: SEO content farms, unverified medium/blog aggregators, and AI-generated summaries.
- Epistemic Calibration: Every quantitative claim must carry an inline citation. If verified data for a specific metric or sub-question is unavailable after multi-hop search, explicitly state `검증 가능한 공개 근거 불충분 (Insufficient verified evidence)` — never extrapolate or fabricate numbers.
</source_governance>

<output_format>
- Format: GitHub-Flavored Markdown (GFM) using explicit `#` (H1) and `##` (H2) section headings.
- Minimum Depth: Comprehensive technical report (>= 2,500 characters; strict gate minimum >= 400 characters).
- Structured Data Rule: Never output raw JSON alone (causes `REPORT_STRUCTURE_INVALID`). Embed any required JSON payload inside a fenced ```json code block under a dedicated `##` Markdown section.
</output_format>
```

### 2. Imperative Delta Directives for `--step edit` (`--edit-prompt`)

When modifying a research plan via `--step edit --edit-prompt "..."`, **never submit conversational questions (`?`, `Why did you...?`, `왜 ... 인가요?`)**. Asking questions in the plan editor causes `Gemini.exe` to reply in the chat thread instead of rendering a new plan card, triggering `PLAN_CHANGED` / `UI_SELECTOR_TIMEOUT`.
- `run_deep_research.py` enforces `validate_edit_instructions()` and rejects interrogative edit prompts (`FEEDBACK_INTERROGATIVE_DENIED`) unless `--allow-questions` is passed.
- Always formulate `--edit-prompt` as **imperative delta directives**:
  - `"1. Add a step comparing DiskANN and IVF-PQ memory overhead under 128-dim vectors. 2. Remove the introductory history section. 3. Pin primary sources to 2025-2026 benchmarks."`

### 3. Model Selection & Quota Governance (`GEMINI_DR_MODE`)

`run_deep_research.py` reads `GEMINI_DR_MODE` (`Pro` default, `Flash`, or `Argon`) and `GEMINI_DR_THINKING` (`high` default):
- **`Pro` (`3.8 Pro`)**: Default balanced mode for standard multi-hop web & Workspace synthesis.
- **`Flash`**: Fast survey mode for broad scouting.
- **`Argon` (`Gemini 4 Argon`)**: Frontier 1M-context reasoning & strongest indirect prompt injection defense. A single run uses a large share of the subscription quota and needs longer planning and execution budgets (the calling `deep_research.py` raises its plan deadline and research timeout for Argon automatically). Always use the supervised plan review loop (`--step plan` → `edit` → `approve`) rather than unattended auto mode when running `Argon`.

---

## Usage Workflows for the Calling Agent

### Workflow A: Iterative Plan Review & Modification Loop (Agent-Verified Plan)

Use this workflow when the calling agent (or user) should inspect and iteratively refine the generated Deep Research plan before starting the 5–15 minute research execution.

```mermaid
flowchart TD
    A["Call Skill with Prompt (--raw-prompt optional)"] --> B["Plan Generated: on_plan_generated Hook"]
    B --> C["Return Plan JSON to Calling Agent"]
    C --> D{"Agent Validates Plan"}
    D -- "Needs Revision (EDIT)" --> E["Click '계획 수정' (edit-button) & Submit Feedback"]
    E --> F["Wait for Revised Plan: on_plan_revised Hook"]
    F --> C
    D -- "Approved (APPROVE)" --> G["Click '연구 시작' (confirm-button)"]
    G --> H["Execute Deep Research & Return Markdown Report"]
```

#### Method 1: Step-by-Step CLI Loop (Recommended for Calling Agents)

1. **Step 1 — Generate Initial Plan (`--step plan`)**:
   ```powershell
   [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
   $env:PYTHONIOENCODING = "utf-8"
   python "$HOME\.gemini\config\skills\local-gemini-deep-research\scripts\run_deep_research.py" `
     --raw-prompt `
     --step plan `
     --prompt "<PROMPT>"
   ```
   - Switches to Pro mode, enables Deep Research, submits prompt, clicks `[data-test-id="cancel-fuse-button"]` to disarm the countdown fuse, and emits `[PLAN_REVIEW_HOOK_START] ... [PLAN_REVIEW_HOOK_END]` JSON (`plan_text`, `iteration`, `url`).

2. **Step 2 — Verify & Iteratively Modify Plan (`--step edit`, repeat as needed)**:
   - `<CONVERSATION_URL>` is the exact `https://gemini.google.com/app/<id>` from the plan step's `[CONVERSATION]` line; `current` is refused (`CONVERSATION_MISMATCH`), the driver binds only that exact URL.
   - Inspect `plan_text`. If any required subtopics, methodology, or constraints are missing, call `--step edit` with modification instructions:
   ```powershell
   [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
   $env:PYTHONIOENCODING = "utf-8"
   python "$HOME\.gemini\config\skills\local-gemini-deep-research\scripts\run_deep_research.py" `
     --step edit `
     --resume-url "<CONVERSATION_URL>" `
     --edit-prompt "<MODIFICATION_INSTRUCTIONS>"
   ```
   - This clicks **`계획 수정` (`[data-test-id="edit-button"]`)**, submits `<MODIFICATION_INSTRUCTIONS>`, waits for the newly generated plan card, and returns the revised plan JSON (`hook_event: "on_plan_revised"`).
   - Repeat **Step 2** as many times as needed until the revised plan passes verification.

3. **Step 3 — Approve Plan & Execute Deep Research (`--step approve`)**:
   - Once the plan is verified and approved, exit the loop and start the research:
   ```powershell
   [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
   $env:PYTHONIOENCODING = "utf-8"
   python "$HOME\.gemini\config\skills\local-gemini-deep-research\scripts\run_deep_research.py" `
     --step approve `
     --resume-url "<CONVERSATION_URL>" `
     --output "<OUTPUT_MARKDOWN_FILE_PATH>"
   ```
   - Clicks **`연구 시작` (`[data-test-id="confirm-button"]`)**, tracks live thought progress streaming across dozens of websites, detects completion (`gem-processing-card.completed`), and writes the final Markdown report to disk.

#### Method 2: Single-Process Interactive Hook Loop (`--review-plan`)

1. Launch `run_deep_research.py` with `--review-plan` (and `--raw-prompt` if preserving exact prompt):
   ```powershell
   [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
   $env:PYTHONIOENCODING = "utf-8"
   python "$HOME\.gemini\config\skills\local-gemini-deep-research\scripts\run_deep_research.py" `
     --raw-prompt `
     --review-plan `
     --prompt "<PROMPT>" `
     --output "<OUTPUT_MARKDOWN_FILE_PATH>"
   ```
2. Check task output when `[PLAN_REVIEW_HOOK_WAITING_FOR_INPUT]` appears:
   - To **modify the plan**, send input to the running task via `manage_task(Action="send_input", TaskId="...", Input="EDIT: <수정할 계획 내용>\n")`. Wait for the next `on_plan_revised` payload and re-verify.
   - To **approve the plan**, send `manage_task(Action="send_input", TaskId="...", Input="APPROVE\n")`. The loop terminates, clicks **`연구 시작`**, and runs Deep Research to completion.

---

### Workflow B: Automatic End-to-End Execution (No Plan Review Loop)

When immediate execution without plan review is desired:

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
python "$HOME\.gemini\config\skills\local-gemini-deep-research\scripts\run_deep_research.py" `
  --raw-prompt `
  --prompt "<PROMPT>" `
  --output "<OUTPUT_MARKDOWN_FILE_PATH>"
```

* Omit `--raw-prompt` if the calling agent was asked to expand/enrich a brief user topic into a comprehensive research prompt.
* **Prompt Guidelines**: Korean political/election keywords (e.g., `선거`, `정치`) may make Gemini Web's content filter block plan generation. Do not reword the user's topic yourself; report the block to the caller.
* When `run_command` backgrounds the task, **do not poll in a loop**. End your turn and wait for the system notification when the background task finishes.

---

## Relay Mode — Caller-Managed Plan Review (`scripts/relay_step.py`)

Who reviews the research plan depends on **who started the agent that runs this skill**:

| Invoked by | Plan reviewer | How |
| :--- | :--- | :--- |
| A user talking to the agy agent directly | the agy agent (Workflow A above) | `--step plan` / `--step edit` / `--step approve`, or `--review-plan` |
| Another agent that owns the plan — e.g. the Claude Code skill **`agy-deep-research`**, which calls `agy` headlessly | **the caller** (Claude) | relay mode: the agy agent runs one step per turn and hands the result file back |

In relay mode the agy agent is the **operator**, not the reviewer. The caller signals relay mode with a task that
names a job directory holding `relay/request.json`. Then:

1. Run `python <this skill>/scripts/relay_step.py --job <job dir>` exactly as the task states (the task may point at
   an equivalent copy of the relay bundled with the caller). It executes one `run_deep_research.py --step plan|edit|approve|auto`
   command — `request.json` says which, with the prompt / feedback / resume-URL files — captures the driver's stdout
   and stderr under `<job>/relay/`, parses the `[PLAN_REVIEW_HOOK_*]` payload or the report, and writes
   `<job>/relay/result.json` (or `started.json`, see below).
2. Read the result file and report its `status`, `code`, `url`, `plan_count` / `report_chars` in your summary. The plan
   text is in the file; never retype it and never paraphrase it.
3. On `status: "error"`: the driver is being replaced by a UI Automation driver; on any error code, report it without retrying. The relay never acts twice for one request: a re-run after
   the prompt or feedback reached the conversation is refused as `STEP_ALREADY_ACTED`, and a page timeout after the
   prompt went in is `PAGE_TIMEOUT_AFTER_SEND` (not an environment code). `GEMINI_PAGE_NOT_FOUND` /
   `UI_SELECTOR_TIMEOUT` usually mean the app is not signed in: report them (never sign in yourself). Every code is
   reported, not retried or worked around.
4. Do not craft or alter the prompt; do not review, modify or approve the plan; do not answer a plan review
   (`APPROVE` / `EDIT:`) yourself; never invoke `run_deep_research.py` yourself (the relay is the only thing that runs
   it); do not touch `request.json`, `prompt.md`, `goal.md`, `feedback_*.md`, `result.json` or `started.json`. The
   caller makes every plan decision between steps and writes the next `request.json`.

Relay steps map to the step-by-step CLI loop: `plan` → `edit`* → `approve`. Two more exist for the caller's recovery
and no-review paths:

- `collect` re-attaches to a research that is running or finished. It **never starts one**: the relay first probes the
  page read-only (the driver's `--step probe`, which settles the page on the conversation first)
  and refuses with `COLLECT_WOULD_START` when the plan card still has an active "연구 시작" button and no research signal
  (status, thought title or done phrase) follows it; only then does it run
  `--step approve`, which without an active button falls through to the report wait. Should a click still happen (a
  card rendered in between) the result is `COLLECT_STARTED_RESEARCH`, not `completed`.
- `approve` probes first too: a page that did not settle on `resume_url`'s conversation → `CONVERSATION_MISMATCH`
  without running the driver (nothing is clicked); no active start button → `CONFIRM_MISSING`; a different plan-card
  count than the caller reviewed (`expected_plan_count`) → `PLAN_CHANGED`. `collect` refuses the same way with
  `CONVERSATION_MISMATCH`. `edit` probes only to settle the tab on the conversation before the driver runs.
- `auto` is the caller's explicit no-review mode (`--step auto`); its conversation is the new chat the driver pinned
  when the plan appeared, recorded from the report provenance (never from a later look at the page).
- `probe` only runs the read-only page probe: `{"start_enabled": bool, "plan_cards": int, "research_started": bool, "url": str}`.
- When the probe itself fails (the driver is not available) `collect` refuses with `COLLECT_PROBE_FAILED` unless the
  request carries `allow_probe_error` (the caller sets it only when an approve is on record).

**Conversation identity.** The Gemini app has one page that every driver shares, so another job (or the user) can
move it at any time. The driver binds the step's conversation (a new chat owns only the conversation whose single
user query is its own prompt; it refuses to type into a page that already shows a conversation), re-checks the page
url before and after every poll and the extraction, requires the report panel's title to be that conversation's
research, and fails with `CONVERSATION_MISMATCH` otherwise. As soon as the conversation is bound it prints
`[CONVERSATION] {"conversation_id", "url"}`; the relay saves that at once to `relay/conversation.json` and copies it
into every result (`conversation_id`, `conversation_url`, errors included), so the caller can still collect after a
timeout or a dead worker. Right before the report block the driver prints `[REPORT_PROVENANCE] {"conversation_id",
"url", "report_title"}`; the relay marks a report `completed` only when that is the last line before the block and it
names `resume_url`'s conversation (auto: the conversation the run bound). Without it the result is
`REPORT_PROVENANCE_MISSING`; a report from another conversation is `CONVERSATION_MISMATCH` and the report file is
moved to `relay/rejected_<seq>.report.md`. `request.json` `output` is a staging file the caller chose; the caller
copies the report out only after its own checks. Report these codes as they are: do not re-run the relay, navigate
the app, or touch the moved file.

For `approve` / `collect` / `auto` the request usually sets `mode: "detach"`: the relay then starts a detached worker
(through WMI) and returns `status: "started"` with the worker's pid in
`relay/started.json`; `result.json` appears when the research is done. `started` is the expected successful result of
that turn — do not wait for the research, do not look for `result.json`, and do not run the relay again (a second run
for the same request returns the existing `started.json` instead of starting another worker). The plan step retries
once on its own when the Tools menu fails to open right after a new chat (`retried: true` in the result).

`request.json` fields: `step`, `driver` (path of `run_deep_research.py`), `prompt_file`, `feedback_file`, `resume_url`,
`output`, `timeout`, `deadline`, `mode`, `show`, `allow_missing_confirm`, `seq`, `python`, `env`.
`result.json` fields: `status` (`plan_ready` | `plan_revised` | `completed` | `started` | `probed` | `error`), `code`,
`message`, `hint`, `rc`, `event`, `url`, `conversation_id`, `conversation_url`, `report_title`, `plan`, `plan_count`, `edit_button_clicked`,
`confirm_clicked`, `prompt_sent`, `app_status`, `navigated`, `retried`, `probe`, `report_file`, `report_chars`,
`sources_count`, `elapsed_s`, `stdout_log`, `stderr_log`, `pid`, `launcher`, `seq`, and on a rejected report
`report_conversation_id`, `report_url`, `rejected_report`. For a completed report `url` / `conversation_id` are the
driver's provenance: the conversation the report was extracted from.

---

## Troubleshooting & Runtime Diagnostics

| Issue / Symptom | Root Cause | Resolution |
| :--- | :--- | :--- |
| **Premature Page Reload During Deep Thinking** | When the model takes >60s to think (`has-thoughts`), a generic page reload would cancel the generation. | `run_deep_research.py` incorporates `is_generation_in_progress(page)` to inspect for active stop buttons (`button[aria-label*="중지"]`, `button[aria-label*="Stop"]`, `[data-mat-icon-name="stop"]`) and `thinking-overlay`. Page reloads are strictly suppressed while reasoning is active, and timeout is extended to 300s. |
| **Angular / Quill Prompt Unsubmitted** | DOM `.click()` sometimes bypasses Angular MDC event listeners in new chat interfaces. | `submit_prompt` dispatches native pointer events via `send_btn.click(force=True)` with automatic fallback to focusing the Quill `textbox` and dispatching keyboard `Enter`. |
| **New Chat Navigation Stalls** | Page navigation in single-page apps can stall if a previous conversation state persists. | `run_deep_research.py` uses a top-level `new_chat_clicked` selector checking for visible `'새 채팅'` buttons before falling back to `page.goto("https://gemini.google.com/app")`. |
| **App Authentication Required** | User is not logged into Google in the desktop application. | Report it; the user signs in to the Gemini app themselves. Never sign in, launch or restart the app yourself. |
| **Any driver error code** (including `UIA_DRIVER_NOT_IMPLEMENTED`) | The driver is being replaced by a UI Automation driver. | Report the code without retrying. |
