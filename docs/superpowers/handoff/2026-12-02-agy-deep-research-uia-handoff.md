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

## 6. G4 live run (2026-12-02, user-approved budget: 2 plan sends, 1 edit, 2 research runs)

Used: 2 plan sends; edit 0; research 0. Run environment: Anaconda Python 3.12 for deep_research.py (the PATH python is the Microsoft Store Python, whose AppData virtualization hides the tool's files from other processes), job folders, skill copy (`--dr-skill-dir`) and venv (`AGY_DR_VENV`) outside the user profile (`C:gy-x2\…`), agy relay model `gemini-4-hydrogen-high` (the default `flash 3.8` → gemini-3.8-flash no longer exists in agy 1.5.21).

Worked live: setup --with-venv (hash-pinned comtypes), signin (user), doctor on the hidden desktop (D2, four switches on the browser command line, menu quit), R6 measured on every step with zero foreground events and zero visible windows of ours, mode selection (Neon 높음) and Deep Research toggle, prompt SetValue + read-back + send, conversation binding, one §11-12 recovery (reload → fresh chat → sidebar link by URL → re-bound), app close.

Fixed from live evidence (commits): 2d41a05 D2 launch check accepts profile activity (an existing profile does not rewrite Local State); fb77528 wait for the conversation document after launch; 8ec4895 tools / mode buttons advertise Expand, not Invoke; c73b023 Gemini's generic error reply ("죄송합니다. 문제가 발생했습니다…") is GEMINI_ERROR_RESPONSE; e38d617 wait for the composer after a fresh launch.

**Blocking finding (G-X, design-relevant):** after each of the two plan sends the hidden window showed the reply turn as an empty container — no plan card, no stop button — for 12–13 minutes (PLAN_TIMEOUT), once on an instance idle ~33 min, once sent ~21 s after a fresh launch, both with all four switches. A no-send reload after the first showed Gemini's generic error reply. So spec §23.2's assumption (the switches keep the hidden window rendering) does not hold for the plan reply on this PC, and the plan step has no reload path. Next: decide the design response (e.g. a reload-once recovery in the plan wait when the reply turn stays empty and no stop button shows; or test rendering with the user's other PC / a visible-window comparison), then a new live budget.

Owed code follow-ups: refuse a Microsoft Store Python in preflight/setup; DEFAULT_AGY_MODEL to a model agy lists; relay requests carry local paths (document "keep dr dir, venv and jobs outside the profile" or make the request path-free); doctor reads too early to judge sign-in/locators on a fresh launch; doctor failures drop the foreground summary.

Update after the user-approved second reload (0 sends): the reply to the second plan send was also a Gemini error ("요청하신 작업을 처리하는 중에 오류가 발생했습니다…", already in error_phrases). So both plan requests failed on Gemini's side (cause unknown: account entitlement, rate limit, or the request itself — check the two conversations in the dedicated profile's account), and in both cases the hidden window did not render the reply until a reload. Two separate questions for the next session: why Gemini errors on these Deep Research plan requests, and why the hidden window does not render the reply. App folder after G4: only `logs\gemini.log*` changed (the app's own log rotation). Instance closed.

## 7. Added live run (2026-12-03, user added 2 plan sends)

- Send 3 (Neon 높음, short ko prompt, fresh launch): the reply rendered on its own this time — Gemini's "서버 용량이 부족합니다. 나중에 다시 시도해 보세요." (server capacity). Not recognised then → fix 5542814 (capacity phrase).
- Send 4 (flash = Hydrogen 높음, same prompt, fresh launch): the reply turn stayed EMPTY in the hidden window for 12 min; one no-send reload showed a real plan card (title, steps, 연구 계획 수정 / 연구 시작 enabled / Deep Research 사용하지 않고 다시 시도하기; no 취소 countdown on the reloaded card; research not started). Nothing was clicked; instance closed.
- So: sends 1–3 failed on Gemini's side (errors / capacity on Neon 높음); the pipeline up to the plan works with Hydrogen; and the hidden window does not render the plan reply without a reload in 3 of 4 sends even with all four switches.
- **Next decision (user):** add a plan-step recovery — when the newest reply turn stays empty (no children, no stop_response) for a bound time, do one §11-12 reload + re-entry (only if the return link is visible), then read the card; a reloaded card has no countdown, so the plan is extracted and reviewed as usual. Then a new live budget for the full reviewed run (plan → edit → approve → collect), preferably with Hydrogen while Neon reports capacity errors.
- Budget totals: plan sends 4/4 used; edit 0/1; research 0/2.

## 8. Full-cycle attempt (2026-12-03, user added 1 plan send)

- New: plan/edit card waits recover once when the hidden window does not render the reply (0d7137f, review round 5fbf588): after `render_stall_s` (90 s) with an empty reply turn, no stop button and the return link visible, one §11-12 reload; a reloaded card (no countdown) is verified and accepted as cancel `"reloaded"`, never the plan_edit fallback; new cards are found by position after any reload attempt.
- Live (job g4-cycle, Hydrogen 높음, fresh launch): the recovery fired at 90 s and worked; the reloaded reply was Gemini's error → GEMINI_ERROR_RESPONSE after 143 s (12 min before). The cycle could not continue (no plan card).
- Gemini replies over all 5 plan sends: error, error, capacity, plan card (Hydrogen), error. The driver side now handles every observed case fast and fails closed; what blocks the full cycle is Gemini answering Deep Research plan requests from this account/profile with errors.
- Suggested next step: the user tries one Deep Research request by hand in the visible Gemini app with the dedicated profile's account (or checks that account's Deep Research availability); when it works there, a new budget (plan 1–2, edit 1, research 1) for the full cycle.
- Budget totals: plan sends 5/5 used; edit 0/1; research 0/2.

Update (user, 2026-12-03): a Deep Research request made by hand produced a report normally. So the account and the service work; the failures come from a difference in the automated path. Leading hypothesis (unproven): the hidden window does not process the streamed reply (the same stall that leaves the reply turn empty) and Gemini ends the request with an error. To rule out next: profile (dedicated vs the user's own), the model / thinking level the driver selects, the prompt text set by SetValue.

## 9. Full-cycle run g4-full (2026-12-03; budget: plan 2, edit 1, research 1)

Hydrogen 높음, short ko prompt. Steps that worked live end to end: plan (card rendered with its countdown, cancelled via 취소), Claude's review against goal.md, edit (feedback sent, revised card, countdown cancelled), approve (one plan_start click, research started: 23→43→75 websites in 50 s). R6 clean throughout.

Then the research stopped progressing: status frozen at "웹사이트 75개 조사 중", the window shows the stop button and no completion. After 3600 s the wait ended RECOVERY_UNAVAILABLE because the sidebar was closed (its toggle only supports expand/collapse; the locator expected invoke) so the return link was not visible. Fixes: 5c2a047 (sidebar toggle expands, recovery opens a closed sidebar) and 995fe9b (recovery never clicks 취소 on a running research; transient errors after a reload are retried; margins). One direct recovery then worked, but the server-loaded page still says 75 websites, unchanged at 13:03 (~100 min after the start).

Open questions: is the research dead or just invisible to the hidden client (check the same conversation in the user's own Gemini)? Was the research stall caused by the hidden window (11-27 one research completed there in 19 min with the switches)? Deferred: with an earlier research's report panel open, recovery returns True while a real countdown keeps ticking (plan wait's own stop covers it, a direct call does not).

Update (user, 2026-12-03): the research did stall, and this is a Gemini-side problem that happens now and then. The open question above about the hidden window causing this stall is withdrawn: there is no evidence for it. Our instance is closed; the app folder differs from the baseline only under `logs`.

**State of the full cycle:** plan, review, edit and approve are verified live. **Collect (completion detection, report extraction, provenance) and `auto` are not verified live**: no research has completed on this PC yet. Budget used: plan 1/2, edit 1/1, research 1/1; a rerun needs a new research approval.

## 10. Full cycle completed live (2026-12-03, job g4-full2)

Hydrogen, short ko prompt: plan (countdown cancelled) -> review -> approve through the agy relay -> research (109 websites) -> report after 664 s: 22,088 characters, 53 sources, no warnings, D2, no recovery needed, R6 clean. The driver's `collect` step, run directly on the open conversation, extracted the identical report without any start click. Edit was verified live in g4-full.

Not verified live: `auto`; `collect` through the agy relay; the research wait's stall recovery end to end.

Report rendering defects to fix in `report_md.py`: the source list has no heading; inline citation markers are lost; the space before inline code is dropped ("메인.db").

Still owed (see also section 6): refuse a Microsoft Store Python; default agy relay model; local paths in relay requests; recovery returns True with a live countdown when an earlier report panel is open. Then the whole-branch final review and G5.

## 11. Remaining bugs fixed (2026-12-03, fakes only, each reviewed)

This supersedes the "still owed" lists in sections 6 and 10.

| Bug | Commits |
|---|---|
| Recovery could miss a running countdown beside an earlier report panel (R5) | 74cf820, bc7fded |
| Report: space before inline code lost, source list without a heading | 44dcc05, bc7fded |
| Microsoft Store Python: refused with `STORE_PYTHON_UNSUPPORTED`; agy never runs the relay with one | 0c881db, cc7daf3 |
| Default relay model gone from agy: `flash` is now `gemini-4-hydrogen-<effort>` | c3ea347, cc7daf3 |
| `confine_hook.py` was a SyntaxError before Python 3.12 | 060d5a7 |
| A failed `doctor` dropped its foreground measurement | 1a89377 |
| A bulleted source list counted as 0 sources | f84604f, cc7daf3 |
| Local paths in what agy receives: documented, not removed (agy needs absolute paths) | a0656c6 |

None of these fixes has been run against the real app.

Open:
- Inline citation markers in the report body: the saved fixture only holds a `자세히 알아보기` button. A live dump of that button expanded is needed.
- The `pro` / `argon` relay aliases point at `gemini-4-argon`, which `agy models` did not list on 2026-12-02. Not changed: Argon also switches agy to a special mode, so the replacement is the user's choice.
- Not verified live: `auto`, `collect` through the agy relay, the research wait's stall recovery.

Next: whole-branch final review, then G5 (PR and replacing the installed copies, user approval).

## 12. Final review (2026-12-03)

Two reviewers read the whole branch, one half each. Their Critical and Important findings were fixed, and a re-review of the fixes found no Critical or Important ones. Everything below was tested with fakes only.

| Finding | Commits |
|---|---|
| Critical: an old agy-side copy of the skill accepted new requests and could patch the user's real Gemini. Requests now carry `RELAY_VERSION` 3, and steps refuse a copy that differs (`SKILL_COPY_OUT_OF_SYNC`) | 1b58056 |
| A plan or edit made without agy's confinement was accepted. It now fails with `CONFINEMENT_NOT_VERIFIED`; a research already started only gets a warning | f856466, 6d0d32d |
| Folder names that would reach agy or a command line unsafely: `FOLDER_NAME_REFUSED` | 6d0d32d, 91ca8d7 |
| The foreground trace of a killed plan, edit or collect was never settled; the next step now settles it | 54f243e |
| Remaining Importants and minors: what a failed step leaves behind, error phrases on a half-written plan, room for the reload recovery in `auto` | c2c6592, 0fb49ca, 9fb40ac, 91ca8d7 |
| The last four minors: test sandbox, hint of a failed second plan, two doc lines | the commit that adds this section |

The default relay model is agy `hydrogen` with effort high (user's choice, 2c9e8cd).

Before the next use and the next live run:
- Run `setup` (user approval) wherever an agy-side copy of the skill exists, after every skill update. This PC has none.
- Check that `confinement.enabled` is true on the first plan step. Without it, plan and edit fail. It was true in all 7 recorded live jobs.

Not verified live: `auto`, `collect` through the agy relay, the research wait's stall recovery, and every fix after job g4-full2 (sections 11 and 12).

Deferred: time limits on calls into the app in `doctor`, `signin` and `app close`; closing the hidden app automatically; a sign-in check at each step; inline citation markers; the `pro` / `argon` relay aliases.

Live budget: zero. Next: G5 (PR and replacing the installed copies), user approval needed.
