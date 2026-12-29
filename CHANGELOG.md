# Changelog

All notable changes to `Kralie/recman` are documented here.

## [1.0.0rc2] - 2026-12-27

### Added
- **Low-friction daily one-click checkup (`recman checkup`)**:
  - Combines ledger integrity verification (`verify`), SHA-256 drift/move/missing/duplicate scanning (`scan`), and explicit file-reference auditing for AI-managed guide documents (`AGENTS.md`, `agents.md`, `项目说明.md`, or custom `--docs`) in a single read-only command.
  - Works **even before `recman init`** (zero-setup read-only audit of explicit doc links and byte-exact duplicate files).
  - High-precision explicit reference parser skips fenced code blocks, URLs, anchors, placeholders, CLI commands, slash ratios (`yes/no`, `active/archived`), and external/conceptual bare filenames; resolves document-relative paths before root-relative paths; never guesses semantic mentions and **never edits user documents**.
  - Reports 4 deterministic document-drift signals: `broken_doc_references` (with read-only `moved_candidate_paths` hints), `modified_doc_references` (strictly SHA-256 based, never mtime), `superseded_doc_references`, and `duplicate_doc_references`. `unlisted_files` is strictly opt-in (`--include-unlisted`).
- **Previewable legacy project baseline backfill (`recman baseline-draft`)**:
  - Generates a previewable draft CSV (`--dry-run --json` or `--out <csv>` outside `--root` by default) from the current disk snapshot without modifying `--root` or the ledger.
  - Deterministic duplicate-group tie-breaking prioritizes guide-doc referenced paths > non-backup/archive/copy paths > shallower paths > lexicographic path order, folding duplicates to `draft_action=skip_duplicate`.
  - Records date provenance (`date_source`: `filename` vs `mtime_inferred`), marking inferred dates `needs_review=true`, excludes `AGENTS.md`/`项目说明.md` by default (`--include-docs` optional), and **never guesses `supersedes` chains by default**.
  - Fail-closed handshake in `register-batch`: skips `skip_duplicate`/`skip`/`ignore` rows, blocks committing rows still marked `needs_review=true` (`DRAFT_NEEDS_REVIEW`, exit 1) unless reviewed/cleared or `--accept-reviewed` is explicitly passed.
- **PaperRigor Bridge Alignment (`BRIDGE_SCHEMA_VERSION = "1.1"`)**:
  - Preserves all 12 `v1.0.0rc1` columns of `evidence_bridge.csv` verbatim (`0..11`) and appends 5 aligned columns (`12..16`): `bridge_ref` (`recman:<evidence_id>` or `recman:<file_id>`), `file_ref` (`file:<rel_path>`), `manuscript_scope`, `exported_at` (UTC ISO-8601), and full 64-char `sha256` for read-only snapshot freshness checks.
  - Adds manuscript scoping flags to `export`: `--manuscript-scope`, `--evidence-only`, `--evidence-filter`, and `--from-ledger <evidence_ledger.csv>` (read-only parsing of PaperRigor's `source_ref`, supporting `recman:`/`file:`, gracefully ignoring `bib:`, and reporting `unmatched_ledger_refs` and `bridge_meta`).
- **Verbatim Official Licenses & Empirical Benchmark**:
  - Includes full verbatim PolyForm Noncommercial 1.0.0 (`LICENSE`), CC BY-NC-SA 4.0 (`LICENSE-DOCS`), and `NOTICE`.
  - Adds `examples/ai_managed_project_benchmark.py` and `tests/test_v100rc2_checkup_baseline_and_bridge.py` benchmarking with-vs-without tool recall and false-positive rates on synthetic AI-managed multi-paper projects.

## [1.0.0rc1] - 2026-12-26

### Added
- Standalone GitHub release packaging (`pyproject.toml`, `recman` console entry point, `python -m recman`, single-file portable `recman.py`).
- Cross-platform hardening (Windows/macOS/Linux): UTF-8 stdio reconfiguration, kernel-released advisory locking (`fcntl` / `msvcrt`), Windows-resilient atomic replacement, dot-path & Unicode NFC/NFD interoperability, binary-corrupt WAL salvage (`verify` + `rebuild --salvage`), and pre-overwrite backup snapshots on `restore-backup --force`.
- Full Agent-ready `--json` CLI contract, `schema --json`, `--idempotent` retries, and `SKILL.md`.
