#!/usr/bin/env python3
"""
recman — Lightweight Offline Research Record & Material Version Ledger CLI (v1.0.0rc1)

Maintainer: Kralie (https://github.com/Kralie/recman)
License: PolyForm Noncommercial License 1.0.0 (PolyForm-Noncommercial-1.0.0)

Design goals:
- Zero external dependencies (Python 3.9+ standard library only).
- 100% offline: zero network calls, zero telemetry, zero external services.
- Strictly read-only on managed research files: never renames, moves, edits, or
  deletes files inside the managed root directory.
- Plain-text human-readable state (registry.json + WAL append-only history.jsonl)
  stored in a dedicated state directory.
- Uniform `--json` CLI contract + self-describing `schema --json` + concise
  Agent `SKILL.md` (no MCP daemon required).
- Cross-platform release hardening (Linux / macOS / Windows):
  UTF-8 stdio reconfiguration, kernel-released advisory locking (fcntl / msvcrt),
  Windows-resilient atomic replacement, dot-path & Unicode NFC/NFD interoperability,
  binary-corrupt WAL salvage, and pre-overwrite restore safety snapshots.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import csv
import datetime as dt
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

try:
    import fcntl  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover (non-POSIX)
    fcntl = None

try:
    import msvcrt  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover (non-Windows)
    msvcrt = None

__version__ = "1.0.0rc1"
SCHEMA_VERSION = "1.0"
API_VERSION = "1"
SUPPORTED_EXPORT_FORMATS = ("csv", "bridge", "md", "json")


def _configure_stdio_utf8() -> None:
    """Reconfigure stdout/stderr to UTF-8 when supported to avoid Windows legacy codepage crashes."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

DEFAULT_IGNORES = [
    ".git",
    ".git/*",
    ".recman",
    ".recman/*",
    ".recman.lock",
    "__pycache__",
    "__pycache__/*",
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    "~$*",
    "*.tmp",
    "*.swp",
]

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

EXIT_CODES: Dict[str, int] = {
    "OK": 0,
    "VALIDATION_OR_IO_ERROR": 1,
    "INVALID_ARGUMENTS": 2,
    "CONFLICT_OR_NOOP": 3,
    "NOT_FOUND": 4,
    "LEDGER_INTEGRITY_ERROR": 5,
    "LOCK_TIMEOUT": 6,
}


class RecmanError(Exception):
    """Structured domain error with machine-readable code and semantic exit code."""

    def __init__(
        self,
        message: str,
        code: str = "VALIDATION_ERROR",
        exit_code: int = 1,
        retryable: bool = False,
        recommended_action: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.exit_code = exit_code
        self.retryable = retryable
        self.recommended_action = recommended_action
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "exit_code": self.exit_code,
            "message": self.message,
            "retryable": self.retryable,
            "recommended_action": self.recommended_action,
            "details": self.details,
        }


class CliUsageError(RecmanError):
    """CLI argument parsing error raised instead of printing plain text in JSON mode."""

    def __init__(self, message: str, usage: Optional[str] = None) -> None:
        super().__init__(
            message=message,
            code="INVALID_ARGUMENTS",
            exit_code=EXIT_CODES["INVALID_ARGUMENTS"],
            retryable=False,
            recommended_action="Run `recman.py schema --json` or `<subcommand> --help` to check exact arguments.",
            details={"usage": usage.strip()} if usage else {},
        )


class JsonAwareArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that disables silent prefix abbreviations and supports JSON error output."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:  # type: ignore[override]
        raise CliUsageError(message=message, usage=self.format_usage())


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_local_iso() -> str:
    return dt.date.today().isoformat()


def validate_date(date_str: str) -> str:
    s = date_str.strip()
    if not DATE_RE.match(s):
        raise RecmanError(
            f"日期格式无效: '{date_str}'（请使用 YYYY-MM-DD，例如 2026-12-26）",
            code="INVALID_DATE",
            exit_code=1,
            details={"value": date_str},
        )
    try:
        dt.date.fromisoformat(s)
    except ValueError as exc:
        raise RecmanError(
            f"日期无效: '{date_str}' ({exc})",
            code="INVALID_DATE",
            exit_code=1,
            details={"value": date_str},
        ) from exc
    return s


def validate_file_id(file_id: str) -> str:
    s = file_id.strip()
    if not ID_RE.match(s):
        raise RecmanError(
            f"文件ID格式无效: '{file_id}'（仅允许字母/数字开头，包含字母、数字、点、下划线、短横线，长度1-64）",
            code="INVALID_FILE_ID",
            exit_code=1,
            details={"value": file_id},
        )
    return s


def validate_non_empty(value: str, label: str) -> str:
    s = value.strip()
    if not s:
        raise RecmanError(f"{label}不能为空", code="VALIDATION_ERROR", exit_code=1, details={"field": label})
    return s


def sanitize_csv_cell(value: Any, escape_formulas: bool = True) -> str:
    s = "" if value is None else str(value)
    if escape_formulas and s and s[0] in CSV_FORMULA_PREFIXES:
        return "'" + s
    return s


def sanitize_md_cell(value: Any) -> str:
    s = "" if value is None else str(value)
    s = re.sub(r"[\r\n]+", " ", s).strip()
    return s.replace("|", "\\|")


def sha256_file(path: Path, chunk_size: int = 65536) -> Tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def normalize_rel_path(root: Path, target: Path) -> str:
    """Resolve target relative to root without escaping root or traversing symlinks."""
    root_res = root.resolve()
    raw_str = str(target)
    target_path = target

    if "\\" in raw_str and not (root_res / target_path).exists() and not target_path.exists():
        target_path = Path(raw_str.replace("\\", "/"))

    if target_path.is_absolute():
        candidate = target_path
    else:
        candidate = root_res / target_path
        if not candidate.exists() and not candidate.is_symlink():
            cwd_cand = Path.cwd() / target_path
            if cwd_cand.exists() or cwd_cand.is_symlink():
                candidate = cwd_cand

    lex_path = Path(os.path.normpath(str(candidate)))
    try:
        lex_rel = lex_path.relative_to(root_res)
    except ValueError as exc:
        raise RecmanError(
            f"路径超出受管根目录范围: '{target}' (根目录: {root_res})",
            code="PATH_OUT_OF_ROOT",
            exit_code=1,
            details={"target": str(target), "root": str(root_res)},
        ) from exc

    cur = root_res
    for part in lex_rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise RecmanError(
                f"路径包含符号链接组件 '{cur.relative_to(root_res).as_posix()}'，出于只读与边界安全考虑不支持登记",
                code="SYMLINK_REJECTED",
                exit_code=1,
                details={"symlink_component": cur.relative_to(root_res).as_posix()},
            )

    try:
        resolved = lex_path.resolve(strict=False)
        rel = resolved.relative_to(root_res)
    except ValueError as exc:
        raise RecmanError(
            f"路径超出受管根目录范围: '{target}' (根目录: {root_res})",
            code="PATH_OUT_OF_ROOT",
            exit_code=1,
            details={"target": str(target), "root": str(root_res)},
        ) from exc
    return rel.as_posix()


def strip_leading_dot_slash(raw: str) -> str:
    """Normalize separators to POSIX and strip leading './' without stripping hidden dot-names like '.github/note.md'."""
    s = raw.strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def nfc_norm(text: str) -> str:
    """Normalize Unicode strings to NFC for macOS APFS (NFD) vs Linux/Windows (NFC) interoperability."""
    return unicodedata.normalize("NFC", text)


def _fsync_parent_dir(path: Path) -> None:
    """Best-effort POSIX parent directory fsync after atomic replace (no-op on Windows)."""
    if os.name == "nt":
        return
    try:
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def _replace_with_retry(src: str, dst: Path) -> None:
    """Atomic replace with short bounded backoff on transient Windows AV/sync PermissionError."""
    delay = 0.02
    for attempt in range(6):
        try:
            os.replace(src, dst)
            _fsync_parent_dir(dst)
            return
        except PermissionError:
            if attempt >= 5:
                raise
            time.sleep(delay)
            delay = min(delay * 2.0, 0.25)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _replace_with_retry(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        _replace_with_retry(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def append_jsonl_line(path: Path, obj: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def should_ignore(rel_posix: str, name: str, patterns: Sequence[str]) -> bool:
    parts = rel_posix.split("/")
    for pat in patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_posix, pat):
            return True
        for part in parts:
            if fnmatch.fnmatch(part, pat):
                return True
    return False


def build_superseded_by_map(records: Dict[str, Dict[str, Any]]) -> Dict[str, List[str]]:
    """Reverse index: old_file_id -> sorted list of newer file_ids that supersede it."""
    rev: Dict[str, List[str]] = {}
    for fid, rec in records.items():
        old = rec.get("supersedes")
        if old:
            rev.setdefault(old, []).append(fid)
    for k in rev:
        rev[k].sort()
    return rev


def decorate_record(rec: Dict[str, Any], sup_map: Dict[str, List[str]]) -> Dict[str, Any]:
    out = copy.deepcopy(rec)
    out["sha256_12"] = out.get("sha256", "")[:12]
    out["superseded_by"] = sup_map.get(out["file_id"], [])
    return out


def _clean_optional_path_str(val: Optional[str]) -> Optional[str]:
    if val is None:
        return None
    stripped = val.strip()
    return stripped if stripped else None


def discover_root_and_state(
    root_arg: Optional[str],
    state_arg: Optional[str],
    cmd: str,
    cwd: Optional[Path] = None,
) -> Tuple[Path, Optional[Path]]:
    """
    Resolve (root, state_dir) with precedence:
    1. Explicit CLI --root / --state-dir
    2. Non-empty environment variables RECMAN_ROOT / RECMAN_STATE_DIR
    3. For non-init/non-restore commands when both are unset, walk up parent dirs
       from CWD to find nearest `<ancestor>/.recman/registry.json` (or `.recman/history.jsonl`).
    4. Default to CWD (and `<root>/.recman`).
    """
    cli_root = _clean_optional_path_str(root_arg)
    cli_state = _clean_optional_path_str(state_arg)
    eff_root = cli_root if cli_root is not None else _clean_optional_path_str(os.environ.get("RECMAN_ROOT"))
    eff_state = cli_state if cli_state is not None else _clean_optional_path_str(os.environ.get("RECMAN_STATE_DIR"))
    base_cwd = (cwd or Path.cwd()).resolve()

    if eff_root is None and eff_state is None and cmd not in ("init", "restore-backup", "schema"):
        for ancestor in (base_cwd, *base_cwd.parents):
            recman_dir = ancestor / ".recman"
            if (recman_dir / "registry.json").exists() or (recman_dir / "history.jsonl").exists():
                return ancestor, recman_dir

    root_path = Path(eff_root).resolve() if eff_root else base_cwd
    state_path = Path(eff_state).resolve() if eff_state else None
    return root_path, state_path


def get_schema_specification() -> Dict[str, Any]:
    """Self-describing machine-readable CLI contract for Agents."""
    return {
        "tool": "recman",
        "tool_version": __version__,
        "api_version": API_VERSION,
        "schema_version": SCHEMA_VERSION,
        "invariants": {
            "offline": True,
            "zero_external_dependencies": True,
            "read_only_managed_root": True,
            "wal_write_order": "history.jsonl (fsync) -> registry.json (atomic replace)",
            "backup_scope": "metadata_and_sha256_only_not_file_blobs",
            "default_date_timezone": "host_local_clock (may be UTC in containers; pass explicit --date YYYY-MM-DD when local calendar date matters)",
            "global_flags_position": "before_or_after_subcommand",
        },
        "global_flags": [
            {"flag": "--root <dir>", "env": "RECMAN_ROOT", "desc": "Managed read-only documents root"},
            {"flag": "--state-dir <dir>", "env": "RECMAN_STATE_DIR", "desc": "Ledger state directory (external recommended to keep root 0-pollution)"},
            {"flag": "--json", "desc": "Always emit uniform JSON envelope to stdout (including on errors)"},
            {"flag": "--lock-timeout <sec>", "default": 5.0, "desc": "Max seconds to wait for state-dir advisory lock on writes"},
        ],
        "json_envelope": {
            "success": {
                "ok": True,
                "command": "<subcommand>",
                "api_version": API_VERSION,
                "schema_version": SCHEMA_VERSION,
                "tool_version": __version__,
                "changed": "bool (whether ledger state was mutated)",
                "data": "object (always dict, never bare list)",
            },
            "error": {
                "ok": False,
                "command": "<subcommand or null>",
                "api_version": API_VERSION,
                "schema_version": SCHEMA_VERSION,
                "tool_version": __version__,
                "changed": False,
                "error": {
                    "code": "STRING_ERROR_CODE",
                    "exit_code": "int (1..6)",
                    "message": "human-readable diagnostic",
                    "retryable": "bool",
                    "recommended_action": "string or null",
                    "details": "object",
                },
            },
        },
        "exit_codes": EXIT_CODES,
        "commands": {
            "schema": {"mutating": False, "idempotent": True, "dry_run": False, "desc": "Output this machine-readable CLI contract"},
            "init": {"mutating": True, "idempotent": True, "dry_run": False, "args": "[--label STR] [--idempotent]"},
            "scan": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[--ignore GLOB ...] [--all-untracked]"},
            "duplicates": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[--ignore GLOB ...]"},
            "register": {
                "mutating": True,
                "idempotent": True,
                "dry_run": False,
                "args": "<path> --title STR [--date YYYY-MM-DD] [--ver STR] [--category STR] [--note STR] [--file-id ID] [--cite KEY ...] [--evidence ID ...] [--supersedes ID_OR_PATH] [--allow-duplicate] [--idempotent]",
            },
            "register-batch": {"mutating": True, "idempotent": False, "dry_run": True, "args": "<csv_file> [--allow-duplicate] [--dry-run]"},
            "show": {"mutating": False, "idempotent": True, "dry_run": False, "args": "<id_or_path>"},
            "revise": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> --ver STR [--date YYYY-MM-DD] [--note STR] [--title STR] [--force-same-hash] [--idempotent]"},
            "update": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--title STR] [--date YYYY-MM-DD] [--ver STR] [--category STR] [--note STR] [--supersedes ID_OR_PATH | --clear-supersedes] [--idempotent]"},
            "relocate": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_old_path> <new_path> [--accept-hash-change] [--idempotent]"},
            "link": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--cite KEY ...] [--evidence ID ...] [--idempotent]"},
            "unlink": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--cite KEY ...] [--evidence ID ...] [--idempotent]"},
            "archive": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--idempotent]"},
            "restore": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--idempotent]"},
            "list": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[--status all|active|archived] [--category STR]"},
            "lookup": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[query] [--id ID] [--cite KEY] [--evidence ID] [--path REL] [--hash PREFIX] [--query STR]"},
            "history": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[--limit N] [--id ID]"},
            "undo": {"mutating": True, "idempotent": True, "dry_run": True, "args": "[--steps N | --to TX-XXXX] [--dry-run] [--idempotent] (idempotent supported with --to TX-XXXX)"},
            "redo": {"mutating": True, "idempotent": False, "dry_run": True, "args": "[--steps N] [--dry-run]"},
            "export": {"mutating": False, "idempotent": True, "dry_run": False, "args": "--out-dir DIR [--formats all|csv,bridge,md,json] [--utf8-bom] [--no-csv-escape] [--allow-inside-root]"},
            "restore-backup": {"mutating": True, "idempotent": True, "dry_run": True, "args": "<bundle.json> [--force] [--idempotent] [--dry-run]"},
            "verify": {"mutating": False, "idempotent": True, "dry_run": False, "args": ""},
            "rebuild": {"mutating": True, "idempotent": True, "dry_run": True, "args": "[--salvage] [--dry-run]"},
        },
    }


