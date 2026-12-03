---
name: agy-deep-research
description: Use when the user asks for Gemini Deep Research ("딥리서치", "Gemini Deep Research", "/local-gemini-deep-research") or wants exhaustive multi-source web research run on their own Gemini subscription through the Windows Gemini desktop app, with no API key and nothing shown on their screen. Not for delegating coding work to agy (agy-delegate) and not for research Claude performs itself with its own web tools (anthropic-skills:deep-research).
---

# agy-deep-research

You (Claude) orchestrate; Gemini Deep Research runs on the user's own subscription. `scripts/deep_research.py` hands each step to the Antigravity CLI (`agy`), which runs one relay step; the driver operates the **unmodified Gemini desktop app through Windows UI Automation on a hidden desktop** (`agy-deep-research`) with a dedicated profile. Nothing appears on the user's screen, no browser and no debugging port are involved, and the app's install folder is never written. Gemini proposes a research plan, you review it against acceptance criteria you wrote first, Gemini researches (minutes to tens of minutes), and you check the report against the same criteria.

`DR` below means `python "<this skill's directory>/scripts/deep_research.py"`. Every command prints JSON; on failure read `code`, `exit_code` and `hint`.

**Use for** multi-source comparisons, market or literature surveys, anything worth minutes of autonomous browsing with citations. **Not for** single-fact lookups, machines other than Windows, or when the user wants Claude's own research.

## Rules

