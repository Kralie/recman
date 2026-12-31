---
name: recman
description: Lightweight, zero-dependency, 100% offline research work-log & material version ledger CLI (`v1.0.0rc4`). Strictly read-only on managed research files and user docs. Supports low-friction daily work logging with immutable per-log file snapshots (`log --attach-changed`), automatic official-to-draft demotion and `pending_evidence_ids` suspension when approved files are edited (restored in one `promote` step), weekly lab-meeting summaries (`digest`), single-file offline HTML workbench (`view`), scoped legacy onboarding (`baseline-draft --scope --md-out`), one-click daily checkup (`checkup`), and PaperRigor-aligned `evidence_bridge.csv` v1.1 (`--official-only`, `--evidence-only`, `--from-ledger`).
---

# recman v1.0.0rc4 — Agent & CLI Skill Guide

## 1. Core Invariants (Read First)

- **Zero dependencies & 100% offline**: Invoke via installed `recman ...`, `python -m recman ...`, or portable single-file `python3 recman.py ...` (Python 3.9+ stdlib only). Zero network calls, zero background daemon, zero CDN assets.
- **Strictly read-only on `--root` and user docs**: Never renames, moves, edits, or deletes research files (`.docx`, `.xlsx`, `.pptx`, `.md`, `.bib`, `.ipynb`, figures, scripts) or `AGENTS.md` / `项目说明.md`. Only writes to `--state-dir` (or `<root>/.recman`) and explicit output paths (`--out` / `--md-out` / `--out-dir`, outside `--root` by default).
- **Respect every researcher's existing folder habits**: Never impose a mandatory directory tree. Use `--scope DIR ...` to index only explicitly authorized folders. Run `checkup --json` anytime—even before `init`.
- **Never promote rough drafts OR silently inherit approved evidence onto edited bytes**:
  - New files auto-attached via `log --attach-changed` default to `stage=draft`.
  - Editing an already-approved `official`/`milestone` file on disk and running `log --attach-changed` (or `revise` without explicit `--stage official|milestone`, or `relocate --accept-hash-change`) succeeds immediately without blocking daily work, **demotes the new unverified revision to `draft`**, **suspends active `evidence_ids` into `pending_evidence_ids`**, and preserves the last verified `approved_snapshot`.
  - Consequently, `export --formats bridge --official-only`, `--evidence-only`, and `--from-ledger` **never bind an old approved evidence ID to an unverified new SHA-256**; `bridge_meta.pending_evidence_rows_held` and `checkup.data.pending_evidence_reconfirmations` surface items awaiting re-verification.
  - Once verified, one call to `recman promote <target> --stage official|milestone` restores both official stage and suspended `pending_evidence_ids` (or pass `--drop-pending-evidence` to clear them).
- **Historical vs. current fidelity in work logs**: Every `LOG-XXXX` entry stores immutable `file_snapshots` at creation time. `logs`, `lookup`, `digest`, `research_log.md`, and offline `workbench.html` expose `at_log_time` vs. `current` plus `changed_since_log` / `changes_since_log` (`snapshot_available=false` for legacy pre-rc4 entries). `lookup --hash <prefix>` matches both current and historical revision hashes and log snapshots.
- **Never guess `supersedes` chains by default**: `baseline-draft` leaves `supersedes` blank; only set `--supersedes` when explicitly verified or instructed by the user.
- **Honest backup & history scope**: `bundle.json` backs up ledger metadata, work logs, and SHA-256 hashes (not raw file blobs); `baseline-draft` captures a starting baseline from the current disk snapshot and cannot reconstruct overwritten history.
- **External `--state-dir` recommended**: Set `RECMAN_ROOT` and `RECMAN_STATE_DIR` (blank env vars are ignored) or pass `--root` / `--state-dir` before or after any subcommand.

---

## 2. Minimal Daily & Milestone Loops for Agents

1. **Daily read-only checkup (works before or after `init`)**:
   ```bash
   recman checkup --root <dir> --json
   ```
   Inspect `data.overall_status`, `data.doc_audit`, `data.pending_evidence_reconfirmations`, `data.modified`, `data.moved`, `data.missing`, and `data.recommended_actions`.
