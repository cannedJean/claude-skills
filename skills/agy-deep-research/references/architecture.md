# Architecture, directory layouts, confinement, known limitations

Read this when you debug the scripts, explain how a step travels, or need the job or tool directory layout. Not needed to run a research.

## Layers

```
Claude Code (orchestrator, plan and report reviewer)
  │
  ├─ 1. scripts/deep_research.py (stdlib; runs on the user's desktop)
  │     preflight, setup, doctor, signin, app, compose-prompt, init, plan, edit, approve, auto, status, collect
  │     gates (gates-and-exit-codes.md), job.json, report promotion, <out>.meta.json
  │     starts scripts/fg_tracer.py around every job step (R6, app-mode.md)
  │
  ├─ 2. skills/agy-delegate/scripts/agy_task.py run --deep-research -w <job dir>
  │     agy runs headless under confine_hook.py (AGY_CONFINE_MODE=deep-research), on agy's own hidden desktop
  │     agy may run exactly: python "<dr skill dir>/scripts/relay_step.py" --job "<job dir>"
  │     (the literal interpreter path replaces `python` when PATH has none or only the Microsoft Store Python)
  │
  ├─ 3. scripts/relay_step.py (stdlib): turns <job>/relay/request.json into ONE driver run, writes relay/result.json
  │     runs the driver and its probe with request.json's `python` (the driver venv, comtypes) as `<python> -I -X utf8`
  │     approve / collect / auto with mode "detach": starts a worker through WMI, writes relay/started.json, returns
  │     probes the conversation read-only before approve and collect (driver --step probe)
  │
  └─ 4. scripts/run_deep_research.py (the driver, one step per run)
        holds host.lock; gemini_host.py finds or starts the instance (D2 / D1) on the hidden desktop
        moves its thread onto that desktop, then uia_backend.py (comtypes) reads the tree of the tool's windows only
        steps.py: new chat, model, Deep Research, prompt, plan card + countdown cancel, edit, approve, research wait
        locators.py + locators.json (+ locators.local.json), privacy.py (allow-list + scrub), report_md.py (tree -> GFM)
```

`deep_research.py setup` copies the bundled driver files (`relay_step.py`, `run_deep_research.py`, `gemini_host.py`, `uitree.py`, `privacy.py`, `locators.py`, `locators.json`, `steps.py`, `uia_backend.py`, `report_md.py`, `fg_tracer.py`) and `references/SKILL.md` (the agy-side skill body) to `~/.gemini/config/skills/local-gemini-deep-research`, and deletes files an earlier release installed there (`obsolete_files`). `preflight` compares SHA-256 hashes and reports `sync_status` (`in_sync`, `out_of_sync`, `missing_target`). The relay runs the driver from that copy when it exists, else from this skill; a copy that is not `in_sync` is never run (`SKILL_COPY_OUT_OF_SYNC`).

## The driver's stdout protocol (what the relay parses)

| Line | Printed when |
|---|---|
| `[CONVERSATION] {"conversation_id", "url"}` | the step's conversation is bound; the relay saves it at once to `relay/conversation.json` and copies it into every result, errors included |
| `Prompt submitted.` / `Clicking '계획 수정' (edit-button)...` / `Clicking '연구 시작'` | right before the act (fail closed); the relay sets `prompt_sent`, `edit_button_clicked`, `confirm_clicked` |
| `=== [PLAN_REVIEW_HOOK_START] ===` … `END` | plan / edit: `{"event", "status", "url", "plan", "plan_count", "cancel"}` |
| `[Ns] Progress: <text>` | research wait; appended (scrubbed) to `relay/progress.jsonl` |
| `[RESEARCH_META] {...}` | approve / collect / auto, success and failure: `host_mode`, `switches`, `longest_no_change_s`, `recoveries`, `research_completion_verified`, `report_warnings` |
| `[REPORT_PROVENANCE] {"conversation_id", "url", "report_title"}` | the last line before `=== DEEP RESEARCH REPORT START ===` |
| `[DRIVER_ERROR] {"code", "message", "details", "exit_code"}` (stderr) | every failure; its code and exit code win over anything else the relay could infer |

Gemini text that would look like one of these lines is printed with a `> ` prefix, so it can never stand in for a protocol line. The relay acts on a request at most once: a re-run after `prompt_sent`, `edit_button_clicked` or `confirm_clicked` returns the stored result when that was a success, else `STEP_ALREADY_ACTED`.

