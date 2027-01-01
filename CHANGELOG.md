# Changelog

All notable changes to `Kralie/recman` are documented here.

## [1.0.0rc5] - 2026-12-31

### Changed (General-Purpose Product Repositioning & Everyday UX)
- **Expanded from research-only tool to general-purpose local project work-log & file version manager**:
  - Reframed CLI help, prompts, exports, offline `workbench.html`, `README.md`, `README.zh-CN.md`, `SKILL.md`, and `pyproject.toml` around everyday local folders (software development, writing, study, design, and personal projects), keeping research & PaperRigor bridge as an optional, 100%-compatible use case.
  - Expanded work-log kinds (`VALID_LOG_KINDS`) from 6 to 12: `note`, `decision`, `dev`, `writing`, `design`, `study`, `meeting`, `review`, `release`, `experiment`, `reading`, `analysis`.
  - Expanded automatic file category inference and known extensions to recognize design assets (`.fig`, `.sketch`, `.psd`, `.ai`, `.xd`, `.blend`, `.indd`), study materials, general documents, media, and modern development extensions (`.ts`, `.tsx`, `.jsx`, `.go`, `.rs`, `.java`, `.swift`, `.kt`, `.vue`, `.svelte`, `.toml`, `.env.example`, etc.) without breaking any existing category mappings.
  - Renamed the exported Markdown work log from `research_log.md` to `work_log.md` (`written["log"]` key preserved).

### Added
- **Zero-setup project overview (`recman status`, 31st subcommand)**:
  - Strictly read-only, zero-pollution overview that works **both before and after `init`**, surfacing tracked/untracked/modified/missing/duplicate counts, stage & category breakdowns, recent work logs, detected guide docs (`AGENTS.md`, `CLAUDE.md`, `项目说明.md`), and actionable next-step commands.
- **Native `CLAUDE.md` support in read-only guide-doc auditing**:
  - `checkup`, `status`, and `baseline-draft` now auto-detect `CLAUDE.md` alongside `AGENTS.md` and `项目说明.md`.
- **Non-breaking everyday CLI flag aliases**:
  - `--tag` (alias for `--cite`), `--ref` (alias for `--evidence`), `--scope-label` (alias for `--manuscript-scope`), `--ref-only` (alias for `--evidence-only`), `--ref-filter` (alias for `--evidence-filter`), and `--drop-pending-refs` (alias for `--drop-pending-evidence`), preserving 100% backward compatibility with `v1.0.0rc1`–`v1.0.0rc4` scripts and JSON schemas.
- **Bilingual (`中文 / English`) 100% offline HTML Workbench (`recman view`)**:
  - Added an instant `中文 / English` UI switcher alongside Light/Dark mode in the single-file offline `workbench.html` (zero external URLs, zero servers), updating all headings, KPI cards, stage/health badges, detail fields, and one-click copied Markdown digests.
- **Multi-domain fictional showcase & regression suite**:
  - Added `examples/general_projects_showcase.py` (end-to-end validation across synthetic software, writing, study, and design projects) and `tests/test_v100rc5_general_ux_and_historical_digest.py`.

### Fixed
- **Historical-window `digest` headline counts & revision accuracy (resolving the `v1.0.0rc4` known limitation)**:
  - Bounded `recman digest --since <start> --until <end>` now resolves each tracked file's state **as of that date window** (comparing logical dates and reconciling in-place post-window `promote` changes via immutable `file_snapshots`) instead of filtering by current registration date or current stage.
  - Files later edited, promoted, or archived after the requested window retain their historical in-window stage/version/hash in both `official_deliverables` / `active_drafts` and summary counts, with explicit `changed_since_window=true` and `current_state` annotations. The offline `workbench.html` live digest builder applies the same period-accurate resolution.

## [1.0.0rc4] - 2026-12-30

### Fixed (Release Blockers)
- **Prevent silent inheritance of `official`/`milestone` stage and approved `evidence_ids` after editing a file**:
  - When an already-approved `official` or `milestone` file is edited on disk and captured via `recman log --attach-changed`, `recman revise` (without explicit `--stage official|milestone`), or `recman relocate --accept-hash-change`, the new unverified revision automatically demotes to `stage=draft`, suspends active `evidence_ids` into `pending_evidence_ids`, and records/preserves the last verified state in `approved_snapshot`.
  - Consequently, `export --formats bridge --official-only`, `--evidence-only`, and `--from-ledger` never silently bind an old approved evidence ID to an unverified new SHA-256 hash; suspended items are surfaced explicitly in `bridge_meta.pending_evidence_rows_held`, `bridge_meta.pending_evidence_reconfirmations`, `unmatched_ledger_refs` (`reason="pending_evidence_reconfirmation"`), `checkup.pending_evidence_reconfirmations`, `version_history.md`, and offline `workbench.html`.
  - Keeps daily workflow low-friction: daily `log --attach-changed` succeeds immediately without blocking prompts, and once verified, one command (`recman promote <ID> --stage official|milestone`) restores both official stage and suspended `pending_evidence_ids` (or pass `--drop-pending-evidence` to discard them).
  - Full atomic WAL coverage: `undo`, `redo`, `verify`, `rebuild --salvage`, and `restore-backup` cleanly restore pre-demotion `stage`, `evidence_ids`, `pending_evidence_ids`, and `approved_snapshot`.