2. **Low-friction daily work log + read-only change attachment (one atomic WAL transaction)**:
   ```bash
   recman log --what "Re-ran cohort B normalization" \
     --why "Removed outlier batch #2 after QC check" \
     --next "Compare sensitivity curves before Friday group meeting" \
     --kind experiment --attach-changed --scope results \
     --entry-key "2026-12-28-cohort-b-norm" --idempotent --json
   ```
   - Inspect `data.demoted_official_revisions` when an edited `official`/`milestone` file was automatically demoted to `draft` with suspended `pending_evidence_ids`.
   - Preview first with `--dry-run --json` if unsure which files changed; retry safely with `--entry-key <stable_key> --idempotent`.
   - Roll back BOTH the `LOG-XXXX` entry and all auto-attached/auto-revised files atomically via `recman undo --steps 1 --json` or idempotently via `recman undo --to <TX-XXXX> --idempotent --json`.
3. **Explicitly promote verified outputs (`draft -> official | milestone`) & restore suspended evidence**:
   ```bash
   # Restores any suspended pending_evidence_ids in one step (add --drop-pending-evidence to discard them)
   recman promote <file_id_or_path> --stage official --ver v1.0 --note "Verified by advisor" --idempotent --json
   recman link <file_id_or_path> --evidence P1-EV-01 --cite Smith2025 --idempotent --json
   ```
4. **Scoped legacy onboarding (with native Markdown/Office/BibTeX/ipynb metadata extraction)**:
   ```bash
   recman init --root <dir> --state-dir <state> --label "<Project>" --idempotent --json
   recman baseline-draft --root <dir> --scope experiments --scope papers \
     --out <outside/draft.csv> --md-out <outside/draft_preview.md> --json
   recman register-batch <outside/draft.csv> --accept-reviewed --dry-run --json
   recman register-batch <outside/draft.csv> --accept-reviewed --json
   ```
5. **Weekly lab-meeting digest, offline HTML workbench & PaperRigor handoff**:
   ```bash
   recman digest --days 7 --out <outside/weekly_digest.md> --json
   recman view --out <outside/recman_workbench.html> --json
   recman export --out-dir <outside/exports_p1> --formats all \
     --manuscript-scope paper-1 --evidence-only --official-only --json
   # Or scope directly from PaperRigor's evidence_ledger.csv:
   recman export --out-dir <outside/exports_p1> --formats bridge,json \
     --manuscript-scope paper-1 --official-only --from-ledger <paper/evidence_ledger.csv> --json
   ```

### Windows PowerShell Invocation Notes
```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:RECMAN_ROOT = "C:\work\my_research"
$env:RECMAN_STATE_DIR = "C:\work\my_research_ledger"

# Parse JSON directly as PowerShell objects (backtick ` continues lines; quote paths with spaces)
$chk = recman checkup --json | ConvertFrom-Json
$log = recman log --what "Updated Fig 1" --attach-changed --entry-key "2026-12-30-fig1" --idempotent --json | ConvertFrom-Json
if ($log.data.demoted_official_revisions.Count -gt 0) {
  recman promote "figures\fig1.png" --stage official --json | ConvertFrom-Json
}
```

---

## 3. Machine-Parseable JSON Contract (`--json`)

Always pass `--json` (before or after any subcommand). Every outcome—success, domain error, CLI syntax error, or unexpected error—prints one JSON object to **stdout**:

```json
// Success (exit 0)
{
  "ok": true,
  "command": "log",
  "api_version": "1",
  "schema_version": "1.0",
  "tool_version": "1.0.0rc4",
  "changed": true,
  "data": { ... }
}