## Plan, edit, approve, research

- **plan**: new chat (only through the sidebar's `새 채팅` link), the job's model and thinking level by the names the menu shows, Deep Research on, the prompt set and read back by SHA-256, send, bind the new `/app/<id>` url, wait for the plan card and cancel its countdown at once (verified; `plan_edit` is the second stop; fail closed with `COUNTDOWN_NOT_CANCELLED` / `UNREVIEWED_START`). When the hidden window leaves the reply turn empty for 90 s (`render_stall_s`) while Gemini is not writing and the job's sidebar link is visible, the card wait does one reload recovery (the same as the research wait's) if it fits in the wait; a card seen after it has no countdown and is accepted with cancel `reloaded` after the same verification (never through `plan_edit`); the result then carries `recoveries`. Saves `relay/driver_state.json` (url, card count, cancel method, host mode, browser pid).
- **edit**: refuses with `ALREADY_STARTED` when a research signal or a user turn follows the newest plan card; else `연구 계획 수정`, the feedback, the revised card (countdown cancelled; the same one reload recovery, the revised card then found by position).
- **approve**: only with this job's driver state for that url (else `PLAN_CARD_STALE`, reason `no_reviewed_state`). Refuses before any click when a research already started (`ALREADY_STARTED`), when any turn follows the newest plan card, when that card has no enabled start, a running countdown, or another card count than reviewed (`PLAN_CARD_STALE`). Then exactly one Invoke of `연구 시작` and a progress signal within 60 seconds (else `RESEARCH_NOT_STARTED`).
- **research wait** (approve / collect / auto): reads the tree only (except that one sidebar toggle), every 5 seconds, re-binding the job's url each time. Progress = node count, status texts, thought titles, text length. Completion = no stop button, the done phrase, and a report control inside the report panel, held for 20 seconds. No refresh while progress changes; after `stall_s` (3600 s) without change, one recovery (app menu 보기 → 새로고침, back through the sidebar link whose url equals the job url exactly), and only when that link is visible right now. Back in the conversation, a plan countdown on the newest card (enabled start, no user turn after it) is cancelled whatever report panel, progress text or stop button shows; no other `취소` is pressed, and a countdown that stays makes the recovery fail. A closed sidebar hides the link, so at that decision the wait (like the card wait above) opens the sidebar once and looks again; if the link is still missing it closes the sidebar and reloads nothing. The wait also ends at its hard cap, which `--timeout` sets.
- **extraction**: re-binds the url, re-checks completion, converts the report panel to GitHub-Flavored Markdown (`report_md.py`; the cited links at the end are numbered under `## 참고 출처 (Sources)`) and flags structural problems as `report_warnings` (`empty_report`, `no_heading`, `no_links`, `empty_table_cell`); nothing is refused for them.
- **collect** runs the driver's `--step collect`: it never invokes anything but that one recovery. Before it, the relay's probe refuses with `COLLECT_WOULD_START` when the plan card still has an enabled start and no research signal follows it, unless an earlier step of the job clicked the start (`start_clicked`: the hidden window may not have re-rendered).

## Privacy

Only nodes inside the page's single `main` landmark, outside the sidebar region (chat titles, account), may have their text read out; anything unexpected reads nothing. Every line, log, result, progress entry and snapshot also passes `privacy.scrub` (e-mail addresses and `Google 계정:` / `Google Account:` lines redacted). `doctor --snapshot` hides Text, ListItem and Hyperlink names even inside that region.

## Confinement of the agy operator

`agy_task.py run --deep-research -w <job dir>` installs `confine_hook.py` for the run:

