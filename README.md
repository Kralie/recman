# recman (`v1.0.0rc5`)

**A lightweight, zero-dependency, 100% offline local project work-log & file version ledger — keep your files where they are.**

[中文说明 (README.zh-CN.md)](README.zh-CN.md) · [Agent Skill (SKILL.md)](SKILL.md) · [Changelog](CHANGELOG.md)

`recman` sits quietly beside any ordinary folder on your computer — **software projects, writing drafts, study notes, design deliverables, personal folders, or research projects** — and solves four everyday headaches without forcing you to move files or adopt a heavy workspace app:

1. **"Which file is actually the final version?"** — Separates `draft`, `official`, and `milestone` by SHA-256 content hash. Editing a finalized file never silently overwrites your approved status; it drops back to `draft` until you explicitly confirm with `recman promote`.
2. **"What did I change last Tuesday, and why?"** — One command (`recman log "what" --why "..." --attach-changed`) records a human-readable work log plus an immutable snapshot of every changed file at that moment. Looking back at last week always shows **what the file was back then vs. what it is today**.
3. **"I don't want to migrate into Notion, RecallLeaf, or learn complex Git commands for Word/Figma/PDFs."** — Your project folder stays **100% untouched** (strictly read-only on `--root`, zero hidden files inside your folder when `--state-dir` is kept outside). Works on any file type (`.md`, `.docx`, `.xlsx`, `.pptx`, `.pdf`, `.fig`, `.psd`, `.py`, `.ts`, `.png`, etc.).
4. **"My AI coding agent and I both touch this folder."** — Zero MCP server required. Agents use the exact same CLI with `--json`, idempotent retries, atomic WAL `undo`/`redo`, and read-only auditing of explicit file references inside `AGENTS.md`, `CLAUDE.md`, or `项目说明.md`.

> **Positioning**: `recman` is a **local-first work-log & version layer**, not a cloud note workspace (like Notion) and not a media/flashcard library (like RecallLeaf). Use whatever editors, folders, or Git tools you already love.

---

## Who Is It For?

| Scenario | How `recman` Helps | Typical Commands |
| :--- | :--- | :--- |
| **Software & Side Projects** | Track architecture decisions, release milestones, non-Git assets (specs, diagrams, `.pdf`), and AI agent handoffs (`CLAUDE.md` / `AGENTS.md`) | `status`, `log --kind dev --attach-changed`, `promote`, `checkup` |
| **Writing & Content** | Separate rough chapters (`draft`) from finalized drafts (`official`), track why sections changed, and trace exact SHA-256 versions sent to editors | `log --kind writing --attach-changed`, `promote`, `digest` |
| **Study & Coursework** | Keep lecture notes, problem sets, slides, and reading summaries in your own folders while generating weekly review summaries without importing files into a closed app | `baseline-draft --scope ...`, `log --kind study`, `view` |
| **Design & Client Deliverables** | Manage binary exports (`.fig`, `.psd`, `.ai`, `.png`, `.svg`, `.pdf`) with clear `v1.0`/`v2.0` history and approved deliverable tags (`--ref`) | `log --kind design --attach-changed`, `promote`, `export --ref-only` |
| **Research & Data Work (Optional)** | Everything from `v1.0.0rc1`–`v1.0.0rc4` remains 100% supported: experiment logs, `evidence_bridge.csv` v1.1, and optional PaperRigor integration (`--from-ledger`) | `log --kind experiment`, `export --formats bridge --official-only` |

---

## Core Capabilities

- **Zero-Setup First Look (`recman status`)**: Run `recman status --root ./my_project` on any folder — even **before `init`** — to see file counts, category breakdown, guide docs (`AGENTS.md`, `CLAUDE.md`, `项目说明.md`), and exact byte-duplicate files without creating a single byte on disk.
- **Strictly Read-Only on Originals**: `recman` never renames, moves, edits, or uploads your project files. Keep `--state-dir` outside `--root` for **zero hidden files** inside your project directory.
- **One-Line Daily Work Log (`recman log`)**:
  - Supports positional shorthand (`recman log "Finished v2 header layout" --attach-changed`), 4-prompt guided interactive mode (`recman log -i`), and 12 general kinds (`note`, `decision`, `dev`, `writing`, `design`, `study`, `meeting`, `review`, `release`, `experiment`, `reading`, `analysis`).
  - `--attach-changed` scans by SHA-256, records revisions for modified files, and registers new files as **`draft`** in **one atomic WAL transaction** (`undo --steps 1` reverts the entire log + auto-attached changes cleanly).
- **Safe Finalization & Anti-Drift Protection (`promote`)**:
  - Editing an `official`/`milestone` file automatically demotes the new unverified revision back to `draft`, suspends active reference/evidence IDs (`pending_evidence_ids`), and keeps the last approved SHA-256 in `approved_snapshot`.
  - When verified, one command (`recman promote <ID> --stage official`) restores final status and reference bindings (or pass `--drop-pending-refs` / `--drop-pending-evidence` to discard old bindings).
- **Period-Accurate History & Digests (`logs`, `lookup`, `digest`)**:
  - Every `LOG-XXXX` entry freezes immutable `file_snapshots`. Looking back at any day or bounded date range (`recman digest --since ... --until ...`) accurately reports **at-window / at-log-time state vs. current state**, fixing the `v1.0.0rc4` historical-digest headline count limitation.
  - Reverse lookup by current or historical SHA-256 hash: `recman lookup --hash <sha_prefix>`.
- **100% Offline Bilingual HTML Workbench (`recman view`)**:
  - Generates a single-file `workbench.html` (zero server, zero CDN, zero network calls) with instant **中文 / English** UI switching, Light/Dark mode, search across files & logs, expandable revision history, health alerts, and one-click period-accurate Markdown summary copy.