// Error (exit 1..6)
{
  "ok": false,
  "command": "register-batch",
  "api_version": "1",
  "schema_version": "1.0",
  "tool_version": "1.0.0rc4",
  "changed": false,
  "error": {
    "code": "DRAFT_NEEDS_REVIEW",
    "exit_code": 1,
    "message": "...",
    "retryable": false,
    "recommended_action": "...",
    "details": { ... }
  }
}
```

- `data` is always a JSON object (never a bare array).
- Run `recman schema --json` anytime for the complete self-describing contract (`bridge_schema_version: "1.1"`).

### Semantic Exit Codes

| Exit Code | Meaning | Typical `error.code` | Agent Action |
|---|---|---|---|
| `0` | Success (`ok: true`, inspect `changed`) | — | Proceed |
| `1` | Validation / review gate / boundary / I/O error | `DRAFT_NEEDS_REVIEW`, `INVALID_DRAFT_ACTION`, `VALIDATION_ERROR`, `INVALID_DATE`, `ENCODING_ERROR`, `PATH_OUT_OF_ROOT`, `SYMLINK_REJECTED`, `EXPORT_INSIDE_ROOT`, `BATCH_VALIDATION_FAILED`, `IO_ERROR` | Fix input or review draft rows (`--accept-reviewed` after review); do not blindly retry |
| `2` | CLI argument syntax error | `INVALID_ARGUMENTS` | Check exact flags via `schema --json` or `<cmd> --help` |
| `3` | Conflict / already exists / no-op | `ALREADY_EXISTS`, `ALREADY_REGISTERED`, `DUPLICATE_CONTENT`, `NO_CHANGE`, `STATUS_CONFLICT`, `PATH_OCCUPIED`, `IDEMPOTENCY_CONFLICT`, `CYCLE_DETECTED`, `NOTHING_TO_UNDO` | Inspect `error.details` or use `--idempotent` |
| `4` | Missing ledger, file, record, or tx | `LEDGER_NOT_INITIALIZED`, `FILE_NOT_FOUND`, `NOT_FOUND`, `TX_NOT_FOUND` | Run `init` or inspect paths via `checkup`/`scan`/`list` |
| `5` | Ledger integrity / WAL out-of-sync / bad backup | `REGISTRY_CORRUPT`, `HISTORY_CORRUPT`, `LEDGER_MISMATCH`, `LEDGER_OUT_OF_SYNC`, `BACKUP_INVALID` | Follow `error.recommended_action` (`rebuild`, `rebuild --salvage`, `restore-backup`) |
| `6` | Concurrent write lock timeout | `LOCK_TIMEOUT` (`retryable: true`) | Back off briefly and retry (or raise `--lock-timeout`) |

---

## 4. Exact Command Reference (30 Commands)

Global flags (before or after subcommand): `--root DIR`, `--state-dir DIR`, `--json`, `--lock-timeout SEC`.
`<id_or_path>` accepts either `REC-0001` or a root-relative path (supports `.github/...` dot-paths, Windows backslashes, and NFC/NFD Unicode).

### A. Daily Work Log, Promotion, Weekly Digest & Offline View
```bash
recman log [WHAT] [--what STR] [--why STR] [--next STR] [--date YYYY-MM-DD] \
  [--kind experiment|reading|decision|analysis|writing|meeting|note] \
  [--files ID_OR_PATH ...] [--attach-changed] [--scope DIR ...] [--include-docs] \
  [--stage draft|official|milestone] [--cite KEY ...] [--evidence ID ...] \
  [--entry-key KEY] [--ignore GLOB ...] [--dry-run] [--idempotent] --json
# Interactive 4-prompt human mode (non-JSON terminals only): recman log -i
recman logs [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--kind STR] [--file ID_OR_PATH] [--query STR] [--limit N] --json
recman promote <id_or_path> [--stage official|milestone|draft] [--ver STR] [--note STR] [--drop-pending-evidence] [--idempotent] --json
recman digest [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--days N] [--all] [--scope DIR ...] [--out|--md-out MD_FILE] [--allow-inside-root] --json
recman view --out HTML_FILE [--title STR] [--allow-inside-root] --json
```

### B. Daily Checkup, Scoped Legacy Backfill & Discovery
```bash
recman schema --json
recman checkup [--docs PATH ...] [--no-docs] [--ignore GLOB ...] [--include-unlisted] --json
recman baseline-draft [--out CSV_FILE] [--md-out MD_FILE] [--scope DIR ...] [--ignore GLOB ...] [--include-docs] [--allow-inside-root] [--dry-run] --json
recman init [--label STR] [--idempotent] --json
recman scan [--ignore GLOB ...] [--all-untracked] --json
recman duplicates [--ignore GLOB ...] --json
recman show <id_or_path> --json
```

### C. Register, Revise & Link
```bash
recman register <rel_path> --title STR [--date YYYY-MM-DD] [--ver STR] [--category STR] [--stage official|draft|milestone] [--note STR] \
  [--file-id ID] [--cite KEY ...] [--evidence ID ...] [--supersedes ID_OR_PATH] [--allow-duplicate] [--idempotent] --json
