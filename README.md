# recman

[English](README.md) | [简体中文](README.zh-CN.md)

**Lightweight, zero-dependency, 100% offline research record & material version ledger CLI — built for both humans and AI Agents.**

`recman` keeps a plain-text, human-readable version ledger (`registry.json` + append-only WAL `history.jsonl`) alongside your local research documents without running a database, server, or cloud service—and without ever renaming, editing, moving, or deleting your research files.

## Core Capabilities

- **Strictly Read-Only on Research Files**: Never modifies files inside `--root`. Store ledger state in an external `--state-dir` (or `<root>/.recman`) to keep your research folder completely free of hidden files.
- **Zero Dependencies & 100% Offline**: Single-file Python 3.9+ standard-library implementation. Zero network calls, zero telemetry, zero external packages.
- **Explicit Version & Provenance Tracking**: Register titles, dates, versions, notes, citation keys (`--cite`), evidence IDs (`--evidence`), and `--supersedes` links (with automatic reverse `superseded_by` warnings).
- **Drift, Move & Duplicate Detection**: Read-only SHA-256 `scan` detects content edits (`modified`), file moves/renames (`moved`, cleanly excluded from `untracked`), missing files, and exact duplicate groups.
- **Undo, Export & Disaster Recovery**: Reversible metadata `undo`/`redo`, CSV/Markdown/JSON exports (including a 12-column evidence bridge CSV), WAL lag guards, binary-corrupt WAL salvage (`rebuild --salvage`), and verified backup restoration (`restore-backup` with automatic pre-overwrite snapshots on `--force`).
- **Agent-Ready JSON CLI + Skill**: Every command supports `--json` (uniform stdout envelope even on errors), 7 semantic exit codes (`0`–`6`), `--idempotent` retries, advisory file locking (`fcntl` / `msvcrt`), `schema --json`, and a concise [`SKILL.md`](SKILL.md)—no MCP server required.

## Installation

### Option 1: Install the `recman` command (recommended)

```bash
# From a local clone or unpacked source archive
pip install .

# Or isolated CLI install with pipx / uv
pipx install .
# uv tool install .
```

Verify installation:

```bash
recman --version
recman schema --json
```

You can also invoke it as a module (`python -m recman ...`).

### Option 2: Zero-install single file

Copy `recman.py` anywhere and run directly with Python 3.9+:

```bash
python3 recman.py --version
```

## Quick Start (2 Minutes)

Keep your research folder (`--root`) clean by placing ledger state in a sibling folder (`--state-dir`):

```bash
export RECMAN_ROOT=./study_docs
export RECMAN_STATE_DIR=./study_ledger

# 1. Initialize ledger
recman init --label "Daylight-Study"

# 2. Scan untracked files (read-only)
recman scan

# 3. Register a reading note, protocol, or decision memo
recman register 01_reading/daylight_note.md \
  --title "Daylight Reading Note" --date 2026-12-20 --ver v1.0 \
  --category reading --cite SynthDaylight2025_Han --evidence BG-1

# 4. Record an in-place edit or a new superseding version
recman revise 01_reading/daylight_note.md --ver v1.1 --date 2026-12-22 --note "Added second study"
recman register 02_experiments/protocol_v2.md \
  --title "Sampling Protocol v2" --date 2026-12-24 --ver v2.0 \
  --supersedes 02_experiments/protocol_v1.md --evidence Method-1

# 5. Track a moved/renamed file without losing its ID or links
recman relocate REC-0002 03_decisions/final/desk_memo.md

# 6. Search, inspect, or undo a metadata mistake
recman lookup Method-1
recman show REC-0001
recman undo --steps 1 --dry-run

# 7. Export manifest, evidence bridge, history Markdown, and JSON backup bundle
recman export --out-dir ./study_exports --formats all
```

Run the self-contained fictional demos (uses temporary directories only):

```bash
python3 examples/quickstart_demo.py
python3 examples/agent_workflow_example.py
```

## Using `recman` with AI Agents

Give your coding or research Agent [`SKILL.md`](SKILL.md) (or let it call `recman schema --json`):

- Pass `--json` before or after any subcommand for a guaranteed JSON envelope on `stdout` (`ok`, `command`, `api_version`, `schema_version`, `tool_version`, `changed`, `data` or `error`).
- Pass `--idempotent` on mutating commands so timeout retries return `ok: true, changed: false` instead of duplicate writes.
- Use `verify --json` and follow `error.recommended_action` (`rebuild`, `rebuild --salvage`, or `restore-backup`) on exit code `5`.

## Safety & Scope Boundaries

- **Metadata ledger, not raw file backup**: `bundle.json` backs up titles, versions, links, SHA-256 fingerprints, and transaction history—not raw file contents. Continue backing up your research files normally.
- **Safe exports**: `export` refuses to write inside `--root` by default (`--allow-inside-root` overrides explicitly) and escapes CSV spreadsheet formulas by default.
- **Cross-platform defaults**: UTF-8 stdio reconfiguration on Windows, kernel-released advisory locks (`fcntl.flock` on Linux/macOS, `msvcrt.locking` on Windows), Windows-safe atomic replace retries, and Unicode NFC/NFD filename matching across macOS/Linux/Windows.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## Maintainer

- **Kralie** (`https://github.com/Kralie/recman`)

## License

Copyright (c) 2026 Kralie.

- **Original source code** (`recman.py`, `pyproject.toml`, `examples/*.py`, `tests/*.py`): **PolyForm Noncommercial License 1.0.0** (`PolyForm-Noncommercial-1.0.0`). See [`LICENSE`](LICENSE).
- **Original documentation & teaching materials** (`README.md`, `README.zh-CN.md`, `SKILL.md`, `CHANGELOG.md`): **Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International** (`CC-BY-NC-SA-4.0`). See [`LICENSE-DOCS`](LICENSE-DOCS).
- **Third-party notices**: See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) (no third-party code is bundled).
