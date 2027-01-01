---
name: recman
description: Lightweight, zero-dependency, 100% offline local project work-log & file version ledger CLI for everyday folders (software, writing, study, design, personal projects, or research). Tracks versions, work logs, guide-doc links (AGENTS.md / CLAUDE.md / 项目说明.md), and deliverable references without moving or modifying original files.
version: 1.0.0rc5
---

# `recman` Agent Skill (`v1.0.0rc5`)

Use `recman` whenever a human or AI Agent needs to record daily project progress, track file revisions (`draft` vs. `official` / `milestone`) by SHA-256 without moving or editing original files, audit explicit file links in `AGENTS.md` / `CLAUDE.md` / `项目说明.md`, generate period-accurate Markdown progress digests, or export traceable deliverable manifests.

## Core Invariants (Must Always Hold)

1. **Original project files are strictly read-only**: `recman` NEVER edits, renames, moves, deletes, or uploads files inside `--root`. Always prefer an external `--state-dir` (outside `--root`) to keep zero hidden files in the user's folder.
2. **Always pass `--json` in Agent calls**: `--json` can appear before or after the subcommand. Stdout is guaranteed to be a single JSON envelope (`ok`, `api_version`, `tool_version`, `command`, `changed`, `data` or `error`).
3. **Draft vs. Approved protection (never silently promote or drift)**:
   - `log --attach-changed` registers newly discovered files as `stage=draft`.
   - Editing an `official` or `milestone` file on disk and capturing it via `log --attach-changed`, `revise` (without explicit `--stage official|milestone`), or `relocate --accept-hash-change` **automatically demotes** the new unverified revision to `draft`, suspends active reference/evidence IDs into `pending_evidence_ids`, and retains the last approved state in `approved_snapshot`.
   - Never silently promote a file; only call `promote --stage official|milestone` once verified (or pass `--drop-pending-refs` / `--drop-pending-evidence` to discard old bindings).
4. **Historical vs. current accuracy**:
   - Every `LOG-XXXX` entry freezes immutable `file_snapshots`. `logs`, `lookup`, `digest`, `export --formats log` (`work_log.md`), and `view` (`workbench.html`) expose `at_log_time` vs. `current` (`changed_since_log`, `changes_since_log`, `snapshot_available`).
   - Bounded `digest --since ... --until ...` resolves each file's revision state as of that date window (reporting `changed_since_window` when later modified or promoted).
5. **100% backward compatible with `v1.0.0rc1`–`v1.0.0rc4` ledgers**: Existing JSON keys, WAL format, and all 30 previous commands remain intact; `v1.0.0rc5` adds `status` (31st command) plus general-purpose CLI aliases.

---

## Fast Invocation & Environment Setup

### POSIX (bash / zsh)
```bash
export RECMAN_ROOT="/path/to/project"
export RECMAN_STATE_DIR="/path/to/project_ledger"

# Zero-setup read-only overview (works before or after init)
recman status --json
```

### Windows PowerShell
```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:RECMAN_ROOT = "D:\Projects\MyProject"
$env:RECMAN_STATE_DIR = "D:\ProjectLedgers\MyProject_recman"

$st = recman status --json | ConvertFrom-Json
$st.data.summary
```

---

## Everyday Agent Workflows

### 1. First Contact with Any Project Folder (Read-Only)
1. Call `recman status --json` (works even if `init` was never run; inspects disk totals, categories, duplicate files, guide docs `AGENTS.md`/`CLAUDE.md`/`项目说明.md`, and ledger state).
2. If you also need full explicit-link auditing of `AGENTS.md` / `CLAUDE.md` / `项目说明.md`, call `recman checkup --json`.
3. To onboard an existing messy folder safely:
   - `recman baseline-draft --scope <dir1> --scope <dir2> --out /tmp/draft.csv --md-out /tmp/draft.md --json`
   - Review `needs_review=true` rows with the user, then preview `recman register-batch /tmp/draft.csv --accept-reviewed --dry-run --json` before committing.

