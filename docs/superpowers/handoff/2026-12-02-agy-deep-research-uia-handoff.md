# Handoff: agy-deep-research UIA driver (2026-12-02)

Supersedes `2026-11-27-agy-deep-research-uia-handoff.md` for state and remaining work; its §1 (fixed approach and binding user decisions), §5 (measured facts) and §7 (incidents) still hold. Spec: `docs/superpowers/specs/2026-11-26-agy-deep-research-uia-design.md` — §24 is the current state, §24.1 the live-check list, §24.2 the open implementation differences.

## 1. Done since 2026-11-27 (branch `feat/agy-deep-research-uia`, local commits, nothing pushed)

| Unit | Commits | Status |
|---|---|---|
| R1 open item: one card-count definition (plan-control turns) for plan/edit `cards`, probe `plan_cards`, approve `expect_cards` | 553fadf | reviewed |
| B5 fix 2: tracer stop files in the tool dir, `relay/fg_*` protected, `--worker` removed from confinement, seq-aware stop, collect Case 3 enforces the saved trace, tracer-not-started fails before the relay, no_end_record/max_duration unmeasured, auto max_s, `--show` only signin/doctor, pending_launch, unseen-pid refresh, strict pid records, no orphan tracers; a violated job is spent; JOB_WORKER_RUNNING | 811b2d9, 6f29671, dbe728e, baa5db9 | reviewed (1 fix round) |
| R3: approve / collect / auto on UIA, recovery (app menu reload + sidebar link by URL value), `[RESEARCH_META]` result fields | 41916ec, 4ac94c4 | reviewed (1 fix round) |
| M3 X2 (agy gemini-4-neon-high, effort high, 3 groups) → findings verified by Claude, fixes | f2e4746 (C), d775e68, 07f820e (A), 3a8d205, dda0f8d, 9175b81 (B) | each reviewed |
| Docs rewrite (writing-skills: RED 7/12 not in docs + wrong Chrome/patch guidance → GREEN 17/17) | 1b109b1, ffb7203 | GREEN-tested |
| Post-docs code fixes: job steps run the driver with the skill venv (`-I -X utf8`, DRIVER_PYTHON_INVALID), honest hints, approve-gate refusals restore the plan, default research timeout 4200 s, previous_result, carbon alias; probe bound kills the whole tree | 251be89, 9e871a3, ce6a0ff, b5cca04, 6b57531 | reviewed |

Test state at 6b57531 (lead, 2026-12-02): agy-deep-research `unittest discover` 1050 OK (1 skipped); `run_verification.py` 7/7; agy-delegate 104 OK (system Python; this PC has no `py` launcher — use `python`).

Ledgers, review packages, X2 inputs/outputs and verdicts (git-ignored, this PC only): `.superpowers/sdd/2026-11-27-agy-deep-research-uia-{research,backend}/progress.md`, `.superpowers/sdd/x2-m3/` (task files, `verify/verdicts-{a,b,c}.md`, `agy-out/`), `.superpowers/sdd/docs-rewrite/`, `.superpowers/sdd/tools/scan_inputs.py` (privacy scan for agy inputs; identities read at run time).

## 2. Remaining, in order

1. **G4 — live run** (needs the user's approval and budget): one-time setup on this PC, live `doctor`, then the E2E through the agy relay (plan → edit → approve → collect, and auto), settling the live-check list (spec §24.1) on the way.
2. **Whole-branch final review** (SDD final review, most capable model) after G4 and its fixes, with the ledgers' deferred minors.
3. **G5** — PR and replacing the installed copies (`~/.claude/skills`, `~/.gemini/config/skills`): user approval.

## 3. State of this PC (2026-12-02)

- No skill venv (`%LOCALAPPDATA%\agy-deep-research\venv`), no dedicated profile (`…\gemini-profile`), no host.json, no agy-side skill copy. The signed-in profile of the previous handoff lives on another PC. So G4 here starts with `setup --with-venv` (downloads hash-pinned comtypes 1.4.11 from PyPI into the tool venv) and a visible `signin` by the user.
- The user's own Gemini app is running (D2 coexists; D1 would be refused).
- Leftover scratch from X2: `C:\agy-x2\` (agy work dirs, ~8 MB) with junctions `agy_tasks/x2-m3-{a,b,c}` — the harness refused to delete them; safe to delete by hand.
- An unstaged deletion of `docs/superpowers/handoff/2026-11-27-agy-deep-research-uia-resume-prompt.md` was already in the tree when this session started; it was left untouched.

## 4. How X2 was run (for the next milestone)

- Work dirs from `git archive HEAD` (skills + spec + plans), real files outside the user profile (`C:\agy-x2\…`) with junctions under `agy_tasks/`, because agy_task frames the absolute work dir into the prompt and a profile path is forbidden in agy inputs (a `subst` drive is resolved back by agy_task). Inputs and the framed prompt (`--dry-run`) scanned with `scan_inputs.py` before each run.
- agy's default confinement denies every shell command, so agy reads and writes only; its proposed tests were checked (sandbox first, no real process / Win32 call) and run in a scratch copy, then every finding was verified by a Claude agent before any fix.

## 5. Rules (unchanged)

Never run the real app, a browser, a patcher or anything with `--remote-debugging-port` outside an approved live budget; never write under `%LOCALAPPDATA%\Google\Gemini\`; tests only with fakes (`tests/sandbox.py` first); no conversation URLs, account strings or local user paths in commits, docs, logs or agy inputs; never read the user's other conversations; no push / PR / installed-copy edits / system-Python installs without approval.