- **Supervised by default.** `auto` only when the user said to skip plan review *and* the Gemini model is not Argon (or 카본). A bad plan costs a full research run of the user's quota.
- **One job at a time, from `plan` to its last `collect`.** The hidden instance shows one conversation and no step navigates back to one. Once another job's `plan`, or `app close`, replaces it, the first job can no longer be edited, approved or collected (the conversation stays in the account's Gemini history).
- **Only `DR` commands touch Gemini.** Never run `relay_step.py`, `run_deep_research.py` or `fg_tracer.py` yourself, never start or kill `Gemini.exe`, never pass app switches, never write under `%LOCALAPPDATA%\Google\Gemini\`.
- **No visible mode for jobs.** No command takes `--show`. Only `signin` opens a window, for the user to sign in; `doctor` and every job step stay on the hidden desktop.
- **Stop on `FOREGROUND_INVARIANT_VIOLATED`.** The tool's Gemini took the focus or showed a window on the user's desktop. The job is spent: tell the user, and start a new job only after the cause is known.
- **D1 is "research completion unverified".** When a result has `host_mode: "D1"` / `research_completion_verified: false`, say so at the top of your report (step 8); never call that report complete.
- **Locator overrides need consent.** Write `%LOCALAPPDATA%\agy-deep-research\locators.local.json` only after the user agreed to the exact snippet.
- **Never sign in for the user** and never type into a login form; `signin` only waits for them.
- **Do not rewrite the user's topic to dodge a filter.** If `init` returns `warnings` (sensitive Korean keywords; substring match, so `정치경제학` also hits) or a step fails with `SAFETY_BLOCKED`, tell the user which words hit and agree on wording with them. A warning alone blocks nothing.

## First-time setup (once per PC)

Needs Windows, Python 3.9+ (not the Microsoft Store one), the Gemini desktop app installed for the user, `agy` signed in, and the sibling skill `agy-delegate`. What the user does by hand: agree to the venv download, and sign in once in step 3.

1. `$DR preflight` (read-only). Exit 4: read `checks` / `codes`; `checks.agy_preflight` not ok means agy is missing or signed out. `UNSUPPORTED_PLATFORM`: stop. `APP_NOT_INSTALLED`: the user installs the Gemini desktop app. `sync_status` not `in_sync`: ask the user (it writes to `~/.gemini`), then `$DR setup`; job steps refuse an out-of-date copy (`SKILL_COPY_OUT_OF_SYNC`).
2. `checks.uia.ok: false` (`UIA_UNAVAILABLE`): ask the user, then `$DR setup --with-venv`. It downloads the hash-pinned `comtypes==1.4.11` from PyPI into the skill's own venv (`%LOCALAPPDATA%\agy-deep-research\venv`); nothing is installed into the system Python.
3. Tell the user, then `$DR signin`: a Gemini window of the dedicated profile opens **on their screen**; they sign in to their Google account there and answer any first-run dialog. Nothing is typed for them. It closes itself once sign-in is detected (`signed_in: true`), or after `--timeout` (900 s) with `NOT_SIGNED_IN`: run it in the background or with a long timeout.
4. Optional, no quota: `$DR doctor` checks the hidden instance (`signed_in`, locator `summary`, `foreground`).

```bash
$DR preflight
$DR setup --with-venv
$DR signin
$DR doctor
```

## Workflow

**0. Preflight and tell the user.** Run `$DR preflight`. Tell the user the research uses their Gemini quota and runs invisibly, one job at a time.

**1. Fix what preflight reports**: exit 4 as in the setup section; `warnings` name an orphan instance (`app close` when no job is active) or an app version change (`doctor` first).

**2. Write `prompt.md` and `goal.md`, two different files, in a temp directory.** If the request does not say what to compare, by which measures, at what scale, or in which report language, ask once first. `prompt.md` is for Gemini: the 5-block XML form in [references/prompt-spec.md](references/prompt-spec.md) (or a plain objective plus `--compose-xml`), with any code or schema inlined (Gemini cannot read local paths). `goal.md` is for you, written before any plan exists, every item checkable yes/no:

```markdown
# Acceptance criteria: vector DB comparison
## Must cover
- [ ] Milvus, Qdrant, Weaviate, pgvector (each one, not "several")
## Must report
- [ ] Recall@10, p99 latency, memory per 10M vectors, each with dataset and hardware named
## Out of scope
- [ ] No embedding-model comparison, nothing older than 2023
## Source standard
- [ ] Numbers come from papers, official docs, or reproducible benchmarks, not vendor blog claims alone
```

**3. Create the job** with a bare id (a path inside a git repository is `GIT_REPO_ESCAPE`; only `--out` may point into the project). Check `warnings` and `architecture_warnings`.

```bash
$DR init --job vector-db --prompt-file prompt.md --goal-file goal.md --out ./reports/vector-db.md
```

**4. Get the plan and review it against `goal.md`** item by item: covered / missing / contradicted ([prompts/plan_review_guide.md](prompts/plan_review_guide.md)). `plan` takes minutes; run it in the background if your shell would time out.

```bash
$DR plan --job vector-db
```

**5. Fix gaps with `edit`, at most twice.** Imperative changes only (Add, Remove, Reorder, Pin); a question is `FEEDBACK_INTERROGATIVE_DENIED`. It can take 16 minutes: run it in the background or with a long timeout. Re-review each revised plan; one that comes with a `note` cannot be approved yet. After two edits that still leave goal items missing, show the user the plan and the gaps instead of looping.

```bash
$DR edit --job vector-db --feedback "Add a step measuring pgvector HNSW memory per 10M vectors. Remove the embedding-model comparison."
```

**6. Approve, then collect in the background.** `--reason` maps plan items to goal items (20+ characters, enforced; it is the audit record). Start `collect` as a background command: it streams the worker and exits when the report is in. Tell the user it is running; do not poll `status` in a loop and start no other job meanwhile.

```bash
$DR approve --job vector-db --no-wait --reason "plan_v2 covers all four engines and the three metrics with dataset/hardware; embedding comparison removed."
$DR collect --job vector-db
```

**7. Check the report** when `collect` returns `status: "completed"`: read `report_file` and `goal.md`; judge every goal item met / partial / missing; search for `검증 가능한 공개 근거 불충분` / `Insufficient verified evidence`; look at `sources_count`, `report_warnings`, `host_mode`, `research_completion_verified`; spot-check that the "Must report" numbers carry citations.

**8. Report to the user**: report path, verdict per goal item, unverified points, source count, the conversation `url`. If `research_completion_verified` is false, start with "research completion unverified (fallback mode D1)" and present the report as possibly incomplete. For partial or missing items, let the user choose: accept, a new job with a tightened prompt, or another way. Never rerun on your own.

**9. Close the hidden instance** when no other job of this skill is active: `$DR app close` (only the tool's instances; never the user's Gemini). After a D1 job do it promptly: while a D1 instance runs, the user's own Gemini app cannot open.

```bash
$DR app close
```

## `auto` (no plan review)

Only under the first rule. Steps 0–2 and 7–9 still apply; follow it with a background `$DR collect --job quick-scan`.

```bash
$DR auto --job quick-scan --prompt-file prompt.md --goal-file goal.md --out ./reports/quick-scan.md --no-wait
```

## Codes you will meet most

| Code (exit) | Meaning | Do |
|---|---|---|
| `GIT_REPO_ESCAPE` / `IDENTICAL_PROMPT_AND_GOAL` / `FEEDBACK_INTERROGATIVE_DENIED` / `APPROVAL_GATE_REASON_TOO_SHORT` (5) | Bad input | Bare `--job` id; distinct goal checklist; imperative feedback; reason of 20+ characters |
| `UIA_UNAVAILABLE` (3) | No driver venv / comtypes (job steps refuse before anything starts) | Step 2 of setup, with consent |
| `UI_LOCATOR_MISS` (3) | A Gemini label changed | Show the user `candidates` and `override_snippet`; with consent put it in `locators.local.json`, `doctor`, then repeat |
| `GEMINI_IN_USE` (3) | Fallback D1 needed while the user's Gemini runs | Ask the user to quit their Gemini app, or wait; then repeat |
| `HOST_BUSY` (3) | Another step, `doctor` or `signin` holds the instance | Wait for it; `app status` |
| `PLAN_TIMEOUT` / `SAFETY_BLOCKED` (2) | No plan card: prose answer, or filtered | Reshape the prompt as a research task; a filter hit goes to the user |
| `PLAN_CARD_STALE` (2) | The card on screen is not the reviewed, startable one; nothing was clicked; the plan awaits approval again | Read the plan again with `edit`, or a new job. Never approve blind |
| `PLAN_CHANGED` / `CONFIRM_MISSING` (2) | Card count or start button differs from the reviewed plan; nothing was clicked; the plan awaits approval again | `status`: if a research runs there, `collect` later; else read the plan again with `edit`, or a new job |
| `RESEARCH_TIMEOUT` / `RESEARCH_STALLED` / `RECOVERY_UNAVAILABLE` / `RESEARCH_NOT_STARTED` / `REPORT_EMPTY` / `ALREADY_STARTED` (2) | The research may still be running or finished | Tell the user; `collect` later (never approve again) |
| `UNEXPECTED_SURFACE` (3) | A dialog or settings page opened inside the hidden instance; no command closes it | Tell the user; after a research `collect` later; `app close` ends the job too. [references/troubleshooting.md](references/troubleshooting.md) |
| `FOREGROUND_INVARIANT_VIOLATED` (2) | The tool's Gemini took focus or showed a window | Job spent: tell the user; new job only after the cause is known |
| `FOREGROUND_UNMEASURED` (2) | The R6 tracer could not measure the step | Nothing from it is used; fix the environment (`reason`), then repeat |
| `JOB_WORKER_RUNNING` (2) | This job's research worker still runs | Wait, or `collect` (it streams the worker); nothing was changed |
| `CONVERSATION_MISMATCH` (2) | The hidden instance shows another conversation | Nothing was saved; see the rule on one job at a time |

Every code, its exit code and the next step: [references/gates-and-exit-codes.md](references/gates-and-exit-codes.md).

## References

- [references/prompt-spec.md](references/prompt-spec.md): before hand-writing `prompt.md`, or when `init` reports missing XML blocks.
- [references/cli.md](references/cli.md): every subcommand and option, output fields, models (Argon, 카본), timeouts, `collect --url`, environment variables.
- [references/gates-and-exit-codes.md](references/gates-and-exit-codes.md): any code not in the table above, and the recovery steps.
- [references/troubleshooting.md](references/troubleshooting.md): environment, sign-in, locator drift, dialogs, long waits, known limitations.
- [references/app-mode.md](references/app-mode.md): the host model: hidden desktop, D2 / D1, the four allowed switches, the R6 invariant, closing the instance.
- [references/architecture.md](references/architecture.md): layers, the job and tool directory layouts, confinement of agy.
- `references/SKILL.md` is not for you: it is the body of the agy-side skill `local-gemini-deep-research`, which `setup` copies.
