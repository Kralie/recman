---
name: recman
description: Lightweight, zero-dependency, 100% offline research record & material version ledger CLI (`v1.0.0rc1`). Strictly read-only on managed research files. Use to inventory local research files, register titles/dates/versions, detect edits/moves/duplicates, link citations & evidence IDs, track superseded versions, export manifest/evidence-bridge CSVs, undo metadata mistakes, and recover from interrupted writes or backups.
---

# recman v1.0.0rc1 — Agent & CLI Skill Guide

## 1. Core Invariants (Read First)

- **Zero dependencies & 100% offline**: Invoke via installed `recman ...`, `python -m recman ...`, or portable single-file `python3 recman.py ...` (Python 3.9+ stdlib only). Never makes network calls.
- **Strictly read-only on managed files (`--root`)**: Never renames, edits, moves, or deletes user documents. Only writes to `--state-dir` (or `<root>/.recman`) and explicit `--out-dir` (which must be outside `--root` by default).
- **External `--state-dir` recommended**: Set `RECMAN_ROOT` and `RECMAN_STATE_DIR` (blank/whitespace env vars are treated as unset) or pass `--root` and `--state-dir` before or after any subcommand so `--root` stays 100% free of hidden files.
- **Backup scope**: `bundle.json` backs up ledger metadata, SHA-256 fingerprints, and transaction history—**not** raw file contents. User files still require normal disk/cloud backup.
- **Date timezone**: Omitting `--date` uses the host/container system clock date (often UTC in containers). Pass explicit `--date YYYY-MM-DD` when an exact local calendar date is required.

---

## 2. Machine-Parseable JSON Contract (`--json`)

Always pass `--json` (accepted **before or after** any subcommand). Every outcome—**success, domain error, CLI usage error, and unexpected internal error**—prints a single JSON object to **stdout**:

```json
// Success (exit 0)
{
  "ok": true,
  "command": "register",
  "api_version": "1",
  "schema_version": "1.0",
  "tool_version": "1.0.0rc1",
  "changed": true,
  "data": { ... }
}

// Error (exit 1..6)
{
  "ok": false,
  "command": "register",
  "api_version": "1",
  "schema_version": "1.0",
  "tool_version": "1.0.0rc1",
  "changed": false,
  "error": {
    "code": "ALREADY_REGISTERED",
    "exit_code": 3,
    "message": "...",
    "retryable": false,
    "recommended_action": "...",
    "details": { ... }
  }
}
```

- `data` is **always a JSON object** (never a bare array: `list`/`lookup` return `{"count": N, "records": [...]}`; `history` returns `{"count": N, "events": [...]}`; `show` returns `{"record": {...}}`).
- Mutating commands (`register`, `revise`, `update`, `relocate`, `link`, `unlink`, `archive`, `restore`) return `tx_id` (`null` on idempotent no-op), `file_id`, and the updated `record` (with full 64-char `sha256`, `sha256_12`, and `superseded_by`).
- Run `recman schema --json` anytime for the full self-describing command/error contract.

### Semantic Exit Codes

| Exit Code | Meaning | Typical `error.code` | Agent Action |
|---|---|---|---|
| `0` | Success (`ok: true`, check `changed`) | — | Proceed |
| `1` | Validation / encoding / boundary / I/O error | `VALIDATION_ERROR`, `INVALID_DATE`, `ENCODING_ERROR`, `PATH_OUT_OF_ROOT`, `SYMLINK_REJECTED`, `EXPORT_INSIDE_ROOT`, `BATCH_VALIDATION_FAILED`, `IO_ERROR`, `INTERNAL_ERROR` | Fix input path/value/encoding; do not blindly retry |
| `2` | CLI argument syntax error | `INVALID_ARGUMENTS` | Check exact flags via `schema --json` or `<cmd> --help` |
| `3` | Conflict / already exists / no-op | `ALREADY_EXISTS`, `ALREADY_REGISTERED`, `DUPLICATE_CONTENT`, `NO_CHANGE`, `STATUS_CONFLICT`, `PATH_OCCUPIED`, `IDEMPOTENCY_CONFLICT`, `CYCLE_DETECTED`, `NOTHING_TO_UNDO` | Inspect `error.details` or retry with `--idempotent` where appropriate |
| `4` | Missing ledger, file, record, or tx | `LEDGER_NOT_INITIALIZED`, `FILE_NOT_FOUND`, `NOT_FOUND`, `TX_NOT_FOUND` | Run `init` or check path/ID via `scan`/`list` |
| `5` | Ledger integrity / WAL out-of-sync / bad backup | `REGISTRY_CORRUPT`, `HISTORY_CORRUPT`, `LEDGER_MISMATCH`, `LEDGER_OUT_OF_SYNC`, `BACKUP_INVALID` | Follow `error.recommended_action` (`rebuild`, `rebuild --salvage`, or `restore-backup`) |
| `6` | Concurrent write lock timeout | `LOCK_TIMEOUT` (`retryable: true`) | Back off briefly and retry (or increase `--lock-timeout`) |

---

## 3. Exact Command Reference

Global flags (valid before or after subcommand): `--root DIR`, `--state-dir DIR`, `--json`, `--lock-timeout SEC`.
Target `<id_or_path>` accepts either `REC-0001` OR a root-relative path (dot-paths like `.github/note.md` and macOS NFD / Linux-Windows NFC Unicode forms are handled safely).

