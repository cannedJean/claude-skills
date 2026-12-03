# CLI reference: subcommands, options, outputs, models

Read this when you need an option SKILL.md does not show (compose flags, timeouts, `collect --url`, model pinning, environment variables) or the meaning of an output field. The argument parser in `scripts/deep_research.py` (`build_parser`) is the source of truth; timeouts and thresholds are the constants at the top of that file.

## Naming a job

Every job subcommand takes `--job` (aliases `--job-dir`, `-j`).

- A bare id (`--job vector-db`) resolves under the isolated jobs root (architecture.md, "Job directory"). **Use this form.**
- Omitting `--job` on `init` / `auto` allocates `<timestamp>-<hex>`; read `job_id` from the output.
- A path (absolute, or containing `/`, `\`, or a leading `.`) is used as given and refused with `GIT_REPO_ESCAPE` when any parent holds `.git`.

`--out` may point anywhere, including the user's repository; only the job directory must be outside git. Jobs created by an earlier release (a `browser` field, no `host: "uia"`) are refused with `LEGACY_BROWSER_MODE`: start a new job.

## Subcommands

| Subcommand | Options | What it does |
|---|---|---|
| `preflight` | `[--target-dir DIR]` | Read-only. Platform, agy (`agy_task.py preflight`), bundled files, `sync_status`, driver venv (`checks.uia`), app install (`checks.app`), the tool's instances (orphan warning), app version against the last successful start. Exit 4 with `codes` (`FOLDER_NAME_REFUSED`, `SKILL_COPY_OUT_OF_SYNC`, `UNSUPPORTED_PLATFORM`, `STORE_PYTHON_UNSUPPORTED`, `UIA_UNAVAILABLE`, `APP_NOT_INSTALLED`) or when agy / bundled files fail. |
| `setup` | `[--target-dir DIR]` `[--with-venv]` | Copies the driver files and `references/SKILL.md` to the agy skill dir, removes obsolete files. `--with-venv` also creates `%LOCALAPPDATA%\agy-deep-research\venv` and installs `comtypes==1.4.11` with `--require-hashes` from `scripts/requirements-uia.txt` (a download from PyPI: ask the user first). |
| `doctor` | `[--snapshot]` `[--no-start]` | No quota, read-only on the page. Finds or starts the tool's hidden instance (`--no-start`: only an instance that already runs), reports `host_mode`, `host_reason`, `instances`, `binding`, `privacy_region`, `signed_in`, every locator (`resolved` / `miss` with `candidates` and `override_snippet`), `summary`, `locators_override` (keys taken from `locators.local.json`) and `foreground` (R6 trace). Closes an instance it started itself. `--snapshot` writes a scrubbed snapshot under `%LOCALAPPDATA%\agy-deep-research\doctor`. |
| `signin` | `[--timeout SEC]` (default 900) | Starts the dedicated profile **visibly** on the user's desktop, waits until the user signed in (logs only true/false), then quits it through the app menu. `HOST_BUSY` while any instance of the tool runs; `NOT_SIGNED_IN` (exit 2) on timeout or when the window was closed first. |
| `app` | `status` \| `close` | `status`: the tool's instances. `close`: closes all of them (never the user's Gemini); `APP_CLOSE_INCOMPLETE` (exit 3) when some remain. |
| `compose-prompt` | `--objective TEXT` `[--goal TEXT]` `[--context-scope TEXT]` `[--axes TEXT]...` `[--sources-policy TEXT]` `[--output-spec TEXT]` `[--workspace-sources TEXT]` `[--entities TEXT]...` `[--metrics TEXT]...` `[--exclusions TEXT]` `[--prompt-out FILE]` `[--goal-out FILE]` | Prints (and optionally writes) a 5-block XML prompt and a goal rubric. Starts nothing. |
| `init` | `[--job ID]` `--prompt TEXT` \| `--prompt-file FILE` `--goal TEXT` \| `--goal-file FILE` `[--out PATH]` `[--compose-xml]` `[--strict-xml]` + compose flags | Creates the job, writes `prompt.md` / `goal.md`, locks model settings. `warnings`: sensitive-keyword hits; `architecture_warnings`: `LOCAL_PATH_REFERENCE`, `JSON_ONLY_OUTPUT_TRAP`. Re-using an existing id moves its `relay/` to `relay.prev-<time>`. |
| `plan` | `--job ID` `[--deadline SEC]` `[--strict-xml]` | New chat, model, Deep Research, prompt, plan card with its countdown cancelled; saves `plan_v1.md`. |
| `edit` | `--job ID` `--feedback TEXT` \| `--feedback-file FILE` `[--allow-questions]` `[--deadline SEC]` | Sends imperative feedback, saves `plan_vN.md`. Needs status `plan_ready` / `plan_revised`. |
| `approve` | `--job ID` `--reason TEXT` `[--out PATH]` `[--no-wait]` `[--timeout SEC]` `[--poll-interval SEC]` | Approval gate, then a detached worker clicks `연구 시작` once and waits for the report. `--no-wait` returns `status: "started"` once the worker runs; without it, it streams progress and finalizes the report. |
| `auto` | `init` options + `[--reason TEXT]` `[--no-wait]` `[--timeout SEC]` `[--poll-interval SEC]` | `init`, then one detached worker: plan (countdown cancelled, plan saved), approve of that plan, research, report gates. No review. |
| `status` | `--job ID` | Job state, worker pid and liveness, latest progress, last relay result `relay_result_status` / `relay_result_code`. `ready_to_collect`: the worker finished with a report. |
| `collect` | `--job ID` `[--out PATH]` `[--url URL]` `[--no-wait]` `[--detach]` `[--timeout SEC]` `[--poll-interval SEC]` | Finalizes a finished worker's result, streams a running worker, or runs a `collect` relay step on the job's own conversation and applies the report gates. Never starts a research (`COLLECT_WOULD_START` on a plan whose start was never clicked). `--url` binds a job that never recorded its conversation. |

`compose-prompt`, `init`, `plan`, `edit`, `approve`, `auto`, `collect` also accept `--agy-model`, `--agy-effort`, `--gemini-model`. `plan`, `edit`, `approve`, `auto`, `collect` accept `--dr-skill-dir` (override the agy skill dir). No subcommand has a `--show` or `--browser` option.

`doctor`, `signin` and `app close` re-run themselves in the driver venv when the current Python lacks the pinned comtypes (`AGY_DR_REEXEC` marks the child). Every job step (`plan`, `edit`, `approve`, `auto`, and `collect` when it starts a relay step) names the venv's interpreter in `relay/request.json` (`python`), and the relay runs the driver with it, isolated; without the venv the step refuses with `UIA_UNAVAILABLE` before anything starts.

## Timeouts

| Setting | Default | Argon / 카본 |
|---|---|---|
| `plan` / `edit` `--deadline` (the relay kills the driver after it) | `DEFAULT_PLAN_DEADLINE` 960 s | `ARGON_PLAN_DEADLINE` 1200 s |
| `approve` / `auto` / `collect` `--timeout` (research wait budget; the driver's hard cap and `deep_research.py`'s stream wait) | `DEFAULT_TIMEOUT` 4200 s | `ARGON_TIMEOUT` 4200 s |

Inside a plan step the plan-card wait gets what the deadline leaves after the other waits, capped by `GEMINI_DR_PLAN_MAX_WAIT` (default 900 s). The research wait's single stall recovery needs `stall_s` (3600 s) without progress, so it can only happen when `--timeout` is larger than that plus the step's margins; the default 4200 s (70 minutes, more than twice the one measured research of about 19 minutes) leaves room for it. The default is the largest round value whose relay deadline on a waiting `collect` (`--timeout` plus 3 minutes) still leaves agy about 10 minutes of its own turns inside `agy_task.py`'s shortest deep-research print timeout (90 minutes at effort low; medium 135, high 180); a larger `--timeout` on `collect` may outlast agy at effort low. `approve` and `auto` run in a detached worker, which that timeout does not bound; `auto` gets 16 more minutes for its plan part. A deadline or timeout too short for the step's own waits is `DEADLINE_TOO_SHORT`.

## Output fields

- `plan` / `edit`: `status` (`plan_ready` / `plan_revised`), `job_id`, `seq`, `plan_iterations`, `url` (the conversation), `plan_count` (plan-control turns in the conversation), `plan_file`, `plan`, `cancel` (how the card's countdown was stopped; `edit_fallback` comes with a `note`: `approve` refuses that plan until an `edit` revised it), `foreground_invariant`, `foreground_invariant_violated`.
- `approve --no-wait` / `auto --no-wait`: `status: "started"`, `pid`, `out_path`, `fg_run_id`.
- A completed `approve` / `auto` / `collect`: `status: "completed"`, `report_file`, `meta_file`, `url`, `conversation_id`, `report_title`, `report_chars`, `sources_count`, `report_warnings`, `plan_iterations`, `elapsed_s`, `progress_highlights`, the models, and the research meta:
  - `host_mode`: `D2` or `D1` (app-mode.md);
  - `switches`: allowed switch names on the running app's command line (names only);
  - `longest_no_change_s`: the longest stretch without progress during the wait;
  - `recoveries`: the stall recovery, if one ran;
  - `research_completion_verified`: false on D1 (present the report as "research completion unverified");
  - `foreground_invariant`, `foreground_invariant_violated`.
- Every failure: `status: "error"`, `exit_code`, `code`, `message`, often `hint`, and for relay steps `relay_result` (the relay's result, including `prompt_sent` / `confirm_clicked`, `details`, `conversation_url`).

## Model and effort settings

| Option | Controls | Default |
|---|---|---|
| `--agy-model` | agy model that operates the relay (`agy_task.py --model`) | `hydrogen` (`gemini-4-hydrogen-<effort>`, so `gemini-4-hydrogen-high` by default) |
| `--agy-effort` | agy reasoning effort: `low`, `medium`, `high` | `high` |
| `--gemini-model` | Gemini mode that does the research, with thinking level | `Pro`, `high` |

Leave the agy settings at their defaults: agy only runs `relay_step.py`.

| `--gemini-model` | Menu item picked | Use for |
|---|---|---|
| `flash` | Hydrogen | Fast, broad scoping with low quota use |
| `pro` (default) | Neon | Standard literature reviews and technical comparisons |
| `argon` / `carbon` | 카본 | Frontier reasoning. One run uses a large share of the subscription quota: never in `auto` (`auto` warns for either); the longer plan deadline applies automatically |

The driver matches the menu items the app shows at run time (`model_aliases` in `locators.json`); a request no item matches is `MODEL_NOT_AVAILABLE` with `details.available`, several matches `MODEL_AMBIGUOUS`. `GEMINI_DR_THINKING` (`low` / `medium` / `high`; ko menu words are tried too) sets the thinking level.

**Model lock.** The model is selected only in the new chat of `plan` / `auto`. `edit`, `approve`, `collect` never touch the model menu. To change the model, start a new job.

**Aliases** (case-insensitive; anything else is passed through verbatim):

| Setting | Canonical | Aliases |
|---|---|---|
| agy model | `hydrogen` (agy slug `gemini-4-hydrogen-<effort>`) | `hydrogen`, `flash`, `flash 3.8`, `flash-3.8`, `flash3.8`, `3.8 flash`, `3.8-flash`, `플래시` |
| agy model | `pro` | `pro`, `pro 3.8`, `pro-3.8`, `pro3.8`, `3.8 pro`, `프로` |
| agy effort | `high` / `medium` / `low` | `높음`, `h`, `최대`, `hi` / `중간`, `보통`, `m`, `med`, `mid` / `낮음`, `l`, `lo` |
| Gemini model | `Pro` / `high` | `pro`, `3.8 pro`, `pro 3.8`, `high`, `높음`, `pro high`, `pro-high`, `pro (높음)`, `프로`, `advanced` |
| Gemini model | `Flash` / `high` | `flash`, `flash 3.8`, `flash-3.8`, `flash3.8`, `3.8 flash`, `플래시` |
| Gemini model | `Argon` / `high` | `argon`, `아르곤` |
| Gemini model | `Carbon` / `high` (the 카본 item, Argon's settings) | `carbon`, `카본` |

An invalid effort exits 5 (`INVALID_EFFORT`).

**Resolution order**, highest first: the command-line option; `job.json` (inherited by later steps); `AGY_DR_MODEL`, `AGY_DR_EFFORT`, `GEMINI_DR_MODEL` (`GEMINI_DR_THINKING` overrides the thinking level); `AGY_MODEL` / `AGY_TASK_MODEL`, `AGY_EFFORT` / `AGY_TASK_EFFORT`, `GEMINI_MODEL` / `GEMINI_DR_MODE`; the built-in defaults.

## Environment variables

`AGY_DR_JOBS` (jobs root), `AGY_DR_SKILL_DIR` / `AGY_CONFINE_DR_DIR` (agy skill dir), `AGY_TASK` (path of `agy_task.py`), `AGY_DR_VENV` (driver venv), `AGY_DR_POLL_INTERVAL` (stream poll), `GEMINI_DR_PLAN_MAX_WAIT` (plan-card wait cap). `LOCALAPPDATA` must be set: the tool directory and the app's stub are found through it.

### Keeping the profile folder's name out of agy's input

agy's prompt holds the absolute paths of the relay script and the job folder, and `relay/request.json`, which agy may read, also holds those of the driver and the driver venv. By default they lie under the user's profile folder. A user who does not want that folder's name sent can move them, for example to `D:\agy-dr`:

- `AGY_DR_JOBS=D:\agy-dr\jobs`: the jobs root. It must be outside every git repository (`GIT_REPO_ESCAPE`) and set for every command of the job.
- `AGY_DR_VENV=D:\agy-dr\venv`: the driver venv. Set it before `setup --with-venv`, which creates the venv there, and for every later command.
- `--dr-skill-dir D:\agy-dr\skill` on `plan`, `edit`, `approve`, `auto` and `collect` (or `AGY_DR_SKILL_DIR` for all of them): the copy of the relay and driver. Create it first with `setup --target-dir D:\agy-dr\skill`; without `relay_step.py` in it, the steps silently use this skill's own folder instead.

When agy is told to use a full interpreter path instead of `python` (architecture.md, "Layers"), that path is in the prompt too: put a Python outside the profile first on PATH. This covers what agy is given, not every file it may read: `job.json` in the job folder still records `--out` and the tracer's stop file under `%LOCALAPPDATA%`.

## Scripts Claude never runs directly

`relay_step.py` (agy runs it), `run_deep_research.py` (the relay runs it), `fg_tracer.py` (`deep_research.py` runs it). Running them by hand skips the gates, the confinement or the R6 measurement.

## Examples

Pin models with Korean aliases, files for the two inputs, report into the current project:

```bash
python scripts/deep_research.py init --job vector-db \
  --prompt-file prompt.md --goal-file goal.md \
  --gemini-model "프로" --agy-effort "높음" \
  --out ./reports/vector_db_report.md
```

Let the tool wrap a plain objective into the 5-block prompt and a goal rubric:

```bash
python scripts/deep_research.py init --job vector-db --compose-xml \
  --prompt "Compare HNSW, DiskANN and IVF-PQ for 100M-embedding vector search." \
  --goal "Every index type has Recall@10, p99 latency and memory numbers from primary benchmarks." \
  --entities HNSW --entities DiskANN --entities IVF-PQ \
  --metrics "Recall@10" --metrics "p99 latency" --exclusions "vendor marketing pages"
```

Give a longer research more time (the stall recovery becomes possible above 3600 s plus margins):

```bash
python scripts/deep_research.py approve --job vector-db --no-wait --timeout 5400 --reason "plan_v1 covers every goal item: engines, metrics, cost."
```

Bind a job that never recorded its conversation (refused when another job owns it):

```bash
python scripts/deep_research.py collect --job vector-db --url https://gemini.google.com/app/<conversation_id>
```

Inspect and close the tool's hidden instance:

```bash
python scripts/deep_research.py app status
python scripts/deep_research.py app close
python scripts/deep_research.py doctor --no-start
```