recman register-batch <csv_file> [--allow-duplicate] [--accept-reviewed] [--dry-run] --json
recman revise <id_or_path> --ver STR [--date YYYY-MM-DD] [--note STR] [--title STR] [--stage draft|official|milestone] [--force-same-hash] [--idempotent] --json
recman update <id_or_path> [--title STR] [--date YYYY-MM-DD] [--ver STR] [--category STR] [--stage draft|official|milestone] [--note STR] [--supersedes ID_OR_PATH | --clear-supersedes] [--idempotent] --json
recman relocate <id_or_old_path> <new_rel_path> [--accept-hash-change] [--idempotent] --json
recman link <id_or_path> [--cite KEY ...] [--evidence ID ...] [--idempotent] --json
recman unlink <id_or_path> [--cite KEY ...] [--evidence ID ...] [--idempotent] --json
recman archive <id_or_path> [--idempotent] --json
recman restore <id_or_path> [--idempotent] --json
```

### D. Query, History, Undo & Export
```bash
recman list [--status all|active|archived] [--stage all|draft|official|milestone] [--category STR] --json
recman lookup [query] [--id ID] [--cite KEY] [--evidence ID] [--path REL] [--hash PREFIX] [--query STR] --json
recman history [--limit N] [--id ID] --json
recman undo [--steps N | --to TX-XXXX] [--dry-run] [--idempotent] --json
recman redo [--steps N] [--dry-run] --json
recman export --out-dir DIR [--formats all|csv,bridge,md,json,log,html] \
  [--manuscript-scope STR] [--evidence-only] [--official-only] [--evidence-filter ID_OR_PREFIX ...] [--from-ledger LEDGER_CSV] \
  [--utf8-bom] [--no-csv-escape] [--allow-inside-root] --json
```

### E. Integrity & Disaster Recovery
```bash
recman verify --json
recman rebuild [--salvage] [--dry-run] --json
recman restore-backup <bundle.json> [--force] [--idempotent] [--dry-run] --json
```

---

## 5. Self-Contained CSV, Work-Log & PaperRigor Bridge Contracts

### A. `baseline-draft` CSV Columns (16 columns)
`draft_action`, `needs_review`, `rel_path`, `title`, `record_date`, `date_source` (`filename` | `doc_metadata` | `mtime_inferred`), `version`, `category`, `stage` (`draft` | `official`), `supersedes` (always blank by default), `cite_keys`, `evidence_ids`, `note`, `duplicate_of`, `sha256_12`, `size_bytes`.
- Reads native read-only metadata from Markdown/YAML frontmatter, OpenXML Office (`.docx`/`.xlsx`/`.pptx`, capped at 256 KiB), BibTeX (`.bib`), and Jupyter (`.ipynb`) without modifying files.
- Valid `draft_action` values: `register` (default when blank), `skip_duplicate`, `skip`, `ignore`.
- Fail-closed gate: if any `register` row has `needs_review=true`, `register-batch` rejects with `DRAFT_NEEDS_REVIEW` (`exit 1`) unless cleared or `--accept-reviewed` is passed.

### B. PaperRigor `evidence_bridge.csv` v1.1 (17 columns, strictly preserved)
- **Columns `0..11` (preserved verbatim from `v1.0.0rc1`)**: `file_id`, `evidence_id`, `cite_keys`, `title`, `version`, `record_date`, `rel_path`, `sha256_12`, `supersedes`, `record_status`, `sync_status`, `superseded_by`.
- **Columns `12..16` (PaperRigor alignment)**: `bridge_ref` (`recman:<evidence_id>` or `recman:<file_id>`), `file_ref` (`file:<rel_path>`), `manuscript_scope`, `exported_at` (UTC ISO-8601), `sha256` (full 64-char hex).
- **Approved-evidence & draft-leakage protection**: `--official-only` excludes `stage=draft` rows (`draft_rows_skipped`), and edited `official`/`milestone` files automatically demote to `draft` with active `evidence_ids` suspended into `pending_evidence_ids` (`pending_evidence_rows_held`, `pending_evidence_reconfirmations`), so neither `--official-only` nor `--evidence-only` nor `--from-ledger` can silently bind an old approved evidence ID to an unverified new hash.

### C. Export Bundle (`--formats all`)
Exports 6 read-only artifacts outside `--root`: `manifest.csv` (`csv`), `evidence_bridge.csv` (`bridge`), `version_history.md` (`md`), `research_log.md` (`log`), `workbench.html` (`html`), and `bundle.json` (`json`, including `registry.entries`, `file_snapshots`, `pending_evidence_ids`, `approved_snapshot`, and WAL `history`).