### A. Initialize, Inspect & Scan
```bash
# Self-describing machine contract
recman schema --json

# Initialize ledger (idempotent retry safe)
recman init --label "My-Study" --idempotent --json

# Read-only filesystem scan (NOTE: `moved` candidate paths are excluded from `untracked`!)
# `data.untracked` items are objects: `{"rel_path", "sha256", "sha256_12", "size_bytes", "mtime_utc"}`
# `data.moved` items are objects: `{"file_id", "old_rel_path", "candidate_paths", "sha256", ...}`
recman scan --json

# Duplicates only
recman duplicates --json

# Full single-record card (live disk sync_status, revisions[], superseded_by)
recman show <id_or_path> --json
```

### B. Register, Revise & Track Versions
```bash
# Register a new file (--date defaults to host today, --ver to v1.0)
recman register <rel_path> --title "Title" --date 2026-12-26 --ver v1.0 \
  --category reading --cite CiteKey1 --evidence EV-1 --note "Optional" --idempotent --json

# Register a new file that supersedes an older version (sets reverse `superseded_by` warning)
recman register <new_path> --title "Protocol v2" --date 2026-12-26 --ver v2.0 \
  --category experiment --supersedes <old_id_or_path> --evidence Method-1 --idempotent --json

# Atomic batch register from UTF-8 CSV (supports --dry-run preflight; requires rel_path,title,record_date,version)
recman register-batch intake.csv --dry-run --json
recman register-batch intake.csv --json

# Record in-place file content edit as a new revision snapshot
recman revise <id_or_path> --ver v1.1 --date 2026-12-26 --note "Updated" --idempotent --json

# Update metadata typos without changing content (syncs revisions[-1]; blocks ghost no-op tx)
recman update <id_or_path> --date 2026-12-25 --note "Fixed date typo" --idempotent --json

# Sync ledger after a file is moved/renamed on disk (preserves file_id & links)
recman relocate <id_or_old_path> <new_rel_path> --idempotent --json

# Add or remove citation keys / evidence slot IDs
recman link <id_or_path> --cite Key2 --evidence EV-2 --idempotent --json
recman unlink <id_or_path> --evidence WRONG-99 --idempotent --json

# Soft-archive obsolete version (preserves history) or restore to active
recman archive <id_or_path> --idempotent --json
recman restore <id_or_path> --idempotent --json
```

### C. Search, Retrieve & Audit History
```bash
# List records (filter by --status all|active|archived and/or --category)
recman list --status active --json

# Lookup by quick positional query OR exact field filters
recman lookup Method-1 --json
recman lookup --evidence Method-1 --json
recman lookup --cite CiteKey1 --json
recman lookup --id REC-0001 --json
recman lookup --path 01_reading/note.md --json
recman lookup --hash a0b92b7f --json

# Inspect transaction log (oldest->newest in JSON `data.events`)
recman history --limit 20 --json
```

### D. Undo Mistakes, Export & Disaster Recovery
```bash
# Preview then undo (NOTE: metadata-only; NEVER touches user files)
recman undo --steps 1 --dry-run --json
recman undo --steps 1 --json

# Retry-safe rollback to exact transaction ID (use TX-0000 to reset to empty initialized state)
recman undo --to TX-0005 --idempotent --json
recman redo --steps 1 --json

# Export manifest.csv, evidence_bridge.csv (12 cols), version_history.md, bundle.json
recman export --out-dir ../exports --formats all --json

# Integrity check (binary-corrupt safe; returns structured error + recommended_action on exit 5)
recman verify --json

# Recover corrupt/missing registry.json or WAL lag without data loss (supports --dry-run)
recman rebuild --dry-run --json
recman rebuild --json

# Recover truncated or binary-corrupt history.jsonl line (preserves exact raw bytes backup first)
recman rebuild --salvage --json

# Disaster recovery from exported bundle.json into a clean state dir (or with --force, which snapshots existing state to pre_restore_backup.<ts>/)
recman restore-backup ../exports/bundle.json --dry-run --json
recman restore-backup ../exports/bundle.json --idempotent --json
```

---

## 4. Recommended Agent Workflow Rules

1. **Always check `scan` before bulk actions**: Handle `data.moved` with `relocate`, `data.modified` with `revise`, and `data.untracked` with `register`. (`scan` automatically excludes `moved` candidates from `untracked` so you will not double-register moved files.)
2. **Always pass `--idempotent` on retries**: If a tool call times out or is re-run, `--idempotent` returns `ok: true, changed: false, tx_id: null` when state already matches, and fails with `IDEMPOTENCY_CONFLICT` (exit `3`) if state diverges. For retryable rollbacks, prefer `undo --to <TX-XXXX> --idempotent` over `undo --steps 1`.
3. **Warn on superseded evidence**: Check `record.superseded_by` (non-empty list) before citing a file in a paper or evidence table; prefer the superseding `file_id` and `archive` obsolete versions.
4. **Recovery decision tree (on exit code `5`)**:
   - `REGISTRY_CORRUPT` or `LEDGER_OUT_OF_SYNC` / `LEDGER_MISMATCH` -> run `rebuild --json`, then `verify --json`.
   - `HISTORY_CORRUPT` (truncated or binary-corrupt line) -> inspect with `rebuild --salvage --dry-run --json`, then run `rebuild --salvage --json`, then `verify --json`.
   - Full state loss (`history.jsonl` gone) -> run `restore-backup <bundle.json> --json` (if replacing an existing state dir with `--force`, the previous ledger is saved automatically under `pre_restore_backup.<timestamp>/`), then `verify --json`.
