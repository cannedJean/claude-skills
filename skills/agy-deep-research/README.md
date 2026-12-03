# agy-deep-research

A Claude Code skill that runs Google Gemini Deep Research without an API key. Claude orchestrates; the Antigravity CLI (`agy`) runs one relay step at a time; a driver operates the locally installed, **unmodified** Gemini desktop app for Windows through **Windows UI Automation on a hidden desktop**, with a dedicated profile, so nothing appears on the user's screen; the user's own Gemini subscription does the research. Claude reviews Gemini's research plan against acceptance criteria before any quota is spent on research, and checks the finished report against the same criteria.

No browser, no debugging port, no app patch: the app's install folder is never written, the app is started with at most four allowed switches, and a tracer measures every step to prove the tool's Gemini never takes the focus or shows a window on the user's desktop. See [references/app-mode.md](references/app-mode.md).

## Files

| Path | For | Content |
|---|---|---|
| `SKILL.md` | Claude | The procedure: setup, prompt and goal, plan review, approval, report review, closing the instance, common codes |
| `references/prompt-spec.md` | Claude | 5-block XML prompt specification |
| `references/cli.md` | Claude, humans | Every subcommand and option, output fields, models, timeouts, environment variables |
| `references/gates-and-exit-codes.md` | Claude, humans | Every gate and error code with its exit code and next step |
| `references/troubleshooting.md` | Claude, humans | Symptoms and fixes, locator drift, dialogs, long waits, known limitations |
| `references/app-mode.md` | Claude, humans | The host model: hidden desktop, D2 / D1, allowed switches, the R6 invariant, closing the instance |
| `references/architecture.md` | humans | Layers, the driver protocol, job and tool directory layouts, confinement |
| `references/SKILL.md` | **agy** | Not a reference: the body of the agy-side skill `local-gemini-deep-research`. `setup` copies it to `~/.gemini/config/skills/local-gemini-deep-research/SKILL.md`, and `preflight` compares its hash. Its path is fixed by `BUNDLED_REF_SKILL` in `deep_research.py` |
| `prompts/agy_relay_task.md` | agy | Task template for one relay step |
| `prompts/plan_review_guide.md` | Claude | What to look for when reviewing a plan |
| `scripts/` | | `deep_research.py` (orchestrator, stdlib only), `relay_step.py` (relay), `run_deep_research.py` (driver), `gemini_host.py`, `uia_backend.py`, `uitree.py`, `steps.py`, `locators.py` + `locators.json`, `privacy.py`, `report_md.py`, `fg_tracer.py`, `requirements-uia.txt` |

## Requirements

- Windows 10 or 11 (x64) with the Gemini desktop app installed for the current user, and a Google account with Deep Research access.
- Python 3.9+, not the Microsoft Store one (developed and tested on 3.12).
- The skill's own driver venv with `comtypes==1.4.11`, installed hash-pinned by `setup --with-venv` into `%LOCALAPPDATA%\agy-deep-research\venv`.
- Antigravity CLI (`agy`) signed in, and the sibling skill `agy-delegate` (`../agy-delegate/scripts/agy_task.py`).
- A one-time `signin`: the dedicated profile opens visibly and the user signs in there by hand.

## Setup

```bash
python scripts/deep_research.py preflight            # read-only: platform, agy, venv, app, sync status, instances
python scripts/deep_research.py setup --with-venv    # copy the driver files to the agy skill dir; create the venv (downloads comtypes)
python scripts/deep_research.py signin               # the user signs in to the dedicated profile once
python scripts/deep_research.py doctor               # no quota: checks the hidden instance and every label
```

## Tests

Everything runs offline against fakes (`scripts/tests/sandbox.py` refuses every real process, desktop, window and UI Automation call; `scripts/tests/fake_agy_dr.py` simulates agy); no Gemini app, network or quota is used.

```bash
python -m unittest discover -s scripts/tests
python scripts/tests/run_verification.py
```

`scripts/tests/test_docs_consistency.py` keeps the documentation honest: numbers quoted in the docs equal the constants in the code, example commands parse with the real argument parser, every error code the scripts emit is documented in `references/gates-and-exit-codes.md`, and `SKILL.md` stays within its line budget. `run_verification.py` adds syntax, `--help` (in the sandbox), frontmatter, static guards (no browser automation, no unlisted app switch, no writes under the app's folder) and the unit tests; `rubric_assessment.py` is a standalone scored rubric.

Tests of the confinement hook live in `../agy-delegate/scripts/tests`.