- **General CLI Aliases (100% Backward Compatible)**:
  - Everyday aliases work seamlessly alongside existing `v1.0.0rc4` flags and JSON schemas: `--tag` (`--cite`), `--ref` (`--evidence`), `--scope-label` (`--manuscript-scope`), `--ref-only` (`--evidence-only`), `--ref-filter` (`--evidence-filter`), `--drop-pending-refs` (`--drop-pending-evidence`).
  - Ledgers created by `v1.0.0rc1`–`v1.0.0rc4` open, verify, and upgrade non-destructively.

---

## Install (Zero External Dependencies, Python >= 3.9)

```bash
# Install from local source (works 100% offline)
pip install --no-deps --no-build-isolation .

# Or run directly without installing
python3 recman.py --version
```

---

## Quickstart (3 Minutes)

### macOS / Linux (bash / zsh)

```bash
# 0. Peek at any existing folder first (0 files created, even before init)
recman status --root ./my_project

# 1. Initialize external state ledger (keeps ./my_project 100% clean)
export RECMAN_ROOT="./my_project"
export RECMAN_STATE_DIR="./my_project_ledger"
recman init --label "My-Project" --idempotent

# 2. Daily work log (auto-attaches changed/new files as draft)
recman log "Drafted v1 landing page copy and wireframe" \
  --kind writing \
  --why "Simplified hero section to 3 value props" \
  --next "Review typography and export final PDF" \
  --tag "LaunchQ1" \
  --attach-changed

# Or use interactive 4-question prompt:
recman log -i

# 3. Mark a verified file as official (only when you decide it's final)
recman promote REC-0001 --stage official --note "Approved for launch"

# 4. Generate a weekly/period Markdown summary & offline visual Workbench
recman digest --days 7 --out ./exports/weekly_summary.md
recman view --out ./exports/workbench.html

# 5. One-click read-only health check (ledger + SHA-256 + AGENTS.md/CLAUDE.md links)
recman checkup
```

### Windows PowerShell

```powershell
# Ensure UTF-8 output on Windows PowerShell 5.1+
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"

# Point to your folder and an external ledger directory
$env:RECMAN_ROOT = "D:\Projects\MyApp"
$env:RECMAN_STATE_DIR = "D:\ProjectLedgers\MyApp_recman"

# Zero-setup status overview (works before or after init)
recman status

# Initialize & record today's progress (backtick ` is line continuation in PowerShell)
recman init --label "MyApp" --idempotent
recman log "Refactored local cache & exported onboarding deck" `
  --kind dev `
  --why "Cut startup latency by 40%" `
  --next "Run release checklist" `
  --attach-changed

# Promote verified deliverable & open the 100% offline HTML Workbench
recman promote REC-0001 --stage official --note "Ready for v1.2 release"
recman view --out "D:\ProjectExports\workbench.html"
Start-Process "D:\ProjectExports\workbench.html"

# Parse structured JSON output directly in PowerShell
$res = recman status --json | ConvertFrom-Json
$res.data.summary
```

### Onboarding an Existing Folder Safely (Preview Before Commit)

```bash
# Scan only chosen folders, reading native Office/Markdown/BibTeX/ipynb metadata
recman baseline-draft --root ./existing_folder --scope docs --scope designs \
  --out ./draft_index.csv --md-out ./draft_index_preview.md

# Preview and commit atomically after checking needs_review=true rows
recman register-batch ./draft_index.csv --accept-reviewed --dry-run
recman register-batch ./draft_index.csv --accept-reviewed
```

---

## AI Agent Integration (`SKILL.md` + `--json`)

No MCP server or background daemon required. Point any CLI-capable Agent (Claude Code, Codex, Cursor, Gemini CLI, etc.) to `SKILL.md` and pass `--json` (before or after any subcommand):

- Uniform JSON envelope on stdout for success (`ok: true`, `changed`, `data`) and errors (`ok: false`, `error.code`, `error.exit_code` 1–6, `error.recommended_action`).
- Self-describing contract via `recman schema --json` (all 31 commands).
- Retry-safe `--idempotent` writes (`log --entry-key <key> --idempotent`, `undo --to <TX-XXXX> --idempotent`), atomic WAL recovery (`verify`, `rebuild --salvage`), and cross-platform file locking (`fcntl` / `msvcrt`).
- Read-only guide-doc auditing automatically checks explicit file links in `AGENTS.md`, `CLAUDE.md`, and `项目说明.md` without ever rewriting your docs.

---

## Reproducible Tests & Examples

All included tests and demos run inside isolated temporary directories using purely fictional files:

```bash
# Run full unit & integration test suite (including v1.0.0rc5 general UX & rc1-rc4 compatibility)
python3 -m unittest discover -s tests -v

# Multi-domain everyday projects end-to-end showcase (software, writing, study, design)
python3 examples/general_projects_showcase.py

# General quickstart & Agent JSON workflow examples
python3 examples/quickstart_demo.py
python3 examples/agent_workflow_example.py

# Optional research workflow benchmarks (preserved from v1.0.0rc2-rc4)
python3 examples/grad_student_multiweek_benchmark.py
python3 examples/ai_managed_project_benchmark.py
```

---

## License

- **Source code** (`recman.py`, `examples/*.py`, `tests/*.py`, packaging files): [PolyForm Noncommercial License 1.0.0](LICENSE) (`PolyForm-Noncommercial-1.0.0`).
- **Documentation & teaching materials** (`README.md`, `README.zh-CN.md`, `SKILL.md`, `CHANGELOG.md`): [CC BY-NC-SA 4.0](LICENSE-DOCS).
- **Notices**: See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Maintainer: **Kralie** (`https://github.com/Kralie/recman`)
