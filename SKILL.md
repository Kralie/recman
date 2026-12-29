---
name: recman
description: Lightweight, zero-dependency, 100% offline research record & material version ledger CLI (`v1.0.0rc2`). Strictly read-only on managed research files and user docs. Use for one-click daily checkups (including explicit file-reference auditing in `AGENTS.md`/`项目说明.md`, even without an initialized ledger), previewable legacy baseline backfill (`baseline-draft`, never guessing `supersedes`), milestone version tracking, PaperRigor-aligned scoped `evidence_bridge.csv` export, undo/redo, and WAL recovery.
---

# recman v1.0.0rc2 — Agent & CLI Skill Guide

## 1. Core Invariants (Read First)

- **Zero dependencies & 100% offline**: Invoke via installed `recman ...`, `python -m recman ...`, or portable single-file `python3 recman.py ...` (Python 3.9+ stdlib only). Zero network calls.
- **Strictly read-only on `--root` and user docs**: Never renames, moves, edits, or deletes research files or `AGENTS.md` / `项目说明.md`. Only writes to `--state-dir` (or `<root>/.recman`) and explicit output paths (`--out` / `--out-dir`, outside `--root` by default).
- **Respect AI-managed habits**: Do NOT force users to register every scratch file. Run `checkup --json` anytime (even when no ledger exists yet) to verify explicit references in `AGENTS.md` / `项目说明.md` and byte-exact duplicates.
- **Never guess `supersedes` chains by default**: `baseline-draft` leaves `supersedes` blank; only set `--supersedes` when explicitly verified or instructed by the user.
- **Honest backup & history scope**: `bundle.json` backs up ledger metadata and SHA-256 hashes (not raw file blobs); `baseline-draft` captures a starting baseline from the current disk snapshot and cannot reconstruct overwritten history.
- **External `--state-dir` recommended**: Set `RECMAN_ROOT` and `RECMAN_STATE_DIR` (blank env vars are ignored) or pass `--root` / `--state-dir` before or after any subcommand.

---

## 2. Minimal 4-Step Closed Loop for Agents

1. **Daily read-only checkup (works before or after `init`)**:
   ```bash
   recman checkup --root <dir> --json
   ```
   Inspect `data.overall_status`, `data.doc_audit` (`broken_doc_references`, `modified_doc_references`, `superseded_doc_references`, `duplicate_doc_references`), `data.modified`, `data.moved`, `data.missing`, and `data.recommended_actions`. Note: `data.issue_count` sums all detected finding items across ledger/disk/doc checks (while `data.recommended_actions` groups them into deduplicated suggestions), and when `data.ledger_initialized` is `false`, `data.state_dir` only reports the default expected path without creating it on disk. If user docs need link updates, propose or confirm edits via your own doc-editing workflow—`recman` never edits docs.
2. **Initialize (once) & onboard legacy projects safely (optional)**:
   ```bash
   recman init --root <dir> --state-dir <state> --label "<Project>" --idempotent --json
   recman baseline-draft --root <dir> --out <outside/draft.csv> --json
   # Review needs_review=true rows (mtime_inferred dates): either edit needs_review -> false in CSV,
   # OR pass --accept-reviewed explicitly on both dry-run preview and import:
   recman register-batch <outside/draft.csv> --accept-reviewed --dry-run --json
   recman register-batch <outside/draft.csv> --accept-reviewed --json
   ```
3. **Track milestone artifacts & revisions**:
   ```bash
   recman register <rel_path> --title "<Title>" --date YYYY-MM-DD --ver v1.0 \
     --category table --evidence P1-EV-01 --idempotent --json
   recman revise <id_or_path> --ver v1.1 --date YYYY-MM-DD --note "<Why>" --idempotent --json
   recman relocate <id_or_old_path> <new_rel_path> --idempotent --json
   ```
4. **Export PaperRigor-aligned scoped bridge & backup bundle**:
   ```bash
   recman export --out-dir <outside/exports> --formats all \
     --manuscript-scope paper-1 --evidence-only --json
   # Or scope automatically from PaperRigor's evidence_ledger.csv:
   recman export --out-dir <outside/exports> --formats bridge,json \
     --manuscript-scope paper-1 --from-ledger <paper/evidence_ledger.csv> --json
   ```

---

## 3. Machine-Parseable JSON Contract (`--json`)

Always pass `--json` (before or after any subcommand). Every outcome—success, domain error, CLI syntax error, or unexpected error—prints one JSON object to **stdout**:

```json
// Success (exit 0)
{
  "ok": true,
  "command": "checkup",
  "api_version": "1",
  "schema_version": "1.0",
  "tool_version": "1.0.0rc2",
  "changed": false,
  "data": { ... }
}

// Error (exit 1..6)
{
  "ok": false,
  "command": "register-batch",
  "api_version": "1",
  "schema_version": "1.0",
  "tool_version": "1.0.0rc2",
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

## 4. Exact Command Reference (25 Commands)

Global flags (before or after subcommand): `--root DIR`, `--state-dir DIR`, `--json`, `--lock-timeout SEC`.
`<id_or_path>` accepts either `REC-0001` or a root-relative path (supports `.github/...` dot-paths and NFC/NFD Unicode).

### A. Daily Checkup, Legacy Backfill & Discovery
```bash
recman schema --json
recman checkup [--docs PATH ...] [--no-docs] [--ignore GLOB ...] [--include-unlisted] --json
recman baseline-draft [--out CSV_FILE] [--ignore GLOB ...] [--include-docs] [--allow-inside-root] [--dry-run] --json
recman init [--label STR] [--idempotent] --json
recman scan [--ignore GLOB ...] [--all-untracked] --json
recman duplicates [--ignore GLOB ...] --json
recman show <id_or_path> --json
```

### B. Register, Revise & Link
```bash
recman register <rel_path> --title STR [--date YYYY-MM-DD] [--ver STR] [--category STR] [--note STR] \
  [--file-id ID] [--cite KEY ...] [--evidence ID ...] [--supersedes ID_OR_PATH] [--allow-duplicate] [--idempotent] --json
