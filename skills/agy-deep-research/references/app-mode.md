# Host model: hidden desktop, D2 / D1, allowed switches, R6

Read this to explain where and how Gemini runs, what `host_mode` / `research_completion_verified` mean, what may and may not appear on the user's screen, and how the tool's Gemini instance is closed.

## The instance

- **App**: the installed Gemini desktop app, unmodified. The tool starts it only through its launcher stub `%LOCALAPPDATA%\Google\Gemini\Gemini.exe` and never writes anything under `%LOCALAPPDATA%\Google\Gemini\` (`setup` and `doctor --snapshot` refuse a target there; `scripts/tests/run_verification.py` checks the scripts for such writes).
- **Desktop**: a hidden Windows desktop named `agy-deep-research` in `WinSta0`. Windows on it are never shown on the user's screen and never receive the user's keyboard or mouse. It exists while the instance runs and vanishes when the instance exits.
- **Driver**: Windows UI Automation (COM `IUIAutomation` through `comtypes==1.4.11`). It reads the accessibility tree of the tool's own windows only and acts by UI Automation patterns (Invoke, Toggle, Expand, SetValue). There is no browser, no debugging port, no Chrome profile, no app patch.
- **Labels**: what the driver looks for is data, `scripts/locators.json`, ko and en. A label changed by an app update is fixed by an override file (see troubleshooting.md, "Locator drift"), not by code.

## Host modes

| Mode | What runs | When |
|---|---|---|
| **D2** (default) | The stub with `--user-data-dir=%LOCALAPPDATA%\agy-deep-research\gemini-profile` plus the three throttle switches below, on the hidden desktop. Its own profile and single-instance lock, so it runs alongside the user's own Gemini | Always tried first. Needs the one-time `signin` |
| **D1** (fallback) | The bare stub with no switch at all, on the hidden desktop, using the app's default profile | Only automatically, when the D2 launch is blocked (the app exits on the switch, or ignores `--user-data-dir`: `host_reason: "data_dir_switch_ignored"` in `doctor`). Refused with `GEMINI_IN_USE` while any Gemini process of the user runs (a process the tool cannot inspect counts as the user's) |

- **Pinned per job.** The mode of a job's first `plan` (or `auto`) is recorded in the job's `relay/driver_state.json`; later steps run only on that mode. A mismatch is `HOST_MODE_UNAVAILABLE` (the pinned mode cannot be had, or the running instance has the other mode) or `DRIVER_STATE_MISMATCH` (the job's files disagree). Neither switches modes inside a job: start a new job.
- **D1 consequences.** D1 runs without the throttle switches, and no D1 research has been verified to complete in a hidden window, so every D1 research result carries `host_mode: "D1"` and `research_completion_verified: false`. Present such a report as "research completion unverified": say it at the top, list what the report lacks against `goal.md`, never call it complete, and point the user to the conversation `url` to check it in their own Gemini. While a D1 instance runs, the user's own Gemini app cannot open (it only signals the hidden instance): close it with `app close` as soon as the job is done.
- **D2 results** carry `host_mode: "D2"`; `research_completion_verified` is true only when the research wait saw the completion (it is false on every failed wait).

## Allowed app switches: exactly four

| Switch | Mode |
|---|---|
| `--user-data-dir=<tool profile dir>` (`%LOCALAPPDATA%\agy-deep-research\gemini-profile`, never under a `Google\Gemini` folder) | D2 |
| `--disable-backgrounding-occluded-windows` | D2 |
| `--disable-renderer-backgrounding` | D2 |
| `--disable-features=CalculateNativeWinOcclusion` | D2 |

D1 passes none. `gemini_host.build_launch_command` refuses any other switch, and `run_verification.py` fails if another switch literal appears in `gemini_host.py`. Research results report the switch **names** found on the running browser's command line in `switches` (never the profile path). The launch environment drops every `NODE_*` / `ELECTRON_*` variable. The D2 launch check also needs write activity in the profile after the launch: the newest mtime of `Local State`, `Preferences` or `Session Storage` (an existing profile does not rewrite `Local State` at startup; measured 2026-12-02).

## R6: the user's desktop is never touched

**Invariant**: the tool's Gemini instance never becomes the foreground window and never shows a window on the user's (default) desktop.

- **Measured, not assumed.** `deep_research.py` runs on the user's desktop and starts `scripts/fg_tracer.py` there around every job step (`plan`, `edit`, `approve`, `collect`, `auto`); `doctor` runs the same tracer in-process. It samples the foreground window and the visible windows, and records only counts, booleans and whether Gemini was in front (`<other>` for every other program, never its name) in `<job>/relay/foreground.jsonl`. The user's own Gemini windows are counted (`gemini_foreground_events`, `visible_windows`) but are never a violation. agy runs the relay on its own hidden desktop, so nothing is measured there.
- **Detached steps.** For `approve`, `auto` and `collect --detach` the tracer stays alive after `--no-wait` returns, until the worker writes this step's `relay/result.json`, its stop file appears, or its time limit ends; the next step or `collect` merges its trace.
- **`FOREGROUND_INVARIANT_VIOLATED`** (exit 2): one of the tool's processes owned the foreground or a visible window during the step. Nothing from the step is used, `driver_code` names what the driver reported, and the job is **spent**: every later step of that job refuses with the same code. Tell the user (what happened, that their screen may have shown a Gemini window), do not retry, and start a new job only after the cause is known (`doctor` shows `foreground`; an app update is the usual suspect).
- **`FOREGROUND_UNMEASURED`** (exit 2): the tracer could not start, wrote no start record within 5 s, ended early (`max_duration`, killed), never read a sample, or never knew the instance's pids (`reason` says which). It fails closed: a step whose tracer did not start never runs the relay; a step that ran without a whole trace is not used. There is no visible-mode exemption for job steps.
- Every step result carries `foreground_invariant` (the trace summary) and `foreground_invariant_violated`.

## Visible windows that are allowed

Only `signin` shows a window: it starts the dedicated profile **on the default desktop** so the user can sign in and answer first-run dialogs, logs only `signed_in=true/false`, then quits it through the app menu. It refuses (`HOST_BUSY`) while any instance of the tool runs. Its output has `visible_mode: true`. No other command, and no job step, has a visible mode: `deep_research.py` has no `--show` option, and the driver ignores the relay's `show` field.

## Lifetime, closing, orphans

- The instance and the hidden desktop stay up between steps: each driver run re-opens the desktop by name and reuses the instance on it. `doctor` closes an instance it started itself; nothing else closes it automatically.
- **No step navigates to a conversation.** `edit`, `approve`, `collect` and the relay's probe act only when the hidden instance still shows the job's own conversation (exact url match), else `CONVERSATION_MISMATCH`. Only the research wait's single stall recovery (troubleshooting.md, "Long waits") may reload and return to the job's conversation through its sidebar link. Hence one job at a time, and no `app close` until the job is collected or given up.
- **`app status`** lists the tool's instances (desktop, mode, pids, `data_dir` dedicated / default, `orphan`, last job). It never lists the user's Gemini.
- **`app close`** closes every instance of the tool: the app menu (메인 메뉴 → 파일 → 종료) from a thread on the hidden desktop, then `WM_CLOSE` to its windows, then `TerminateProcess` of its verified process tree only. It takes the host lock (`HOST_BUSY` while a step runs). `remaining` other than 0 is `APP_CLOSE_INCOMPLETE` (exit 3).
- **Orphans**: an instance whose last job is no longer active (status `completed` or `error`) is `orphan: true`; `preflight` warns and names `app close`.
- **One host operation at a time**: every driver run, `doctor`, `signin` and `app close` holds `%LOCALAPPDATA%\agy-deep-research\host.lock`; a second one gets `HOST_BUSY`. `%LOCALAPPDATA%\agy-deep-research\host.json` records the instance (mode, browser pid, start time, last job, app version).
- **App updates**: `preflight` compares the installed app version with the one of the last successful start and recommends `doctor` when it changed.
