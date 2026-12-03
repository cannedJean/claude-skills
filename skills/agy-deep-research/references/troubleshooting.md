# Troubleshooting

Read this when a step fails with an environment, sign-in, UI, dialog or long-wait symptom, or to learn the known limitations. The meaning and next step of every code are in gates-and-exit-codes.md; the host model is in app-mode.md.

## Setup and environment

| Symptom | Cause | Fix |
|---|---|---|
| `preflight` exits 4 | Read `codes` and `checks` | `UNSUPPORTED_PLATFORM`: stop (Windows only). `STORE_PYTHON_UNSUPPORTED` (`checks.python`): make the `python` found first on PATH a python.org or Anaconda one, or turn off the Store's `python` app execution alias when such a one is behind it. `UIA_UNAVAILABLE` (`checks.uia`): with the user's consent `setup --with-venv`; when `checks.uia.hint` names a Store venv, delete that folder first. `APP_NOT_INSTALLED` (`checks.app`): the user installs the Gemini desktop app. `checks.agy_preflight` not ok: `python ../agy-delegate/scripts/agy_task.py preflight` and sign in to agy. `bundled_files` not ok: restore the skill |
| `sync_status` is `out_of_sync` / `missing_target`, or `obsolete_files` listed | The agy-side copy differs from this skill. While it is there but not `in_sync`, `preflight` fails and every job step refuses (`SKILL_COPY_OUT_OF_SYNC`) | Ask the user (it writes outside the skill), then `$DR setup` and `preflight` again |
| `UIA_SETUP_FAILED` | The venv or the hash-pinned comtypes install failed | Show the user `failed` / `exit_code` (network, proxy, PyPI). Never install comtypes any other way |
| `preflight` warns about an orphan instance | A tool instance whose last job is finished or failed | `$DR app close` when no job of this skill is active |
| `preflight` warns that the app version changed | An app update since the last successful start | `$DR doctor` before the next job; then "Locator drift" if it reports misses |
| A command hangs in `doctor`, `signin` or `app close` | A UI Automation call does not return (no timeout yet) | Stop the command, `$DR app status`, tell the user |

## Sign-in

| Symptom | Cause | Fix |
|---|---|---|
| First use, or `doctor` shows `signed_in: false` | The dedicated profile is not signed in | Tell the user a Gemini window will open on their screen, then `$DR signin`; they sign in there. Never sign in for them |
| `signin` fails with `HOST_BUSY` | A tool instance already runs (hidden or visible) | When no job needs it: `$DR app close`, then `signin` |
| `signin` ends with `NOT_SIGNED_IN` | The user closed the window or `--timeout` (900 s) passed | Ask the user; run `signin` again |
| A job step fails with `UI_LOCATOR_MISS` on `prompt_input`, `tools` or `new_chat` right after a fresh start | Often a signed-out profile, not a changed label | `$DR doctor`: `signed_in: false` means `signin`; else "Locator drift" |
| `doctor` / a job runs in `host_mode: "D1"` | The D2 launch was blocked (`host_reason: "data_dir_switch_ignored"`); D1 uses the app's default profile | D1 uses the user's own sign-in. Tell the user D1 results are "research completion unverified" and close the instance after the job |

## Locator drift (`UI_LOCATOR_MISS`)

An app update renamed or moved a control. The fix is data, never code:

1. Read the miss: the failing step's `relay_result.details` (or `doctor`'s `locators.<key>`) carries `locator`, `scope`, `expect`, `found`, `candidates` (similar names, only from the readable part of the page or a fixed list of generic labels), `override_snippet` and sometimes `hint` (`ambiguous: narrow names or scope` when several controls matched).
2. Run `$DR doctor` (no quota) to see every locator at once: `summary` counts `resolved` / `miss`.
3. Show the user the key, the candidates and the snippet. **Only with their consent**, merge the snippet into `%LOCALAPPDATA%\agy-deep-research\locators.local.json`: `{"version": 1, "locators": {"<key>": {"names": [...]}}}`. Only `version` and `locators` are allowed at the top (else `LOCATOR_CONFIG_ERROR`); each key's fields replace the bundled ones. Never edit `scripts/locators.json`.
4. `$DR doctor` again: the key is `resolved`, and `locators_override` lists the keys the override file holds.
5. Repeat the step only if nothing was sent (`relay_result.prompt_sent` is false). A `plan` that already sent its prompt left a conversation behind; a repeated `plan` starts a second one (quota).

No candidates: nothing similar is on the page. Report it; the skill's bundled labels need an update.

## Dialogs in the hidden instance (`UNEXPECTED_SURFACE`)

A page other than the conversation (for example a crash-report consent dialog or the settings page) appeared in the tool's instance, or its privacy structure could not be read. The step stops before clicking anything more. Nobody can see or close a dialog in the hidden instance, and no command closes it.

- During a research (`approve`, `collect`, `auto`): the research may still finish on Gemini's side. Tell the user and collect later; `collect` refuses the same way while the dialog is there.
- If it keeps refusing: the report can be read in the user's Gemini history (the job's `url`, in the account the instance is signed in to). `$DR app close` clears the instance, and the job ends with it (no step re-opens its conversation).
- A dialog that appears at every start of the dedicated profile (first-run or crash-report consent) is answered once by the user in `$DR signin`, which needs `app close` first.

## Long waits

The research wait reads the tree only; it never refreshes while progress (node count, status texts, thought titles, text length) changes. It ends with:

| End | When | Then |
|---|---|---|
| `completed` | No stop button, the done phrase and a report control, held for 20 seconds | Report gates, step 7 of SKILL.md |
| `RESEARCH_TIMEOUT` | The wait reached its cap, which `--timeout` sets (default 4200 s) | Collect later; a longer research may need `collect --timeout` larger than the default. When the start click had no effect (the plan card still waits in the Gemini app), `collect` also waits the whole `--timeout` and ends here: check the card in the app, or try a short `--timeout` first, then start a new job |
| `RECOVERY_UNAVAILABLE` | `stall_s` (3600 s) without change, and the job's return link (a sidebar link whose url equals the job's) is not visible now, also after opening a closed sidebar; nothing refreshed | Collect later |
| `RESEARCH_STALLED` | No change for `stall_s` again after the one recovery (app menu reload, back through that link), or the recovery failed | Collect later; if the app was left on a new chat, see below |

**A failed recovery can leave the app on a new chat (`/app`)**; the result then says `details.left_conversation: true`. The reload always goes there first, and the way back may fail. Then every later `collect` of this job ends with `CONVERSATION_MISMATCH`, and repeating it does not help: no step opens the conversation again. The research itself is not lost, it keeps running on Gemini's side. Tell the user to read it in their own Gemini history: the job's `url`, in the account the hidden instance is signed in to.

The stall branch exists only when `--timeout` exceeds `stall_s` plus the step's margins (the default 4200 s does). Every result reports `longest_no_change_s` and `recoveries`. A research keeps running on Gemini's side after the wait ends; `collect` binds the same conversation as long as the hidden instance still shows it (no other job, no `app close`).

## Workers and the relay

| Symptom | Cause | Fix |
|---|---|---|
| `JOB_WORKER_RUNNING` with a `worker_pid` | The job's detached worker still runs | Wait, or `collect` (it streams the worker). Nothing was changed |
| `JOB_WORKER_RUNNING` with `worker_pid: null` | agy left only `relay/<step>_worker.log` (or `started.json` is unreadable): a worker may run with no recorded pid. The job is `running`; its tracer keeps running until the worker writes this step's result or the tracer's time limit ends | Tell the user. A later `collect` finalizes the report if that worker wrote one. If it keeps refusing once no worker runs, start a new job; a new job cannot bind this conversation while this job owns it |
| `RELAY_NO_WORKER` | agy's relay wrote neither `started.json` nor `result.json` for `approve` / `auto` (`agy_rc`) | `status` (did a research start?), `preflight` for agy. A click cannot be ruled out (a worker spawned in the WMI window may run unmeasured): check `status` and run `collect` later before considering a new plan; never `approve` again. The job is `error` |
| `OUTPUT_NOT_CLEARED` | A file already at the staged report path could not be moved aside; the driver did not start | Report it (something holds the file). After `collect`: collect again once it is free. After `approve` / `auto`: `plan` again or a new job |
| `WORKER_DIED` | The worker exited without a result | Collect later |
| `STREAM_TIMEOUT` | `deep_research.py` waited `--timeout` for the worker | `status`, then collect later |
| `NO_RELAY_RESULT` | agy produced no result (`agy_rc`) | `preflight` (agy signed in?). A `plan` or `collect` can be repeated once; after `edit` the job is in `error`: `plan` again or a new job |
| `--effort is not supported for model` from agy | A raw friendly model name reached `agy.exe` | Pass the model through `deep_research.py`, or use a slug `agy models` lists, such as `gemini-4-hydrogen-high` |

## Host and instance

| Symptom | Cause | Fix |
|---|---|---|
| `GEMINI_IN_USE` | D1 is needed and the user's Gemini app runs | Ask the user to quit their Gemini app (their choice), or wait; repeat |
| `HOST_BUSY` | Another step, `doctor`, `signin` or `app close` holds the host lock, or a `signin` window is open | Wait for the other command; `app status` |
| `HOST_MODE_UNAVAILABLE` / `DRIVER_STATE_MISMATCH` | The job's pinned mode is not available, or its files disagree | A new job |
| `HOST_START_TIMEOUT` | Gemini did not start within 60 seconds | Repeat once, then `doctor` |
| `CONVERSATION_MISMATCH` on `edit` / `approve` / `collect` | The hidden instance shows another conversation (another job's `plan`, `app close`, a crash) | gates-and-exit-codes.md, "Recovery" |
| `MODEL_NOT_AVAILABLE` | The requested model or thinking level is not in the menu | Show the user `details.available`; a new job with another `--gemini-model` |

## R6

| Symptom | Fix |
|---|---|
| `FOREGROUND_INVARIANT_VIOLATED` | The job is spent. Tell the user that the tool's Gemini took the focus or showed a window on their screen, ask what they saw, run `doctor` (its `foreground`), and start a new job only once the cause is known |
| `FOREGROUND_UNMEASURED` | `foreground_invariant.reason` says why (`no_start_record`, `no_end_record`, `max_duration`, `sample_errors`, `no_pid_inventory`, `no_tool_dir`, `tracer_missing`, `start_failed: ...`, `watched_pid_ended`: the previous `plan`, `edit` or `collect` was killed, so its trace is not whole; repeating the command once is enough). Needs Windows, `LOCALAPPDATA` set and `scripts/fg_tracer.py` startable with `python -I`. Fix, then repeat the step |

## Known limitations

- **WMI spawn window.** On the WMI spawn path, a worker started in the instant before its `relay/<step>_worker.log` exists is not detectable: `approve` / `auto` report `RELAY_NO_WORKER` although such a worker may run unmeasured. A click cannot be ruled out, so `collect` later before any new plan; never `approve` again.
- **No COM call timeouts** in `doctor`, `signin` and `app close`.
- **No conversation re-entry.** Nothing opens a job's conversation again once the hidden instance left it; only the research wait's single stall recovery returns to it, through a sidebar link that must be visible.
