# recman

> **Current preview: v1.0.0-rc.4** · [Release notes and downloads](https://github.com/Kralie/recman/releases/tag/v1.0.0-rc.4) · [中文说明](README.zh-CN.md)
>
> The new candidate fixes two evidence-integrity issues: edited approved files return to draft until reconfirmed, and work logs preserve the file state recorded at the time. Independent Windows verification: 29/29 tests with Python UTF-8 mode; offline installation, synthetic evidence workflow and Edge historical views passed. Other OSs have not been independently retested for this candidate. Historical digest headline counts still reflect current file registration dates rather than historical snapshots; consult the historical-state rows when reviewing an older period.

**A lightweight, 100% offline, zero-dependency research work-log & material version ledger — designed to attach to how graduate students and AI Agents actually work.**

Keep your existing folders, Word/Excel/PowerPoint files, figures, Markdown notes, Jupyter notebooks, BibTeX libraries, or AI-managed `AGENTS.md` / `项目说明.md`. `recman` attaches a strictly read-only SHA-256 index, a low-friction "what / why / changed files / next step" work log, weekly lab-meeting digests, an offline single-file HTML workbench, and PaperRigor-aligned evidence handoff—without forcing folder migrations, daily check-ins, or heavy databases.

> **Core safety guarantee:** `recman` is **strictly read-only** on your research directory (`--root`). It never moves, renames, edits, overwrites, or uploads your original files.

---

## Who It Helps & What It Solves

| Researcher Workflow | Typical Pain Point | How `recman v1.0.0rc4` Helps |
|---|---|---|
| **Habit-preserving grad student** (Word/Excel/PPT, figures, PDFs, folders) | `final_v2_real.xlsx` confusion, forgotten rationale 3 weeks later, past logs showing later versions, frantic pre-meeting recap | One-line `recman log "what" --why "..." --next "..." --attach-changed` (or `recman log -i`); immutable per-log file snapshots distinguish historical vs. current state; `recman digest` for weekly lab meeting; `recman view` offline HTML browser |
| **Researcher with an existing messy project** | Too many files to register by hand; scared a tool will rearrange folders or mark rough drafts as final | Scoped `recman baseline-draft --scope <dir> --out ... --md-out ...` reads native `.md`/`.docx`/`.xlsx`/`.pptx`/`.bib`/`.ipynb` metadata read-only, folds exact duplicates, separates `draft` vs `official`, never guesses `supersedes` |
| **AI-managed project (`AGENTS.md` / `项目说明.md`)** | Drift between guide docs and actual files; agent retries duplicating records; edited official figures silently inheriting old approved evidence IDs | Zero-ledger `recman checkup --json`, idempotent `--entry-key` logs, automatic official-to-draft demotion with suspended `pending_evidence_ids` on edits (restored in one `promote` step), atomic WAL `undo`/`redo`, `export --official-only --evidence-only --from-ledger` for PaperRigor |

---

## Core Capabilities

- **Low-friction daily work log with immutable file snapshots (`recman log`, `recman logs`)**:
  - Capture **what** you did, **why** you decided it, and **what is next** (`recman log "Ran cohort B QC" --why "Excluded sensor drift" --next "Check sensitivity" --attach-changed`, or 4-prompt guided `recman log -i`).
  - `--attach-changed` performs a read-only SHA-256 scan: modified tracked files get an automatic revision snapshot, while newly created files are auto-registered as **`stage=draft`**—never silently promoted to official records.
  - Every `LOG-XXXX` entry records immutable `file_snapshots` at log creation time. When looking up past days (`logs`, `lookup`, `digest`, `research_log.md`, or offline `workbench.html`), `recman` clearly separates **at-log-time state** (version, stage, SHA-256, path) from **current state**, and supports reverse lookup by historical hash (`recman lookup --hash <old_sha>`).
  - Everything commits in **one atomic WAL transaction**, so `recman undo --steps 1` cleanly rolls back both the log entry and all auto-attached file entries.
- **Draft/official protection & approved-evidence integrity (`recman promote`)**:
  - Clearly separates work-in-progress (`draft`), verified records (`official`), and paper/thesis milestones (`milestone`).
  - **No silent inheritance after editing official outputs**: when an already-approved `official`/`milestone` file is edited on disk and captured via `log --attach-changed` (or `revise` without explicit `--stage official|milestone`, or `relocate --accept-hash-change`), daily logging still succeeds with zero interruption, but the new unverified revision automatically demotes to `draft`, suspends active `evidence_ids` into `pending_evidence_ids`, and preserves the last verified `approved_snapshot`. Thus `export --formats bridge --official-only`, `--evidence-only`, and `--from-ledger` **never silently point an old approved evidence ID at an unverified new SHA-256**.
  - **One-step re-confirmation**: after verifying the edited output, run `recman promote <target> --stage official` (or `milestone`) to restore both official status and suspended `pending_evidence_ids` in one command (or pass `--drop-pending-evidence` to discard old evidence links).
- **Weekly lab-meeting summary (`recman digest`) & readable Markdown ledger (`export --formats log`)**:
  - Generates an advisor-ready Markdown digest (progress & decisions with rationale, official outputs with SHA-256, open drafts & pending evidence alerts, next steps, and read-only health alerts) without needing a CLI to read or share.
- **100% offline single-file HTML Workbench (`recman view --out ...`)**:
  - Exports one self-contained HTML file (zero server, zero CDN, zero external scripts) that opens cleanly by double-clicking in Edge/Chrome/Firefox/Safari to search files & work logs (including historical hashes), inspect at-log-time vs. current changes and pending evidence alerts, filter by stage, and copy a weekly lab-meeting summary.
- **Scoped legacy onboarding (`recman baseline-draft --scope ... --md-out ...`)**:
  - Indexes only explicitly authorized directories (`--scope`), extracts read-only native metadata from Markdown/YAML frontmatter, OpenXML Office (`.docx`/`.xlsx`/`.pptx`), BibTeX (`.bib`), and Jupyter (`.ipynb`), folds exact duplicates deterministically, and never guesses `supersedes` chains.
- **One-click daily checkup (`recman checkup`) & PaperRigor bridge (`evidence_bridge.csv` v1.1)**:
  - Works even before `init` to audit explicit file references in `AGENTS.md` / `项目说明.md`, byte-exact duplicates, and pending evidence reconfirmations.
  - Preserves all 17 columns of `evidence_bridge.csv` v1.1 (`bridge_ref`, `file_ref`, `manuscript_scope`, `exported_at`, full 64-char `sha256`), plus `--official-only`, `--evidence-only`, and `--from-ledger`.
- **Honest scope boundary**: `recman` tracks metadata, work logs, and SHA-256 fingerprints only—it is not a replacement for Obsidian/Notion or Git/cloud backups (`bundle.json` backs up ledger metadata and work logs, not raw file blobs).

---

## Installation

Requires **Python 3.9+** (standard library only, zero external packages).

```bash
# macOS / Linux — Offline local install (recommended)
pip install --no-deps --no-build-isolation .
recman --version

# Portable single-file usage (no installation)
python3 recman.py --version
```

```powershell
# Windows PowerShell — Offline local install (UTF-8 console recommended)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
py -3 -m pip install --no-deps --no-build-isolation .
recman --version
# Or run single-file without install: py -3 .\recman.py --version
```

---

## Quick Start (3 Minutes — macOS / Linux)

```bash
export RECMAN_ROOT=./my_research
export RECMAN_STATE_DIR=./my_research_ledger   # keeps research folder 100% untouched

# 1. Initialize once (or run `recman checkup --root ./my_research` with zero setup)
recman init --label "My-Thesis-Study" --idempotent

# 2. Record today's work & auto-attach changed/new files as drafts (strictly read-only on files)
recman log "Cleaned batch-2 assay table and plotted Fig 1" \
  --why "Removed saturated control wells (#4, #9)" \
  --next "Confirm cutoff with advisor on Friday" \
  --kind experiment --attach-changed

# 3. Promote a verified output from draft -> official & link evidence ID
recman promote results/table1_summary.xlsx --stage official --ver v1.0
recman link results/table1_summary.xlsx --evidence P1-EV-01 --cite Smith2025

# 4. If you later edit that official figure, logging auto-demotes it to draft & suspends P1-EV-01
#    (preventing unverified hashes from leaking into bridge exports); reconfirm in one step:
recman log "Adjusted Fig 1 axis font size" --attach-changed
recman promote results/table1_summary.xlsx --stage official

# 5. Generate a weekly lab-meeting summary & open the offline HTML Workbench
recman digest --days 7 --out ./exports/weekly_digest.md
recman view --out ./exports/recman_workbench.html

# 6. Hand off verified official-only evidence to PaperRigor + full backup bundle
recman export --out-dir ./exports/paper1_handoff --formats all \
  --manuscript-scope paper-1 --evidence-only --official-only
```

### Windows PowerShell Quick Start

```powershell
# Enable UTF-8 output (works in both Windows PowerShell 5.1 and PowerShell 7)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:RECMAN_ROOT = "$PWD\my_research"
$env:RECMAN_STATE_DIR = "$PWD\my_research_ledger"   # keeps research folder untouched

# 1. Initialize & record a daily work log (PowerShell uses backtick ` for line continuation)
recman init --label "My-Thesis-Study" --idempotent
recman log "Cleaned batch-2 assay table and plotted Fig 1" `
  --why "Removed saturated control wells (#4, #9)" `
  --next "Confirm cutoff with advisor on Friday" `
  --kind experiment --attach-changed

# 2. Promote & link evidence (both \ and / work; quote paths containing spaces)
recman promote "results\table1_summary.xlsx" --stage official --ver v1.0
recman link "results\table1_summary.xlsx" --evidence P1-EV-01 --cite Smith2025

# 3. Inspect past logs (at-log-time vs. current state) & search historical hashes
recman logs --since 2026-12-20 --until 2026-12-25
recman lookup --hash <old_sha256_prefix>

# 4. Generate weekly digest, open offline Workbench in Edge/default browser, & export for Excel/PaperRigor
recman digest --days 7 --out ".\exports\weekly_digest.md"
recman view --out ".\exports\recman_workbench.html"
Start-Process ".\exports\recman_workbench.html"
recman export --out-dir ".\exports\paper1_handoff" --formats all `
  --manuscript-scope paper-1 --evidence-only --official-only --utf8-bom
