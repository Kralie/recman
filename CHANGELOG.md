# Changelog

All notable changes to `recman` are documented in this file.

## [1.0.0rc1] - 2026-12-26 (Standalone GitHub Release Candidate)

Focused on standalone packaging, cross-platform safety (Linux/macOS/Windows), and failure-recovery hardening on top of `v0.6.0`—without adding feature bloat.

### Added
- **Dual-mode zero-dependency packaging (`pyproject.toml`)**: installable via `pip` / `pipx` / `uv tool install` (`recman` CLI entrypoint and `python -m recman`) while retaining single-file zero-install portability (`python3 recman.py`).
- **Pre-overwrite backup snapshot on `restore-backup --force`**: automatically copies any existing `registry.json` / `history.jsonl` into `state_dir/pre_restore_backup.<timestamp>/` and returns `previous_state_backup` before overwriting.
- **Concise bilingual documentation**: `README.md` (English), `README.zh-CN.md` (Chinese), `SKILL.md` (Agent skill), `THIRD_PARTY_NOTICES.md`, and runnable synthetic examples.

### Fixed
- **Windows terminal encoding**: reconfigure `stdout`/`stderr` to UTF-8 (`errors="replace"`) at CLI entry to prevent `UnicodeEncodeError` on legacy Windows codepages (CP936/CP1252).
- **Windows advisory locking**: added stdlib `msvcrt.locking` kernel-released lock tier between POSIX `fcntl.flock` and `O_EXCL` fallback, eliminating permanent stale-lock deadlocks after crashes on Windows.
- **Windows transient file-replace contention**: added bounded backoff retries on transient `PermissionError` in atomic file replacement (e.g., Windows Defender / OneDrive sync scanners), plus best-effort POSIX parent-directory `fsync`.
- **Dot-path & macOS APFS Unicode NFC/NFD bugs**: replaced `.lstrip("./")` (which corrupted leading-dot paths such as `.github/note.md`) with `strip_leading_dot_slash()`, and added NFC fallback matching in `scan`, `resolve_file_id`, and `lookup`.
- **Binary / non-UTF-8 WAL corruption crashes**: `load_history`, `verify`, and `rebuild --salvage` now decode `history.jsonl` from raw bytes line-by-line, preserving exact corrupt bytes into `history.jsonl.corrupt.<timestamp>` instead of crashing with `UnicodeDecodeError`.
- **Defensive event replay & CLI robustness**: added schema validation inside `_replay_events()`, structured `ENCODING_ERROR` for non-UTF-8 batch CSV files, blank `RECMAN_ROOT`/`RECMAN_STATE_DIR` environment-variable handling, clean `BrokenPipeError` exit, and an `INTERNAL_ERROR` JSON fallback so `--json` always emits valid JSON on stdout.

## [0.6.0] - 2026-12-26

- Uniform `--json` stdout envelope for success, domain errors, and CLI usage errors; 7 semantic exit codes (`0`–`6`) and `recommended_action`.
- Global flags accepted before or after subcommands; strict `allow_abbrev=False`.
- `--idempotent` retry safety across mutating commands; eliminated ghost no-op transactions in `update`.
- Advisory lock (`.recman.lock`), WAL out-of-sync pre-write guard (`last_tx_id`), clean separation of `moved` candidates from `untracked` in `scan`, `schema --json`, `--dry-run` on `register-batch`/`rebuild`/`restore-backup`, and `SKILL.md`.

## [0.5.0] - 2026-12-26

- Daily graduate-student usability refinements: automatic parent `.recman` discovery, `<id_or_path>` target resolution, `show` record card, `update`, `unlink`, `superseded_by` warnings, `register-batch` CSV intake, and `restore-backup`.

## [0.4.0] - 2026-12-26

- Initial standalone offline, zero-dependency, strictly read-only research record & version ledger prototype (`init`, `scan`, `duplicates`, `register`, `revise`, `relocate`, `link`, `archive`, `restore`, `list`, `lookup`, `history`, `undo`, `redo`, `export`, `verify`, `rebuild`).
