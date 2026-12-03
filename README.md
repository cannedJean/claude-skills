# claude-skills

Personal [Claude Code](https://claude.com/claude-code) skills. Each skill is a self-contained folder with a
`SKILL.md` (what the agent reads), a `README.md` (setup for humans) and a Python tool under `scripts/`
(stdlib-only unless its README says otherwise) that can also be run by hand or by other agents.

| Skill | What it does | Backend |
|---|---|---|
| [colab-notebook-runner](skills/colab-notebook-runner/) | Run a local `.ipynb` on a Google Colab GPU/TPU runtime and bring back the executed notebook plus everything it wrote to `$COLAB_OUTPUT_DIR` | official `google-colab-cli` (native on macOS/Linux, via WSL on Windows) |
| [agy-delegate](skills/agy-delegate/) | Hand a bounded coding task to the Antigravity CLI (`agy`) headlessly and get back the exact list of files it created/modified, plus an optional local verification result; agy's tool calls are confined to the work dir by a `PreToolUse` hook (including a `--deep-research` profile for Gemini Deep Research relay execution) | Antigravity CLI 1.2+ |
| [agy-deep-research](skills/agy-deep-research/) | Orchestrate Google Gemini Deep Research through headless `agy` (`agy-delegate --deep-research`) and the unmodified Windows Gemini desktop app, operated through Windows UI Automation on a hidden desktop (nothing appears on the user's screen, no browser or debugging port), without API keys: Claude owns the research plan review loop (`init` → `plan` → `edit`* → `approve --reason`) in an isolated job dir outside any `.git` repo, starts detached research with live `progress.jsonl` streaming and PID liveness checks, and enforces deterministic Pre-Plan, Plan Approval, and Report Quality gates before writing `<out>.md` + `<out>.md.meta.json`; `setup`/`preflight` keep the agy-side copy of the relay and driver in sync | Antigravity CLI 1.2+ via agy-delegate; Windows; Gemini desktop app; `comtypes` in the skill's own venv |
| [agy-outsource](skills/agy-outsource/) | Lead/contractor coding with `agy`: Claude splits a task into unit-testable units (deliverables, exact interface, behaviour rules, dependencies) and writes visible + sealed hidden tests; agy implements one unit per session in a strict delivery format (only the listed files + `DELIVERY.json`); deterministic gates (integrity, scope, manifest, AST interface, imports, forbidden patterns, test tampering, visible/hidden tests) accept or send feedback, units run in dependency order and are integration-tested before `integrate` copies them into the project. agy works in a job dir outside every repository; a different Claude model audits the tests before any code and referees failures, so test author, coder and judge are never one model; the contractor side is kept fast (effort ladder, inlined inputs, no report frame) without loosening a gate; see [references/isolation.md](skills/agy-outsource/references/isolation.md) | Antigravity CLI 1.2+ via agy-delegate; stdlib only |
| [agy-slide-analyzer](skills/agy-slide-analyzer/) | Transcribe and analyse a folder of lecture slide images slide-by-slide through `agy` (persona + chain-of-thought + few-shot analyst), then verify each result without a second LLM look at the image: a sealed local-OCR reference (Tesseract / Windows OCR + layout stats; an upscaled second pass when only one engine exists) is built for the whole deck first and compared with the JSON, header/footer-band deck-template lines and dark panels OCR reads as code set aside, with exact checks on numbers, identifiers, comparison operators and code-line order (also on thin references and on every copy of a line); omissions are retried with OCR-derived feedback, and only disputed lines are cropped for Claude to read blind (fingerprinted, shardable queue; answers written for a replaced item are never reused); outputs structured JSON plus a QA report with an audited residual-error estimate (and, while the new scorer rules roll out, a separate shadow-mode audit of the slides only they accept). On a real 123-slide deck (stored analyses re-scored) the first-pass escalations fell from 101 to 23 and the review queue from ≈32.6k to ≈6.8k image tokens, with none of the slides the review had flagged accepted. Holds the evaluation code shared with agy-pdf-analyzer and lecture-knowledge-pack (pinned by a contract test); see [docs/ocr-evaluation-design.md](docs/ocr-evaluation-design.md) | Antigravity CLI 1.2+ via agy-delegate; Pillow; Tesseract (`kor`) and/or `winsdk` |
| [agy-pdf-analyzer](skills/agy-pdf-analyzer/) | The same analysis for a whole lecture PDF of any length, without converting it to images for `agy`: the page count is read from the PDF, `agy` views the PDF a few pages per session and writes one structured JSON per page, each verified against the page's text layer (born-digital; exact, so an operator or number that differs from it sends the page back to the analyst) or its embedded image through local OCR (scanned), with the same scorer, prompt rules and blind Claude review of disputed crops; one output folder per PDF, UTF-8 output, atomic writes | Antigravity CLI 1.2+ via agy-delegate + agy-slide-analyzer; `pypdf`; Pillow |
| [lecture-knowledge-pack](skills/lecture-knowledge-pack/) | Turn a whole course's slide analyses (agy-slide-analyzer / agy-pdf-analyzer output, one folder per lecture) into a layered knowledge package for a tutoring agent: verified text first, slide images and region crops as linked evidence. Re-checks what character coverage cannot (code/SQL operators, table cells, arrow direction, formulas, `[?]`, digits on single-OCR-engine slides) with blind Claude subagent reads of whole-block crops and a 2-of-3 vote that never deletes analysis text; builds decks (sections, Bloom objectives, concepts with KO/EN aliases, prerequisites, exam points), an append-only concept registry for stable learner-state keys, per-slide cards with trust labels and a `TUTOR_GUIDE`; publishes only when a deterministic gate (coverage, verbatim preservation, links, ids, read limits, provenance, freshness) passes. Tested on a real 123-slide deck: see [references/trust.md](skills/lecture-knowledge-pack/references/trust.md) | agy-slide-analyzer (shared code); Pillow, numpy recommended |
| [kaggle-submit](skills/kaggle-submit/) | End-to-end Kaggle competition submission: first-run `doctor`/`setup` (install CLI, place credentials, verify auth), competition info and rules check, data download, `sample_submission` validation, submit with score polling, local submission log, leaderboard | official `kaggle` CLI (PyPI 2.2.x and git main both supported) |
| [gdrive-bridge](skills/gdrive-bridge/) | Move data bundles and Colab outputs through Google Drive: push a zip into the Drive for Desktop mount, verify a human-made share link for `gdown` (fresh-VM runner path), generate Colab `drive.mount`/`export` cells with manifest verification, and pull results back with sha256 checks | Google Drive for Desktop mount (`G:\` on Windows, `~/Library/CloudStorage` on macOS); stdlib only |
| [ssafy-materials](skills/ssafy-materials/) | Bring SSAFY course material to a local folder in the `lm` / `ws` / `hw` layout: lecture repos from the lab.ssafy.com course group, plus one repo per project.ssafy.com problem from the user's own GitLab namespace, sorted by the site's 유형 (실습 → `ws`, 과제 → `hw`) into subject folders, with each problem statement saved as the repo's `README.md`. Page scripts run in the user's signed-in Chrome; the project-site collector drives the site's own UI in hidden iframes (never its token or API) and checkpoints to resume. `sync.py` only clones or fast-forwards and never prompts | Claude in Chrome; git (Git Credential Manager); stdlib only |

## Install

Copy the skill folders you want into `~/.claude/skills/` (any OS):

```bash
git clone https://github.com/cannedJean/claude-skills.git
cp -r claude-skills/skills/colab-notebook-runner ~/.claude/skills/
cp -r claude-skills/skills/agy-delegate ~/.claude/skills/
cp -r claude-skills/skills/agy-deep-research ~/.claude/skills/
cp -r claude-skills/skills/agy-outsource ~/.claude/skills/
cp -r claude-skills/skills/agy-slide-analyzer ~/.claude/skills/
cp -r claude-skills/skills/agy-pdf-analyzer ~/.claude/skills/
cp -r claude-skills/skills/lecture-knowledge-pack ~/.claude/skills/
cp -r claude-skills/skills/kaggle-submit ~/.claude/skills/
cp -r claude-skills/skills/gdrive-bridge ~/.claude/skills/
cp -r claude-skills/skills/ssafy-materials ~/.claude/skills/
```

Windows PowerShell:

```powershell
git clone https://github.com/cannedJean/claude-skills.git
Copy-Item -Recurse claude-skills\skills\* "$env:USERPROFILE\.claude\skills\"
```

Then follow each skill's `README.md` for the one-time backend setup (Colab CLI + gcloud auth, `agy` sign-in, Kaggle API credentials, Google Drive for Desktop, or an OCR engine for the analyzers)
and run its `preflight` command. Restart Claude Code so the new skills are picked up.

## Layout

```
skills/
  colab-notebook-runner/   SKILL.md, README.md, scripts/colab_nb_run.py, scripts/setup.sh, examples/smoke_test.ipynb
  agy-delegate/            SKILL.md, README.md, scripts/{agy_task,confine_hook}.py, scripts/tests/test_confine.py
  agy-deep-research/       SKILL.md, README.md, scripts/{deep_research,relay_step,run_deep_research,steps,gemini_host,uia_backend,
                           uitree,locators,privacy,report_md,fg_tracer}.py, scripts/locators.json, scripts/tests/ (unittest, fakes),
                           prompts/{agy_relay_task,plan_review_guide}.md, references/ (references/SKILL.md is the agy-side skill)
  agy-outsource/           SKILL.md, README.md, scripts/{outsource,gates,roles,mini_test}.py,
                           scripts/tests/{test_outsource,fake_agy_task,fake_claude}.py, prompts/{work_order,audit,triage}.md,
                           references/{plan-format,isolation}.md, examples/slugkit/{plan.json,project/,tests/,hidden/}
  agy-slide-analyzer/      SKILL.md, README.md, scripts/{slide_analyze,slide_validate,ocr_ref,ocr_score,crops,textnorm}.py,
                           scripts/tests/{test_contract,test_ocr_score,test_scorer_v2,test_ocr_ref,test_pipeline,
                           test_regressions,fake_agy_task,synth}.py, prompts/{analyst,reviewer}.md
  agy-pdf-analyzer/        SKILL.md, README.md, scripts/{pdf_analyze,pdf_validate}.py, scripts/tests/{test_pdf,fake_agy_pdf}.py,
                           prompts/{analyst,reviewer}.md
  lecture-knowledge-pack/  SKILL.md, README.md, scripts/{knowledge_pack,kp_common,kp_ingest,kp_regions,kp_compare,kp_verify,
                           kp_integrate,kp_render,kp_gate,kp_safety,kp_stages}.py, scripts/tests/ (unittest, fakes, synthetic slides),
                           prompts/{struct_read,integrate_lecture,merge_concepts}.md, references/{trust,schemas,tutor_guide,eval}.md
  kaggle-submit/           SKILL.md, README.md, scripts/kaggle_submit.py, references/{kaggle-cli-competitions,troubleshooting}.md
  gdrive-bridge/           SKILL.md, README.md, scripts/gdrive_bridge.py
  ssafy-materials/         SKILL.md, README.md, scripts/{lab_lister,project_collector,project_poll,project_export}.js,
                           scripts/{sync.py,subject_map.json}
docs/
  ocr-evaluation-design.md  why and how the analyzers verify agy's transcriptions without a second LLM look
```

The agy-outsource isolation note (measured agy/Claude sandbox behaviour, the leak paths to hidden tests, role
separation) lives inside the skill, [skills/agy-outsource/references/isolation.md](skills/agy-outsource/references/isolation.md),
so it is installed with it.

## License

MIT. See [LICENSE](LICENSE).