```

> Tip — Parse structured JSON natively in PowerShell:
> `$res = recman checkup --json | ConvertFrom-Json; $res.data.overall_status`

### Onboarding an Existing Messy Project Safely
```bash
# Index only authorized folders, reading native Office/Markdown/BibTeX/ipynb metadata
recman baseline-draft --root ./existing_project --scope experiments --scope lit \
  --out ./draft_index.csv --md-out ./draft_index_preview.md

# Preview and commit atomically after reviewing needs_review=true rows
recman register-batch ./draft_index.csv --accept-reviewed --dry-run
recman register-batch ./draft_index.csv --accept-reviewed
```

---

## AI Agent Integration (`SKILL.md` + `--json`)

No MCP server or background daemon required. Point any CLI-capable Agent to `SKILL.md` and pass `--json` (before or after any subcommand):

- Uniform JSON envelope on stdout for success (`ok: true`, `changed`, `data`) and errors (`ok: false`, `error.code`, `error.exit_code` 1–6, `error.recommended_action`).
- Self-describing contract via `recman schema --json`.
- Retry-safe `--idempotent` writes (including `log --entry-key <key> --idempotent`), atomic WAL `undo`/`redo`, and kernel-released file locking (`fcntl` / `msvcrt`).

---

## Reproducible Tests & Benchmarks

All included demos and tests use newly generated fictional synthetic files in temporary directories:

```bash
# Run full unit & integration test suite (including v1.0.0rc4 evidence & history regressions)
python3 -m unittest discover -s tests -v

# Head-to-head graduate-student multi-week benchmark
python3 examples/grad_student_multiweek_benchmark.py

# AI-managed project checkup/bridge benchmark, quickstart & Agent demos
python3 examples/ai_managed_project_benchmark.py
python3 examples/quickstart_demo.py
python3 examples/agent_workflow_example.py
```

---

## License

- **Source code** (`recman.py`, `examples/*.py`, `tests/*.py`, packaging files): [PolyForm Noncommercial License 1.0.0](LICENSE) (`PolyForm-Noncommercial-1.0.0`).
- **Documentation & teaching materials** (`README.md`, `README.zh-CN.md`, `SKILL.md`, `CHANGELOG.md`): [CC BY-NC-SA 4.0](LICENSE-DOCS).
- **Notices**: See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Maintainer: **Kralie** (`https://github.com/Kralie/recman`)