- **Shell**: one `run_command` shape only, `INTERP [FLAGS] <dr skill dir>\scripts\relay_step.py --job <job dir>` (`--job=<job dir>` also accepted): INTERP a bare `python` / `python3` / `py` (optionally `.exe`) or the literal interpreter path of the hook; FLAGS from `-u -B -E -s -S -O -OO`; nothing after the job dir (no `--worker`: the relay starts its own worker); no `'` `^` `%` `!` `&` `|` `<` `>` `(` `)` `;` `` ` `` `$` or newline. Anything else: `rule: "shell"`.
- **Reads**: the job dir and the deep-research skill dir only (`rule: "path"` elsewhere).
- **Writes**: the job dir only, and never `job.json`, `prompt.md`, `goal.md`, `feedback_*.md`, anything under `relay/` (request, result, started, foreground and tracer files, driver state, staged reports, conversation pin, progress), executable or Python files, or files named like the interpreter (`rule: "protected"`). The relay's own writes come from its child processes, which the hook does not see.
- **Every other tool**: denied (`rule: "tool"`), except agy's own `finish` and `manage_task`. agy runs with `--dangerously-skip-permissions`, so the hook is the only barrier.

`agy_task.py` reports whether the hook saw every tool call (`confinement.enabled`). `plan` and `edit` fail closed without it (`CONFINEMENT_NOT_VERIFIED`); a research started or collected without it keeps its report, with that name among `report_warnings`.

**Local paths agy receives.** agy must be given absolute paths: its prompt names the relay script and the job folder, and by default both lie under the user's profile folder, so the model sees that folder's name. The paths cannot be left out, only moved: cli.md, "Keeping the profile folder's name out of agy's input".

This is why a prompt must be self-contained: neither agy nor Gemini can read the user's repository.

## Job directory

Root: `%LOCALAPPDATA%\agy-deep-research\jobs\<job_id>` (Windows), `$XDG_CACHE_HOME` or `~/.cache` + `/agy-deep-research/jobs/<job_id>` elsewhere, or `$AGY_DR_JOBS/<job_id>`.

```
<job_dir>/
  job.json               state: status, seq, url, plan_count, latest_plan, models, goal_sha256, fg_tracer record,
                         foreground_invariant(_violated), research_meta, rejections, plan_status_before_approve,
                         previous_result (a late collect's earlier error result), start_clicked, host "uia"
  prompt.md, goal.md     the research prompt and the fixed acceptance criteria
  plan_v1.md, plan_v2.md, feedback_2.md, approval.md
  report.md              the accepted report (also copied to --out)
  relay/
    request.json         one step request (written by deep_research.py)
    result.json          the step result (written by relay_step.py)
    started.json         the detached worker's pid (approve / collect --detach / auto)
    <step>_worker.log    the worker's log; created before the worker starts
    <step>_<seq>.cmd.json, <step>_<seq>.stdout.txt, <step>_<seq>.stderr.txt   driver argv and scrubbed logs
    conversation.json    the conversation the last relay run bound
    driver_state.json    the reviewed plan state (url, cards, cancel, host_mode, browser_pid)
    progress.jsonl       {"ts", "elapsed_s", "text"} per line
    foreground.jsonl     R6 tracer records of every step
    report_<seq>.md      staged report; promoted to --out / report.md only after the gates
    preexisting_<seq>.report.md   a file found at the staged path before the driver ran, moved aside
    rejected_<seq>.*     result / report / progress refused by the Conversation Identity Gate
  relay.prev-<time>/     an earlier generation's relay/ after `init` reused the job id
```

`<out>.meta.json` next to the report records prompt, goal, `goal_sha256`, approved plan, approval reason, conversation, report statistics, `report_warnings`, models, the research meta and the foreground invariant.

## Tool directory (`%LOCALAPPDATA%\agy-deep-research\`)

| Path | Content |
|---|---|
| `gemini-profile\` | the dedicated Gemini profile (D2); holds the sign-in |
| `host.json`, `host.lock` | the instance record and the one-operation-at-a-time lock |
| `venv\` | the driver venv with `comtypes==1.4.11` (`AGY_DR_VENV` overrides) |
| `locators.local.json` | optional label overrides (troubleshooting.md, "Locator drift") |
| `fg\` | per-run tracer stop files, out of agy's reach |
| `doctor\` | `doctor --snapshot` files |
| `jobs\` | job directories |

## How model settings travel

`deep_research.py` → `agy_task.py --model <slug> run --effort <effort> --deep-research` → `relay/request.json` (`env.GEMINI_DR_MODE`, `env.GEMINI_DR_THINKING`) → the driver picks the menu item by the names the menu shows (`model_aliases` in `locators.json`: `pro` → Neon, `flash` → Hydrogen, `argon` / `carbon` → 카본) in the new chat of `plan` / `auto` only.

## Known limitations

- **WMI spawn window.** A relay worker started through WMI in the instant before its `<step>_worker.log` exists is not detectable: `approve` / `auto` then report `RELAY_NO_WORKER` although a worker may run unmeasured.
- **No COM call timeouts in `doctor`, `signin` and `app close`.** A hung UI Automation call hangs the command; stop it, then check `app status`.
- **No conversation re-entry.** Nothing opens a job's conversation again once the hidden instance left it (app-mode.md, "Lifetime").
