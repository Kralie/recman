# recman

**Lightweight, 100% offline, zero-dependency research record & material version ledger CLI — built for both researchers and AI Agents.**

`recman` keeps a plain-text, auditable SHA-256 ledger (`registry.json` + append-only WAL `history.jsonl`) alongside your existing project workflow—without forcing you to duplicate notes or abandon your AI-managed `AGENTS.md` / `项目说明.md`.

> **Design rule:** `recman` is **strictly read-only** on your research directory (`--root`). It never renames, moves, edits, or deletes your documents or guide docs.

---

## What `recman` Does (and Does Not Do)

- **One-click daily checkup (`recman checkup`) — works even before `init`**:
  - Audits **explicit file references** (Markdown links and concrete path backticks) in `AGENTS.md`, `agents.md`, and `项目说明.md` across subdirectories for broken links (with move-candidate hints), SHA-256 drift, superseded-version links, and duplicate files.
  - Combines ledger integrity (`verify`) and disk fingerprinting (`scan`) into one read-only report. Never auto-edits your docs.
- **Previewable legacy onboarding (`recman baseline-draft`)**:
  - Generates a reviewable baseline CSV from an existing project snapshot: folds byte-exact duplicates deterministically (preferring guide-doc referenced and non-backup paths), marks date provenance (`filename` vs `mtime_inferred`), and **never guesses `supersedes` chains by default**.
  - `register-batch` fails closed (`DRAFT_NEEDS_REVIEW`) if unreviewed rows remain unless edited or explicitly confirmed with `--accept-reviewed`.
- **Reversible version & evidence ledger**:
  - Register active milestones (`register`, `revise`, `relocate`, `update`), link citations/evidence IDs (`link`/`unlink`), mark replacements (`--supersedes`), soft-archive obsolete files (`archive`), and undo/redo metadata mistakes (`undo`/`redo`).
- **PaperRigor-aligned bridge export (`export --formats bridge`)**:
  - Exports a 17-column `evidence_bridge.csv` preserving all 12 legacy columns plus `bridge_ref` (`recman:...`), `file_ref` (`file:...`), `manuscript_scope`, `exported_at`, and full 64-char `sha256` for snapshot freshness verification.
  - Supports manuscript scoping via `--manuscript-scope`, `--evidence-only`, `--evidence-filter`, and `--from-ledger <evidence_ledger.csv>` so unrelated papers in a shared project folder never cause false blocks.
- **Honest scope boundary**: `recman` tracks metadata and SHA-256 fingerprints only. It cannot recover overwritten file history or replace Git/cloud backups (`bundle.json` backs up ledger metadata, not raw file blobs).

---

## Installation

Requires **Python 3.9+** (standard library only, zero external packages).

### Option A — Editable / local install (recommended)
```bash
pip install --no-deps --no-build-isolation .
recman --version
```

### Option B — Portable single-file usage (no installation)
```bash
python3 recman.py --version
```

---

## Quick Start

### 1. Zero-setup checkup on an AI-managed project (no ledger required)
```bash
recman checkup --root ./my_project
# Machine-readable output for AI Agents:
recman checkup --root ./my_project --json
```

### 2. Minimal 4-step closed loop (recommended with external `--state-dir`)
```bash
export RECMAN_ROOT=./my_project
export RECMAN_STATE_DIR=./my_project_ledger   # keeps project folder 100% clean

# 1) Initialize once
recman init --label "My-Study" --idempotent

# 2) Register a milestone artifact (date defaults to today, version to v1.0)
recman register results/table1_v1.csv --title "Main summary table" \
  --category table --evidence P1-EV-01 --idempotent

# 3) Daily checkup (ledger + disk SHA-256 + AGENTS.md/项目说明.md explicit refs)
recman checkup

# 4) Export PaperRigor-scoped bridge + manifest + history + backup bundle
recman export --out-dir ./exports_paper1 --formats all \
  --manuscript-scope paper-1 --evidence-only
```

### 3. Onboard an existing legacy project safely (preview first)
```bash
# Preview draft rows without writing any file
recman baseline-draft --root ./legacy_project --dry-run

# Write draft CSV outside --root, review needs_review=true rows, then commit atomically
recman baseline-draft --root ./legacy_project --out ./legacy_draft.csv
recman register-batch ./legacy_draft.csv --dry-run
recman register-batch ./legacy_draft.csv --accept-reviewed
```

### 4. Scope `evidence_bridge.csv` directly from PaperRigor's `evidence_ledger.csv`
```bash
recman export --out-dir ./paper1_bridge --formats bridge,json \
  --manuscript-scope paper-1 \
  --from-ledger ./paper1_manuscript/evidence_ledger.csv --json
```

---

## AI Agent Integration (`SKILL.md` + `--json`)

`recman` requires **no MCP server or background daemon**. Point any CLI-capable AI Agent to `SKILL.md` and pass `--json` (accepted before or after any subcommand):

- Uniform JSON envelope on stdout for both success (`ok: true`, `changed`, `data`) and errors (`ok: false`, `error.code`, `error.exit_code` 1–6, `error.recommended_action`).
- Self-describing contract via `recman schema --json`.
- Retry-safe `--idempotent` writes and kernel-released advisory file locking (`fcntl` / `msvcrt`).

---

## Reproducible Examples & Verification

All included demos and tests use newly generated fictional synthetic files in temporary directories:

```bash
# Run full unit & integration test suite
python3 -m unittest discover -s tests -v

# Run empirical with-vs-without tool & false-positive benchmark
python3 examples/ai_managed_project_benchmark.py

# Run quickstart and Agent workflow demos
python3 examples/quickstart_demo.py
python3 examples/agent_workflow_example.py
```

---

## License

- **Source code** (`recman.py`, `examples/*.py`, `tests/*.py`, packaging files): [PolyForm Noncommercial License 1.0.0](LICENSE) (`PolyForm-Noncommercial-1.0.0`).
- **Documentation & teaching materials** (`README.md`, `README.zh-CN.md`, `SKILL.md`, `CHANGELOG.md`): [CC BY-NC-SA 4.0](LICENSE-DOCS).
- **Notices**: See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Maintainer: **Kralie** (`https://github.com/Kralie/recman`)