### 2. Recording Daily Progress + Changed Files (Atomic & Retry-Safe)
Always supply `--entry-key <stable_key> --idempotent` so retries after timeouts never create duplicate log entries:
```bash
recman log "Implemented offline search filter" \
  --kind dev \
  --why "Users need instant filtering without a server" \
  --next "Add keyboard shortcuts and write tests" \
  --tag "v1.2" \
  --attach-changed \
  --entry-key "2026-12-31-offline-search" \
  --idempotent \
  --json
```
- Valid `--kind` values (12): `note`, `decision`, `dev`, `writing`, `design`, `study`, `meeting`, `review`, `release`, `experiment`, `reading`, `analysis`.
- General aliases supported across commands: `--tag` (`--cite`), `--ref` (`--evidence`), `--scope-label` (`--manuscript-scope`), `--ref-only` (`--evidence-only`), `--ref-filter` (`--evidence-filter`), `--drop-pending-refs` (`--drop-pending-evidence`).

### 3. Promoting Finalized Deliverables & Re-Confirming Suspended Refs
```bash
# Promote a draft (or re-confirm an edited official file & restore suspended refs)
recman promote REC-0001 --stage official --note "Verified final export" --idempotent --json

# Or promote while intentionally dropping old suspended refs
recman promote REC-0001 --stage official --drop-pending-refs --json
```

### 4. Searching, Period Summaries & Offline Visual Workbench
```bash
# Search across files, work logs, tags/citations, refs/evidence, or historical SHA-256
recman lookup --query "onboarding" --json
recman lookup --hash <sha256_prefix> --json
recman logs --since 2026-12-20 --until 2026-12-26 --json

# Period-accurate Markdown progress summary
recman digest --since 2026-12-20 --until 2026-12-26 --out /path/to/summary.md --json

# 100% offline bilingual (中文/EN) single-file HTML Workbench
recman view --out /path/to/workbench.html --json
```

### 5. Exporting Traceable Manifests & Optional Research Bridge
```bash
# Full read-only export outside --root:
# manifest.csv (csv), evidence_bridge.csv (bridge), version_history.md (md),
# work_log.md (log), workbench.html (html), bundle.json (json)
recman export --out-dir /path/to/exports --formats all --official-only --json

# Export only finalized deliverables carrying reference/evidence IDs (with optional scope label)
recman export --out-dir /path/to/exports --formats bridge \
  --official-only --ref-only --scope-label "Q1-Delivery" --json

# Optional research bridge (PaperRigor evidence_ledger.csv compatibility)
recman export --out-dir /path/to/exports --formats bridge \
  --official-only --from-ledger /path/to/evidence_ledger.csv --json
```

### 6. Error Recovery, Undo & Salvage
- Undo the last atomic transaction (e.g., an accidental `log --attach-changed` or `link`): `recman undo --steps 1 --json` or retry-safe `recman undo --to <TX-XXXX> --idempotent --json`.
- Redo: `recman redo --steps 1 --json`.
- Integrity check: `recman verify --json`.
- If `history.jsonl` was partially truncated or corrupted: `recman rebuild --salvage --json`.
- Backup & restore: export a full JSON bundle via `recman export --out-dir /path/to/backup --formats json --json` (`bundle.json`) and restore via `recman restore-backup /path/to/backup/bundle.json --force --json`.

---

## Complete Command Reference (All 31 Subcommands)

Run `recman schema --json` for machine-readable parameter schemas, exit codes (`0`..`6`), and JSON shapes.

| Group | Subcommands |
| :--- | :--- |
| **Overview & Audit** | `status`, `checkup`, `scan`, `duplicates`, `verify`, `schema` |
| **Daily Log & Digest** | `log`, `logs`, `digest`, `view` |
| **Initialization & Onboarding** | `init`, `baseline-draft`, `register`, `register-batch` |
| **Version & Lifecycle** | `revise`, `promote`, `relocate`, `archive`, `restore`, `update`, `link`, `unlink` |
| **Query & Inspection** | `list`, `show`, `lookup`, `history` |
| **Export & Recovery** | `export`, `undo`, `redo`, `rebuild`, `restore-backup` |
