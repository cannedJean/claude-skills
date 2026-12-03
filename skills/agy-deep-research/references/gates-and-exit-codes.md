# Gates, exit codes, every error code and what to do next

Read this when a command exits non-zero with a code SKILL.md does not cover, or for the full recovery after `CONVERSATION_MISMATCH` / `REPORT_PROVENANCE_MISSING`. Thresholds are the constants at the top of `scripts/deep_research.py`.

Every failure prints JSON with `status: "error"`, `exit_code`, `code`, `message`, often `hint`; relay steps add `relay_result` (with `prompt_sent`, `confirm_clicked`, `details`). Follow the `hint` first. **Report every code to the user in plain words; never work around a gate.**

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | Success, all gates passed |
| 2 | The job or you decide: a gate refused, or Gemini's state is known (no plan, research may still run, wrong conversation) |
| 3 | Environment, host, UI drift, relay or driver error |
| 4 | Preflight failure, or `UNSUPPORTED_PLATFORM` |
| 5 | Bad arguments or isolation violation |

A driver code keeps the driver's exit code (2 for the codes the driver treats as job-level, else 3) through the relay and `deep_research.py`. An unknown option is an argparse usage error (exit 2, no JSON).

## Gates

| Gate | Enforced at | Check | Codes |
|---|---|---|---|
| Job Isolation | every job command | Job directory not inside a git repository, not the home directory or a drive root, and a path agy's confinement hook accepts | `GIT_REPO_ESCAPE`, `INVALID_JOB_DIR`, `FOLDER_NAME_REFUSED` |
| Dual-File & XML | `init`, `plan`, `auto`, `compose-prompt` | `prompt.md` and `goal.md` differ after whitespace/case normalization; with `--strict-xml` all 5 XML blocks present. Local paths and JSON-only requests are `architecture_warnings`, not refusals | `IDENTICAL_PROMPT_AND_GOAL`, `PROMPT_XML_STRUCTURE_INVALID` |
| Sensitive keywords | `init`, `plan`, `edit`, `approve` | Substring match of `SENSITIVE_KEYWORDS`. **Warning only** (`warnings`) | |
| Pre-Plan | `plan`, `edit`, `approve` | `prompt.md` and `goal.md` exist and are non-empty | `PRE_PLAN_GATE_PROMPT_MISSING`, `PRE_PLAN_GATE_GOAL_MISSING` |
| Edit Feedback | `edit` | No line ending in `?`, no "why / can you explain / 왜 …인가요" phrasing, unless `--allow-questions` | `FEEDBACK_INTERROGATIVE_DENIED` |
| Plan Approval | `approve` | Status `plan_ready` / `plan_revised`, a plan recorded, `--reason` of at least `MIN_REASON_CHARS` characters | `APPROVAL_GATE_INVALID_STATE`, `APPROVAL_GATE_NO_PLAN`, `APPROVAL_GATE_REASON_TOO_SHORT` |
| Reviewed card | `approve` (relay probe + driver) | The card on screen is the reviewed one: same conversation, enabled start, same plan-control turn count, no turn after it, no running countdown, the job's own driver state | `CONVERSATION_MISMATCH`, `CONFIRM_MISSING`, `PLAN_CHANGED`, `PLAN_CARD_STALE`, `ALREADY_STARTED` |
| R6 foreground | every job step, `doctor` | The tool's instance never takes the foreground or shows a window on the user's desktop; the step is measured (`doctor` reports an unmeasured trace in `foreground` and does not fail for it) | `FOREGROUND_INVARIANT_VIOLATED`, `FOREGROUND_UNMEASURED` |
| Worker liveness | `approve`, `auto`, `collect`, and any step of a job with a detached worker | The worker is alive while waiting; a step never stops a running worker's trace | `WORKER_DIED`, `JOB_WORKER_RUNNING`, `RELAY_NO_WORKER` |
| Conversation Identity | `plan`, `edit`, `approve`, `auto`, `collect` | See below | `CONVERSATION_MISMATCH`, `REPORT_PROVENANCE_MISSING`, `NO_CONVERSATION_URL`, `INVALID_CONVERSATION_URL`, `CONVERSATION_URL_CONFLICT` |
| Collect never starts | `collect` | An enabled start button with no research signal after it is a pending plan, not a research, unless an earlier step of the job clicked that start | `COLLECT_WOULD_START` |
| Report Quality | `approve`, `auto`, `collect` | At least `REPORT_MIN_CHARS` characters and a Markdown heading | `REPORT_QUALITY_GATE_FAILED`, `REPORT_STRUCTURE_INVALID` |
| Report warnings | `approve`, `auto`, `collect` | Flagged, never refused: `NO_SOURCES`, `REFUSAL_SUSPECTED` (a refusal or error phrase near the top and no sources), `GOAL_CHANGED_SINCE_INIT`, `CONFINEMENT_NOT_VERIFIED` (agy's confinement hook did not see every tool call of a step that started or collected the research), and the driver's structural checks `empty_report`, `no_heading`, `no_links`, `empty_table_cell` | |

No code counts `edit` rounds, and no code checks the report against `goal.md`: both are your job.

## Every code

"Collect later" means: tell the user, then run `collect` on the same job after a while (in the background). Never approve the job again: its plan state no longer allows it. Before a late `collect`, `status` shows the last relay result (`relay_result_code`). A relay result without a code is reported as `PLAN_FAILED`, `EDIT_FAILED`, `APPROVE_FAILED`, `AUTO_FAILED` or `RESEARCH_FAILED`: show the user the relay logs named in `relay_result`.

**A step that failed before it typed or clicked anything keeps the reviewed plan** (`HOST_BUSY`, `UI_LOCATOR_MISS`, `DEADLINE_TOO_SHORT`, host errors, `COLLECT_PROBE_FAILED`, ...): the job stays `plan_ready` / `plan_revised`, so fix the cause and repeat the step. The evidence is the driver's own error record (`driver_record`) or the relay's `driver_started: false`; without it (`NO_RELAY_RESULT`, `RELAY_NO_WORKER`) the job is in `error`.

### Arguments and isolation (`deep_research.py`, exit 5)

| Code | Meaning | Next |
|---|---|---|
| `GIT_REPO_ESCAPE` | Job path inside a git repository | Pass a bare id to `--job` |
| `INVALID_JOB_DIR` | Job path is the home directory or a drive root, or lies in (or holds) the Gemini app's folder or the tool's data folder (its `jobs` folder is fine) | Bare id |
| `FOLDER_NAME_REFUSED` | The path of the job folder or of the skill folder agy runs the relay from holds a non-ASCII upper-case letter (Élodie, Ольга) or one of `' & ( ) ! % ^ $ ;`: agy's confinement hook would refuse the only command agy may run. Nothing was started (`preflight`: exit 4) | Follow the `hint`: a jobs folder without them in `AGY_DR_JOBS` (for every command of the job), or a skill copy elsewhere with `--dr-skill-dir` |
| `MISSING_JOB` / `JOB_NOT_FOUND` | No `--job`, or no such job | Check the id (`init` first) |
| `INVALID_JOB_STATE` | `job.json` missing or corrupted | Start a new job |
| `INPUT_FILE_NOT_FOUND` | A `--*-file` does not exist | Fix the path |
| `EMPTY_PROMPT` / `EMPTY_GOAL` / `EMPTY_FEEDBACK` | Empty input | Write the text |
| `IDENTICAL_PROMPT_AND_GOAL` | Same text for prompt and goal | Rewrite `goal.md` as a checklist |
| `PROMPT_XML_STRUCTURE_INVALID` | `--strict-xml` and a block is missing (`missing_xml_tags`) | Add the blocks (prompt-spec.md) |
| `FEEDBACK_INTERROGATIVE_DENIED` | Edit feedback asks a question | Restate as Add / Remove / Reorder / Pin |
| `APPROVAL_GATE_REASON_TOO_SHORT` | `--reason` under 20 characters (also `auto`) | Map plan items to goal items |
| `INVALID_EFFORT` | Unknown `--agy-effort` | `low`, `medium`, `high` |
| `INVALID_CONVERSATION_URL` | `collect --url` is not `https://gemini.google.com/app/<id>` | Pass the conversation url |
| `CONVERSATION_URL_CONFLICT` | `--url` differs from the job's conversation, or another job owns it | Collect the owning job; a job's conversation never changes |

### Job state (`deep_research.py`, exit 2 unless noted)

| Code | Meaning | Next |
|---|---|---|
| `PRE_PLAN_GATE_PROMPT_MISSING` / `PRE_PLAN_GATE_GOAL_MISSING` | `prompt.md` / `goal.md` missing or empty | `init` again |
| `EDIT_INVALID_STATE` | `edit` outside `plan_ready` / `plan_revised` | `status`; a new plan or job |
| `APPROVAL_GATE_INVALID_STATE` / `APPROVAL_GATE_NO_PLAN` | `approve` outside a reviewed plan state | `status`. After an approve that ran, collect later |
| `NO_CONVERSATION_URL` | The job has no recorded conversation (only `init`, or a failed `plan`) | `plan`. A research that exists in the app: `collect --url` binds it once |
| `LEGACY_BROWSER_MODE` | A job of a removed browser mode (output shows `out_path`, `out_exists`) | Start a new job with the same prompt and goal |
| `JOB_WORKER_RUNNING` | This job's detached worker (`worker_pid`) is still running; nothing was changed | Wait, or `collect` (it streams the running worker) |
| `JOB_WORKER_RUNNING` with `worker_pid: null` | A worker may run with no recorded pid: agy left only `relay/<step>_worker.log`, or `started.json` is unreadable. The job is `running`, its tracer keeps running until the worker writes this step's result or the tracer's time limit ends | Tell the user. Later `collect` finalizes the report if that worker wrote one; if it keeps refusing once no worker runs, start a new job (a new `collect --url` of that conversation is refused while this job owns it, `CONVERSATION_URL_CONFLICT`) |
| `RELAY_NO_WORKER` | `approve` / `auto`: agy's relay wrote neither `relay/started.json` nor `relay/result.json` (`agy_rc` is agy's exit code). Nothing from the step is used; the tracer was stopped and checked | `status`; check agy (`preflight`). A click cannot be ruled out: a worker spawned in the WMI window may run unmeasured. Check `status` and run `collect` later before considering a new plan; never `approve` again. The job is in `error` |
| `STREAM_TIMEOUT` | `deep_research.py` waited `--timeout` for the worker's result | `status`, then collect later |
| `WORKER_DIED` (3) | The worker exited without a result | Collect later (it re-attaches to the job's own conversation) |
| `NO_RELAY_RESULT` (3) | agy wrote no `relay/result.json` (`agy_rc`) | `preflight` (agy signed in?). A `plan` or `collect` can be repeated once; after `edit` the job is in `error`: `plan` again or a new job |
| `CONFINEMENT_NOT_VERIFIED` | `plan` / `edit`: agy's confinement hook did not see every tool call, or agy_task.py did not report it. Nothing from the step is used; the job is in `error` (`driver_code`: what the step itself ended with). After `approve` / `auto` / `collect` it is a report warning instead, because a research may already run | Tell the user; look at the job's `.agy_task/` logs; a new job only once the cause is known |
| `AGY_TASK_NOT_FOUND` (3) | `agy-delegate` is not next to this skill | Install `agy-delegate`, or set `AGY_TASK` |
| `REPORT_FILE_MISSING` | A completed result without the staged report; set aside | `collect` again |
| `REPORT_QUALITY_GATE_FAILED` / `REPORT_STRUCTURE_INVALID` | Report under 400 characters, or no Markdown heading | Show the user `relay/report_<seq>.md`; a new job with a fixed prompt |
| `FOREGROUND_INVARIANT_VIOLATED` | R6 violated in this step, or in an earlier step found now (`driver_code`) | The job is spent; tell the user; new job only after the cause is known (app-mode.md, "R6") |
| `FOREGROUND_UNMEASURED` | The R6 tracer did not measure the step (`foreground_invariant.reason`) | Nothing from the step is used. Fix the cause (Windows, `LOCALAPPDATA` set, `scripts/fg_tracer.py` present and startable); repeat the step (a repeated `plan` makes a new conversation; after `approve` / `auto`, collect later) |

A `collect` that starts a new relay step while the job's current step left an error result (for example an `approve --no-wait` whose worker failed) first copies that result's `seq`, `step`, `status`, `code`, `message`, `exit_code` and `confirm_clicked` to `job.json` `previous_result`.

### Setup, doctor, signin, app (`deep_research.py`)

| Code | Exit | Meaning | Next |
|---|---|---|---|
| `UNSUPPORTED_PLATFORM` | 4 | Not Windows | Stop |
| `STORE_PYTHON_UNSUPPORTED` | 4 in `preflight`, else 3 | `deep_research.py` runs under the Microsoft Store Python (or a venv made from one): Windows hides the files it writes under `%LOCALAPPDATA%` from every other process. `setup --with-venv`, `signin`, `doctor`, `app` and the job steps refuse before writing or starting anything | Make the `python` found first on PATH a python.org or Anaconda one (if one is there behind the Store's, turning off the Store's `python` app execution alias is enough); then run the command again |
| `RELAY_PYTHON_UNUSABLE` | 3 | The `python` on PATH is missing or a Microsoft Store Python, and the path of the running one has a space or a character the confinement hook refuses (for example parentheses), so agy cannot be told to use it. agy was not started | Make the `python` found first on PATH a python.org or Anaconda one (if one is there behind the Store's, turning off the Store's `python` app execution alias is enough); then repeat |
| `UIA_UNAVAILABLE` | 4 in `preflight`, else 3 | No driver venv / pinned comtypes (`setup_command`), a driver venv made from a Microsoft Store Python (`hint`: delete its folder, then `setup --with-venv`), or comtypes cannot load in the Python that runs the driver. A job step (`plan`, `edit`, `approve`, `collect` that would start a relay, `auto`) checks the venv first and refuses before any relay or tracer starts; the job is unchanged | With consent `setup --with-venv`, then repeat the step |
| `APP_NOT_INSTALLED` | 4 in `preflight`, else 3 | No Gemini stub or `app-<version>` folder | The user installs the Gemini desktop app |
| `UIA_SETUP_FAILED` | 3 | venv creation or the hash-pinned install failed (`failed`, `exit_code`) | Show the user; no other install route |
| `SKILL_COPY_OUT_OF_SYNC` | 4 in `preflight`, else 3 | The folder agy would run the relay from is not this skill's own and is not this release's copy (`target_dir`; `obsolete_files` lists scripts of the older release, which patched the user's Gemini app). Every job step (`plan`, `edit`, `approve`, `auto`, `collect`) refuses before anything starts; the job is unchanged | Ask the user, then `setup` (it writes outside the skill), or pass `--dr-skill-dir` with this skill's own folder; then repeat |
| `BUNDLED_SCRIPT_MISSING` | 3 | This skill's copy is incomplete | Restore the skill files |
| `NOT_SIGNED_IN` | 2 | `signin` saw no sign-in before the window closed or the timeout | Ask the user, run `signin` again |
| `APP_CLOSE_INCOMPLETE` | 3 | `app close` left instances (`remaining`) | `app status`; tell the user |
| `HOST_BUSY`, `GEMINI_IN_USE`, `HOST_START_TIMEOUT`, `HOST_DESKTOP_LOST`, `UI_LOCATOR_MISS` | 3 | As in the driver table below | |

### Relay (`relay_step.py`)

| Code | Exit | Meaning | Next |
|---|---|---|---|
| `CONFIRM_MISSING` | 2 | `approve`: no enabled `연구 시작` on the job's conversation (countdown fired, research started, or another card); nothing clicked. The relay refused before the driver ran (`driver_started: false`): the plan is back to awaiting approval | `status`; collect later if a research runs; else read the plan again with `edit`, or a new job |
| `PLAN_CHANGED` | 2 | `approve`: the plan-control turn count or url differs from the reviewed one; nothing clicked, the driver never ran (`driver_started: false`). The plan is back to awaiting approval | Read the current plan again with `edit`, or a new job. Never approve blind |
| `COLLECT_WOULD_START` | 2 | `collect` found a pending plan whose start this job never clicked, not a research | Follow the `hint`: `approve` it (after review) or `edit`, or a new job when the job's plan can no longer be approved; `collect` never starts one |
| `COLLECT_PROBE_FAILED` | 3 | The read-only probe before `collect` failed (`probe.error`) | Fix the environment the error names; collect again |
| `PROBE_FAILED` | 3 | A `probe` request failed | Same |
| `STEP_ALREADY_ACTED` | 2 | The same request already typed or clicked and did not succeed; not run again | Report; decide from `status` |
| `PAGE_TIMEOUT_AFTER_SEND` | 2 | An older driver timed out after the prompt or feedback went in | Never repeat that request; `status` |
| `NO_PLAN_PAYLOAD` / `MARKER_INCOMPLETE` | 2 / 3 | The driver ended without a (complete) plan block | Show the stdout log path; a new `plan` |
| `REPORT_EMPTY` | 2 | The extracted report has under 400 characters (or the driver's own `REPORT_EMPTY`, below) | Collect later |
| `OUTPUT_NOT_CLEARED` | 3 | A file already at the staged report path could not be moved aside (to `relay/preexisting_<seq>.report.md`); the driver was not started | Report it. Nothing ran in Gemini. After `collect`: collect again once the file is gone. After `approve` / `auto` the job is `error`: `plan` again or a new job |
| `DEADLINE` | 3 | The relay killed the driver at its deadline | A plan step: a new `plan`; a research: collect later |
| `DRIVER_CRASH` / `DRIVER_ARGS_REJECTED` / `DRIVER_TOO_OLD` / `DRIVER_NOT_FOUND` / `CMDLINE_TOO_LONG` | 3 | The driver copy is broken, old or missing, or rejected its arguments | `setup`, `preflight` until `in_sync`; then repeat |
| `DRIVER_PYTHON_INVALID` | 3 | `request.json`'s `python` (the driver venv's interpreter) is not absolute, missing, not a python executable, or inside the job dir; neither the probe nor the driver ran | With consent `setup --with-venv`; repeat the step |
| `BAD_REQUEST` / `PROMPT_TOO_LONG` | 5 | Malformed `relay/request.json`, or text too long for an old driver | `setup`; report |
| `UIA_DRIVER_NOT_IMPLEMENTED`, `UI_SELECTOR_TIMEOUT`, `REPORT_TIMEOUT` | 2 / 3 | Text patterns of an outdated driver copy | `setup` until `preflight` shows `in_sync`; then repeat |

### Driver (`run_deep_research.py`, `steps.py`, `gemini_host.py`, `locators.py`)

| Code | Exit | Meaning | Next |
|---|---|---|---|
| `GEMINI_IN_USE` | 3 | D1 is needed (D2 blocked, or the job is pinned to D1) and a Gemini process of the user runs; nothing touched | Ask the user to quit their Gemini app, or wait; then repeat |
| `HOST_BUSY` | 3 | Another step, `doctor`, `signin` or `app close` holds the host lock, or the dedicated profile runs outside the hidden desktop (a `signin` window) | Wait for it to end (`app status`); finish or close the `signin` window |
| `HOST_MODE_UNAVAILABLE` | 2 | The job's pinned mode cannot be had, or the running instance has the other mode | Start a new job (never a mode switch inside a job) |
| `DRIVER_STATE_MISMATCH` | 3 | `job.json`, `relay/driver_state.json` and `host.json` disagree on the mode | Start a new job |
| `HOST_START_TIMEOUT` | 3 | Gemini did not start within 60 seconds | Repeat once; then `doctor` |
| `HOST_DESKTOP_LOST` | 3 | The tool's instance or its hidden desktop vanished mid-step | Tell the user; `app status`. The job's conversation can no longer be reached by this skill |
| `HOST_REFUSED` | 3 | A refusal by the host guard (e.g. a target, `--out`, `--prompt-out` or `--goal-out` under the app folder) | Report |
| `DEADLINE_TOO_SHORT` | 3 | `--deadline` / `--timeout` leaves too little for the step's own waits | Use the defaults |
| `UIA_UNAVAILABLE` | 3 | comtypes cannot load where the driver runs (the venv is incomplete) | With consent `setup --with-venv`; repeat |
| `UI_LOCATOR_MISS` | 3 | A label was not found as expected (`details`: `locator`, `candidates`, `override_snippet`, `hint`) | troubleshooting.md, "Locator drift"; check `prompt_sent` before repeating a `plan` |
| `LOCATOR_CONFIG_ERROR` | 3 | `locators.local.json` is invalid (only `version` and `locators` are allowed) | With consent fix or remove the override |
| `UI_ACTION_FAILED` / `UI_TIMEOUT` / `UIA_BACKEND_ERROR` / `DRIVER_ERROR` | 3 | A UI action or read failed, or a driver bug (`details`) | Report; `doctor`. After `approve` a failed start click may have landed: collect later |
| `INPUT_NOT_EMPTY` / `PROMPT_READBACK_MISMATCH` / `SEND_NOT_AVAILABLE` | 2 / 2 / 3 | The prompt box was not empty, the typed text did not read back, or no send button; nothing sent | Repeat `plan` once; then `doctor` |
| `MODEL_NOT_AVAILABLE` / `MODEL_AMBIGUOUS` / `MODEL_NOT_SELECTED` | 2 | The requested model or thinking level is not in the menu (`details.available`), matches several, or did not stick | Show the user the menu names; a new job with another `--gemini-model` |
| `DEEP_RESEARCH_TOGGLE_NOT_FOUND` | 3 | Deep Research could not be switched on (the relay already retried once: `retried`) | `doctor`; the account may lack Deep Research |
| `SAFETY_BLOCKED` | 2 | Gemini's filter refused the prompt | Tell the user; agree on wording; a new job |
| `GEMINI_ERROR_RESPONSE` | 2 | Gemini answered with an error (the finished reply turn holds a known error phrase, e.g. the generic "죄송합니다. 문제가 발생했습니다" reply; the English text is synthetic, unmeasured; also the server-capacity reply "서버 용량이 부족합니다. 나중에 다시 시도해 보세요." (measured 2026-12-03, Korean only), which means retry later, not that the prompt was wrong). In `approve` (after the click): a research may have started | plan / edit: repeat later or a new job. approve: collect later |
| `PLAN_TIMEOUT` | 2 | No plan card in time (prose answer, or slow; also after the one reload recovery when the reply stayed unrendered, `details.recoveries`); `details.stop_invoked` | Reshape the prompt as a research task; if Gemini was still generating, a larger `--deadline` |
| `NO_PLAN_CARD` / `PLAN_CARD_COUNT_MISMATCH` / `PLAN_CARD_UNRECOGNISED` | 2 / 2 / 3 | No card, several new cards, or an internal card guard | `status`; a new job |
| `COUNTDOWN_NOT_CANCELLED` | 2 | The plan card's auto-start countdown could not be verified as cancelled; the plan is not delivered (`details.stop_invoked`) | Tell the user a research may start unreviewed; `status`; a new job |
| `UNREVIEWED_START` | 2 | A research started without review; the driver stopped it (`details.stopped`) | Tell the user quota may have been used; a new job |
| `ALREADY_STARTED` | 2 | `edit` / `approve`: a research already runs or ran in the conversation; nothing clicked. `details.signal: "user_query_after_card"`: a user turn follows the card | `status`; if a research runs there, collect later; else a new job |
| `PLAN_CARD_STALE` | 2 | `approve`: the newest card is not the reviewed, startable one; nothing clicked. `details.reason`: `turn_after_card`, `newest_card_not_startable`, `card_count`, `countdown_running`, `no_reviewed_state` | The plan is back to awaiting approval: read it again with `edit`, or a new job. Never approve blind. In `auto`: a new job |
| `RESEARCH_NOT_STARTED` | 2 | `approve`: one click, no progress signal within 60 seconds | Collect later |
| `RESEARCH_TIMEOUT` | 2 | The research wait reached its cap (`--timeout`) | Collect later (optionally with a larger `--timeout`) |
| `RESEARCH_STALLED` | 2 | No progress for `stall_s` (3600 s) after the one recovery, or the recovery failed | Collect later: the research may still finish on Gemini's side. With `details.left_conversation: true` the app stayed on a new chat and `collect` cannot work: the user reads the research in their Gemini history (the job's `url`) |
| `RECOVERY_UNAVAILABLE` | 2 | No progress for `stall_s` and the job's return link is not visible; nothing was refreshed | Collect later |
| `REPORT_EMPTY` | 2 | Completion no longer holds, no report panel, or nothing rendered (`details.reason`); nothing written | Collect later |
| `UNEXPECTED_SURFACE` | 3 | A document outside the allowed surfaces (a crash-report dialog, a settings page) appeared in the instance, or the page's privacy structure was unreadable; nothing more was clicked | troubleshooting.md, "Dialogs in the hidden instance". During a research: collect later |
| `CONVERSATION_MISMATCH` | 2 | The instance does not show the job's conversation (another job, `app close`, a new chat) or the url changed mid-step | Below |

Every step that ends in `approve`, `collect` or `auto` still carries the research meta (`host_mode`, `switches`, `longest_no_change_s`, `recoveries`, `research_completion_verified: false`) in its output, failures included.

## Conversation Identity Gate

- The driver binds the step's conversation (`/app/<id>`, exact url). A new chat owns only the conversation whose single user query is its own prompt.
- Every read re-checks the url; a report counts only with the driver's `[REPORT_PROVENANCE]` line naming the job's conversation, printed right before the report block. The report goes to the staging file `relay/report_<seq>.md` and reaches `--out` / `report.md` only after this.
- Two jobs never share a conversation: `plan`, `auto` and `collect --url` refuse one that another job's `job.json` names.
- An `auto` job records its conversation as soon as its new chat is bound (`relay/conversation.json`), so `collect` still reaches the research after `RESEARCH_TIMEOUT`, `STREAM_TIMEOUT` or `WORKER_DIED`.
- No step navigates to a conversation (app-mode.md, "Lifetime"). One job drives the instance at a time.

### Recovery after `CONVERSATION_MISMATCH` or `REPORT_PROVENANCE_MISSING`

1. Nothing was saved to the job or to `--out`; an earlier accepted report is untouched. The refused result, staged report and progress are kept as `relay/rejected_<seq>.*` and listed in `job.json` `rejections`.
2. `REPORT_PROVENANCE_MISSING`: the agy-side driver copy is older than this skill: `setup` (then `preflight` shows `in_sync`), then `collect`.
3. `CONVERSATION_MISMATCH` while no other job ran (the url changed, a transient read): repeat the refused step once (`approve` refused before its click leaves the plan awaiting approval; `edit` with `prompt_sent: false` leaves the reviewed plan unchanged).
4. `CONVERSATION_MISMATCH` because another job's `plan` or `app close` replaced the conversation: this job cannot be continued by the skill. Tell the user; the conversation stays in the account's Gemini history (the `url`). A new job starts over.

A refused re-`collect` of a completed job keeps the job `completed` with its accepted report.