class RecordLedger:
    """Manages plain-text registry.json and WAL append-only history.jsonl with advisory locking."""

    def __init__(self, root: Path, state_dir: Optional[Path] = None, lock_timeout: float = 5.0) -> None:
        self.root = root.resolve()
        self.state_dir = state_dir.resolve() if state_dir else (self.root / ".recman")
        self.registry_path = self.state_dir / "registry.json"
        self.history_path = self.state_dir / "history.jsonl"
        self.lock_path = self.state_dir / ".recman.lock"
        self.lock_timeout = max(0.0, float(lock_timeout))

    def exists(self) -> bool:
        return self.registry_path.exists()

    @contextlib.contextmanager
    def acquire_lock(self) -> Iterator[None]:
        """Acquire exclusive advisory lock in state_dir (POSIX flock -> Windows msvcrt -> O_EXCL fallback)."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.lock_timeout

        if fcntl is not None:
            f = self.lock_path.open("a+", encoding="utf-8")
            try:
                while True:
                    try:
                        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise RecmanError(
                                f"获取账本写锁超时 ({self.lock_timeout:.1f}s): {self.lock_path}，可能有另一进程正在写入",
                                code="LOCK_TIMEOUT",
                                exit_code=EXIT_CODES["LOCK_TIMEOUT"],
                                retryable=True,
                                recommended_action="等待短暂退避后重试，或提高 --lock-timeout 参数",
                                details={"lock_path": str(self.lock_path), "timeout_sec": self.lock_timeout},
                            )
                        time.sleep(0.05)
                try:
                    f.seek(0)
                    f.truncate()
                    f.write(f"pid={os.getpid()} acquired_at={utc_now_iso()}\n")
                    f.flush()
                except OSError:
                    pass
                yield
            finally:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
                f.close()
        elif msvcrt is not None:  # pragma: no cover (Windows kernel-released advisory lock)
            f = self.lock_path.open("a+b")
            locked = False
            try:
                f.seek(0, os.SEEK_END)
                if f.tell() == 0:
                    f.write(b" ")
                    f.flush()
                while True:
                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise RecmanError(
                                f"获取账本写锁超时 ({self.lock_timeout:.1f}s): {self.lock_path}，可能有另一进程正在写入",
                                code="LOCK_TIMEOUT",
                                exit_code=EXIT_CODES["LOCK_TIMEOUT"],
                                retryable=True,
                                recommended_action="等待短暂退避后重试，或提高 --lock-timeout 参数",
                                details={"lock_path": str(self.lock_path), "timeout_sec": self.lock_timeout},
                            )
                        time.sleep(0.05)
                try:
                    f.seek(0)
                    f.write(f"pid={os.getpid()} acquired_at={utc_now_iso()}\n".encode("utf-8"))
                    f.flush()
                except OSError:
                    pass
                yield
            finally:
                if locked:
                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                f.close()
        else:  # pragma: no cover (last-resort non-POSIX/non-Windows fallback)
            fd: Optional[int] = None
            while True:
                try:
                    fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                    os.write(fd, f"pid={os.getpid()} acquired_at={utc_now_iso()}\n".encode("utf-8"))
                    break
                except FileExistsError:
                    if time.monotonic() >= deadline:
                        raise RecmanError(
                            f"获取账本写锁超时 ({self.lock_timeout:.1f}s): {self.lock_path}",
                            code="LOCK_TIMEOUT",
                            exit_code=EXIT_CODES["LOCK_TIMEOUT"],
                            retryable=True,
                            recommended_action="等待后重试，或确认无其他进程占用后移除过期锁文件",
                            details={"lock_path": str(self.lock_path)},
                        )
                    time.sleep(0.05)
            try:
                yield
            finally:
                if fd is not None:
                    os.close(fd)
                try:
                    self.lock_path.unlink()
                except OSError:
                    pass

    def init(self, label: Optional[str] = None, idempotent: bool = False) -> Tuple[Dict[str, Any], bool]:
        if not self.root.exists() or not self.root.is_dir():
            raise RecmanError(
                f"受管根目录不存在或不是目录: {self.root}",
                code="ROOT_NOT_FOUND",
                exit_code=EXIT_CODES["NOT_FOUND"],
                details={"root": str(self.root)},
            )
        with self.acquire_lock():
            if self.exists() or (self.history_path.exists() and self.history_path.stat().st_size > 0):
                if idempotent and self.exists():
                    reg = self.load_registry()
                    self._ensure_wal_synced(reg)
                    req_label = label.strip() if label is not None else None
                    if req_label and req_label != reg.get("root_label"):
                        raise RecmanError(
                            f"幂等初始化冲突：现有账本标签为 '{reg.get('root_label')}'，请求标签为 '{req_label}'",
                            code="IDEMPOTENCY_CONFLICT",
                            exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                            details={"existing_root_label": reg.get("root_label"), "requested_root_label": req_label},
                        )
                    return reg, False
                if not self.exists() and self.history_path.exists():
                    raise RecmanError(
                        f"状态目录存在历史日志但缺少 registry.json: {self.state_dir}",
                        code="LEDGER_OUT_OF_SYNC",
                        exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                        recommended_action="rebuild",
                        details={"state_dir": str(self.state_dir)},
                    )
                raise RecmanError(
                    f"登记账本已存在: {self.registry_path}",
                    code="ALREADY_EXISTS",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action="如需安全重试初始化请附加 --idempotent",
                    details={"registry_path": str(self.registry_path)},
                )

            self.state_dir.mkdir(parents=True, exist_ok=True)
            now = utc_now_iso()
            root_label = (label or self.root.name).strip() or self.root.name
            reg = {
                "schema_version": SCHEMA_VERSION,
                "tool_version": __version__,
                "root_label": root_label,
                "created_at": now,
                "last_tx_id": "TX-0000",
                "next_seq": 1,
                "records": {},
            }
            init_event = {
                "tx_id": "TX-0000",
                "timestamp": now,
                "action": "init",
                "summary": f"初始化登记账本 ({root_label})",
                "targets": [],
                "reversible": False,
                "before_next_seq": 1,
                "after_next_seq": 1,
                "changes": {},
                "meta": {"root_label": root_label, "created_at": now},
            }
            # WAL order: write history first, then registry
            atomic_write_text(
                self.history_path,
                json.dumps(init_event, ensure_ascii=False, separators=(",", ":")) + "\n",
            )
            atomic_write_text(
                self.registry_path,
                json.dumps(reg, ensure_ascii=False, indent=2) + "\n",
            )
            return reg, True

    def load_registry(self) -> Dict[str, Any]:
        if not self.exists():
            if self.history_path.exists() and self.history_path.stat().st_size > 0:
                raise RecmanError(
                    f"registry.json 缺失但检测到历史日志 {self.history_path}（可能上次写入中断）",
                    code="REGISTRY_CORRUPT",
                    exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                    recommended_action="rebuild",
                    details={"registry_path": str(self.registry_path), "history_path": str(self.history_path)},
                )
            raise RecmanError(
                f"未找到登记账本: {self.registry_path}（请先执行 init，或设置 RECMAN_ROOT/RECMAN_STATE_DIR）",
                code="LEDGER_NOT_INITIALIZED",
                exit_code=EXIT_CODES["NOT_FOUND"],
                recommended_action="init",
                details={"registry_path": str(self.registry_path), "root": str(self.root)},
            )
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RecmanError(
                f"无法解析 registry.json（文件可能损坏）: {exc}",
                code="REGISTRY_CORRUPT",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                recommended_action="rebuild",
                details={"registry_path": str(self.registry_path), "parse_error": str(exc)},
            ) from exc
        if not isinstance(data, dict) or "records" not in data or "next_seq" not in data:
            raise RecmanError(
                "registry.json 结构无效，缺少必要字段（records / next_seq）",
                code="REGISTRY_CORRUPT",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                recommended_action="rebuild",
                details={"registry_path": str(self.registry_path)},
            )
        return data

    def save_registry(self, reg: Dict[str, Any]) -> None:
        atomic_write_text(
            self.registry_path,
            json.dumps(reg, ensure_ascii=False, indent=2) + "\n",
        )

    @staticmethod
    def _parse_history_bytes_tolerant(
        raw_bytes: bytes,
    ) -> Tuple[List[Dict[str, Any]], List[int], Dict[int, str]]:
        """Parse history.jsonl raw bytes line-by-line; isolate invalid UTF-8, bad JSON, or invalid schema."""
        events: List[Dict[str, Any]] = []
        corrupt_lines: List[int] = []
        reasons: Dict[int, str] = {}
        for idx, raw_line in enumerate(raw_bytes.splitlines(), start=1):
            if not raw_line.strip():
                continue
            try:
                line = raw_line.decode("utf-8")
            except UnicodeDecodeError as exc:
                corrupt_lines.append(idx)
                reasons[idx] = f"UTF-8 解码失败: {exc}"
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                corrupt_lines.append(idx)
                reasons[idx] = f"JSON 解析失败: {exc}"
                continue
            if not isinstance(obj, dict) or not isinstance(obj.get("tx_id"), str) or not isinstance(obj.get("changes"), dict):
                corrupt_lines.append(idx)
                reasons[idx] = "缺少必需字段 (tx_id:str / changes:dict)"
                continue
            events.append(obj)
        return events, corrupt_lines, reasons

    def load_history(self) -> List[Dict[str, Any]]:
        if not self.history_path.exists():
            return []
        events, corrupt_lines, reasons = self._parse_history_bytes_tolerant(self.history_path.read_bytes())
        if corrupt_lines:
            first_line = corrupt_lines[0]
            raise RecmanError(
                f"history.jsonl 第 {first_line} 行损坏（{reasons.get(first_line, '格式无效')}）",
                code="HISTORY_CORRUPT",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                recommended_action="rebuild --salvage",
                details={
                    "history_path": str(self.history_path),
                    "corrupt_line": first_line,
                    "corrupt_lines": corrupt_lines,
                    "parse_error": reasons.get(first_line, ""),
                },
            )
        return events

    def _ensure_wal_synced(self, reg: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Block mutations if history.jsonl is corrupted or ahead of registry.json (interrupted WAL commit)."""
        events = self.load_history()
        tail_tx = events[-1]["tx_id"] if events else None
        if "last_tx_id" in reg:
            if reg.get("last_tx_id") != tail_tx:
                raise RecmanError(
                    f"检测到账本与事务日志未同步（registry.last_tx_id={reg.get('last_tx_id')} vs history 尾部={tail_tx}），"
                    f"可能上次写入在落盘中途中断；已阻止写入以防丢失历史事务",
                    code="LEDGER_OUT_OF_SYNC",
                    exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                    recommended_action="rebuild",
                    details={"registry_last_tx_id": reg.get("last_tx_id"), "history_tail_tx_id": tail_tx},
                )
        else:
            # Backward compatibility for v0.4.0/v0.5.0 registries that do not yet carry last_tx_id
            rebuilt_records, rebuilt_next_seq, _ = self._replay_events(events)
            if reg.get("records") != rebuilt_records or int(reg.get("next_seq", 1)) != rebuilt_next_seq:
                raise RecmanError(
                    "检测到历史账本 registry.json 与 history.jsonl 重放状态不一致，已阻止写入以防覆盖未同步事务",
                    code="LEDGER_OUT_OF_SYNC",
                    exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                    recommended_action="rebuild",
                    details={
                        "registry_records": len(reg.get("records", {})),
                        "replayed_records": len(rebuilt_records),
                        "history_tail_tx_id": tail_tx,
                    },
                )
        return events

    def next_tx_id(self, events: Optional[List[Dict[str, Any]]] = None) -> str:
        ev = self.load_history() if events is None else events
        max_n = 0
        for item in ev:
            tx = str(item.get("tx_id", ""))
            m = re.match(r"^TX-(\d+)$", tx)
            if m:
                max_n = max(max_n, int(m.group(1)))
        return f"TX-{max_n + 1:04d}"

    def allocate_file_id(self, reg: Dict[str, Any], prefix: str = "REC") -> str:
        seq = int(reg.get("next_seq", 1))
        while True:
            cand = f"{prefix}-{seq:04d}"
            seq += 1
            if cand not in reg["records"]:
                reg["next_seq"] = seq
                return cand

    def resolve_file_id(self, reg: Dict[str, Any], target: str) -> str:
        """Accept either an exact file_id (e.g. REC-0001) OR a registered rel_path (dot-path & NFC safe)."""
        raw = target.strip()
        if raw in reg["records"]:
            return raw

        cand_paths = set()
        lex_norm = strip_leading_dot_slash(raw)
        if lex_norm:
            cand_paths.add(lex_norm)
        try:
            rel_posix = normalize_rel_path(self.root, Path(raw))
            cand_paths.add(rel_posix)
        except RecmanError:
            pass
        cand_paths_nfc = {nfc_norm(p) for p in cand_paths}

        def _matches_path(rec_rp: str) -> bool:
            return rec_rp in cand_paths or nfc_norm(rec_rp) in cand_paths_nfc

        active_matches = [
            fid
            for fid, rec in sorted(reg["records"].items())
            if rec.get("status", "active") == "active" and _matches_path(rec.get("rel_path", ""))
        ]
        if len(active_matches) == 1:
            return active_matches[0]
        if len(active_matches) > 1:
            raise RecmanError(
                f"路径 '{target}' 匹配到多个活动条目 {active_matches}，请直接指定 file_id",
                code="AMBIGUOUS_TARGET",
                exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                details={"target": target, "matches": active_matches},
            )

        archived_matches = [
            fid
            for fid, rec in sorted(reg["records"].items())
            if rec.get("status", "active") != "active" and _matches_path(rec.get("rel_path", ""))
        ]
        if len(archived_matches) == 1:
            return archived_matches[0]
        if len(archived_matches) > 1:
            raise RecmanError(
                f"路径 '{target}' 匹配到多个已归档条目 {archived_matches}，请直接指定 file_id",
                code="AMBIGUOUS_TARGET",
                exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                details={"target": target, "matches": archived_matches},
            )

        raise RecmanError(
            f"未找到匹配的 file_id 或已登记路径: {target}",
            code="NOT_FOUND",
            exit_code=EXIT_CODES["NOT_FOUND"],
            recommended_action="list",
            details={"target": target},
        )

    def commit_transaction(
        self,
        reg: Dict[str, Any],
        action: str,
        summary: str,
        changes: Dict[str, Dict[str, Any]],
        before_next_seq: int,
        reversible: bool = True,
        extra: Optional[Dict[str, Any]] = None,
        events_cache: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        tx_id = self.next_tx_id(events_cache)
        event: Dict[str, Any] = {
            "tx_id": tx_id,
            "timestamp": utc_now_iso(),
            "action": action,
            "summary": summary,
            "targets": sorted(changes.keys()),
            "reversible": reversible,
            "before_next_seq": before_next_seq,
            "after_next_seq": int(reg["next_seq"]),
            "changes": changes,
        }
        if extra:
            event.update(extra)
        reg["last_tx_id"] = tx_id
        reg["tool_version"] = __version__
        # WAL order: append durable event to history.jsonl FIRST, then atomically save registry.json
        append_jsonl_line(self.history_path, event)
        self.save_registry(reg)
        return event

    def _check_supersedes_cycle(
        self, reg: Dict[str, Any], file_id: str, supersedes: Optional[str]
    ) -> None:
        if not supersedes:
            return
        if supersedes == file_id:
            raise RecmanError(
                f"版本替代关系不能指向自身: {file_id}",
                code="CYCLE_DETECTED",
                exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                details={"file_id": file_id, "supersedes": supersedes},
            )
        if supersedes not in reg["records"]:
            raise RecmanError(
                f"被替代的旧版本 file_id 不存在: {supersedes}",
                code="NOT_FOUND",
                exit_code=EXIT_CODES["NOT_FOUND"],
                details={"supersedes": supersedes},
            )
        cur = supersedes
        visited = {file_id}
        while cur:
            if cur in visited:
                raise RecmanError(
                    f"检测到循环版本替代链: {file_id} -> {supersedes}",
                    code="CYCLE_DETECTED",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    details={"file_id": file_id, "supersedes": supersedes},
                )
            visited.add(cur)
            rec = reg["records"].get(cur)
            cur = rec.get("supersedes") if rec else None

    def scan_filesystem(
        self, extra_ignores: Optional[Sequence[str]] = None
    ) -> Dict[str, Any]:
        """Read-only scan of root directory; computes SHA-256 and classifies state cleanly."""
        if not self.root.exists() or not self.root.is_dir():
            raise RecmanError(
                f"受管根目录不存在或不是目录: {self.root}",
                code="ROOT_NOT_FOUND",
                exit_code=EXIT_CODES["NOT_FOUND"],
                details={"root": str(self.root)},
            )

        patterns = list(DEFAULT_IGNORES)
        if extra_ignores:
            patterns.extend(extra_ignores)

        try:
            state_rel = self.state_dir.relative_to(self.root).as_posix()
            patterns.extend([state_rel, state_rel + "/*"])
        except ValueError:
            pass

        files_on_disk: Dict[str, Dict[str, Any]] = {}
        warnings: List[Dict[str, str]] = []

        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            cur_dir = Path(dirpath)
            rel_dir = cur_dir.relative_to(self.root).as_posix()
            if rel_dir == ".":
                rel_dir = ""

            kept_dirs = []
            for d in sorted(dirnames):
                rel_sub = f"{rel_dir}/{d}" if rel_dir else d
                full_sub = cur_dir / d
                if should_ignore(rel_sub, d, patterns):
                    continue
                if full_sub.is_symlink():
                    warnings.append(
                        {"path": rel_sub, "type": "symlink_dir_skipped", "message": "跳过符号链接目录以防循环或越界"}
                    )
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                rel_posix = f"{rel_dir}/{fname}" if rel_dir else fname
                if should_ignore(rel_posix, fname, patterns):
                    continue
                full_path = cur_dir / fname
                if full_path.is_symlink():
                    warnings.append(
                        {"path": rel_posix, "type": "symlink_file_skipped", "message": "跳过符号链接文件以保持只读边界安全"}
                    )
                    continue
                try:
                    digest, size = sha256_file(full_path)
                    st = full_path.stat()
                    mtime_utc = dt.datetime.fromtimestamp(
                        st.st_mtime, tz=dt.timezone.utc
                    ).strftime("%Y-%m-%dT%H:%M:%SZ")
                    files_on_disk[rel_posix] = {
                        "rel_path": rel_posix,
                        "sha256": digest,
                        "sha256_12": digest[:12],
                        "size_bytes": size,
                        "mtime_utc": mtime_utc,
                    }
                except OSError as exc:
                    warnings.append(
                        {"path": rel_posix, "type": "read_error", "message": str(exc)}
                    )

        reg = self.load_registry() if self.exists() else {"records": {}}
        records: Dict[str, Dict[str, Any]] = reg.get("records", {})
        superseded_by_map = build_superseded_by_map(records)

        hash_to_disk_paths: Dict[str, List[str]] = {}
        empty_files: List[str] = []
        for rp, info in files_on_disk.items():
            if info["size_bytes"] == 0:
                empty_files.append(rp)
            else:
                hash_to_disk_paths.setdefault(info["sha256"], []).append(rp)

        tracked_paths = set()
        moved_candidate_paths = set()
        ok_items: List[Dict[str, Any]] = []
        modified_items: List[Dict[str, Any]] = []
        moved_items: List[Dict[str, Any]] = []
        missing_items: List[Dict[str, Any]] = []
        archived_items: List[Dict[str, Any]] = []

        nfc_to_disk_paths: Dict[str, List[str]] = {}
        for rp_disk in files_on_disk:
            nfc_to_disk_paths.setdefault(nfc_norm(rp_disk), []).append(rp_disk)

        def _match_disk_path(recorded_rp: str) -> Optional[str]:
            if recorded_rp in files_on_disk:
                return recorded_rp
            nfc_cands = nfc_to_disk_paths.get(nfc_norm(recorded_rp), [])
            if len(nfc_cands) == 1:
                return nfc_cands[0]
            return None

        active_tracked_paths = set()
        for rec in records.values():
            if rec.get("status", "active") == "active":
                active_tracked_paths.add(rec["rel_path"])
                matched_act = _match_disk_path(rec["rel_path"])
                if matched_act is not None:
                    active_tracked_paths.add(matched_act)

        for fid, rec in sorted(records.items()):
            rp = rec["rel_path"]
            status = rec.get("status", "active")
            sup_by = superseded_by_map.get(fid, [])
            disk_rp = _match_disk_path(rp)
            if status == "archived":
                archived_items.append(
                    {
                        "file_id": fid,
                        "rel_path": rp,
                        "title": rec["title"],
                        "version": rec["version"],
                        "sha256": rec["sha256"],
                        "sha256_12": rec["sha256"][:12],
                        "exists_on_disk": disk_rp is not None,
                        "superseded_by": sup_by,
                    }
                )
                if disk_rp is not None:
                    tracked_paths.add(disk_rp)
                continue

            if disk_rp is not None:
                tracked_paths.add(disk_rp)
                disk_info = files_on_disk[disk_rp]
                if disk_info["sha256"] == rec["sha256"]:
                    ok_items.append(
                        {
                            "file_id": fid,
                            "rel_path": rp,
                            "title": rec["title"],
                            "version": rec["version"],
                            "sha256": rec["sha256"],
                            "sha256_12": rec["sha256"][:12],
                            "superseded_by": sup_by,
                        }
                    )
                else:
                    modified_items.append(
                        {
                            "file_id": fid,
                            "rel_path": rp,
                            "title": rec["title"],
                            "version": rec["version"],
                            "recorded_sha256": rec["sha256"],
                            "recorded_sha256_12": rec["sha256"][:12],
                            "disk_sha256": disk_info["sha256"],
                            "disk_sha256_12": disk_info["sha256"][:12],
                            "disk_size_bytes": disk_info["size_bytes"],
                            "superseded_by": sup_by,
                        }
                    )
            else:
                cand_paths = []
                if rec.get("size_bytes", 0) > 0:
                    cand_paths = [
                        p
                        for p in hash_to_disk_paths.get(rec["sha256"], [])
                        if p not in active_tracked_paths
                    ]
                if cand_paths:
                    moved_candidate_paths.update(cand_paths)
                    moved_items.append(
                        {
                            "file_id": fid,
                            "old_rel_path": rp,
                            "candidate_paths": cand_paths,
                            "title": rec["title"],
                            "version": rec["version"],
                            "sha256": rec["sha256"],
                            "sha256_12": rec["sha256"][:12],
                            "superseded_by": sup_by,
                        }
                    )
                else:
                    missing_items.append(
                        {
                            "file_id": fid,
                            "rel_path": rp,
                            "title": rec["title"],
                            "version": rec["version"],
                            "sha256": rec["sha256"],
                            "sha256_12": rec["sha256"][:12],
                            "superseded_by": sup_by,
                        }
                    )

        # Exclude exact move-candidate paths from untracked so automated Agents do not re-register moved files
        untracked_items = [
            info
            for rp, info in sorted(files_on_disk.items())
            if rp not in tracked_paths and rp not in moved_candidate_paths
        ]

        path_to_fids: Dict[str, List[str]] = {}
        for fid, rec in records.items():
            path_to_fids.setdefault(rec["rel_path"], []).append(fid)

        duplicate_groups: List[Dict[str, Any]] = []
        for digest, paths in sorted(hash_to_disk_paths.items()):
            if len(paths) >= 2:
                duplicate_groups.append(
                    {
                        "sha256": digest,
                        "sha256_12": digest[:12],
                        "size_bytes": files_on_disk[paths[0]]["size_bytes"],
                        "files": [
                            {
                                "rel_path": p,
                                "registered_ids": sorted(path_to_fids.get(p, [])),
                            }
                            for p in sorted(paths)
                        ],
                    }
                )

        return {
            "scanned_at": utc_now_iso(),
            "root": str(self.root),
            "total_disk_files": len(files_on_disk),
            "summary": {
                "ok": len(ok_items),
                "modified": len(modified_items),
                "moved": len(moved_items),
                "moved_candidates": len(moved_candidate_paths),
                "missing": len(missing_items),
                "archived": len(archived_items),
                "untracked": len(untracked_items),
                "duplicate_groups": len(duplicate_groups),
                "empty_files": len(empty_files),
                "warnings": len(warnings),
            },
            "ok": ok_items,
            "modified": modified_items,
            "moved": moved_items,
            "missing": missing_items,
            "archived": archived_items,
            "untracked": untracked_items,
            "duplicate_groups": duplicate_groups,
            "empty_files": sorted(empty_files),
            "warnings": warnings,
        }

    def register(
        self,
        rel_or_path: str,
        title: str,
        record_date: Optional[str] = None,
        version: Optional[str] = None,
        category: str = "general",
        note: str = "",
        file_id: Optional[str] = None,
        cite_keys: Optional[Sequence[str]] = None,
        evidence_ids: Optional[Sequence[str]] = None,
        supersedes: Optional[str] = None,
        allow_duplicate: bool = False,
        idempotent: bool = False,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            before_next_seq = int(reg["next_seq"])

            title = validate_non_empty(title, "标题(title)")
            explicit_date = validate_date(record_date) if record_date is not None else None
            eff_date = explicit_date if explicit_date is not None else today_local_iso()
            explicit_ver = validate_non_empty(version, "版本号(version)") if version is not None else None
            eff_ver = explicit_ver if explicit_ver is not None else "v1.0"
            category = (category or "general").strip() or "general"
            cites = sorted({c.strip() for c in (cite_keys or []) if c.strip()})
            evids = sorted({e.strip() for e in (evidence_ids or []) if e.strip()})

            rel_posix = normalize_rel_path(self.root, Path(rel_or_path))
            full_path = self.root / rel_posix
            if not full_path.exists():
                raise RecmanError(
                    f"目标文件不存在: {rel_posix}",
                    code="FILE_NOT_FOUND",
                    exit_code=EXIT_CODES["NOT_FOUND"],
                    details={"rel_path": rel_posix},
                )
            if full_path.is_dir():
                raise RecmanError(
                    f"目标是目录而非文件: {rel_posix}",
                    code="VALIDATION_ERROR",
                    exit_code=1,
                    details={"rel_path": rel_posix},
                )
            if full_path.is_symlink():
                raise RecmanError(
                    f"不支持登记符号链接文件: {rel_posix}",
                    code="SYMLINK_REJECTED",
                    exit_code=1,
                    details={"rel_path": rel_posix},
                )

            digest, size = sha256_file(full_path)

            for existing_id, existing in reg["records"].items():
                if existing["rel_path"] == rel_posix and existing.get("status", "active") == "active":
                    if idempotent:
                        resolved_sup_req = (
                            self.resolve_file_id(reg, supersedes)
                            if (supersedes is not None and supersedes.strip())
                            else None
                        )
                        conflicts: Dict[str, Any] = {}
                        if existing["sha256"] != digest:
                            conflicts["sha256"] = {"existing": existing["sha256"], "disk": digest}
                        if existing["title"] != title:
                            conflicts["title"] = {"existing": existing["title"], "requested": title}
                        if explicit_date is not None and existing["record_date"] != explicit_date:
                            conflicts["record_date"] = {"existing": existing["record_date"], "requested": explicit_date}
                        if explicit_ver is not None and existing["version"] != explicit_ver:
                            conflicts["version"] = {"existing": existing["version"], "requested": explicit_ver}
                        if existing.get("category", "general") != category:
                            conflicts["category"] = {"existing": existing.get("category"), "requested": category}
                        if file_id is not None and existing_id != validate_file_id(file_id):
                            conflicts["file_id"] = {"existing": existing_id, "requested": file_id}
                        if resolved_sup_req is not None and existing.get("supersedes") != resolved_sup_req:
                            conflicts["supersedes"] = {"existing": existing.get("supersedes"), "requested": resolved_sup_req}
                        if not set(cites).issubset(set(existing.get("cite_keys", []))):
                            conflicts["cite_keys"] = {"existing": existing.get("cite_keys", []), "requested": cites}
                        if not set(evids).issubset(set(existing.get("evidence_ids", []))):
                            conflicts["evidence_ids"] = {"existing": existing.get("evidence_ids", []), "requested": evids}

                        if not conflicts:
                            sup_map = build_superseded_by_map(reg["records"])
                            return decorate_record(existing, sup_map), None, False
                        raise RecmanError(
                            f"幂等登记冲突：{rel_posix} 已登记为 {existing_id}，但字段或文件内容与请求不一致",
                            code="IDEMPOTENCY_CONFLICT",
                            exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                            recommended_action=f"revise {existing_id} 或 update {existing_id}",
                            details={"existing_file_id": existing_id, "rel_path": rel_posix, "conflicts": conflicts},
                        )

                    raise RecmanError(
                        f"该路径已登记为 {existing_id} ({existing['version']})；如需更新版本请使用 revise，如需改元数据请使用 update",
                        code="ALREADY_REGISTERED",
                        exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                        recommended_action=f"revise {existing_id} --ver <新版本> | update {existing_id} | register --idempotent",
                        details={
                            "existing_file_id": existing_id,
                            "rel_path": rel_posix,
                            "existing_version": existing["version"],
                            "existing_sha256": existing["sha256"],
                            "disk_sha256": digest,
                        },
                    )

            st = full_path.stat()
            mtime_utc = dt.datetime.fromtimestamp(
                st.st_mtime, tz=dt.timezone.utc
            ).strftime("%Y-%m-%dT%H:%M:%SZ")

            if size > 0 and not allow_duplicate:
                dup_records = [
                    {"file_id": eid, "rel_path": erec["rel_path"], "version": erec["version"]}
                    for eid, erec in reg["records"].items()
                    if erec["sha256"] == digest and erec.get("status", "active") == "active"
                ]
                if dup_records:
                    dup_desc = ", ".join(f"{d['file_id']} ({d['rel_path']})" for d in dup_records)
                    raise RecmanError(
                        f"检测到完全相同的内容指纹({digest[:12]})已登记于: {dup_desc}。"
                        f"若为文件改名请使用 relocate；若确需登记重复副本请附加 --allow-duplicate",
                        code="DUPLICATE_CONTENT",
                        exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                        recommended_action=f"relocate {dup_records[0]['file_id']} {rel_posix} | register --allow-duplicate",
                        details={"sha256": digest, "rel_path": rel_posix, "duplicate_records": dup_records},
                    )

            if file_id is not None:
                fid = validate_file_id(file_id)
                if fid in reg["records"]:
                    raise RecmanError(
                        f"指定的 file_id 已存在: {fid}",
                        code="ALREADY_EXISTS",
                        exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                        details={"file_id": fid},
                    )
            else:
                fid = self.allocate_file_id(reg)

            resolved_supersedes = None
            if supersedes is not None and supersedes.strip():
                resolved_supersedes = self.resolve_file_id(reg, supersedes)
                self._check_supersedes_cycle(reg, fid, resolved_supersedes)

            now = utc_now_iso()
            rec = {
                "file_id": fid,
                "rel_path": rel_posix,
                "title": title,
                "record_date": eff_date,
                "version": eff_ver,
                "category": category,
                "status": "active",
                "sha256": digest,
                "size_bytes": size,
                "mtime_utc": mtime_utc,
                "note": note.strip(),
                "cite_keys": cites,
                "evidence_ids": evids,
                "supersedes": resolved_supersedes,
                "registered_at": now,
                "updated_at": now,
                "revisions": [
                    {
                        "rev_no": 1,
                        "version": eff_ver,
                        "record_date": eff_date,
                        "rel_path": rel_posix,
                        "sha256": digest,
                        "size_bytes": size,
                        "note": note.strip(),
                        "timestamp": now,
                    }
                ],
            }
            reg["records"][fid] = rec
            event = self.commit_transaction(
                reg=reg,
                action="register",
                summary=f"登记 {fid} [{eff_ver}] {title} -> {rel_posix}",
                changes={fid: {"before": None, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            sup_map = build_superseded_by_map(reg["records"])
            return decorate_record(rec, sup_map), event, True

    def revise(
        self,
        target: str,
        version: str,
        record_date: Optional[str] = None,
        note: str = "",
        title: Optional[str] = None,
        force_same_hash: bool = False,
        idempotent: bool = False,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            before_next_seq = int(reg["next_seq"])
            file_id = self.resolve_file_id(reg, target)

            rec = reg["records"][file_id]
            if rec.get("status", "active") != "active":
                raise RecmanError(
                    f"{file_id} 当前处于归档(archived)状态，禁止直接修订；请先执行 restore 恢复后再 revise",
                    code="STATUS_CONFLICT",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action=f"restore {file_id}",
                    details={"file_id": file_id, "status": rec.get("status")},
                )
            before = copy.deepcopy(rec)
            full_path = self.root / rec["rel_path"]
            if not full_path.exists() or not full_path.is_file():
                raise RecmanError(
                    f"文件当前不在原路径: {rec['rel_path']}（若已移动请先运行 relocate）",
                    code="FILE_NOT_FOUND",
                    exit_code=EXIT_CODES["NOT_FOUND"],
                    recommended_action=f"scan | relocate {file_id} <new_path>",
                    details={"file_id": file_id, "rel_path": rec["rel_path"]},
                )

            version = validate_non_empty(version, "版本号(version)")
            explicit_date = validate_date(record_date) if record_date is not None else None
            new_date = explicit_date if explicit_date is not None else today_local_iso()
            new_title = validate_non_empty(title, "标题(title)") if title is not None else None
            digest, size = sha256_file(full_path)

            if digest == rec["sha256"] and not force_same_hash:
                if idempotent and rec["version"] == version:
                    if (new_title is None or rec["title"] == new_title) and (
                        explicit_date is None or rec["record_date"] == explicit_date
                    ):
                        sup_map = build_superseded_by_map(reg["records"])
                        return decorate_record(rec, sup_map), None, False
                    raise RecmanError(
                        f"幂等修订冲突：{file_id} 已处于版本 {version} 且内容一致，但标题或日期与请求不一致",
                        code="IDEMPOTENCY_CONFLICT",
                        exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                        details={"file_id": file_id, "existing_version": rec["version"]},
                    )
                raise RecmanError(
                    f"文件内容指纹未变化({digest[:12]})。如仅修改标题/备注请用 update，若确需登记新版本标签请附加 --force-same-hash",
                    code="NO_CHANGE",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action=f"update {file_id} | revise {file_id} --ver {version} --force-same-hash",
                    details={"file_id": file_id, "sha256": digest, "current_version": rec["version"]},
                )

            st = full_path.stat()
            mtime_utc = dt.datetime.fromtimestamp(
                st.st_mtime, tz=dt.timezone.utc
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            now = utc_now_iso()

            if new_title is not None:
                rec["title"] = new_title
            rec["version"] = version
            rec["record_date"] = new_date
            rec["sha256"] = digest
            rec["size_bytes"] = size
            rec["mtime_utc"] = mtime_utc
            if note:
                rec["note"] = note.strip()
            rec["updated_at"] = now
            rev_no = len(rec.get("revisions", [])) + 1
            rec.setdefault("revisions", []).append(
                {
                    "rev_no": rev_no,
                    "version": version,
                    "record_date": new_date,
                    "rel_path": rec["rel_path"],
                    "sha256": digest,
                    "size_bytes": size,
                    "note": note.strip(),
                    "timestamp": now,
                }
            )

            event = self.commit_transaction(
                reg=reg,
                action="revise",
                summary=f"修订 {file_id} {before['version']} -> {version} (sha256 {before['sha256'][:8]} -> {digest[:8]})",
                changes={file_id: {"before": before, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            sup_map = build_superseded_by_map(reg["records"])
            return decorate_record(rec, sup_map), event, True

    def update_metadata(
        self,
        target: str,
        title: Optional[str] = None,
        record_date: Optional[str] = None,
        version: Optional[str] = None,
        category: Optional[str] = None,
        note: Optional[str] = None,
        supersedes: Optional[str] = None,
        clear_supersedes: bool = False,
        idempotent: bool = False,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            before_next_seq = int(reg["next_seq"])
            file_id = self.resolve_file_id(reg, target)

            rec = reg["records"][file_id]
            before = copy.deepcopy(rec)
            requested_any = False
            changed_fields: List[str] = []

            if title is not None:
                requested_any = True
                val = validate_non_empty(title, "标题(title)")
                if val != rec.get("title"):
                    rec["title"] = val
                    changed_fields.append("title")
            if record_date is not None:
                requested_any = True
                val = validate_date(record_date)
                if val != rec.get("record_date"):
                    rec["record_date"] = val
                    changed_fields.append("record_date")
            if version is not None:
                requested_any = True
                val = validate_non_empty(version, "版本号(version)")
                if val != rec.get("version"):
                    rec["version"] = val
                    changed_fields.append("version")
            if category is not None:
                requested_any = True
                val = validate_non_empty(category, "分类(category)")
                if val != rec.get("category"):
                    rec["category"] = val
                    changed_fields.append("category")
            if note is not None:
                requested_any = True
                val = note.strip()
                if val != rec.get("note", ""):
                    rec["note"] = val
                    changed_fields.append("note")
            if clear_supersedes:
                requested_any = True
                if rec.get("supersedes") is not None:
                    rec["supersedes"] = None
                    changed_fields.append("supersedes")
            elif supersedes is not None:
                requested_any = True
                sup_fid = self.resolve_file_id(reg, supersedes)
                self._check_supersedes_cycle(reg, file_id, sup_fid)
                if rec.get("supersedes") != sup_fid:
                    rec["supersedes"] = sup_fid
                    changed_fields.append("supersedes")

            if not requested_any:
                raise RecmanError(
                    "未指定任何要更新的字段",
                    code="VALIDATION_ERROR",
                    exit_code=1,
                    details={"file_id": file_id},
                )

            # Also check if latest revision snapshot is out-of-sync with top-level metadata
            revs = rec.get("revisions")
            rev_synced = False
            if revs:
                latest = revs[-1]
                if record_date is not None and latest.get("record_date") != rec["record_date"]:
                    latest["record_date"] = rec["record_date"]
                    rev_synced = True
                if version is not None and latest.get("version") != rec["version"]:
                    latest["version"] = rec["version"]
                    rev_synced = True
                if note is not None and latest.get("note", "") != rec.get("note", ""):
                    latest["note"] = rec["note"]
                    rev_synced = True

            if not changed_fields and not rev_synced:
                if idempotent:
                    sup_map = build_superseded_by_map(reg["records"])
                    return decorate_record(before, sup_map), None, False
                raise RecmanError(
                    f"元数据未发生实际变化，已阻止写入空事务 ({file_id})",
                    code="NO_CHANGE",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action="如需安全重试请附加 --idempotent",
                    details={"file_id": file_id},
                )

            rec["updated_at"] = utc_now_iso()
            event = self.commit_transaction(
                reg=reg,
                action="update",
                summary=f"更新元数据 {file_id} ({', '.join(changed_fields or ['revision_sync'])})",
                changes={file_id: {"before": before, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            sup_map = build_superseded_by_map(reg["records"])
            return decorate_record(rec, sup_map), event, True

    def relocate(
        self,
        target: str,
        new_path: str,
        accept_hash_change: bool = False,
        idempotent: bool = False,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            before_next_seq = int(reg["next_seq"])
            rel_posix = normalize_rel_path(self.root, Path(new_path))

            # If idempotent retry passes old_path after it already moved to new_path, fall back to resolving new_path
            try:
                file_id = self.resolve_file_id(reg, target)
            except RecmanError:
                if idempotent:
                    file_id = self.resolve_file_id(reg, rel_posix)
                else:
                    raise

            rec = reg["records"][file_id]
            full_path = self.root / rel_posix
            if not full_path.exists() or not full_path.is_file():
                raise RecmanError(
                    f"新路径文件不存在: {rel_posix}",
                    code="FILE_NOT_FOUND",
                    exit_code=EXIT_CODES["NOT_FOUND"],
                    details={"new_path": rel_posix},
                )
            if full_path.is_symlink():
                raise RecmanError(
                    f"新路径不支持符号链接: {rel_posix}",
                    code="SYMLINK_REJECTED",
                    exit_code=1,
                    details={"new_path": rel_posix},
                )

            digest, size = sha256_file(full_path)

            if rec["rel_path"] == rel_posix and digest == rec["sha256"]:
                if idempotent:
                    sup_map = build_superseded_by_map(reg["records"])
                    return decorate_record(rec, sup_map), None, False
                raise RecmanError(
                    f"{file_id} 当前已位于路径 {rel_posix} 且内容未变化",
                    code="NO_CHANGE",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action="如需安全重试请附加 --idempotent",
                    details={"file_id": file_id, "rel_path": rel_posix},
                )

            for eid, erec in reg["records"].items():
                if eid != file_id and erec["rel_path"] == rel_posix and erec.get("status", "active") == "active":
                    raise RecmanError(
                        f"新路径已被 {eid} 占用: {rel_posix}",
                        code="PATH_OCCUPIED",
                        exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                        details={"occupied_by": eid, "new_path": rel_posix},
                    )

            if digest != rec["sha256"] and not accept_hash_change:
                raise RecmanError(
                    f"新路径文件内容与原记录不一致({rec['sha256'][:12]} vs {digest[:12]})；"
                    f"如确认移动同时修改了内容，请附加 --accept-hash-change",
                    code="HASH_MISMATCH",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action=f"relocate {file_id} {rel_posix} --accept-hash-change",
                    details={"file_id": file_id, "recorded_sha256": rec["sha256"], "disk_sha256": digest},
                )

            before = copy.deepcopy(rec)
            now = utc_now_iso()
            old_path = rec["rel_path"]
            rec["rel_path"] = rel_posix
            rec["updated_at"] = now
            if digest != rec["sha256"]:
                rec["sha256"] = digest
                rec["size_bytes"] = size
                rev_no = len(rec.get("revisions", [])) + 1
                rec.setdefault("revisions", []).append(
                    {
                        "rev_no": rev_no,
                        "version": rec["version"],
                        "record_date": rec["record_date"],
                        "rel_path": rel_posix,
                        "sha256": digest,
                        "size_bytes": size,
                        "note": f"relocated from {old_path} with content update",
                        "timestamp": now,
                    }
                )
            elif rec.get("revisions"):
                rec["revisions"][-1]["rel_path"] = rel_posix

            event = self.commit_transaction(
                reg=reg,
                action="relocate",
                summary=f"更新路径 {file_id}: {old_path} -> {rel_posix}",
                changes={file_id: {"before": before, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            sup_map = build_superseded_by_map(reg["records"])
            return decorate_record(rec, sup_map), event, True

    def link(
        self,
        target: str,
        cite_keys: Optional[Sequence[str]] = None,
        evidence_ids: Optional[Sequence[str]] = None,
        remove: bool = False,
        idempotent: bool = False,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            before_next_seq = int(reg["next_seq"])
            file_id = self.resolve_file_id(reg, target)

            rec = reg["records"][file_id]
            before = copy.deepcopy(rec)

            c_set = set(rec.get("cite_keys", []))
            e_set = set(rec.get("evidence_ids", []))
            c_in = {c.strip() for c in (cite_keys or []) if c.strip()}
            e_in = {e.strip() for e in (evidence_ids or []) if e.strip()}
            if not c_in and not e_in:
                raise RecmanError(
                    "请至少提供一个 --cite 或 --evidence 关联标识",
                    code="VALIDATION_ERROR",
                    exit_code=1,
                    details={"file_id": file_id},
                )

            if remove:
                c_set -= c_in
                e_set -= e_in
                action = "unlink"
                verb = "解除关联"
            else:
                c_set |= c_in
                e_set |= e_in
                action = "link"
                verb = "添加关联"

            new_cites = sorted(c_set)
            new_evids = sorted(e_set)

            if new_cites == before.get("cite_keys", []) and new_evids == before.get("evidence_ids", []):
                if idempotent:
                    sup_map = build_superseded_by_map(reg["records"])
                    return decorate_record(before, sup_map), None, False
                reason = "待移除的关联均不存在" if remove else "请求的关联均已存在"
                raise RecmanError(
                    f"关联集合未发生任何变化（{reason}）",
                    code="NO_CHANGE",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action="如需安全重试请附加 --idempotent",
                    details={
                        "file_id": file_id,
                        "action": action,
                        "existing_cite_keys": before.get("cite_keys", []),
                        "existing_evidence_ids": before.get("evidence_ids", []),
                    },
                )

            rec["cite_keys"] = new_cites
            rec["evidence_ids"] = new_evids
            rec["updated_at"] = utc_now_iso()

            event = self.commit_transaction(
                reg=reg,
                action=action,
                summary=f"{verb} {file_id}: cite={sorted(c_in)} evidence={sorted(e_in)}",
                changes={file_id: {"before": before, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            sup_map = build_superseded_by_map(reg["records"])
            return decorate_record(rec, sup_map), event, True

    def set_status(
        self, target: str, new_status: str, idempotent: bool = False
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            before_next_seq = int(reg["next_seq"])
            file_id = self.resolve_file_id(reg, target)
            rec = reg["records"][file_id]
            if rec.get("status", "active") == new_status:
                if idempotent:
                    sup_map = build_superseded_by_map(reg["records"])
                    return decorate_record(rec, sup_map), None, False
                raise RecmanError(
                    f"{file_id} 当前已是 {new_status} 状态",
                    code="STATUS_CONFLICT",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action="如需安全重试请附加 --idempotent",
                    details={"file_id": file_id, "current_status": new_status},
                )
            if new_status == "active":
                rp = rec["rel_path"]
                for eid, erec in reg["records"].items():
                    if eid != file_id and erec.get("status", "active") == "active" and erec["rel_path"] == rp:
                        raise RecmanError(
                            f"无法恢复 {file_id}：路径 {rp} 当前已被活动条目 {eid} 占用（请先归档 {eid} 或使用 relocate 迁移路径）",
                            code="PATH_OCCUPIED",
                            exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                            details={"file_id": file_id, "occupied_by": eid, "rel_path": rp},
                        )
            before = copy.deepcopy(rec)
            rec["status"] = new_status
            rec["updated_at"] = utc_now_iso()
            action = "archive" if new_status == "archived" else "restore"
            event = self.commit_transaction(
                reg=reg,
                action=action,
                summary=f"{'归档' if action == 'archive' else '恢复'} {file_id}",
                changes={file_id: {"before": before, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            sup_map = build_superseded_by_map(reg["records"])
            return decorate_record(rec, sup_map), event, True

    def show_record(self, target: str) -> Dict[str, Any]:
        """Return full record details with live disk sync status and superseded_by lineage."""
        reg = self.load_registry()
        file_id = self.resolve_file_id(reg, target)
        sup_map = build_superseded_by_map(reg["records"])
        rec = decorate_record(reg["records"][file_id], sup_map)

        full_path = self.root / rec["rel_path"]
        if not full_path.exists() and not full_path.is_symlink():
            target_nfc = nfc_norm(rec["rel_path"])
            parent_rel = Path(rec["rel_path"]).parent
            parent_dir = self.root if str(parent_rel) == "." else (self.root / parent_rel)
            if parent_dir.exists() and parent_dir.is_dir():
                matches = [
                    p
                    for p in parent_dir.iterdir()
                    if p.is_file()
                    and not p.is_symlink()
                    and nfc_norm(p.relative_to(self.root).as_posix()) == target_nfc
                ]
                if len(matches) == 1:
                    full_path = matches[0]

        if rec.get("status", "active") == "archived":
            sync_status = "archived"
        elif full_path.exists() and full_path.is_file() and not full_path.is_symlink():
            try:
                digest, _ = sha256_file(full_path)
                sync_status = "ok" if digest == rec["sha256"] else "modified_on_disk"
            except OSError:
                sync_status = "read_error"
        else:
            sync_status = "missing_or_moved"
        rec["sync_status"] = sync_status
        return rec

    def register_batch_csv(
        self, csv_path: Path, allow_duplicate: bool = False, dry_run: bool = False
    ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], bool]:
        """Atomically register multiple records from a CSV file (with --dry-run preflight)."""
        if not csv_path.exists():
            raise RecmanError(
                f"批量登记表不存在: {csv_path}",
                code="FILE_NOT_FOUND",
                exit_code=EXIT_CODES["NOT_FOUND"],
                details={"csv_file": str(csv_path)},
            )

        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            before_next_seq = int(reg["next_seq"])
            work_reg = copy.deepcopy(reg)

            try:
                raw_text = csv_path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError as exc:
                raise RecmanError(
                    f"批量登记表不是有效的 UTF-8 编码文件: {csv_path} ({exc})",
                    code="ENCODING_ERROR",
                    exit_code=1,
                    recommended_action="请将 CSV 另存为 UTF-8（或 UTF-8 with BOM）编码后重试",
                    details={"csv_file": str(csv_path), "decode_error": str(exc)},
                ) from exc
            reader = csv.DictReader(io.StringIO(raw_text))
            required_cols = {"rel_path", "title", "record_date", "version"}
            if not reader.fieldnames or not required_cols.issubset(set(reader.fieldnames)):
                raise RecmanError(
                    f"批量登记表缺少必要列 {sorted(required_cols)}，当前列: {reader.fieldnames}",
                    code="VALIDATION_ERROR",
                    exit_code=1,
                    details={"required_columns": sorted(required_cols), "actual_columns": reader.fieldnames},
                )

            raw_rows = list(reader)
            indexed_rows = [
                (idx, row)
                for idx, row in enumerate(raw_rows, start=2)
                if any((v or "").strip() for v in row.values() if isinstance(v, str))
            ]
            if not indexed_rows:
                raise RecmanError("批量登记表为空，无待登记行", code="VALIDATION_ERROR", exit_code=1)

            errors: List[Dict[str, Any]] = []
            created: List[Dict[str, Any]] = []
            changes: Dict[str, Dict[str, Any]] = {}
            now = utc_now_iso()

            for row_idx, row in indexed_rows:
                try:
                    rel_raw = (row.get("rel_path") or "").strip()
                    title = validate_non_empty(row.get("title") or "", "title")
                    rdate = validate_date(row.get("record_date") or "")
                    version = validate_non_empty(row.get("version") or "", "version")
                    category = (row.get("category") or "general").strip() or "general"
                    note = (row.get("note") or "").strip()
                    custom_id = (row.get("file_id") or "").strip() or None
                    cites = [c.strip() for c in (row.get("cite_keys") or "").split(";") if c.strip()]
                    evids = [e.strip() for e in (row.get("evidence_ids") or "").split(";") if e.strip()]
                    supersedes = (row.get("supersedes") or "").strip() or None

                    rel_posix = normalize_rel_path(self.root, Path(rel_raw))
                    full_path = self.root / rel_posix
                    if not full_path.exists() or not full_path.is_file():
                        raise RecmanError(f"文件不存在: {rel_posix}", code="FILE_NOT_FOUND", exit_code=4)
                    if full_path.is_symlink():
                        raise RecmanError(f"不支持符号链接: {rel_posix}", code="SYMLINK_REJECTED", exit_code=1)

                    for eid, erec in work_reg["records"].items():
                        if erec["rel_path"] == rel_posix and erec.get("status", "active") == "active":
                            raise RecmanError(f"路径已登记为 {eid}: {rel_posix}", code="ALREADY_REGISTERED", exit_code=3)

                    digest, size = sha256_file(full_path)
                    if size > 0 and not allow_duplicate:
                        dups = [
                            eid
                            for eid, erec in work_reg["records"].items()
                            if erec["sha256"] == digest and erec.get("status", "active") == "active"
                        ]
                        if dups:
                            raise RecmanError(f"内容指纹与 {dups} 重复({digest[:12]})", code="DUPLICATE_CONTENT", exit_code=3)

                    if custom_id:
                        fid = validate_file_id(custom_id)
                        if fid in work_reg["records"]:
                            raise RecmanError(f"file_id 重复: {fid}", code="ALREADY_EXISTS", exit_code=3)
                    else:
                        fid = self.allocate_file_id(work_reg)

                    resolved_sup = None
                    if supersedes:
                        resolved_sup = self.resolve_file_id(work_reg, supersedes)
                        self._check_supersedes_cycle(work_reg, fid, resolved_sup)

                    st = full_path.stat()
                    mtime_utc = dt.datetime.fromtimestamp(
                        st.st_mtime, tz=dt.timezone.utc
                    ).strftime("%Y-%m-%dT%H:%M:%SZ")

                    rec = {
                        "file_id": fid,
                        "rel_path": rel_posix,
                        "title": title,
                        "record_date": rdate,
                        "version": version,
                        "category": category,
                        "status": "active",
                        "sha256": digest,
                        "size_bytes": size,
                        "mtime_utc": mtime_utc,
                        "note": note,
                        "cite_keys": sorted(set(cites)),
                        "evidence_ids": sorted(set(evids)),
                        "supersedes": resolved_sup,
                        "registered_at": now,
                        "updated_at": now,
                        "revisions": [
                            {
                                "rev_no": 1,
                                "version": version,
                                "record_date": rdate,
                                "rel_path": rel_posix,
                                "sha256": digest,
                                "size_bytes": size,
                                "note": note,
                                "timestamp": now,
                            }
                        ],
                    }
                    work_reg["records"][fid] = rec
                    created.append(rec)
                    changes[fid] = {"before": None, "after": copy.deepcopy(rec)}
                except RecmanError as exc:
                    errors.append({"row": row_idx, "code": exc.code, "message": exc.message})

            if errors:
                msg = "批量登记已中止（原子回滚，未写入任何记录）：\n  - " + "\n  - ".join(
                    f"第 {e['row']} 行: {e['message']}" for e in errors
                )
                raise RecmanError(
                    msg,
                    code="BATCH_VALIDATION_FAILED",
                    exit_code=1,
                    details={"errors": errors},
                )

            if dry_run:
                return created, None, False

            event = self.commit_transaction(
                reg=work_reg,
                action="register_batch",
                summary=f"批量登记 {len(created)} 条记录 ({csv_path.name})",
                changes=changes,
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            return created, event, True

    @staticmethod
    def _replay_events(events: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, Any], int, Dict[str, Any]]:
        rebuilt_records: Dict[str, Any] = {}
        rebuilt_next_seq = 1
        meta: Dict[str, Any] = {}
        for idx, ev in enumerate(events, start=1):
            if not isinstance(ev, dict):
                raise RecmanError(
                    f"事务重放失败：第 {idx} 条事件不是 JSON 对象",
                    code="HISTORY_CORRUPT",
                    exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                    recommended_action="rebuild --salvage",
                )
            if ev.get("action") == "init" and isinstance(ev.get("meta"), dict):
                meta.update(ev["meta"])
            changes = ev.get("changes", {})
            if not isinstance(changes, dict):
                raise RecmanError(
                    f"事务重放失败：事件 {ev.get('tx_id', idx)} 的 changes 字段格式无效",
                    code="HISTORY_CORRUPT",
                    exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                    recommended_action="rebuild --salvage",
                )
            for fid, ch in changes.items():
                if not isinstance(ch, dict):
                    raise RecmanError(
                        f"事务重放失败：事件 {ev.get('tx_id', idx)} 中条目 {fid} 变更结构无效",
                        code="HISTORY_CORRUPT",
                        exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                        recommended_action="rebuild --salvage",
                    )
                after_val = ch.get("after")
                if after_val is None:
                    rebuilt_records.pop(fid, None)
                else:
                    rebuilt_records[fid] = copy.deepcopy(after_val)
            if "after_next_seq" in ev:
                try:
                    rebuilt_next_seq = int(ev["after_next_seq"])
                except (TypeError, ValueError) as exc:
                    raise RecmanError(
                        f"事务重放失败：事件 {ev.get('tx_id', idx)} 的 after_next_seq 无效",
                        code="HISTORY_CORRUPT",
                        exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                        recommended_action="rebuild --salvage",
                    ) from exc
        return rebuilt_records, rebuilt_next_seq, meta

    @staticmethod
    def _compute_undo_redo_stacks(
        events: Sequence[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        undo_stack: List[Dict[str, Any]] = []
        redo_stack: List[Dict[str, Any]] = []
        snapshots: Dict[str, List[Dict[str, Any]]] = {}

        for ev in events:
            act = ev.get("action")
            if act == "init":
                snapshots[ev.get("tx_id", "")] = list(undo_stack)
                continue
            if act == "undo":
                if ev.get("undo_mode") == "to_tx":
                    target_id = ev.get("target_tx_id")
                    undo_stack = list(snapshots.get(target_id, []))
                    redo_stack.clear()
                else:
                    for tid in ev.get("reverted_tx_ids", []):
                        for i in range(len(undo_stack) - 1, -1, -1):
                            if undo_stack[i].get("tx_id") == tid:
                                redo_stack.append(undo_stack.pop(i))
                                break
            elif act == "redo":
                for tid in ev.get("redone_tx_ids", []):
                    for i in range(len(redo_stack) - 1, -1, -1):
                        if redo_stack[i].get("tx_id") == tid:
                            undo_stack.append(redo_stack.pop(i))
                            break
            else:
                undo_stack.append(ev)
                redo_stack.clear()
            snapshots[ev.get("tx_id", "")] = list(undo_stack)

        return undo_stack, redo_stack

    def undo(
        self,
        steps: int = 1,
        to_tx: Optional[str] = None,
        dry_run: bool = False,
        idempotent: bool = False,
    ) -> Tuple[Dict[str, Any], bool]:
        with self.acquire_lock():
            reg = self.load_registry()
            events = self._ensure_wal_synced(reg)
            if not events:
                raise RecmanError(
                    "历史履历为空，没有可撤销的操作",
                    code="NOTHING_TO_UNDO",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                )

            work_reg = copy.deepcopy(reg)
            before_next_seq = int(work_reg["next_seq"])

            if to_tx:
                idx_map = {e["tx_id"]: i for i, e in enumerate(events)}
                if to_tx not in idx_map:
                    raise RecmanError(
                        f"未找到指定的交易编号: {to_tx}",
                        code="TX_NOT_FOUND",
                        exit_code=EXIT_CODES["NOT_FOUND"],
                        details={"target_tx_id": to_tx},
                    )
                target_idx = idx_map[to_tx]
                target_records, target_next_seq, _ = self._replay_events(events[: target_idx + 1])
                if target_records == reg["records"] and target_next_seq == before_next_seq:
                    if idempotent:
                        return {
                            "dry_run": dry_run,
                            "mode": "to_tx",
                            "target_tx_id": to_tx,
                            "reverted_tx_ids": [],
                            "affected_file_ids": [],
                            "undo_tx_id": None,
                            "note": "当前已处于目标交易号之后的状态（幂等无变化），未改动任何本地研究文件。",
                        }, False
                    raise RecmanError(
                        f"当前已处于 {to_tx} 之后的状态，无需撤销",
                        code="NO_CHANGE",
                        exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                        recommended_action=f"undo --to {to_tx} --idempotent",
                        details={"target_tx_id": to_tx},
                    )

                all_fids = sorted(set(reg["records"].keys()) | set(target_records.keys()))
                undo_changes = {
                    fid: {
                        "before": copy.deepcopy(reg["records"].get(fid)),
                        "after": copy.deepcopy(target_records.get(fid)),
                    }
                    for fid in all_fids
                    if reg["records"].get(fid) != target_records.get(fid)
                }
                work_reg["records"] = target_records
                work_reg["next_seq"] = target_next_seq
                reverted_ids = [
                    e["tx_id"]
                    for e in reversed(events[target_idx + 1 :])
                    if e.get("action") != "init"
                ]
                preview: Dict[str, Any] = {
                    "dry_run": dry_run,
                    "mode": "to_tx",
                    "target_tx_id": to_tx,
                    "reverted_tx_ids": reverted_ids,
                    "affected_file_ids": sorted(undo_changes.keys()),
                    "note": "仅撤销登记账本元数据，不会改动或删除任何本地研究文件。",
                }
                if dry_run:
                    return preview, False
                event = self.commit_transaction(
                    reg=work_reg,
                    action="undo",
                    summary=f"回滚账本状态至 {to_tx} 之后",
                    changes=undo_changes,
                    before_next_seq=before_next_seq,
                    extra={
                        "undo_mode": "to_tx",
                        "target_tx_id": to_tx,
                        "reverted_tx_ids": reverted_ids,
                    },
                    events_cache=events,
                )
                preview["undo_tx_id"] = event["tx_id"]
                return preview, True

            if idempotent:
                raise RecmanError(
                    "`undo --steps` 非幂等（重试会多撤销一步）；如需安全可重试回滚，请使用 `undo --to <TX-XXXX> --idempotent`",
                    code="VALIDATION_ERROR",
                    exit_code=1,
                    recommended_action="先通过 history 查询目标 tx_id，再用 undo --to <TX-XXXX> --idempotent",
                )

            if steps < 1:
                raise RecmanError("--steps 必须 >= 1", code="VALIDATION_ERROR", exit_code=1)
            undo_stack, _ = self._compute_undo_redo_stacks(events)
            if not undo_stack:
                raise RecmanError(
                    "当前已无更多可撤销的操作（如需恢复此前撤销的步骤，请使用 redo）",
                    code="NOTHING_TO_UNDO",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                )
            if steps > len(undo_stack):
                raise RecmanError(
                    f"请求撤销 {steps} 步，但当前可撤销操作仅有 {len(undo_stack)} 步",
                    code="NOTHING_TO_UNDO",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    details={"requested_steps": steps, "available_steps": len(undo_stack)},
                )

            to_revert = list(reversed(undo_stack[-steps:]))
            aggregate_before: Dict[str, Any] = {}
            reverted_ids = []

            for ev in to_revert:
                reverted_ids.append(ev["tx_id"])
                for fid, ch in ev.get("changes", {}).items():
                    if fid not in aggregate_before:
                        aggregate_before[fid] = copy.deepcopy(work_reg["records"].get(fid))
                    prev_val = ch.get("before")
                    if prev_val is None:
                        work_reg["records"].pop(fid, None)
                    else:
                        work_reg["records"][fid] = copy.deepcopy(prev_val)
                work_reg["next_seq"] = int(ev.get("before_next_seq", work_reg["next_seq"]))

            undo_changes = {
                fid: {
                    "before": aggregate_before[fid],
                    "after": copy.deepcopy(work_reg["records"].get(fid)),
                }
                for fid in sorted(aggregate_before.keys())
            }

            preview = {
                "dry_run": dry_run,
                "mode": "steps",
                "reverted_tx_ids": reverted_ids,
                "affected_file_ids": sorted(undo_changes.keys()),
                "note": "仅撤销登记账本元数据，不会改动或删除任何本地研究文件。",
            }
            if dry_run:
                return preview, False

            event = self.commit_transaction(
                reg=work_reg,
                action="undo",
                summary=f"撤销 {len(reverted_ids)} 步操作: {', '.join(reverted_ids)}",
                changes=undo_changes,
                before_next_seq=before_next_seq,
                extra={"undo_mode": "steps", "reverted_tx_ids": reverted_ids},
                events_cache=events,
            )
            preview["undo_tx_id"] = event["tx_id"]
            return preview, True

    def redo(self, steps: int = 1, dry_run: bool = False) -> Tuple[Dict[str, Any], bool]:
        if steps < 1:
            raise RecmanError("--steps 必须 >= 1", code="VALIDATION_ERROR", exit_code=1)
        with self.acquire_lock():
            reg = self.load_registry()
            events = self._ensure_wal_synced(reg)
            _, redo_stack = self._compute_undo_redo_stacks(events)
            if not redo_stack:
                raise RecmanError(
                    "当前没有可重做(redo)的已撤销操作",
                    code="NOTHING_TO_REDO",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                )
            if steps > len(redo_stack):
                raise RecmanError(
                    f"请求重做 {steps} 步，但当前可重做操作仅有 {len(redo_stack)} 步",
                    code="NOTHING_TO_REDO",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    details={"requested_steps": steps, "available_steps": len(redo_stack)},
                )

            to_redo = list(reversed(redo_stack[-steps:]))
            work_reg = copy.deepcopy(reg)
            before_next_seq = int(work_reg["next_seq"])
            aggregate_before: Dict[str, Any] = {}
            redone_ids: List[str] = []

            for ev in to_redo:
                redone_ids.append(ev["tx_id"])
                for fid, ch in ev.get("changes", {}).items():
                    if fid not in aggregate_before:
                        aggregate_before[fid] = copy.deepcopy(work_reg["records"].get(fid))
                    after_val = ch.get("after")
                    if after_val is None:
                        work_reg["records"].pop(fid, None)
                    else:
                        work_reg["records"][fid] = copy.deepcopy(after_val)
                work_reg["next_seq"] = int(ev.get("after_next_seq", work_reg["next_seq"]))

            redo_changes = {
                fid: {
                    "before": aggregate_before[fid],
                    "after": copy.deepcopy(work_reg["records"].get(fid)),
                }
                for fid in sorted(aggregate_before.keys())
            }

            preview: Dict[str, Any] = {
                "dry_run": dry_run,
                "redone_tx_ids": redone_ids,
                "affected_file_ids": sorted(redo_changes.keys()),
                "note": "仅重做登记账本元数据，不会改动或删除任何本地研究文件。",
            }
            if dry_run:
                return preview, False

            event = self.commit_transaction(
                reg=work_reg,
                action="redo",
                summary=f"重做 {len(redone_ids)} 步操作: {', '.join(redone_ids)}",
                changes=redo_changes,
                before_next_seq=before_next_seq,
                extra={"redone_tx_ids": redone_ids},
                events_cache=events,
            )
            preview["redo_tx_id"] = event["tx_id"]
            return preview, True

    def lookup(
        self,
        file_id: Optional[str] = None,
        cite_key: Optional[str] = None,
        evidence_id: Optional[str] = None,
        rel_path: Optional[str] = None,
        hash_prefix: Optional[str] = None,
        query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        reg = self.load_registry()
        sup_map = build_superseded_by_map(reg["records"])
        results = []
        q_low = nfc_norm(query).lower() if query else None
        norm_rel = strip_leading_dot_slash(rel_path) if rel_path else None
        norm_rel_nfc = nfc_norm(norm_rel) if norm_rel else None
        for fid, rec in sorted(reg["records"].items()):
            if file_id and fid != file_id:
                continue
            if cite_key and cite_key not in rec.get("cite_keys", []):
                continue
            if evidence_id and evidence_id not in rec.get("evidence_ids", []):
                continue
            if norm_rel:
                rec_rp = rec.get("rel_path", "")
                if rec_rp != norm_rel and nfc_norm(rec_rp) != norm_rel_nfc:
                    continue
            if hash_prefix and not rec.get("sha256", "").startswith(hash_prefix.lower()):
                continue
            if q_low:
                haystack = nfc_norm(
                    " ".join(
                        [
                            fid,
                            rec.get("title", ""),
                            rec.get("rel_path", ""),
                            rec.get("note", ""),
                            rec.get("version", ""),
                            rec.get("category", ""),
                            " ".join(rec.get("cite_keys", [])),
                            " ".join(rec.get("evidence_ids", [])),
                        ]
                    )
                ).lower()
                if q_low not in haystack:
                    continue
            results.append(decorate_record(rec, sup_map))
        return results

    def inspect_integrity(self) -> Dict[str, Any]:
        """Non-throwing structured ledger integrity diagnosis for `verify`."""
        history_exists = self.history_path.exists()
        registry_exists = self.registry_path.exists()

        if not history_exists and not registry_exists:
            raise RecmanError(
                f"未找到登记账本: {self.registry_path}",
                code="LEDGER_NOT_INITIALIZED",
                exit_code=EXIT_CODES["NOT_FOUND"],
                recommended_action="init",
                details={"state_dir": str(self.state_dir)},
            )

        events: List[Dict[str, Any]] = []
        corrupt_lines: List[int] = []
        if history_exists:
            events, corrupt_lines, _ = self._parse_history_bytes_tolerant(self.history_path.read_bytes())

        history_ok = len(corrupt_lines) == 0
        rebuilt_records, rebuilt_next_seq, _ = self._replay_events(events)
        tail_tx = events[-1]["tx_id"] if events else None

        reg: Optional[Dict[str, Any]] = None
        registry_error: Optional[str] = None
        if not registry_exists:
            registry_error = "registry.json 缺失"
        else:
            try:
                parsed = json.loads(self.registry_path.read_text(encoding="utf-8"))
                if not isinstance(parsed, dict) or "records" not in parsed or "next_seq" not in parsed:
                    registry_error = "registry.json 缺少必要字段 (records / next_seq)"
                else:
                    reg = parsed
            except Exception as exc:
                registry_error = str(exc)

        registry_ok = reg is not None
        matches_history = False
        if history_ok and registry_ok and reg is not None:
            tx_match = True
            if "last_tx_id" in reg:
                tx_match = reg.get("last_tx_id") == tail_tx
            matches_history = (
                tx_match
                and reg.get("records") == rebuilt_records
                and int(reg.get("next_seq", 1)) == rebuilt_next_seq
            )

        if history_ok and registry_ok and matches_history:
            return {
                "status": "ok",
                "registry_ok": True,
                "history_ok": True,
                "matches_history": True,
                "events_checked": len(events),
                "corrupt_history_lines": [],
                "registry_records": len(reg["records"]) if reg else 0,
                "replayed_records": len(rebuilt_records),
                "history_tail_tx_id": tail_tx,
                "recommended_action": None,
            }

        if not history_ok:
            err_code = "HISTORY_CORRUPT"
            rec_action = "rebuild --salvage"
            msg = f"history.jsonl 存在 {len(corrupt_lines)} 行损坏（行号 {corrupt_lines}），建议运行 rebuild --salvage 抢救并重建账本"
        elif not registry_ok:
            err_code = "REGISTRY_CORRUPT"
            rec_action = "rebuild"
            msg = f"registry.json 不可读或损坏（{registry_error}），但 history.jsonl 完好（{len(events)} 条事件），可运行 rebuild 无损重建"
        else:
            err_code = "LEDGER_MISMATCH"
            rec_action = "rebuild"
            msg = "registry.json 与 history.jsonl 重放状态不一致，可运行 rebuild 从 WAL 日志对齐重建"

        raise RecmanError(
            msg,
            code=err_code,
            exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
            recommended_action=rec_action,
            details={
                "status": "corrupt" if (not history_ok or not registry_ok) else "mismatch",
                "registry_ok": registry_ok,
                "registry_error": registry_error,
                "history_ok": history_ok,
                "matches_history": False,
                "events_checked": len(events),
                "corrupt_history_lines": corrupt_lines,
                "registry_records": len(reg["records"]) if reg else 0,
                "replayed_records": len(rebuilt_records),
                "history_tail_tx_id": tail_tx,
            },
        )

    def rebuild(self, salvage: bool = False, dry_run: bool = False) -> Tuple[Dict[str, Any], bool]:
        """Rebuild registry.json from history.jsonl (with optional --salvage and --dry-run)."""
        if not self.history_path.exists():
            raise RecmanError(
                f"未找到事务日志 history.jsonl，无法重建: {self.history_path}",
                code="NOT_FOUND",
                exit_code=EXIT_CODES["NOT_FOUND"],
                recommended_action="restore-backup <bundle.json>",
                details={"history_path": str(self.history_path)},
            )

        with self.acquire_lock():
            corrupt_lines_skipped = 0
            corrupt_line_numbers: List[int] = []
            backup_path: Optional[str] = None
            raw_bytes = self.history_path.read_bytes()
            events: List[Dict[str, Any]] = []

            if salvage:
                events, corrupt_line_numbers, _ = self._parse_history_bytes_tolerant(raw_bytes)
                corrupt_lines_skipped = len(corrupt_line_numbers)
            else:
                events = self.load_history()

            rebuilt_records, rebuilt_next_seq, meta = self._replay_events(events)
            tail_tx = events[-1]["tx_id"] if events else None

            existing_label = meta.get("root_label")
            existing_created = meta.get("created_at")
            if (not existing_label or not existing_created) and self.registry_path.exists():
                try:
                    old_reg = json.loads(self.registry_path.read_text(encoding="utf-8"))
                    if isinstance(old_reg, dict):
                        existing_label = existing_label or old_reg.get("root_label")
                        existing_created = existing_created or old_reg.get("created_at")
                except Exception:
                    pass

            resolved_label = existing_label or self.root.name
            out: Dict[str, Any] = {
                "dry_run": dry_run,
                "status": "would_rebuild" if dry_run else "rebuilt",
                "root_label": resolved_label,
                "events_replayed": len(events),
                "records_count": len(rebuilt_records),
                "next_seq": rebuilt_next_seq,
                "last_tx_id": tail_tx,
                "corrupt_lines_skipped": corrupt_lines_skipped,
                "corrupt_line_numbers": corrupt_line_numbers,
            }
            if dry_run:
                return out, False

            if salvage and corrupt_lines_skipped > 0:
                ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                bpath = self.state_dir / f"history.jsonl.corrupt.{ts}"
                atomic_write_bytes(bpath, raw_bytes)
                backup_path = str(bpath)
                clean_content = "".join(
                    json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n"
                    for ev in events
                )
                atomic_write_text(self.history_path, clean_content, encoding="utf-8")

            new_reg = {
                "schema_version": SCHEMA_VERSION,
                "tool_version": __version__,
                "root_label": resolved_label,
                "created_at": existing_created or utc_now_iso(),
                "rebuilt_at": utc_now_iso(),
                "last_tx_id": tail_tx,
                "next_seq": rebuilt_next_seq,
                "records": rebuilt_records,
            }
            self.save_registry(new_reg)
            if backup_path:
                out["corrupt_history_backup"] = backup_path
            return out, True

    def restore_backup(
        self,
        bundle_path: Path,
        force: bool = False,
        idempotent: bool = False,
        dry_run: bool = False,
    ) -> Tuple[Dict[str, Any], bool]:
        """Restore registry.json and history.jsonl from an exported bundle.json."""
        if not self.root.exists() or not self.root.is_dir():
            raise RecmanError(
                f"受管根目录不存在或不是目录: {self.root}",
                code="ROOT_NOT_FOUND",
                exit_code=EXIT_CODES["NOT_FOUND"],
                details={"root": str(self.root)},
            )
        if not bundle_path.exists() or not bundle_path.is_file():
            raise RecmanError(
                f"备份包不存在: {bundle_path}",
                code="FILE_NOT_FOUND",
                exit_code=EXIT_CODES["NOT_FOUND"],
                details={"bundle_file": str(bundle_path)},
            )

        try:
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RecmanError(
                f"无法解析备份包 JSON: {exc}",
                code="BACKUP_INVALID",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                details={"bundle_file": str(bundle_path), "parse_error": str(exc)},
            ) from exc

        if not isinstance(bundle, dict):
            raise RecmanError(
                "备份包结构无效（根节点须为 JSON 对象）",
                code="BACKUP_INVALID",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
            )
        if bundle.get("schema_version") != SCHEMA_VERSION:
            raise RecmanError(
                f"不支持的备份包 schema_version: {bundle.get('schema_version')}（当前支持 {SCHEMA_VERSION}）",
                code="BACKUP_INVALID",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                details={"bundle_schema_version": bundle.get("schema_version")},
            )
        reg = bundle.get("registry")
        history = bundle.get("history")
        if not isinstance(reg, dict) or "records" not in reg or "next_seq" not in reg:
            raise RecmanError(
                "备份包缺少有效的 registry 字段",
                code="BACKUP_INVALID",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
            )
        if not isinstance(history, list):
            raise RecmanError(
                "备份包缺少有效的 history 列表",
                code="BACKUP_INVALID",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
            )

        try:
            replayed_records, replayed_next_seq, _ = self._replay_events(history)
        except RecmanError as exc:
            raise RecmanError(
                f"备份包 history 事件结构损坏，无法重放: {exc.message}",
                code="BACKUP_INVALID",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                details={"bundle_file": str(bundle_path)},
            ) from exc
        if replayed_records != reg["records"] or replayed_next_seq != int(reg["next_seq"]):
            raise RecmanError(
                "备份包内部自检失败：history 重放结果与 registry 快照不一致，已拒绝恢复",
                code="BACKUP_INVALID",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                details={"registry_records": len(reg["records"]), "replayed_records": len(replayed_records)},
            )

        with self.acquire_lock():
            has_existing = self.registry_path.exists() or (
                self.history_path.exists() and self.history_path.stat().st_size > 0
            )
            if has_existing and not force:
                if idempotent and self.registry_path.exists():
                    try:
                        cur_reg = self.load_registry()
                        cur_hist = self.load_history()
                        if cur_reg.get("records") == reg["records"] and cur_hist == history:
                            scan = self.scan_filesystem()
                            return {
                                "dry_run": dry_run,
                                "status": "already_restored",
                                "state_dir": str(self.state_dir),
                                "root_label": cur_reg.get("root_label", self.root.name),
                                "records_restored": len(cur_reg["records"]),
                                "events_restored": len(cur_hist),
                                "disk_sync_summary": scan["summary"],
                                "note": "目标状态目录已与该备份包一致（幂等无变化），未改动本地研究文件。",
                            }, False
                    except RecmanError:
                        pass
                raise RecmanError(
                    f"目标状态目录已存在账本: {self.state_dir}。为防覆盖现有记录已中止；"
                    f"请改用空目录，或确认后附加 --force",
                    code="ALREADY_EXISTS",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action="改用新的 --state-dir，或确认覆盖时附加 --force",
                    details={"state_dir": str(self.state_dir)},
                )

            if dry_run:
                return {
                    "dry_run": True,
                    "status": "would_restore",
                    "state_dir": str(self.state_dir),
                    "root_label": reg.get("root_label", self.root.name),
                    "records_restored": len(reg["records"]),
                    "events_restored": len(history),
                    "would_backup_existing": bool(has_existing and force),
                    "note": "预演校验通过，未写入任何状态文件，亦未改动本地研究文件。",
                }, False

            self.state_dir.mkdir(parents=True, exist_ok=True)
            previous_backup_dir: Optional[str] = None
            if has_existing and force:
                ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                bdir = self.state_dir / f"pre_restore_backup.{ts}"
                suffix = 1
                while bdir.exists():
                    bdir = self.state_dir / f"pre_restore_backup.{ts}_{suffix}"
                    suffix += 1
                bdir.mkdir(parents=True, exist_ok=True)
                if self.registry_path.exists():
                    shutil.copy2(self.registry_path, bdir / "registry.json")
                if self.history_path.exists():
                    shutil.copy2(self.history_path, bdir / "history.jsonl")
                previous_backup_dir = str(bdir)

            hist_text = "".join(
                json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n"
                for ev in history
            )
            restored_reg = copy.deepcopy(reg)
            restored_reg["tool_version"] = __version__
            restored_reg["last_tx_id"] = history[-1]["tx_id"] if history else None
            restored_reg["restored_from_backup_at"] = utc_now_iso()
            # WAL order: write history first, then registry
            atomic_write_text(self.history_path, hist_text, encoding="utf-8")
            self.save_registry(restored_reg)

            scan = self.scan_filesystem()
            out: Dict[str, Any] = {
                "dry_run": False,
                "status": "restored",
                "state_dir": str(self.state_dir),
                "root_label": restored_reg.get("root_label", self.root.name),
                "records_restored": len(restored_reg["records"]),
                "events_restored": len(history),
                "disk_sync_summary": scan["summary"],
                "note": "仅恢复账本状态文件，未改动受管根目录中的任何研究文件。",
            }
            if previous_backup_dir:
                out["previous_state_backup"] = previous_backup_dir
            return out, True

    def export_all(
        self,
        out_dir: Path,
        formats: Sequence[str] = ("csv", "bridge", "md", "json"),
        utf8_bom: bool = False,
        escape_csv_formulas: bool = True,
        allow_inside_root: bool = False,
    ) -> Dict[str, str]:
        fmt_list = [f.strip().lower() for f in formats if f and f.strip()]
        if not fmt_list:
            raise RecmanError(
                f"未指定任何导出格式（支持: {', '.join(SUPPORTED_EXPORT_FORMATS)}）",
                code="VALIDATION_ERROR",
                exit_code=1,
            )
        invalid = [f for f in fmt_list if f not in SUPPORTED_EXPORT_FORMATS]
        if invalid:
            raise RecmanError(
                f"不支持的导出格式: {', '.join(invalid)}（支持: {', '.join(SUPPORTED_EXPORT_FORMATS)}）",
                code="VALIDATION_ERROR",
                exit_code=1,
                details={"invalid_formats": invalid, "supported_formats": list(SUPPORTED_EXPORT_FORMATS)},
            )

        out_dir = out_dir.resolve()
        if not allow_inside_root:
            try:
                out_dir.relative_to(self.root)
                raise RecmanError(
                    f"为防止污染或覆盖受管目录中的原文件，默认禁止将导出目录设在 --root 内: {out_dir}。"
                    f"请改用外部目录，或确有必要时显式附加 --allow-inside-root",
                    code="EXPORT_INSIDE_ROOT",
                    exit_code=1,
                    details={"out_dir": str(out_dir), "root": str(self.root)},
                )
            except ValueError:
                pass

        reg = self.load_registry()
        events = self.load_history()
        scan_res = self.scan_filesystem()
        sup_map = build_superseded_by_map(reg["records"])

        sync_map: Dict[str, str] = {}
        for item in scan_res["ok"]:
            sync_map[item["file_id"]] = "ok"
        for item in scan_res["modified"]:
            sync_map[item["file_id"]] = "modified_on_disk"
        for item in scan_res["moved"]:
            sync_map[item["file_id"]] = "moved_on_disk"
        for item in scan_res["missing"]:
            sync_map[item["file_id"]] = "missing_on_disk"
        for item in scan_res["archived"]:
            sync_map[item["file_id"]] = "archived"

        out_dir.mkdir(parents=True, exist_ok=True)
        encoding = "utf-8-sig" if utf8_bom else "utf-8"
        written: Dict[str, str] = {}

        records_sorted = [reg["records"][k] for k in sorted(reg["records"].keys())]

        if "csv" in fmt_list:
            buf = io.StringIO()
            cols = [
                "file_id",
                "status",
                "sync_status",
                "title",
                "record_date",
                "version",
                "category",
                "rel_path",
                "sha256_12",
                "size_bytes",
                "revisions_count",
                "supersedes",
                "cite_keys",
                "evidence_ids",
                "note",
                "updated_at",
                "superseded_by",
            ]
            w = csv.writer(buf)
            w.writerow(cols)
            for rec in records_sorted:
                fid = rec["file_id"]
                row = [
                    fid,
                    rec.get("status", "active"),
                    sync_map.get(fid, "unknown"),
                    rec.get("title", ""),
                    rec.get("record_date", ""),
                    rec.get("version", ""),
                    rec.get("category", ""),
                    rec.get("rel_path", ""),
                    rec.get("sha256", "")[:12],
                    rec.get("size_bytes", 0),
                    len(rec.get("revisions", [])),
                    rec.get("supersedes") or "",
                    ";".join(rec.get("cite_keys", [])),
                    ";".join(rec.get("evidence_ids", [])),
                    rec.get("note", ""),
                    rec.get("updated_at", ""),
                    ";".join(sup_map.get(fid, [])),
                ]
                w.writerow([sanitize_csv_cell(v, escape_csv_formulas) for v in row])
            p = out_dir / "manifest.csv"
            atomic_write_text(p, buf.getvalue(), encoding=encoding)
            written["csv"] = str(p)

        if "bridge" in fmt_list:
            buf = io.StringIO()
            cols = [
                "file_id",
                "evidence_id",
                "cite_keys",
                "title",
                "version",
                "record_date",
                "rel_path",
                "sha256_12",
                "supersedes",
                "record_status",
                "sync_status",
                "superseded_by",
            ]
            w = csv.writer(buf)
            w.writerow(cols)
            for rec in records_sorted:
                fid = rec["file_id"]
                ev_list = rec.get("evidence_ids") or [""]
                sup_by_str = ";".join(sup_map.get(fid, []))
                for evid in ev_list:
                    row = [
                        fid,
                        evid,
                        ";".join(rec.get("cite_keys", [])),
                        rec.get("title", ""),
                        rec.get("version", ""),
                        rec.get("record_date", ""),
                        rec.get("rel_path", ""),
                        rec.get("sha256", "")[:12],
                        rec.get("supersedes") or "",
                        rec.get("status", "active"),
                        sync_map.get(fid, "unknown"),
                        sup_by_str,
                    ]
                    w.writerow([sanitize_csv_cell(v, escape_csv_formulas) for v in row])
            p = out_dir / "evidence_bridge.csv"
            atomic_write_text(p, buf.getvalue(), encoding=encoding)
            written["bridge"] = str(p)

        if "md" in fmt_list:
            lines = [
                f"# 科研记录与资料版本履历导出 ({sanitize_md_cell(reg.get('root_label', ''))})",
                "",
                f"- 导出时间 (UTC): `{utc_now_iso()}` | 工具版本: `recman v{__version__}`",
                f"- 已登记条目数: `{len(records_sorted)}`（当前磁盘同步正常: `{scan_res['summary']['ok']}`，内容变更待修订: `{scan_res['summary']['modified']}`，疑似移动: `{scan_res['summary']['moved']}`，缺失: `{scan_res['summary']['missing']}`，未登记新文件: `{scan_res['summary']['untracked']}`）",
                f"- 重复内容组数 (非空文件): `{scan_res['summary']['duplicate_groups']}`",
                "",
                "## 1. 当前登记清单",
                "",
                "| 文件ID | 状态 | 同步状态 | 标题 | 日期 | 版本 | 相对路径 | SHA256(12) | 版本谱系 | 引用/证据关联 |",
                "|---|---|---|---|---|---|---|---|---|---|",
            ]
            for rec in records_sorted:
                fid = rec["file_id"]
                links = sanitize_md_cell(", ".join(rec.get("cite_keys", []) + rec.get("evidence_ids", [])) or "-")
                lineage_parts = []
                if rec.get("supersedes"):
                    lineage_parts.append(f"替代 {rec['supersedes']}")
                if sup_map.get(fid):
                    lineage_parts.append(f"已被 {','.join(sup_map[fid])} 替代")
                lineage = sanitize_md_cell("；".join(lineage_parts) or "-")
                lines.append(
                    f"| {sanitize_md_cell(fid)} | {sanitize_md_cell(rec.get('status','active'))} | {sanitize_md_cell(sync_map.get(fid,'unknown'))} | "
                    f"{sanitize_md_cell(rec.get('title',''))} | {sanitize_md_cell(rec.get('record_date',''))} | "
                    f"{sanitize_md_cell(rec.get('version',''))} | `{sanitize_md_cell(rec.get('rel_path',''))}` | "
                    f"`{rec.get('sha256','')[:12]}` | {lineage} | {links} |"
                )

            lines.extend(["", "## 2. 重复内容、漂移与旧版引用告警", ""])
            any_alert = False
            if scan_res["duplicate_groups"]:
                any_alert = True
                for g in scan_res["duplicate_groups"]:
                    fdesc = ", ".join(
                        f"`{f['rel_path']}`({','.join(f['registered_ids']) or '未登记'})"
                        for f in g["files"]
                    )
                    lines.append(f"- 重复组 `{g['sha256_12']}` ({g['size_bytes']} B): {fdesc}")
            for m in scan_res["modified"]:
                any_alert = True
                lines.append(
                    f"- 内容已变更 `{m['file_id']}` (`{m['rel_path']}`): 登记指纹 `{m['recorded_sha256_12']}` -> 磁盘指纹 `{m['disk_sha256_12']}`"
                )
            for mv in scan_res["moved"]:
                any_alert = True
                lines.append(
                    f"- 疑似改名/移动 `{mv['file_id']}`: `{mv['old_rel_path']}` -> 候选 `{mv['candidate_paths']}`"
                )
            for ms in scan_res["missing"]:
                any_alert = True
                lines.append(f"- 磁盘缺失 `{ms['file_id']}`: `{ms['rel_path']}`")
            for rec in records_sorted:
                fid = rec["file_id"]
                if rec.get("status", "active") == "active" and sup_map.get(fid) and rec.get("evidence_ids"):
                    any_alert = True
                    lines.append(
                        f"- 旧版仍挂接证据 `{fid}` ({rec['version']}，已被 `{','.join(sup_map[fid])}` 替代): 关联证据 `{rec['evidence_ids']}`，请确认是否归档或改引新版"
                    )
            if not any_alert:
                lines.append("- 未检测到重复、漂移或旧版证据挂接告警。")

            lines.extend(["", "## 3. 操作与版本履历（倒序）", ""])
            lines.append("| 交易号 | 时间 (UTC) | 操作 | 目标ID | 摘要 |")
            lines.append("|---|---|---|---|---|")
            for ev in reversed(events):
                lines.append(
                    f"| {ev['tx_id']} | {ev['timestamp']} | {ev['action']} | "
                    f"{sanitize_md_cell(', '.join(ev.get('targets', [])))} | {sanitize_md_cell(ev.get('summary',''))} |"
                )

            p = out_dir / "version_history.md"
            atomic_write_text(p, "\n".join(lines) + "\n", encoding="utf-8")
            written["md"] = str(p)

        if "json" in fmt_list:
            bundle = {
                "exported_at": utc_now_iso(),
                "tool_version": __version__,
                "schema_version": SCHEMA_VERSION,
                "registry": reg,
                "scan_summary": scan_res["summary"],
                "history": events,
            }
            p = out_dir / "bundle.json"
            atomic_write_text(p, json.dumps(bundle, ensure_ascii=False, indent=2) + "\n")
            written["json"] = str(p)

        return written


def build_parser() -> JsonAwareArgumentParser:
    # Shared global options accepted AFTER any subcommand (using SUPPRESS so top-level values aren't overwritten)
    common = JsonAwareArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--state-dir", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--json", dest="as_json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument("--lock-timeout", type=float, default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    p = JsonAwareArgumentParser(
        prog="recman",
        description=f"轻量离线科研记录与资料版本登记助手（v{__version__}：零依赖、JSON CLI、对研究文件严格只读）",
    )
    p.add_argument(
        "--root",
        default=None,
        help="受管资料根目录（可设环境变量 RECMAN_ROOT，或在已初始化子目录内自动发现；可置于子命令前或后）",
    )
    p.add_argument(
        "--state-dir",
        default=None,
        help="账本状态目录（可设环境变量 RECMAN_STATE_DIR，默认 <root>/.recman；可置于子命令前或后）",
    )
    p.add_argument("--json", dest="as_json", action="store_true", default=False, help="以统一 JSON 信封输出结果（stdout，含错误；可置于子命令前或后）")
    p.add_argument("--lock-timeout", type=float, default=5.0, help="写入时等待并发文件锁的最大秒数（默认 5.0）")
    p.add_argument("--version", action="version", version=f"recman {__version__}")

    sub = p.add_subparsers(dest="cmd", required=True, parser_class=JsonAwareArgumentParser)

    sub.add_parser("schema", parents=[common], help="输出面向 Agent 的自描述命令/错误码/JSON 契约")

    sp = sub.add_parser("init", parents=[common], help="初始化登记账本")
    sp.add_argument("--label", default=None, help="项目/资料集显示名称")
    sp.add_argument("--idempotent", action="store_true", help="若账本已存在且健康，返回 ok=true, changed=false")

    sp = sub.add_parser("scan", parents=[common], help="只读扫描目录并列出变更/移动/重复/未登记新文件")
    sp.add_argument("--ignore", action="append", default=[], help="附加忽略通配符（可重复）")
    sp.add_argument("--all-untracked", action="store_true", help="显示全部未登记文件（默认最多显示前20条）")

    sp = sub.add_parser("duplicates", parents=[common], help="仅显示重复内容文件组")
    sp.add_argument("--ignore", action="append", default=[], help="附加忽略通配符")

    sp = sub.add_parser("register", parents=[common], help="主动登记一个本地文件（日期默认系统当天，版本默认 v1.0）")
    sp.add_argument("path", help="相对 --root 的文件路径")
    sp.add_argument("--title", required=True, help="用户登记标题")
    sp.add_argument("--date", default=None, help="登记日期 (YYYY-MM-DD，省略则用宿主系统当天日期)")
    sp.add_argument("--ver", default=None, dest="ver", help="版本号（默认 v1.0）")
    sp.add_argument("--category", default="general", help="资料类别（如 reading/experiment/decision/draft/table）")
    sp.add_argument("--note", default="", help="变更或用途备注")
    sp.add_argument("--file-id", default=None, help="自定义文件ID（省略则自动生成 REC-0001）")
    sp.add_argument("--cite", action="append", default=[], help="关联引文键（可多次指定）")
    sp.add_argument("--evidence", action="append", default=[], help="关联论文证据槽位/主张ID（可多次指定）")
    sp.add_argument("--supersedes", default=None, help="声明本文件替代哪个旧 file_id 或路径")
    sp.add_argument("--allow-duplicate", action="store_true", help="允许登记与已有条目内容指纹相同的副本")
    sp.add_argument("--idempotent", action="store_true", help="若同路径已登记且内容与参数一致，返回 ok=true, changed=false")

    sp = sub.add_parser("register-batch", parents=[common], help="从 CSV 模板原子批量登记")
    sp.add_argument("csv_file", help="CSV 路径（需含 rel_path,title,record_date,version 列）")
    sp.add_argument("--allow-duplicate", action="store_true", help="允许内容指纹重复")
    sp.add_argument("--dry-run", action="store_true", help="仅预演校验全部行，不写入账本")

    sp = sub.add_parser("show", parents=[common], help="查看单条记录的完整详情、实时同步状态、修订时间线与替代谱系")
    sp.add_argument("target", help="文件ID（如 REC-0001）或相对路径")

    sp = sub.add_parser("revise", parents=[common], help="当已登记文件内容更新后，记录新版本快照")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--ver", required=True, dest="ver", help="新版本号")
    sp.add_argument("--date", default=None, help="修订日期 (YYYY-MM-DD，默认系统当天)")
    sp.add_argument("--note", default="", help="修订说明")
    sp.add_argument("--title", default=None, help="可选：同步更新标题")
    sp.add_argument("--force-same-hash", action="store_true", help="允许内容未变时仍打新版本快照")
    sp.add_argument("--idempotent", action="store_true", help="若当前版本与磁盘指纹已匹配，返回 ok=true, changed=false")

    sp = sub.add_parser("update", parents=[common], help="更新已登记条目的元数据（同步最新修订快照，杜绝空事务）")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--title", default=None)
    sp.add_argument("--date", default=None)
    sp.add_argument("--ver", default=None, dest="ver")
    sp.add_argument("--category", default=None)
    sp.add_argument("--note", default=None)
    sp.add_argument("--supersedes", default=None)
    sp.add_argument("--clear-supersedes", action="store_true")
    sp.add_argument("--idempotent", action="store_true", help="若字段值均未变化，返回 ok=true, changed=false")

    sp = sub.add_parser("relocate", parents=[common], help="登记文件改名或移动后的新路径（保留 file_id 与引用关联）")
    sp.add_argument("target", help="文件ID 或旧相对路径")
    sp.add_argument("new_path", help="新的相对路径")
    sp.add_argument("--accept-hash-change", action="store_true", help="若移动同时修改了内容，允许一并更新指纹")
    sp.add_argument("--idempotent", action="store_true", help="若记录已位于 new_path 且指纹匹配，返回 ok=true, changed=false")

    sp = sub.add_parser("link", parents=[common], help="为文件添加引文键或论文证据槽位关联")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--cite", action="append", default=[])
    sp.add_argument("--evidence", action="append", default=[])
    sp.add_argument("--idempotent", action="store_true", help="若关联均已存在，返回 ok=true, changed=false")

    sp = sub.add_parser("unlink", parents=[common], help="从文件移除引文键或论文证据槽位关联")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--cite", action="append", default=[])
    sp.add_argument("--evidence", action="append", default=[])
    sp.add_argument("--idempotent", action="store_true", help="若关联均已不存在，返回 ok=true, changed=false")

    sp = sub.add_parser("archive", parents=[common], help="软归档条目（不删除历史，不改动本地文件）")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--idempotent", action="store_true", help="若已归档，返回 ok=true, changed=false")

    sp = sub.add_parser("restore", parents=[common], help="将已归档条目恢复为 active")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--idempotent", action="store_true", help="若已处于 active，返回 ok=true, changed=false")

    sp = sub.add_parser("list", parents=[common], help="列出已登记条目（含已被新版替代提示）")
    sp.add_argument("--status", choices=["all", "active", "archived"], default="all")
    sp.add_argument("--category", default=None)

    sp = sub.add_parser("lookup", parents=[common], help="按关键词/文件ID/引文键/证据ID/路径/指纹前缀反查")
    sp.add_argument("query_pos", nargs="?", default=None, help="可选快捷模糊查询词（等同 --query）")
    sp.add_argument("--id", dest="file_id", default=None)
    sp.add_argument("--cite", default=None)
    sp.add_argument("--evidence", default=None)
    sp.add_argument("--path", default=None)
    sp.add_argument("--hash", dest="hash_prefix", default=None)
    sp.add_argument("--query", default=None)

    sp = sub.add_parser("history", parents=[common], help="查看可撤销的操作履历")
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--id", dest="file_id", default=None)

    sp = sub.add_parser("undo", parents=[common], help="撤销最近操作或回滚到指定交易号之后（仅改账本，不改文件）")
    sp.add_argument("--steps", type=int, default=1)
    sp.add_argument("--to", dest="to_tx", default=None, help="回滚到指定 TX-XXXX（含 TX-0000）之后的状态（支持 --idempotent）")
    sp.add_argument("--dry-run", action="store_true", help="仅预览撤销影响，不实际写入")
    sp.add_argument("--idempotent", action="store_true", help="仅与 --to TX-XXXX 合用：若已处于目标状态则返回 changed=false")

    sp = sub.add_parser("redo", parents=[common], help="重做最近被 undo 的账本操作（仅改账本，不改文件）")
    sp.add_argument("--steps", type=int, default=1)
    sp.add_argument("--dry-run", action="store_true", help="仅预览重做影响，不实际写入")

    sp = sub.add_parser("export", parents=[common], help="导出清单CSV、证据链桥接表CSV、Markdown履历与JSON备份包")
    sp.add_argument("--out-dir", required=True, help="导出目录（建议放在受管目录之外）")
    sp.add_argument("--formats", default="all", help="逗号分隔: csv,bridge,md,json 或 all")
    sp.add_argument("--utf8-bom", action="store_true", help="CSV使用UTF-8-BOM以便Excel直接打开")
    sp.add_argument("--no-csv-escape", action="store_true", help="关闭CSV公式前缀转义")
    sp.add_argument("--allow-inside-root", action="store_true", help="允许导出到受管目录内（默认禁止）")

    sp = sub.add_parser("restore-backup", parents=[common], help="从导出的 bundle.json 备份包完整恢复账本与操作履历")
    sp.add_argument("bundle_file", help="导出的 bundle.json 路径")
    sp.add_argument("--force", action="store_true", help="允许覆盖目标状态目录中已有的账本")
    sp.add_argument("--idempotent", action="store_true", help="若目标目录已与该备份包一致，返回 ok=true, changed=false")
    sp.add_argument("--dry-run", action="store_true", help="仅校验备份包完整性，不写入状态目录")

    sub.add_parser("verify", parents=[common], help="校验 registry.json 与 history.jsonl 一致性并给出结构化修复建议")
    sp = sub.add_parser("rebuild", parents=[common], help="从 history.jsonl 重建损坏的 registry.json（保留自定义标签）")
    sp.add_argument("--salvage", action="store_true", help="跳过损坏日志行并备份原日志后尽力恢复")
    sp.add_argument("--dry-run", action="store_true", help="仅预演重放结果，不写入文件")

    return p


def emit_json_success(cmd: str, data: Dict[str, Any], changed: bool) -> None:
    envelope = {
        "ok": True,
        "command": cmd,
        "api_version": API_VERSION,
        "schema_version": SCHEMA_VERSION,
        "tool_version": __version__,
        "changed": changed,
        "data": data,
    }
    print(json.dumps(envelope, ensure_ascii=False, indent=2))


def emit_json_error(cmd: Optional[str], exc: RecmanError) -> None:
    envelope = {
        "ok": False,
        "command": cmd,
        "api_version": API_VERSION,
        "schema_version": SCHEMA_VERSION,
        "tool_version": __version__,
        "changed": False,
        "error": exc.to_dict(),
    }
    print(json.dumps(envelope, ensure_ascii=False, indent=2))


def print_kv_human(data: Dict[str, Any]) -> None:
    for k, v in data.items():
        if k == "record" and isinstance(v, dict):
            continue
        print(f"{k}: {v}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdio_utf8()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    wants_json = "--json" in raw_argv
    cmd_hint: Optional[str] = None
    parser = build_parser()

    try:
        args = parser.parse_args(raw_argv)
        wants_json = bool(args.as_json)
        cmd_hint = args.cmd

        if args.cmd == "schema":
            spec = get_schema_specification()
            if wants_json:
                emit_json_success("schema", spec, changed=False)
            else:
                print(f"recman v{__version__} (api_version={API_VERSION}, schema_version={SCHEMA_VERSION})")
                print("Commands:", ", ".join(spec["commands"].keys()))
                print("Tip: run `recman schema --json` for full machine-readable contract.")
            return 0

        root_path, state_dir = discover_root_and_state(args.root, args.state_dir, args.cmd)
        ledger = RecordLedger(root_path, state_dir=state_dir, lock_timeout=args.lock_timeout)

        if args.cmd == "init":
            reg, changed = ledger.init(label=args.label, idempotent=args.idempotent)
            out = {
                "status": "initialized" if changed else "already_initialized",
                "root": str(ledger.root),
                "state_dir": str(ledger.state_dir),
                "root_label": reg["root_label"],
                "last_tx_id": reg.get("last_tx_id"),
            }
            if wants_json:
                emit_json_success("init", out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd == "scan":
            res = ledger.scan_filesystem(extra_ignores=args.ignore)
            if wants_json:
                emit_json_success("scan", res, changed=False)
            else:
                s = res["summary"]
                print(
                    f"[SCAN] 根目录: {res['root']} | 磁盘文件: {res['total_disk_files']} | "
                    f"正常: {s['ok']} | 变更: {s['modified']} | 疑似移动: {s['moved']} | "
                    f"缺失: {s['missing']} | 未登记新文件: {s['untracked']} | 重复组: {s['duplicate_groups']} | 空文件: {s['empty_files']}"
                )
                for m in res["modified"]:
                    print(
                        f"  [变更] {m['file_id']} {m['rel_path']} ({m['recorded_sha256_12']} -> {m['disk_sha256_12']}) "
                        f"| 建议: revise {m['file_id']} --ver <新版本>"
                    )
                for mv in res["moved"]:
                    cand0 = mv["candidate_paths"][0]
                    print(
                        f"  [移动] {mv['file_id']} {mv['old_rel_path']} -> 候选 {mv['candidate_paths']} "
                        f"| 建议: relocate {mv['file_id']} \"{cand0}\""
                    )
                for ms in res["missing"]:
                    print(f"  [缺失] {ms['file_id']} {ms['rel_path']} | 建议: 核查文件或 archive {ms['file_id']}")
                for g in res["duplicate_groups"]:
                    paths = ", ".join(f["rel_path"] for f in g["files"])
                    print(f"  [重复] {g['sha256_12']} ({g['size_bytes']} B): {paths}")
                if res["untracked"]:
                    limit = len(res["untracked"]) if args.all_untracked else 20
                    for item in res["untracked"][:limit]:
                        print(f"  [未登记] {item['rel_path']} ({item['size_bytes']} B)")
                    remaining = len(res["untracked"]) - limit
                    if remaining > 0:
                        print(f"  ... 其余 {remaining} 个未登记文件（附加 --all-untracked 查看全部）")
                for w in res["warnings"]:
                    print(f"  [告警] {w['type']} {w['path']}: {w['message']}")

        elif args.cmd == "duplicates":
            res = ledger.scan_filesystem(extra_ignores=args.ignore)
            out = {"duplicate_groups": res["duplicate_groups"], "empty_files": res["empty_files"]}
            if wants_json:
                emit_json_success("duplicates", out, changed=False)
            else:
                print(f"非空重复组: {len(out['duplicate_groups'])} | 0字节空文件: {len(out['empty_files'])}")
                for g in out["duplicate_groups"]:
                    print(f"  - {g['sha256_12']} ({g['size_bytes']} B):")
                    for f in g["files"]:
                        ids = ",".join(f["registered_ids"]) or "未登记"
                        print(f"      {f['rel_path']} [{ids}]")

        elif args.cmd == "register":
            rec, ev, changed = ledger.register(
                rel_or_path=args.path,
                title=args.title,
                record_date=args.date,
                version=args.ver,
                category=args.category,
                note=args.note,
                file_id=args.file_id,
                cite_keys=args.cite,
                evidence_ids=args.evidence,
                supersedes=args.supersedes,
                allow_duplicate=args.allow_duplicate,
                idempotent=args.idempotent,
            )
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "record_date": rec["record_date"],
                "version": rec["version"],
                "rel_path": rec["rel_path"],
                "sha256": rec["sha256"],
                "sha256_12": rec["sha256_12"],
                "record": rec,
            }
            if wants_json:
                emit_json_success("register", out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd == "register-batch":
            created, ev, changed = ledger.register_batch_csv(
                Path(args.csv_file), allow_duplicate=args.allow_duplicate, dry_run=args.dry_run
            )
            out = {
                "dry_run": args.dry_run,
                "tx_id": ev["tx_id"] if ev else None,
                "count": len(created),
                "file_ids": [r["file_id"] for r in created],
            }
            if wants_json:
                emit_json_success("register-batch", out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd == "show":
            rec = ledger.show_record(args.target)
            if wants_json:
                emit_json_success("show", {"record": rec}, changed=False)
            else:
                print(f"=== {rec['file_id']} [{rec['status']} | 磁盘:{rec['sync_status']}] ===")
                if rec.get("superseded_by"):
                    print(f"[注意] 本版本已被新版替代: {', '.join(rec['superseded_by'])}")
                print(f"标题: {rec['title']}")
                print(f"路径: {rec['rel_path']}")
                print(f"当前版本: {rec['version']} | 日期: {rec['record_date']} | 分类: {rec['category']}")
                print(f"指纹: {rec['sha256'][:12]} ({rec['size_bytes']} B)")
                if rec.get("supersedes"):
                    print(f"替代旧版: {rec['supersedes']}")
                if rec.get("cite_keys"):
                    print(f"引文键: {', '.join(rec['cite_keys'])}")
                if rec.get("evidence_ids"):
                    print(f"证据槽位: {', '.join(rec['evidence_ids'])}")
                if rec.get("note"):
                    print(f"备注: {rec['note']}")
                print(f"修订历史 ({len(rec.get('revisions', []))} 版):")
                for rv in rec.get("revisions", []):
                    note_s = f" | {rv['note']}" if rv.get("note") else ""
                    print(
                        f"  #{rv['rev_no']} {rv['version']} ({rv['record_date']}) "
                        f"sha256={rv['sha256'][:12]} path={rv['rel_path']}{note_s}"
                    )

        elif args.cmd == "revise":
            rec, ev, changed = ledger.revise(
                target=args.target,
                version=args.ver,
                record_date=args.date,
                note=args.note,
                title=args.title,
                force_same_hash=args.force_same_hash,
                idempotent=args.idempotent,
            )
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "version": rec["version"],
                "sha256": rec["sha256"],
                "sha256_12": rec["sha256_12"],
                "record": rec,
            }
            if wants_json:
                emit_json_success("revise", out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd == "update":
            rec, ev, changed = ledger.update_metadata(
                target=args.target,
                title=args.title,
                record_date=args.date,
                version=args.ver,
                category=args.category,
                note=args.note,
                supersedes=args.supersedes,
                clear_supersedes=args.clear_supersedes,
                idempotent=args.idempotent,
            )
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "summary": ev["summary"] if ev else f"无变化 ({rec['file_id']})",
                "record": rec,
            }
            if wants_json:
                emit_json_success("update", out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd == "relocate":
            rec, ev, changed = ledger.relocate(
                args.target,
                args.new_path,
                accept_hash_change=args.accept_hash_change,
                idempotent=args.idempotent,
            )
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "rel_path": rec["rel_path"],
                "record": rec,
            }
            if wants_json:
                emit_json_success("relocate", out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd in ("link", "unlink"):
            rec, ev, changed = ledger.link(
                args.target,
                cite_keys=args.cite,
                evidence_ids=args.evidence,
                remove=(args.cmd == "unlink"),
                idempotent=args.idempotent,
            )
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "cite_keys": rec["cite_keys"],
                "evidence_ids": rec["evidence_ids"],
                "record": rec,
            }
            if wants_json:
                emit_json_success(args.cmd, out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd in ("archive", "restore"):
            rec, ev, changed = ledger.set_status(
                args.target,
                "archived" if args.cmd == "archive" else "active",
                idempotent=args.idempotent,
            )
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "status": rec["status"],
                "record": rec,
            }
            if wants_json:
                emit_json_success(args.cmd, out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd == "list":
            reg = ledger.load_registry()
            sup_map = build_superseded_by_map(reg["records"])
            items = []
            for fid, rec in sorted(reg["records"].items()):
                if args.status != "all" and rec.get("status", "active") != args.status:
                    continue
                if args.category and rec.get("category") != args.category:
                    continue
                items.append(decorate_record(rec, sup_map))
            if wants_json:
                emit_json_success("list", {"count": len(items), "records": items}, changed=False)
            else:
                for rec in items:
                    sup_tag = f" [已被 {','.join(rec['superseded_by'])} 替代]" if rec.get("superseded_by") else ""
                    print(
                        f"{rec['file_id']} [{rec['status']}] {rec['version']} ({rec['record_date']}) "
                        f"{rec['title']} -> {rec['rel_path']} ({rec['sha256'][:12]}){sup_tag}"
                    )

        elif args.cmd == "lookup":
            eff_query = args.query if args.query is not None else args.query_pos
            items = ledger.lookup(
                file_id=args.file_id,
                cite_key=args.cite,
                evidence_id=args.evidence,
                rel_path=args.path,
                hash_prefix=args.hash_prefix,
                query=eff_query,
            )
            if wants_json:
                emit_json_success("lookup", {"count": len(items), "records": items}, changed=False)
            else:
                print(f"匹配条目: {len(items)}")
                for rec in items:
                    sup_tag = f" [已被 {','.join(rec['superseded_by'])} 替代]" if rec.get("superseded_by") else ""
                    print(
                        f"  {rec['file_id']} [{rec['version']}] {rec['title']} -> {rec['rel_path']} "
                        f"| cite={rec['cite_keys']} | evidence={rec['evidence_ids']}{sup_tag}"
                    )

        elif args.cmd == "history":
            events = ledger.load_history()
            if args.file_id:
                events = [e for e in events if args.file_id in e.get("targets", [])]
            events = events[-args.limit :] if args.limit > 0 else events
            if wants_json:
                emit_json_success("history", {"count": len(events), "events": events}, changed=False)
            else:
                for ev in reversed(events):
                    print(f"{ev['tx_id']} | {ev['timestamp']} | {ev['action']} | {ev['summary']}")

        elif args.cmd == "undo":
            res, changed = ledger.undo(
                steps=args.steps, to_tx=args.to_tx, dry_run=args.dry_run, idempotent=args.idempotent
            )
            if wants_json:
                emit_json_success("undo", res, changed=changed)
            else:
                print_kv_human(res)

        elif args.cmd == "redo":
            res, changed = ledger.redo(steps=args.steps, dry_run=args.dry_run)
            if wants_json:
                emit_json_success("redo", res, changed=changed)
            else:
                print_kv_human(res)

        elif args.cmd == "export":
            fmts = (
                ("csv", "bridge", "md", "json")
                if args.formats.strip().lower() == "all"
                else tuple(x.strip().lower() for x in args.formats.split(",") if x.strip())
            )
            written = ledger.export_all(
                out_dir=Path(args.out_dir),
                formats=fmts,
                utf8_bom=args.utf8_bom,
                escape_csv_formulas=not args.no_csv_escape,
                allow_inside_root=args.allow_inside_root,
            )
            if wants_json:
                emit_json_success("export", {"files": written}, changed=False)
            else:
                print_kv_human(written)

        elif args.cmd == "restore-backup":
            res, changed = ledger.restore_backup(
                Path(args.bundle_file),
                force=args.force,
                idempotent=args.idempotent,
                dry_run=args.dry_run,
            )
            if wants_json:
                emit_json_success("restore-backup", res, changed=changed)
            else:
                print_kv_human(res)

        elif args.cmd == "verify":
            res = ledger.inspect_integrity()
            if wants_json:
                emit_json_success("verify", res, changed=False)
            else:
                print_kv_human(res)

        elif args.cmd == "rebuild":
            res, changed = ledger.rebuild(salvage=args.salvage, dry_run=args.dry_run)
            if wants_json:
                emit_json_success("rebuild", res, changed=changed)
            else:
                print_kv_human(res)

        return 0
    except BrokenPipeError:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            os.close(devnull)
        except OSError:
            pass
        return 0
    except RecmanError as exc:
        if wants_json:
            emit_json_error(cmd_hint, exc)
        else:
            print(f"[错误:{exc.code}] {exc.message}", file=sys.stderr)
            if exc.recommended_action:
                print(f"[建议] {exc.recommended_action}", file=sys.stderr)
        return exc.exit_code
    except OSError as exc:
        wrapped = RecmanError(
            f"文件系统 I/O 错误: {exc}",
            code="IO_ERROR",
            exit_code=1,
            retryable=False,
            details={"os_error": str(exc)},
        )
        if wants_json:
            emit_json_error(cmd_hint, wrapped)
        else:
            print(f"[错误:IO_ERROR] {wrapped.message}", file=sys.stderr)
        return 1
    except Exception as exc:
        wrapped = RecmanError(
            f"未预期内部错误: {type(exc).__name__}: {exc}",
            code="INTERNAL_ERROR",
            exit_code=1,
            retryable=False,
            details={"exception_type": type(exc).__name__, "exception_message": str(exc)},
        )
        if wants_json:
            emit_json_error(cmd_hint, wrapped)
        else:
            print(f"[错误:INTERNAL_ERROR] {wrapped.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
