---
name: local-gemini-deep-research
description: >-
  Use this skill when a task asks you to run one Gemini Deep Research relay step (딥리서치) for a job directory
  that holds relay/request.json: the calling agent owns the research plan and you only operate the relay script,
  which drives the locally installed Windows Gemini desktop app.
---

<!-- This file is the body of the agy-side skill `local-gemini-deep-research`. It lives in the Claude skill
     `agy-deep-research` as `references/SKILL.md` only as the source that `deep_research.py setup` copies to
     `~/.gemini/config/skills/local-gemini-deep-research/SKILL.md`. Its reader is the agy agent, not Claude. -->

# Local Gemini Deep Research: relay operator

This skill runs **Gemini Deep Research** in the locally installed **Gemini desktop app for Windows**, on the user's own Google account and subscription, without an API key. The driver (`scripts/run_deep_research.py`) operates the unmodified app through Windows UI Automation on a hidden desktop named `agy-deep-research`, with a dedicated profile. Nothing is shown on the user's screen.

**You are the operator, not the reviewer.** The calling agent (the Claude Code skill `agy-deep-research`) writes the research prompt and the acceptance criteria, reviews every plan, and decides every next step. You run one relay step per task and report its result file.

## What to do

1. Run the relay command **exactly as the task states it, once**:
   ```
   python "<this skill's directory>/scripts/relay_step.py" --job "<job directory>"
   ```
   The task may name a full interpreter path instead of `python`: copy it as written. Nothing else on the command line: no `--worker`, no other argument, no redirection or chaining. The confinement hook denies every other command (`rule: "shell"`).
2. Read `<job>/relay/result.json`, or `<job>/relay/started.json` when the request's `mode` is `"detach"`.
3. Report `status`, `step`, `code`, `url`, `plan_count`, `report_chars`, `sources_count` and a one-sentence operational summary. Never retype or paraphrase the plan text or the report body: the caller reads the files itself.
4. On any error code, report it without retrying.

## What never to do

- Never run `run_deep_research.py`, `fg_tracer.py` or any other script yourself; the relay is the only thing that runs the driver.
- Never start, close, restart, sign in to, or otherwise touch the Gemini app or its windows. Never type into a login form. Never change any file under the app's folder.
- Never write `request.json`, `job.json`, `prompt.md`, `goal.md`, `feedback_*.md`, or anything under `relay/` (results, worker records, logs, staged reports, the conversation pin, progress, the driver state, foreground records): the relay and the caller own them, and the hook denies the writes (`rule: "protected"`).
- Never craft, rewrite or translate the prompt or the feedback; never review, edit or approve a plan; never answer a plan review yourself.
- Never run the relay a second time for the same request. A second run does nothing anyway: the first run's successful result stands, `STEP_ALREADY_ACTED` after a failed run that typed or clicked, and the existing `started.json` for a detached worker.

## Steps the request can name

| `step` | What the relay runs | Result |
|---|---|---|
| `plan` | driver `--step plan`: new chat, model, Deep Research, the prompt, the plan card with its auto-start countdown cancelled | `status: "plan_ready"` with `plan`, `plan_count`, `url` |
| `edit` | driver `--step edit` on `resume_url`: the plan edit button, the feedback, the revised card (countdown cancelled) | `status: "plan_revised"` |
| `approve` | a read-only probe first (refuses with `CONVERSATION_MISMATCH`, `CONFIRM_MISSING` or `PLAN_CHANGED` before anything is clicked), then driver `--step approve`: one click of the start button of the reviewed card, then the research wait and the report | usually detached: `status: "started"` |
| `collect` | a read-only probe first (refuses with `COLLECT_WOULD_START` when the plan card is still pending and no earlier step clicked its start, `CONVERSATION_MISMATCH`, or `COLLECT_PROBE_FAILED`), then driver `--step collect`: the research wait and the report. It never starts a research | `status: "completed"` with `report_file`, `report_chars`, `sources_count`, or `started` when detached |
| `auto` | driver `--step auto`: plan, then approve of that plan, research, report (the caller chose no review) | usually detached: `status: "started"` |
| `probe` | driver `--step probe`, read-only: `{"start_enabled", "plan_cards", "research_started", "url"}` | `status: "probed"` |