- **Distinguish historical at-log-time file state from current file state in work logs**:
  - Every `LOG-XXXX` entry now captures immutable `file_snapshots` at creation time (`file_id`, `rel_path`, `title`, `rev_no`, `version`, `record_date`, `stage`, `sha256`, `sha256_12`, `action`, `evidence_ids`, `pending_evidence_ids`).
  - `logs`, `lookup`, `digest`, `export --formats log` (`research_log.md`), and `view` (`workbench.html`) clearly display **at-log-time (`当时`)** vs. **current (`当前`)** state whenever a file is later revised, promoted, relocated, or archived, and expose structured `at_log_time`, `current`, `changed_since_log`, `changes_since_log`, and `snapshot_available` fields in JSON.
  - `lookup --hash <prefix>` now matches both current and historical revision hashes as well as historical work-log snapshots.
  - Legacy pre-rc4 logs lacking `file_snapshots` are explicitly labeled `snapshot_available=false` (`无历史快照·当前: ...`) instead of falsely presenting current state as historical.

### Documentation & Tests
- Added concise **Windows PowerShell** usage examples (`[Console]::OutputEncoding`, `$env:RECMAN_ROOT`, `$env:RECMAN_STATE_DIR`, backtick line continuation, `ConvertFrom-Json`, `Start-Process`) to `README.zh-CN.md`, `README.md`, and `SKILL.md`.
- Added comprehensive regression suite `tests/test_v100rc4_evidence_integrity_and_history.py` covering both release blockers, multi-week synthetic workflows, legacy rc3 log backward compatibility, and WAL recovery.

### Independent acceptance (2026-12-31)
- Windows Python 3.12.14 (UTF-8 mode): 29/29 tests; offline CLI installation and synthetic evidence re-confirmation verified.
- Microsoft Edge historical state rendering checked with a synthetic multi-week workflow.
- Known limitation: historical digest headline counts filter by current file registration date; historical snapshot rows remain correct. Other operating systems were not independently retested for this candidate.

## [1.0.0rc3] - 2026-12-29

### Added
- **Low-friction daily research work log (`recman log`, `recman logs`)**:
  - Captures "what was done / why / changed files / next step" (`LOG-XXXX`) with optional positional shorthand (`recman log "what"`) and 4-prompt guided interactive mode (`recman log -i`).
  - `--attach-changed` performs a strictly read-only SHA-256 scan: automatically records revisions for modified tracked files and registers newly created files as **`stage=draft`** (never silently marking drafts as official) in **one atomic WAL transaction** so `undo --steps 1` or `undo --to TX-XXXX --idempotent` reverts both the log entry and all auto-attached file entries together.
  - Supports `--entry-key <key> --idempotent` for safe AI Agent retries, `--dry-run` preview, `--scope DIR ...` filtering, and joint search via `lookup` (`records` + `log_matches`) and `logs`.
- **Explicit draft vs. official lifecycle (`recman promote` & `export --official-only`)**:
  - Introduces `stage` (`draft` | `official` | `milestone`) on file records (legacy ledgers default non-mutatingly to `official` for 100% backward compatibility).
  - `export --formats bridge --official-only` guarantees zero rough drafts leak into PaperRigor manuscripts while preserving the exact 17-column `evidence_bridge.csv` v1.1 schema; without `--official-only`, draft rows carrying `evidence_ids` emit `unpromoted_draft_evidence_warnings` in `bridge_meta`.
- **Weekly lab-meeting digest (`recman digest`) & readable Markdown ledger (`export --formats log`)**:
  - Generates an advisor-ready Markdown digest covering chronological progress & rationale, official/milestone outputs with SHA-256, open drafts, open next steps, and read-only health alerts; `export --formats log` produces `research_log.md`.
- **100% offline single-file HTML Workbench (`recman view` & `export --formats html`)**:
  - Generates a zero-server, zero-CDN, XSS-safe single-file `workbench.html` for non-CLI browsing: instant search across files & work logs, stage/status filtering, expandable revision timelines, checkup alerts, and one-click weekly lab-meeting summary copy.
- **Scoped legacy onboarding & native format metadata extraction (`recman baseline-draft`)**:
  - Adds `--scope DIR ...` for explicitly authorized indexing, `--md-out <file>` for a human-readable Markdown review checklist, `stage` inference (`draft` for `drafts/`/`wip/`/`草稿` paths), and strictly read-only metadata extraction from Markdown/YAML frontmatter, OpenXML Office (`.docx`/`.xlsx`/`.pptx`, capped at 256 KiB), BibTeX (`.bib`), and Jupyter (`.ipynb`) using Python stdlib only (`date_source=doc_metadata`).
- **Full WAL & backup recovery for work logs**:
  - `undo`, `redo`, `verify`, `rebuild --salvage`, and `restore-backup` now cover both `records` and `entries` (`LOG-XXXX`) atomically while remaining backward-compatible with `v1.0.0rc1`/`v1.0.0rc2` ledgers and bundles.
- **Empirical graduate-student benchmark & test suite**:
  - Adds `tests/test_v100rc3_grad_workflow_and_ui.py` and `examples/grad_student_multiweek_benchmark.py` benchmarking `v1.0.0rc3` vs `v1.0.0rc2` on a fictional multi-week grad-student project (Word/Excel/Markdown/BibTeX/ipynb/figures/`AGENTS.md`).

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