recman register-batch <csv_file> [--allow-duplicate] [--accept-reviewed] [--dry-run] --json
recman revise <id_or_path> --ver STR [--date YYYY-MM-DD] [--note STR] [--title STR] [--force-same-hash] [--idempotent] --json
recman update <id_or_path> [--title STR] [--date YYYY-MM-DD] [--ver STR] [--category STR] [--note STR] [--supersedes ID_OR_PATH | --clear-supersedes] [--idempotent] --json
recman relocate <id_or_old_path> <new_rel_path> [--accept-hash-change] [--idempotent] --json
recman link <id_or_path> [--cite KEY ...] [--evidence ID ...] [--idempotent] --json
recman unlink <id_or_path> [--cite KEY ...] [--evidence ID ...] [--idempotent] --json
recman archive <id_or_path> [--idempotent] --json
recman restore <id_or_path> [--idempotent] --json
```

### C. Query, History, Undo & Export
```bash
recman list [--status all|active|archived] [--category STR] --json
recman lookup [query] [--id ID] [--cite KEY] [--evidence ID] [--path REL] [--hash PREFIX] [--query STR] --json
recman history [--limit N] [--id ID] --json
recman undo [--steps N | --to TX-XXXX] [--dry-run] [--idempotent] --json
recman redo [--steps N] [--dry-run] --json
recman export --out-dir DIR [--formats all|csv,bridge,md,json] \
  [--manuscript-scope STR] [--evidence-only] [--evidence-filter ID_OR_PREFIX ...] [--from-ledger LEDGER_CSV] \
  [--utf8-bom] [--no-csv-escape] [--allow-inside-root] --json
```

### D. Integrity & Disaster Recovery
```bash
recman verify --json
recman rebuild [--salvage] [--dry-run] --json
recman restore-backup <bundle.json> [--force] [--idempotent] [--dry-run] --json
```

---

## 5. Self-Contained CSV & PaperRigor Bridge Contracts

### A. `baseline-draft` CSV Columns (15 columns)
`draft_action`, `needs_review`, `rel_path`, `title`, `record_date`, `date_source` (`filename` or `mtime_inferred`), `version`, `category`, `supersedes` (always blank by default), `cite_keys`, `evidence_ids`, `note`, `duplicate_of`, `sha256_12`, `size_bytes`.
- Valid `draft_action` values: `register` (default when blank), `skip_duplicate`, `skip`, `ignore` (any other value fails with `INVALID_DRAFT_ACTION`).
- Fail-closed gate: if any `register` row has `needs_review=true`, `register-batch` rejects with `DRAFT_NEEDS_REVIEW` (`exit 1`) on both `--dry-run` and real runs until `needs_review` is set to `false` or `--accept-reviewed` is passed.

### B. PaperRigor `evidence_bridge.csv` v1.1 (17 columns)
- **Columns `0..11` (preserved verbatim from `v1.0.0rc1`)**: `file_id`, `evidence_id`, `cite_keys`, `title`, `version`, `record_date`, `rel_path`, `sha256_12`, `supersedes`, `record_status`, `sync_status`, `superseded_by`.
- **Columns `12..16` (PaperRigor alignment)**:
  - `bridge_ref`: `recman:<evidence_id>` (or `recman:<file_id>` when `evidence_id` is empty) — directly matches PaperRigor `evidence_ledger.csv` `source_ref`.
  - `file_ref`: `file:<rel_path>` — directly matches PaperRigor's native `file:` prefix.
  - `manuscript_scope`: label from `--manuscript-scope` (e.g. `paper-1`).
  - `exported_at`: UTC ISO-8601 snapshot timestamp for freshness checks.
  - `sha256`: full 64-character hex digest enabling read-only disk freshness verification without invoking `recman`.

### C. `--from-ledger <evidence_ledger.csv>` & `data.bridge_meta` Shapes
- Reads PaperRigor's `evidence_ledger.csv` read-only: requires a `source_ref` column (optional `claim_id` column is preserved when present; multi-ref cells split on `;`, `,`, or whitespace).
- Matches `recman:<id>` and `file:<rel_path>` tokens while gracefully ignoring `bib:<key>` bibliography references.
- Exact `data.bridge_meta` field types:
  - `matched_ledger_refs`: list of objects (`[{"claim_id": ..., "source_ref": ..., ...}]`)
  - `unmatched_ledger_refs`: list of objects (`[{"claim_id": ..., "source_ref": ...}]`)
  - `ignored_bib_refs`: list of strings (`["bib:..."]`)