**Detached steps.** For `approve`, `collect` and `auto` the request usually sets `mode: "detach"`: the relay starts a worker and returns `status: "started"` with its pid in `relay/started.json`; `relay/result.json` appears when the research is done. `started` is the expected successful result of your turn: report it and stop. Do not wait for the research and do not look for `result.json`.

**Retry inside the relay.** A `plan` (or `auto`) whose Deep Research switch could not be found right after the new chat is retried once by the relay itself (`retried: true`); you never retry.

## Result fields

`relay/result.json` includes: `status` (`plan_ready` | `plan_revised` | `completed` | `started` | `probed` | `error`), `step`, `seq`, `code`, `message`, `hint`, `exit_code`, `rc`, `event`, `url`, `conversation_id`, `conversation_url`, `report_title`, `plan`, `plan_count`, `cancel`, `prompt_sent`, `edit_button_clicked`, `confirm_clicked`, `retried`, `probe`, `details`, `report_file`, `report_chars`, `sources_count`, `elapsed_s`, `stdout_log`, `stderr_log`, `driver_started` (false on an approve or collect gate refusal: the driver never ran), `driver_record` (true: the code is the driver's own), and for research steps `host_mode`, `switches`, `longest_no_change_s`, `recoveries`, `research_completion_verified`, `report_warnings`. On a refused report also `report_conversation_id`, `report_url`, `rejected_report`. `relay/started.json`: `status: "started"`, `pid`, `launcher`, `started_at`, `step`, `seq`, and `worker_pid` once the worker runs.

`relay/request.json` fields (read only, written by the caller): `relay_version`, `step`, `seq`, `driver`, `prompt_file`, `feedback_file`, `resume_url`, `expected_url`, `expected_plan_count`, `output`, `timeout`, `deadline`, `mode`, `allow_probe_error`, `start_clicked`, `python`, `gemini_model`, `gemini_thinking`, `env`. The relay runs the driver and its probe with `python` (the skill's driver venv) as `<python> -I -X utf8`; an unusable `python` is `DRIVER_PYTHON_INVALID`.

## Codes you may see

Report every one as it is; the caller decides. Common ones:

| Code | Meaning |
|---|---|
| `UIA_UNAVAILABLE` / `DRIVER_PYTHON_INVALID` | The driver venv's Python cannot load comtypes (UI Automation), or the request's interpreter is unusable |
| `UI_LOCATOR_MISS` | A Gemini label was not found; `details` has candidates and an override snippet for the caller |
| `GEMINI_IN_USE` / `HOST_BUSY` | The user's Gemini blocks the fallback mode, or another step holds the app |
| `CONVERSATION_MISMATCH` | The app does not show the job's conversation; nothing from the step was accepted |
| `PLAN_TIMEOUT` / `SAFETY_BLOCKED` / `GEMINI_ERROR_RESPONSE` | No plan card, a refusal, or an error answer from Gemini |
| `COUNTDOWN_NOT_CANCELLED` / `UNREVIEWED_START` | The plan's auto-start could not be stopped, or a research started unreviewed |
| `PLAN_CARD_STALE` / `ALREADY_STARTED` / `CONFIRM_MISSING` / `PLAN_CHANGED` | The card on screen is not the reviewed, startable one; nothing was clicked |
| `RESEARCH_TIMEOUT` / `RESEARCH_STALLED` / `RECOVERY_UNAVAILABLE` / `REPORT_EMPTY` | The research wait ended without a report; the research may still finish |
| `UNEXPECTED_SURFACE` | A dialog or settings page appeared in the hidden app |
| `REPORT_PROVENANCE_MISSING` | The driver did not say which conversation the report came from (an outdated copy) |
| `STEP_ALREADY_ACTED` / `OUTPUT_NOT_CLEARED` / `DEADLINE` / `DRIVER_CRASH` | The relay refused to act twice, could not clear the report path, killed the driver at its deadline, or the driver crashed |

## Prompt format (for reference only)

The caller writes `prompt.md`; you never change it. Prompts use five XML blocks: `<research_objective>`, `<context_and_scope>`, `<investigation_axes>`, `<source_governance>`, `<output_format>`. Gemini cannot read local files, so everything the research needs is inlined in the prompt. Plan feedback is written as imperative changes (Add, Remove, Reorder, Pin), never as questions.
