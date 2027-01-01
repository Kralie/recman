#!/usr/bin/env python3
"""
recman — Lightweight Offline Local Project Work-Log & File Version Manager CLI (v1.0.0rc5)

Maintainer: Kralie (https://github.com/Kralie/recman)
License: PolyForm Noncommercial License 1.0.0 (PolyForm-Noncommercial-1.0.0)

Design goals:
- Zero external dependencies (Python 3.9+ standard library only).
- 100% offline: zero network calls, zero telemetry, zero external services.
- Strictly read-only on managed project files: never renames, moves, edits, or
  deletes files inside the managed root directory ("originals stay in place").
- Low-friction local record & version layer for everyday projects (software
  development, writing, study, design, personal projects, and optional research)
  as well as AI-agent workflows (`AGENTS.md` / `CLAUDE.md` / `项目说明.md`):
  * `status` for a 1-second read-only snapshot of where you left off, disk changes,
    pending reconfirmations, and tailored next commands (works even before `init`);
  * `log` (`--what/--why/--next --attach-changed`) for 1-step daily capture with
    read-only SHA-256 change detection (auto-attaching new files as `draft`,
    automatically demoting edited `official`/`milestone` files back to `draft`
    and suspending approved ref/evidence links until explicit `promote`, and storing
    immutable per-file historical snapshots inside every `LOG-XXXX` entry);
  * `promote` for explicit `draft -> official|milestone` graduation and 1-step
    link/evidence re-confirmation;
  * `digest` for period-accurate Markdown/JSON progress summaries (resolving
    historical revisions within the requested date window);
  * `view` for a 100% offline, zero-server, bilingual (中文/EN) single-file
    interactive HTML Workbench;
  * `checkup`, scoped & format-aware `baseline-draft` (Markdown/Word/Excel/PPT/BibTeX/ipynb),
    and 17-column `evidence_bridge.csv` v1.1 (`--official-only` & pending-link guards,
    preserving full PaperRigor compatibility).
- Plain-text human-readable state (registry.json + WAL append-only history.jsonl)
  stored in a dedicated state directory.
- Uniform `--json` CLI contract + self-describing `schema --json` + concise
  Agent `SKILL.md` (no MCP daemon required).
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import csv
import datetime as dt
import fnmatch
import hashlib
import html
import io
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

try:
    import fcntl  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover (non-POSIX)
    fcntl = None

try:
    import msvcrt  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover (non-Windows)
    msvcrt = None

__version__ = "1.0.0rc5"
SCHEMA_VERSION = "1.0"
API_VERSION = "1"
BRIDGE_SCHEMA_VERSION = "1.1"
SUPPORTED_EXPORT_FORMATS = ("csv", "bridge", "md", "json", "log", "html")
VALID_STAGES = ("draft", "official", "milestone")
VALID_LOG_KINDS = (
    "note",
    "decision",
    "dev",
    "writing",
    "design",
    "study",
    "meeting",
    "review",
    "release",
    "experiment",
    "reading",
    "analysis",
)

DEFAULT_GUIDE_DOC_LOWER = {"agents.md", "claude.md"}
DEFAULT_GUIDE_DOC_EXACT_NFC = {"项目说明.md"}

MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\r\n]+)\)")
INLINE_CODE_RE = re.compile(r"`([^`\r\n]+)`")
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
PLAUSIBLE_EXT_RE = re.compile(r"\.([A-Za-z0-9]{1,10})$")
FILENAME_DATE_RE = re.compile(
    r"(?:^|[^0-9])((?:19|20)\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])(?:[^0-9]|$)"
)
FILENAME_VER_RE = re.compile(r"(?:^|[-_.])(v\d+(?:\.\d+)*)(?:[-_.]|$)", re.IGNORECASE)
BIB_ENTRY_RE = re.compile(r"@([A-Za-z]+)\s*\{\s*([^,\s{}\"'()]+)\s*,")
MAX_METADATA_READ_BYTES = 262144  # 256 KiB cap for safe read-only native metadata parsing

BACKUP_PATH_TOKENS = {
    "backup",
    "backups",
    "bak",
    "old",
    "archive",
    "archived",
    "archives",
    "deprecated",
    "legacy",
    "tmp",
    "temp",
    "copy",
    "dup",
    "duplicate",
    "duplicates",
    "trash",
}
BACKUP_CJK_SUBSTRINGS = ("备份", "副本", "旧版", "归档", "作废", "废弃")

DRAFT_PATH_TOKENS = {
    "draft",
    "drafts",
    "wip",
    "tmp",
    "temp",
    "scratch",
    "sandbox",
    "rough",
    "sketch",
    "unverified",
    "working",
}
DRAFT_CJK_SUBSTRINGS = ("草稿", "初稿", "临时", "暂存", "待定", "试跑", "草图")

KNOWN_FILE_EXTENSIONS = {
    "md", "txt", "rst", "tex", "bib", "cls", "sty", "org", "adoc", "epub",
    "csv", "tsv", "xls", "xlsx", "ods", "numbers",
    "json", "jsonl", "yaml", "yml", "toml", "xml", "ini", "cfg", "graphql", "proto",
    "pdf", "doc", "docx", "ppt", "pptx", "odt", "odp", "rtf", "pages", "key",
    "png", "jpg", "jpeg", "gif", "svg", "tif", "tiff", "webp", "eps", "bmp",
    "fig", "sketch", "xd", "psd", "ai", "blend", "drawio", "excalidraw",
    "py", "r", "rmd", "qmd", "ipynb", "sh", "bash", "zsh", "ps1", "bat",
    "sql", "js", "ts", "jsx", "tsx", "vue", "svelte", "html", "htm", "css", "scss", "less",
    "c", "cpp", "h", "hpp", "java", "kt", "swift", "go", "rs", "rb", "php", "jl", "m", "mat",
    "parquet", "feather", "h5", "hdf5", "h5ad", "nc", "rds", "rda", "rdata", "sav", "dta",
    "pdb", "cif", "mmcif", "sdf", "mol", "mol2", "fasta", "fa", "fq", "fastq",
    "vcf", "bed", "gff", "gff3", "gtf", "bam", "sam",
    "zip", "tar", "gz", "tgz", "bz2", "xz", "7z",
    "log", "out", "err", "dat", "raw", "bin", "npy", "npz", "pkl", "pt", "pth", "ckpt", "onnx",
    "wav", "mp3", "mp4", "mov", "avi", "mkv", "webm", "flac", "m4a",
}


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
    ".~lock.*",
    ".obsidian/workspace*",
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


def validate_stage(stage: str) -> str:
    s = stage.strip().lower()
    if s not in VALID_STAGES:
        raise RecmanError(
            f"无效的阶段标识 stage: '{stage}'（仅支持 {', '.join(VALID_STAGES)}）",
            code="INVALID_STAGE",
            exit_code=1,
            details={"value": stage, "valid_stages": list(VALID_STAGES)},
        )
    return s


def validate_log_kind(kind: str) -> str:
    s = (kind or "note").strip().lower()
    if not s:
        return "note"
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", s):
        raise RecmanError(
            f"无效的记录类型 kind: '{kind}'（常用: {', '.join(VALID_LOG_KINDS)}）",
            code="VALIDATION_ERROR",
            exit_code=1,
            details={"value": kind, "recommended_kinds": list(VALID_LOG_KINDS)},
        )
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


def _make_approved_snapshot(rec: Dict[str, Any], confirmed_at: Optional[str] = None) -> Dict[str, Any]:
    """Capture an immutable snapshot of the last confirmed official/milestone state."""
    revs = rec.get("revisions") or []
    rev_no = int(revs[-1].get("rev_no", len(revs))) if revs else 1
    sha = rec.get("sha256", "")
    return {
        "rev_no": rev_no,
        "version": rec.get("version", ""),
        "record_date": rec.get("record_date", ""),
        "rel_path": rec.get("rel_path", ""),
        "sha256": sha,
        "sha256_12": sha[:12],
        "stage": rec.get("stage") or "official",
        "evidence_ids": sorted(set(rec.get("evidence_ids", []))),
        "confirmed_at": confirmed_at or rec.get("updated_at") or utc_now_iso(),
    }


def _demote_official_on_content_change(rec: Dict[str, Any], now: str) -> Dict[str, Any]:
    """
    Guard against silent inheritance of `official`/`milestone` and approved `evidence_ids`
    onto newly edited, unverified file bytes.
    Call BEFORE mutating rec["sha256"] / rec["version"] / rec["revisions"].
    """
    old_stage = rec.get("stage") or "official"
    if old_stage in ("official", "milestone"):
        approved_snap = _make_approved_snapshot(rec, confirmed_at=rec.get("updated_at") or now)
        rec["approved_snapshot"] = approved_snap
        rec["stage"] = "draft"
        active_evids = sorted(set(rec.get("evidence_ids", [])))
        if active_evids:
            merged_pending = sorted(set(rec.get("pending_evidence_ids", [])) | set(active_evids))
            rec["pending_evidence_ids"] = merged_pending
            rec["evidence_ids"] = []
        else:
            rec.setdefault("pending_evidence_ids", [])
        return {
            "demoted": True,
            "old_stage": old_stage,
            "suspended_evidence_ids": active_evids,
            "approved_snapshot": approved_snap,
        }
    rec.setdefault("pending_evidence_ids", [])
    return {
        "demoted": False,
        "old_stage": old_stage,
        "suspended_evidence_ids": [],
        "approved_snapshot": rec.get("approved_snapshot"),
    }


def _make_log_file_snapshot(rec: Dict[str, Any], action: str) -> Dict[str, Any]:
    """Create an immutable per-file snapshot recorded inside a LOG-XXXX entry at log creation time."""
    revs = rec.get("revisions") or []
    rev_no = int(revs[-1].get("rev_no", len(revs))) if revs else 1
    sha = rec.get("sha256", "")
    return {
        "file_id": rec["file_id"],
        "rel_path": rec.get("rel_path", ""),
        "title": rec.get("title", ""),
        "rev_no": rev_no,
        "version": rec.get("version", ""),
        "record_date": rec.get("record_date", ""),
        "stage": rec.get("stage") or "official",
        "sha256": sha,
        "sha256_12": sha[:12],
        "action": action,
        "evidence_ids": sorted(set(rec.get("evidence_ids", []))),
        "pending_evidence_ids": sorted(set(rec.get("pending_evidence_ids", []))),
    }


def _resolve_log_linked_files(ent: Dict[str, Any], records: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Resolve linked files for a work-log entry, strictly separating historical at-log-time state
    (`at_log_time`) from current live registry state (`current`) and computing `changed_since_log`.
    Gracefully handles legacy v1.0.0rc3 logs that predate `file_snapshots` (`snapshot_available=False`).
    """
    snap_by_fid: Dict[str, Dict[str, Any]] = {}
    for s in ent.get("file_snapshots") or []:
        if isinstance(s, dict) and s.get("file_id"):
            snap_by_fid[s["file_id"]] = s

    out: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    ordered_fids: List[str] = list(ent.get("file_ids", []))
    for fid in snap_by_fid:
        if fid not in ordered_fids:
            ordered_fids.append(fid)

    for fid in ordered_fids:
        if fid in seen:
            continue
        seen.add(fid)
        snap = snap_by_fid.get(fid)
        rec = records.get(fid)
        cur_obj: Optional[Dict[str, Any]] = None
        if rec is not None:
            revs = rec.get("revisions") or []
            cur_rev_no = int(revs[-1].get("rev_no", len(revs))) if revs else 1
            cur_sha = rec.get("sha256", "")
            cur_obj = {
                "file_id": fid,
                "rel_path": rec.get("rel_path", ""),
                "title": rec.get("title", ""),
                "rev_no": cur_rev_no,
                "version": rec.get("version", ""),
                "record_date": rec.get("record_date", ""),
                "stage": rec.get("stage") or "official",
                "status": rec.get("status", "active"),
                "sha256": cur_sha,
                "sha256_12": cur_sha[:12],
                "evidence_ids": sorted(set(rec.get("evidence_ids", []))),
                "pending_evidence_ids": sorted(set(rec.get("pending_evidence_ids", []))),
            }

        if snap is not None:
            hist_sha = snap.get("sha256", "")
            hist_obj = {
                "file_id": fid,
                "rel_path": snap.get("rel_path", ""),
                "title": snap.get("title", ""),
                "rev_no": int(snap.get("rev_no", 1)),
                "version": snap.get("version", ""),
                "record_date": snap.get("record_date", ""),
                "stage": snap.get("stage") or "official",
                "sha256": hist_sha,
                "sha256_12": snap.get("sha256_12") or hist_sha[:12],
                "action": snap.get("action", "linked_existing"),
                "evidence_ids": sorted(set(snap.get("evidence_ids", []))),
                "pending_evidence_ids": sorted(set(snap.get("pending_evidence_ids", []))),
            }
            changes_since: List[str] = []
            if cur_obj is None:
                changes_since.append("missing_from_registry")
            else:
                if cur_obj["rel_path"] != hist_obj["rel_path"]:
                    changes_since.append("rel_path")
                if cur_obj["version"] != hist_obj["version"]:
                    changes_since.append("version")
                if cur_obj["stage"] != hist_obj["stage"]:
                    changes_since.append("stage")
                if cur_obj["sha256"] != hist_obj["sha256"]:
                    changes_since.append("sha256")
                if cur_obj["status"] != "active":
                    changes_since.append("archived")
            out.append(
                {
                    "file_id": fid,
                    "rel_path": hist_obj["rel_path"],
                    "title": hist_obj["title"],
                    "rev_no": hist_obj["rev_no"],
                    "version": hist_obj["version"],
                    "record_date": hist_obj["record_date"],
                    "stage": hist_obj["stage"],
                    "sha256": hist_obj["sha256"],
                    "sha256_12": hist_obj["sha256_12"],
                    "action": hist_obj["action"],
                    "evidence_ids": hist_obj["evidence_ids"],
                    "pending_evidence_ids": hist_obj["pending_evidence_ids"],
                    "snapshot_available": True,
                    "at_log_time": hist_obj,
                    "current": cur_obj,
                    "changed_since_log": bool(changes_since),
                    "changes_since_log": changes_since,
                }
            )
        elif cur_obj is not None:
            # Legacy v1.0.0rc3 entry without file_snapshots: explicitly mark snapshot_available=False
            out.append(
                {
                    "file_id": fid,
                    "rel_path": cur_obj["rel_path"],
                    "title": cur_obj["title"],
                    "rev_no": cur_obj["rev_no"],
                    "version": cur_obj["version"],
                    "record_date": cur_obj["record_date"],
                    "stage": cur_obj["stage"],
                    "sha256": cur_obj["sha256"],
                    "sha256_12": cur_obj["sha256_12"],
                    "action": "legacy_no_snapshot",
                    "evidence_ids": cur_obj["evidence_ids"],
                    "pending_evidence_ids": cur_obj["pending_evidence_ids"],
                    "snapshot_available": False,
                    "at_log_time": None,
                    "current": cur_obj,
                    "changed_since_log": None,
                    "changes_since_log": [],
                }
            )
    return out


def _format_linked_file_label(lf: Dict[str, Any], markdown: bool = False) -> str:
    """Format a work-log linked file unambiguously showing historical at-log-time state vs current state."""
    fid = lf["file_id"]
    if lf.get("snapshot_available"):
        hist = lf.get("at_log_time") or lf
        cur = lf.get("current")
        if markdown:
            base = (
                f"`{sanitize_md_cell(hist['rel_path'])}` (`{fid}`, "
                f"当时: {sanitize_md_cell(hist['version'])}, {hist['stage']}, `{hist['sha256_12']}`"
            )
            if lf.get("changed_since_log") and cur:
                path_diff = (
                    f", 路径→`{sanitize_md_cell(cur['rel_path'])}`"
                    if cur["rel_path"] != hist["rel_path"]
                    else ""
                )
                arch_diff = ", archived" if cur.get("status") != "active" else ""
                base += (
                    f" -> 当前: {sanitize_md_cell(cur['version'])}, {cur['stage']}, "
                    f"`{cur['sha256_12']}`{path_diff}{arch_diff}"
                )
            elif lf.get("changed_since_log") and not cur:
                base += " -> 当前: 已不在账本"
            return base + ")"
        base = f"{fid}:{hist['rel_path']} (当时: {hist['version']}, {hist['stage']}, {hist['sha256_12']}"
        if lf.get("changed_since_log") and cur:
            path_diff = f", 路径->{cur['rel_path']}" if cur["rel_path"] != hist["rel_path"] else ""
            arch_diff = ", archived" if cur.get("status") != "active" else ""
            base += f" -> 当前: {cur['version']}, {cur['stage']}, {cur['sha256_12']}{path_diff}{arch_diff}"
        elif lf.get("changed_since_log") and not cur:
            base += " -> 当前: 已不在账本"
        return base + ")"

    cur = lf.get("current") or lf
    if markdown:
        return (
            f"`{sanitize_md_cell(cur['rel_path'])}` (`{fid}`, "
            f"无历史快照·当前: {sanitize_md_cell(cur['version'])}, {cur['stage']}, `{cur['sha256_12']}`)"
        )
    return f"{fid}:{cur['rel_path']} (无历史快照·当前: {cur['version']}, {cur['stage']}, {cur['sha256_12']})"


def decorate_record(rec: Dict[str, Any], sup_map: Dict[str, List[str]]) -> Dict[str, Any]:
    out = copy.deepcopy(rec)
    out["sha256_12"] = out.get("sha256", "")[:12]
    out["superseded_by"] = sup_map.get(out["file_id"], [])
    out.setdefault("stage", "official")
    out.setdefault("pending_evidence_ids", [])
    out.setdefault("approved_snapshot", None)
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


def is_default_guide_doc(rel_posix: str) -> bool:
    """Return True if rel_posix is a default AI/project guide doc (AGENTS.md / CLAUDE.md / 项目说明.md)."""
    base = posixpath.basename(rel_posix)
    if base.lower() in DEFAULT_GUIDE_DOC_LOWER:
        return True
    if nfc_norm(base) in DEFAULT_GUIDE_DOC_EXACT_NFC:
        return True
    return False


def _has_plausible_file_ext(token: str) -> bool:
    base = posixpath.basename(token.rstrip("/"))
    m = PLAUSIBLE_EXT_RE.search(base)
    if not m:
        return False
    ext = m.group(1)
    # Require at least one ASCII letter so versions/numbers like v1.0, 3.12, 0.05 are never mistaken for file extensions.
    if not any(ch.isalpha() for ch in ext):
        return False
    # Reject bare leading-dot hidden names without basename like ".csv"
    stem = base[: m.start()]
    if not stem or stem == ".":
        return False
    return True


def _clean_markdown_link_target(raw_target: str) -> Optional[str]:
    """Normalize a Markdown link target and return None if it is external, anchor-only, or a placeholder."""
    s = raw_target.strip()
    if not s:
        return None
    if s.startswith("<") and ">" in s:
        end_idx = s.find(">")
        inner = s[1:end_idx].strip()
        # Distinguish `<path with spaces.md>` from placeholder `<file_path>`
        if not inner or ("/" not in inner and not _has_plausible_file_ext(inner)):
            return None
        s = inner
    else:
        # Strip optional title part: target "title" or target 'title'
        parts = s.split(None, 1)
        s = parts[0]

    s = s.split("#", 1)[0].split("?", 1)[0].strip()
    if not s:
        return None
    if URL_SCHEME_RE.match(s) or s.startswith("//") or s.startswith("~"):
        return None
    if any(ch in s for ch in ("<", ">", "{", "}", "*", "?", "|", '"', "'")):
        return None
    s = unquote(s).replace("\\", "/")
    if not s or s.startswith("/") or s in (".", ".."):
        return None
    return s


def _classify_inline_code_token(raw_token: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Classify an inline backtick span as an explicit local file reference candidate.
    Returns (cleaned_token, candidate_kind) where candidate_kind is:
      - 'inline_path' for explicit relative paths (with '/' and plausible extension or ./ / ../)
      - 'bare_filename' for bare filenames with a known scientific/doc file extension
      - None for commands, flags, URLs, ratios (yes/no, active/archived), versions, or placeholders.
    """
    s = raw_token.strip()
    if not s or len(s) > 260:
        return None, None
    # Strip wrapping quotes occasionally used inside inline code
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    if not s:
        return None, None
    if any(ch.isspace() for ch in s):
        return None, None
    if s.startswith(("-", "$", "~", "/", "#")) or URL_SCHEME_RE.match(s):
        return None, None
    if any(ch in s for ch in ("<", ">", "{", "}", "*", "?", "|", '"', "'", ";", "=", "(", ")", "[", "]", ",", ":")):
        return None, None
    s_norm = s.replace("\\", "/")
    if s_norm in (".", "..", "./", "../"):
        return None, None

    if "/" in s_norm:
        # Explicit relative path: must start with ./ or ../ OR end with a plausible file extension
        # (so ratios/alternatives like `active/archived`, `yes/no`, `Linux/macOS`, `v1/v2` are ignored).
        trimmed = s_norm.rstrip("/")
        if s_norm.startswith(("./", "../")) or _has_plausible_file_ext(trimmed):
            return s_norm, "inline_path"
        return None, None

    # Bare filename without '/': require a known file extension and reject version/numeric tokens
    m = PLAUSIBLE_EXT_RE.search(s_norm)
    if m and m.group(1).lower() in KNOWN_FILE_EXTENSIONS:
        stem = s_norm[: m.start()]
        if stem and not stem.startswith(".") and not re.match(r"^v?\d+(?:\.\d+)*$", stem, re.IGNORECASE):
            return s_norm, "bare_filename"
    return None, None


def extract_explicit_doc_references(doc_rel_path: str, content: str) -> List[Dict[str, Any]]:
    """
    Extract explicit file/path references from a Markdown document while skipping fenced code blocks,
    URLs, anchors, placeholders, CLI commands, and non-path slash alternatives.
    """
    refs: List[Dict[str, Any]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line_no, line in enumerate(content.splitlines(), start=1):
        m_fence = FENCE_RE.match(line)
        if m_fence:
            marker = m_fence.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue
        if in_fence:
            continue

        seen_on_line: Set[str] = set()

        def _consume_link(match: re.Match[str]) -> str:
            raw_t = match.group(1)
            cleaned = _clean_markdown_link_target(raw_t)
            if cleaned and cleaned not in seen_on_line:
                seen_on_line.add(cleaned)
                refs.append(
                    {
                        "doc_path": doc_rel_path,
                        "line": line_no,
                        "raw_ref": cleaned,
                        "candidate_kind": "markdown_link",
                    }
                )
            return " " * len(match.group(0))

        # Mask Markdown links before scanning inline backticks to avoid double-counting `[`a.csv`](a.csv)`
        masked_line = MD_LINK_RE.sub(_consume_link, line)

        for m_code in INLINE_CODE_RE.finditer(masked_line):
            tok, kind = _classify_inline_code_token(m_code.group(1))
            if tok and kind and tok not in seen_on_line:
                seen_on_line.add(tok)
                refs.append(
                    {
                        "doc_path": doc_rel_path,
                        "line": line_no,
                        "raw_ref": tok,
                        "candidate_kind": kind,
                    }
                )

    return refs


def _norm_rel_candidate(base_dir: str, raw_target: str) -> Optional[str]:
    """Join base_dir and raw_target in POSIX form; return None if it escapes root via '..'."""
    joined = posixpath.join(base_dir, raw_target) if base_dir else raw_target
    normed = posixpath.normpath(joined)
    if normed in (".", "") or normed == ".." or normed.startswith("../") or normed.startswith("/"):
        return None
    return normed


def _extract_filename_date(rel_posix: str) -> Optional[str]:
    """Extract a valid calendar date YYYY-MM-DD from the file basename if explicitly present."""
    base = posixpath.basename(rel_posix)
    m = FILENAME_DATE_RE.search(base)
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return dt.date(y, mo, d).isoformat()
    except ValueError:
        return None


def _extract_filename_version(rel_posix: str) -> str:
    """Extract an explicit version token (e.g. v2, v1.2) from basename, defaulting to v1.0."""
    stem = posixpath.splitext(posixpath.basename(rel_posix))[0]
    matches = FILENAME_VER_RE.findall(stem)
    if matches:
        return matches[-1].lower()
    return "v1.0"


def _is_backup_or_copy_path(rel_posix: str) -> bool:
    """Heuristic check used ONLY for deterministic duplicate-group canonical tie-breaking."""
    nfc_path = nfc_norm(rel_posix)
    if any(sub in nfc_path for sub in BACKUP_CJK_SUBSTRINGS):
        return True
    low = nfc_path.lower()
    for part in low.split("/"):
        tokens = [t for t in re.split(r"[^a-z0-9]+", part) if t]
        if any(t in BACKUP_PATH_TOKENS for t in tokens):
            return True
    return False


def _infer_title_from_path(rel_posix: str) -> str:
    """Generate a clean human-readable draft title from basename."""
    stem = posixpath.splitext(posixpath.basename(rel_posix))[0]
    cleaned = re.sub(r"^(?:19|20)\d{2}[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:0[1-9]|[12]\d|3[01])[-_.\s]*", "", stem)
    cleaned = re.sub(r"[_]+", " ", cleaned).strip(" -_.")
    return cleaned or stem or posixpath.basename(rel_posix)


def _infer_category_from_path(rel_posix: str) -> str:
    """Light, non-binding category suggestion for baseline-draft CSV and auto-attached files."""
    low = rel_posix.lower()
    parts = low.split("/")
    ext = posixpath.splitext(low)[1]
    dir_tokens = set()
    for seg in parts[:-1]:
        dir_tokens.update(t for t in re.split(r"[^a-z0-9]+", seg) if t)
    if dir_tokens & {"experiments", "experiment", "exp", "raw", "runs", "measurements", "lab"}:
        return "experiment"
    if dir_tokens & {"reading", "readings", "lit", "literature", "papers", "refs", "references"}:
        return "reading"
    if dir_tokens & {"study", "course", "courses", "lecture", "lectures", "homework", "exam", "syllabus", "book", "books"}:
        return "study"
    if dir_tokens & {"decision", "decisions", "meeting", "meetings", "log", "logs", "notes"}:
        return "decision"
    if dir_tokens & {"design", "designs", "ui", "ux", "brand", "mockup", "mockups", "figma", "assets"} or ext in (
        ".fig", ".sketch", ".xd", ".psd", ".ai", ".blend", ".drawio", ".excalidraw",
    ):
        return "design"
    if dir_tokens & {"table", "tables", "results", "summary", "metrics", "data", "processed"}:
        return "table"
    if dir_tokens & {"fig", "figs", "figure", "figures", "plot", "plots", "charts"}:
        return "figure"
    if dir_tokens & {"draft", "drafts", "manuscript", "manuscripts", "paper", "writing", "chapters", "articles", "posts"}:
        return "draft"
    if dir_tokens & {"script", "scripts", "src", "code", "notebooks", "app", "lib", "pkg", "cmd", "tests"} or ext in (
        ".py", ".r", ".sh", ".ipynb", ".jl", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs",
        ".java", ".kt", ".swift", ".c", ".cpp", ".h", ".sql", ".rb", ".php", ".vue", ".svelte",
        ".html", ".css", ".scss",
    ):
        return "code"
    if dir_tokens & {"docs", "doc", "spec", "specs", "rfc", "rfcs", "wiki", "manual", "guides"}:
        return "doc"
    if dir_tokens & {"media", "video", "audio", "recordings"} or ext in (
        ".mp4", ".mov", ".avi", ".mkv", ".webm", ".mp3", ".wav", ".flac", ".m4a",
    ):
        return "media"
    if ext in (".csv", ".tsv", ".xlsx", ".xls", ".parquet", ".ods", ".numbers"):
        return "table"
    if ext in (".png", ".svg", ".jpg", ".jpeg", ".webp", ".pdf", ".eps"):
        return "figure"
    if ext in (".md", ".txt", ".docx", ".doc", ".pptx", ".ppt", ".rst", ".adoc", ".org", ".epub", ".rtf"):
        return "doc"
    return "general"


def _is_draft_like_path(rel_posix: str) -> bool:
    """Detect obvious rough-draft/WIP paths so baseline-draft defaults them to stage='draft'."""
    nfc_path = nfc_norm(rel_posix)
    if any(sub in nfc_path for sub in DRAFT_CJK_SUBSTRINGS):
        return True
    low = nfc_path.lower()
    for part in low.split("/"):
        tokens = [t for t in re.split(r"[^a-z0-9]+", part) if t]
        if any(t in DRAFT_PATH_TOKENS for t in tokens):
            return True
    return False


def _bump_auto_version(current_ver: str) -> str:
    """Deterministically bump a version string for auto-attached modified files (e.g. v1.0 -> v1.1)."""
    s = (current_ver or "v1.0").strip()
    m = re.match(r"^(v?)(\d+)\.(\d+)(.*)$", s, re.IGNORECASE)
    if m:
        prefix, maj, minor, suffix = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        return f"{prefix or 'v'}{maj}.{minor + 1}{suffix}"
    m2 = re.match(r"^(v?)(\d+)$", s, re.IGNORECASE)
    if m2:
        prefix, maj = m2.group(1), m2.group(2)
        return f"{prefix or 'v'}{maj}.1"
    return f"{s}.1"


def _matches_scope(rel_posix: str, scopes: Optional[Sequence[str]]) -> bool:
    """Return True if rel_posix lies within at least one normalized relative scope directory/file."""
    if not scopes:
        return True
    rp_nfc = nfc_norm(rel_posix)
    for sc in scopes:
        sc_clean = nfc_norm(sc.strip("/"))
        if not sc_clean or sc_clean == ".":
            return True
        if rp_nfc == sc_clean or rp_nfc.startswith(sc_clean + "/"):
            return True
    return False


def _parse_iso_date_prefix(raw: str) -> Optional[str]:
    """Extract a valid YYYY-MM-DD prefix from an ISO date or datetime string."""
    s = (raw or "").strip().strip("'\"")
    m = re.match(r"^((?:19|20)\d{2})-(\d{2})-(\d{2})(?:$|[T\s])", s)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def _extract_markdown_metadata(full_path: Path) -> Dict[str, Any]:
    """Strictly read-only parser for Markdown YAML frontmatter and first # H1 heading."""
    meta: Dict[str, Any] = {}
    try:
        with full_path.open("rb") as f:
            raw = f.read(MAX_METADATA_READ_BYTES)
        text = raw.decode("utf-8-sig", errors="replace")
    except OSError:
        return meta

    lines = text.splitlines()
    body_start = 0
    if lines and lines[0].strip() == "---":
        fm_end = -1
        for i in range(1, min(len(lines), 80)):
            if lines[i].strip() in ("---", "..."):
                fm_end = i
                break
        if fm_end > 0:
            body_start = fm_end + 1
            for fm_line in lines[1:fm_end]:
                m_kv = re.match(r"^\s*([A-Za-z0-9_-]+)\s*:\s*(.+?)\s*$", fm_line)
                if not m_kv:
                    continue
                k = m_kv.group(1).lower()
                v = m_kv.group(2).strip().strip("'\"")
                if not v:
                    continue
                if k == "title" and len(v) <= 140:
                    meta["title"] = v
                    meta["title_source"] = "doc_metadata"
                elif k in ("date", "record_date", "created"):
                    d = _parse_iso_date_prefix(v)
                    if d:
                        meta["date"] = d
                        meta["date_source"] = "doc_metadata"
                elif k == "version" and len(v) <= 32:
                    meta["version"] = v
                elif k == "stage" and v.lower() in VALID_STAGES:
                    meta["stage"] = v.lower()
                elif k == "category" and len(v) <= 32:
                    meta["category"] = v
                elif k in ("cite_keys", "cite", "citation"):
                    cleaned = v.strip("[]")
                    keys = [c.strip().strip("'\"") for c in re.split(r"[,;]+", cleaned) if c.strip().strip("'\"")]
                    if keys:
                        meta["cite_keys"] = keys[:20]

    if "title" not in meta:
        in_fence = False
        for line in lines[body_start : body_start + 120]:
            if FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            m_h1 = re.match(r"^\s*#\s+(.+?)\s*#*$", line)
            if m_h1:
                h1 = m_h1.group(1).strip()
                if h1 and len(h1) <= 140:
                    meta["title"] = h1
                    meta["title_source"] = "doc_metadata"
                break
    return meta


def _extract_openxml_metadata(full_path: Path) -> Dict[str, Any]:
    """Strictly read-only parser for .docx / .xlsx / .pptx docProps/core.xml using stdlib zipfile + ET."""
    meta: Dict[str, Any] = {}
    try:
        with zipfile.ZipFile(full_path, "r") as zf:
            try:
                info = zf.getinfo("docProps/core.xml")
            except KeyError:
                return meta
            if info.file_size <= 0 or info.file_size > MAX_METADATA_READ_BYTES:
                return meta
            xml_bytes = zf.read(info)
        root_el = ET.fromstring(xml_bytes)
    except (OSError, zipfile.BadZipFile, ET.ParseError, ValueError):
        return meta

    dc_title: Optional[str] = None
    dc_creator: Optional[str] = None
    created_date: Optional[str] = None
    modified_date: Optional[str] = None

    for elem in root_el.iter():
        tag = elem.tag.rsplit("}", 1)[-1].lower()
        text = (elem.text or "").strip()
        if not text:
            continue
        if tag == "title" and not dc_title and len(text) <= 140:
            dc_title = text
        elif tag == "creator" and not dc_creator and len(text) <= 80:
            dc_creator = text
        elif tag == "created" and not created_date:
            created_date = _parse_iso_date_prefix(text)
        elif tag == "modified" and not modified_date:
            modified_date = _parse_iso_date_prefix(text)

    if dc_title:
        meta["title"] = dc_title
        meta["title_source"] = "doc_metadata"
    if modified_date or created_date:
        meta["date"] = modified_date or created_date
        meta["date_source"] = "doc_metadata"
    if dc_creator:
        meta["author"] = dc_creator
    return meta


def _extract_bib_metadata(full_path: Path) -> Dict[str, Any]:
    """Strictly read-only parser for .bib files extracting entry count and cite-key preview."""
    meta: Dict[str, Any] = {}
    try:
        with full_path.open("rb") as f:
            raw = f.read(MAX_METADATA_READ_BYTES)
        text = raw.decode("utf-8-sig", errors="replace")
    except OSError:
        return meta

    keys: List[str] = []
    seen: Set[str] = set()
    for m in BIB_ENTRY_RE.finditer(text):
        etype = m.group(1).lower()
        key = m.group(2).strip()
        if etype in ("comment", "preamble", "string") or not key:
            continue
        if key not in seen:
            seen.add(key)
            keys.append(key)
    if keys:
        meta["bib_entry_count"] = len(keys)
        meta["cite_keys"] = keys[:10]
        meta["note_hint"] = f"bib_entries:{len(keys)}"
    return meta


def _extract_ipynb_metadata(full_path: Path) -> Dict[str, Any]:
    """Strictly read-only parser for Jupyter .ipynb extracting first Markdown # H1 title."""
    meta: Dict[str, Any] = {}
    try:
        if full_path.stat().st_size > MAX_METADATA_READ_BYTES * 8:
            return meta
        with full_path.open("rb") as f:
            raw = f.read(MAX_METADATA_READ_BYTES)
        nb = json.loads(raw.decode("utf-8-sig", errors="replace"))
    except (OSError, json.JSONDecodeError, ValueError):
        return meta
    if not isinstance(nb, dict):
        return meta
    cells = nb.get("cells")
    if not isinstance(cells, list):
        return meta
    for cell in cells[:10]:
        if isinstance(cell, dict) and cell.get("cell_type") == "markdown":
            src = cell.get("source", "")
            text = "".join(src) if isinstance(src, list) else str(src)
            for line in text.splitlines():
                m_h1 = re.match(r"^\s*#\s+(.+?)\s*#*$", line)
                if m_h1:
                    h1 = m_h1.group(1).strip()
                    if h1 and len(h1) <= 140:
                        meta["title"] = h1
                        meta["title_source"] = "doc_metadata"
                        return meta
    return meta


def _extract_native_metadata(full_path: Path, rel_posix: str) -> Dict[str, Any]:
    """Read-only native format metadata extraction (Markdown, OpenXML Office, BibTeX, ipynb)."""
    ext = posixpath.splitext(rel_posix.lower())[1]
    if ext in (".md", ".markdown", ".rmd", ".qmd"):
        return _extract_markdown_metadata(full_path)
    if ext in (".docx", ".xlsx", ".pptx"):
        return _extract_openxml_metadata(full_path)
    if ext == ".bib":
        return _extract_bib_metadata(full_path)
    if ext == ".ipynb":
        return _extract_ipynb_metadata(full_path)
    return {}


def _render_offline_workbench_html(payload: Dict[str, Any]) -> str:
    """
    Generate a 100% offline, zero-server, zero-CDN, XSS-safe single-file HTML Workbench
    with instant 中文 / EN language toggle and historical-window digest resolution.
    All dynamic strings are stored in an escaped JSON script block and rendered via DOM textContent.
    """
    page_title = html.escape(str(payload.get("title") or payload.get("root_label") or "recman Workbench"))
    safe_json = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{page_title} — recman Offline Workbench</title>
<style>
:root {{
  --bg: #f8f9fc; --surface: #ffffff; --surface2: #f1f3f9;
  --text: #1b1f29; --muted: #5a6275; --border: #e1e5ef;
  --accent: #5b4bdb; --accent-soft: #eeecfc;
  --ok: #15803d; --ok-bg: #dcfce7;
  --warn: #b45309; --warn-bg: #fef3c7;
  --bad: #b91c1c; --bad-bg: #fee2e2;
  --draft: #4338ca; --draft-bg: #e0e7ff;
  --mile: #0f766e; --mile-bg: #ccfbf1;
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Noto Sans SC", sans-serif;
}}
body.dark {{
  --bg: #111319; --surface: #181c25; --surface2: #202532;
  --text: #e8ecf5; --muted: #98a2b8; --border: #2c3345;
  --accent: #8b7cf6; --accent-soft: #262244;
  --ok: #4ade80; --ok-bg: #122d1e;
  --warn: #fbbf24; --warn-bg: #31250e;
  --bad: #f87171; --bad-bg: #351518;
  --draft: #a5b4fc; --draft-bg: #1e2348;
  --mile: #5eead4; --mile-bg: #112d2c;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: var(--sans); background: var(--bg); color: var(--text); line-height: 1.5; }}
.wrap {{ max-width: 1180px; margin: 0 auto; padding: 20px 18px 48px; }}
header {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding-bottom: 14px; border-bottom: 1px solid var(--border); }}
.brand h1 {{ margin: 0; font-size: 20px; font-weight: 700; letter-spacing: -0.01em; }}
.brand .sub {{ font-size: 12px; color: var(--muted); font-family: var(--mono); margin-top: 2px; word-break: break-all; }}
.hdr-actions {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
.btn {{ border: 1px solid var(--border); background: var(--surface); color: var(--text); padding: 6px 12px; border-radius: 6px; font-size: 13px; cursor: pointer; }}
.btn:hover {{ border-color: var(--accent); }}
.btn.primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
.kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(165px, 1fr)); gap: 10px; margin: 16px 0; }}
.kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; cursor: pointer; transition: border-color 0.15s; }}
.kpi:hover {{ border-color: var(--accent); }}
.kpi .val {{ font-size: 24px; font-weight: 700; line-height: 1.2; }}
.kpi .lbl {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}
.toolbar {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; margin: 12px 0 14px; }}
.tabs {{ display: flex; gap: 6px; flex-wrap: wrap; }}
.tab {{ padding: 7px 14px; border-radius: 6px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); font-size: 13px; font-weight: 600; cursor: pointer; }}
.tab.active {{ background: var(--accent-soft); color: var(--accent); border-color: var(--accent); }}
.search-box {{ flex: 1 1 260px; max-width: 420px; display: flex; gap: 6px; }}
.search-box input {{ width: 100%; padding: 7px 11px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); color: var(--text); font-size: 13px; }}
.pills {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }}
.pill {{ font-size: 12px; padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); cursor: pointer; }}
.pill.active {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
.card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 14px 16px; margin-bottom: 10px; }}
.card-head {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 6px; }}
.badge {{ display: inline-block; font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 999px; font-family: var(--mono); }}
.b-ok {{ background: var(--ok-bg); color: var(--ok); }}
.b-warn {{ background: var(--warn-bg); color: var(--warn); }}
.b-bad {{ background: var(--bad-bg); color: var(--bad); }}
.b-draft {{ background: var(--draft-bg); color: var(--draft); }}
.b-mile {{ background: var(--mile-bg); color: var(--mile); }}
.b-muted {{ background: var(--surface2); color: var(--muted); }}
.log-what {{ font-size: 15px; font-weight: 600; margin: 4px 0; }}
.log-row {{ font-size: 13px; margin: 4px 0; color: var(--text); }}
.log-row .k {{ color: var(--muted); font-weight: 600; margin-right: 6px; }}
.chip-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
.chip {{ font-size: 12px; font-family: var(--mono); padding: 3px 8px; border-radius: 5px; background: var(--surface2); border: 1px solid var(--border); color: var(--text); cursor: pointer; }}
.chip:hover {{ border-color: var(--accent); color: var(--accent); }}
.tbl-wrap {{ overflow-x: auto; background: var(--surface); border: 1px solid var(--border); border-radius: 8px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
th {{ background: var(--surface2); font-weight: 600; font-size: 12px; color: var(--muted); white-space: nowrap; }}
tbody tr {{ cursor: pointer; }}
tbody tr:hover {{ background: var(--surface2); }}
code {{ font-family: var(--mono); font-size: 12px; }}
.detail-panel {{ background: var(--surface); border: 1px solid var(--accent); border-radius: 8px; padding: 14px 16px; margin-bottom: 12px; }}
.digest-bar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }}
.digest-bar input {{ padding: 5px 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); color: var(--text); font-size: 13px; }}
pre.md-box {{ background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 14px; font-family: var(--mono); font-size: 12.5px; white-space: pre-wrap; word-break: break-word; overflow-x: auto; }}
.empty {{ padding: 28px; text-align: center; color: var(--muted); background: var(--surface); border: 1px dashed var(--border); border-radius: 8px; }}
footer {{ margin-top: 28px; padding-top: 12px; border-top: 1px solid var(--border); font-size: 12px; color: var(--muted); display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; }}
.hidden {{ display: none !important; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <h1 id="hdr-title"></h1>
      <div class="sub" id="hdr-sub"></div>
    </div>
    <div class="hdr-actions">
      <span class="badge b-ok" id="hdr-offline">100% OFFLINE · READ-ONLY SNAPSHOT</span>
      <button class="btn" id="btn-lang" type="button">EN / 中文</button>
      <button class="btn" id="btn-theme" type="button">深浅主题</button>
    </div>
  </header>

  <section class="kpis" id="kpi-grid"></section>

  <div class="toolbar">
    <div class="tabs" id="tab-bar">
      <button class="tab active" data-tab="timeline" type="button" id="tab-timeline">工作日志 Timeline</button>
      <button class="tab" data-tab="files" type="button" id="tab-files">文件台账 Files</button>
      <button class="tab" data-tab="digest" type="button" id="tab-digest">阶段摘要 Digest</button>
      <button class="tab" data-tab="health" type="button" id="tab-health">健康体检 Health</button>
    </div>
    <div class="search-box">
      <input id="search-input" type="search" placeholder="搜索日志(做了什么/为什么/下一步)、文件名、ID、标签、标记、SHA256...">
    </div>
  </div>

  <div class="pills" id="stage-pills"></div>

  <main>
    <section id="view-timeline"></section>
    <section id="view-files" class="hidden">
      <div id="file-detail" class="detail-panel hidden"></div>
      <div class="tbl-wrap">
        <table>
          <thead>
            <tr id="files-thead-row">
              <th>File ID</th><th>Stage</th><th>Sync</th><th>Title</th><th>Ver</th><th>Date</th><th>Path</th><th>SHA-256</th><th>Tags / Refs</th>
            </tr>
          </thead>
          <tbody id="files-tbody"></tbody>
        </table>
      </div>
    </section>
    <section id="view-digest" class="hidden">
      <div class="digest-bar">
        <label><span id="lbl-since">起始日期</span> <input type="date" id="dg-since"></label>
        <label><span id="lbl-until">截止日期</span> <input type="date" id="dg-until"></label>
        <button class="btn" id="dg-7d" type="button">近 7 天</button>
        <button class="btn" id="dg-14d" type="button">近 14 天</button>
        <button class="btn" id="dg-all" type="button">全部时间</button>
        <button class="btn primary" id="dg-copy" type="button">复制 Markdown</button>
        <span id="dg-status" style="font-size:12px;color:var(--muted);"></span>
      </div>
      <pre class="md-box" id="dg-preview"></pre>
    </section>
    <section id="view-health" class="hidden"></section>
  </main>

  <footer>
    <span id="ft-left"></span>
    <span id="ft-right">只读离线快照 · 原文件不搬家、不改动、不上传</span>
  </footer>
</div>

<script id="recman-data" type="application/json">{safe_json}</script>
<script>
(function() {{
  const DATA = JSON.parse(document.getElementById('recman-data').textContent);
  if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {{
    document.body.classList.add('dark');
  }}
  const state = {{ tab: 'timeline', query: '', stage: 'all', selectedFileId: null, lang: 'zh' }};
  const recMap = Object.create(null);
  (DATA.records || []).forEach(r => {{ recMap[r.file_id] = r; }});

  const I18N = {{
    zh: {{
      themeBtn: '深浅主题',
      langBtn: 'English',
      tabTimeline: '工作日志 Timeline',
      tabFiles: '文件台账 Files',
      tabDigest: '阶段摘要 Digest',
      tabHealth: '健康体检 Health',
      searchPlaceholder: '搜索日志(做了什么/为什么/下一步)、文件名、ID、标签、标记、SHA256...',
      kpiLogs: '工作日志 (Work Logs)',
      kpiOfficial: '正式/里程碑文件 (Official)',
      kpiDrafts: '进行中草稿 (Drafts)',
      kpiRefs: '已挂接标记/证据 (Linked)',
      kpiIssues: '健康告警 (Issues)',
      pillAll: '全部 All',
      pillOfficial: '正式 Official',
      pillMilestone: '里程碑 Milestone',
      pillDraft: '草稿 Draft',
      pillArchived: '已归档 Archived',
      pillAttention: '需关注 Attention',
      whyLabel: '为什么 / 判断:',
      nextLabel: '下一步:',
      emptyLogSearch: '没有匹配当前搜索词的工作日志。',
      emptyLogInit: '暂无工作日志。运行 `recman log --what "..." --why "..." --next "..." --attach-changed` 即可低摩擦记录。',
      closeDetail: '关闭详情',
      pendingBadge: '待复核标记: ',
      metaPath: '相对路径',
      metaVerDateCat: '当前版本 / 日期 / 分类',
      metaSha: 'SHA-256 (完整)',
      metaLineage: '版本谱系',
      metaLinks: '标签/引文 | 已生效标记/证据',
      metaPending: '暂挂待复核标记/证据',
      metaApproved: '上次已核定正式版',
      metaNote: '备注',
      revHistory: '修订历史',
      revUnit: '版',
      relLogs: '关联工作日志',
      relLogsUnit: '条',
      atLogTime: '当时',
      currentLabel: '当前',
      noSnapCur: '无历史快照·当前',
      pathArrow: '路径→',
      emptyFiles: '无匹配文件条目',
      lblSince: '起始日期',
      lblUntil: '截止日期',
      btn7d: '近 7 天',
      btn14d: '近 14 天',
      btnAll: '全部时间',
      btnCopy: '复制 Markdown',
      copiedOk: '已复制 Markdown 到剪贴板',
      copiedFail: '请手动选中下方文本复制',
      ftRight: '只读离线快照 · 原文件不搬家、不改动、不上传',
      dgTitle: '项目进展与阶段摘要',
      dgWindow: '统计区间',
      dgLogs: '工作日志',
      dgOfficial: '正式/里程碑文件',
      dgDrafts: '进行中草稿',
      dgSec1: '## 1. 进展与关键决策',
      dgNoLogs: '- 本区间暂无工作日志。',
      dgWhy: '原因/判断',
      dgFiles: '关联文件',
      dgNext: '下一步',
      dgSec2: '## 2. 正式与里程碑版本文件',
      dgNoOfficial: '- 本区间无新增或修订的正式/里程碑文件。',
      dgSec3: '## 3. 进行中草稿（未定稿，不作为正式交付/外部引用）',
      dgNoDrafts: '- 无。',
      dgSec4: '## 4. 待办下一步',
      dgChangedNote: '后续→当前',
      hlDocs: '说明文档已检',
      hlRefs: '显式引用',
      hlBroken: '断链',
      hlSup: '旧版引用',
      hlPendingTitle: 'PENDING RECONFIRMATION',
      hlDraftWarnTitle: 'DRAFT LINK WARNING',
      hlClean: '当前账本、磁盘指纹与说明文档显式引用均健康无告警。',
      hlCmd: '建议命令:',
    }},
    en: {{
      themeBtn: 'Theme',
      langBtn: '中文',
      tabTimeline: 'Work Logs',
      tabFiles: 'Files',
      tabDigest: 'Progress Digest',
      tabHealth: 'Health',
      searchPlaceholder: 'Search logs (what/why/next), filename, ID, tags, refs, SHA-256...',
      kpiLogs: 'Work Logs',
      kpiOfficial: 'Official / Milestone Files',
      kpiDrafts: 'In-Progress Drafts',
      kpiRefs: 'Linked Refs / Evidence',
      kpiIssues: 'Health Issues',
      pillAll: 'All',
      pillOfficial: 'Official',
      pillMilestone: 'Milestone',
      pillDraft: 'Draft',
      pillArchived: 'Archived',
      pillAttention: 'Needs Attention',
      whyLabel: 'Why / Rationale:',
      nextLabel: 'Next step:',
      emptyLogSearch: 'No work logs match your search query.',
      emptyLogInit: 'No work logs yet. Run `recman log --what "..." --why "..." --next "..." --attach-changed` to capture your first entry.',
      closeDetail: 'Close',
      pendingBadge: 'Pending reconfirm: ',
      metaPath: 'Relative path',
      metaVerDateCat: 'Version / Date / Category',
      metaSha: 'SHA-256 (full)',
      metaLineage: 'Version lineage',
      metaLinks: 'Tags/Cites | Active Refs/Evidence',
      metaPending: 'Suspended pending refs/evidence',
      metaApproved: 'Last approved snapshot',
      metaNote: 'Note',
      revHistory: 'Revision history',
      revUnit: 'revs',
      relLogs: 'Linked work logs',
      relLogsUnit: 'entries',
      atLogTime: 'at log time',
      currentLabel: 'current',
      noSnapCur: 'no snapshot · current',
      pathArrow: 'path→',
      emptyFiles: 'No matching file records',
      lblSince: 'Since',
      lblUntil: 'Until',
      btn7d: 'Last 7d',
      btn14d: 'Last 14d',
      btnAll: 'All time',
      btnCopy: 'Copy Markdown',
      copiedOk: 'Markdown copied to clipboard',
      copiedFail: 'Select and copy the Markdown text below',
      ftRight: 'Read-only offline snapshot · Originals stay in place, never altered or uploaded',
      dgTitle: 'Project Progress Digest',
      dgWindow: 'Window',
      dgLogs: 'Work logs',
      dgOfficial: 'Official / Milestone files',
      dgDrafts: 'In-progress drafts',
      dgSec1: '## 1. Progress & Key Decisions',
      dgNoLogs: '- No work logs in this date window.',
      dgWhy: 'Why',
      dgFiles: 'Linked files',
      dgNext: 'Next',
      dgSec2: '## 2. Official & Milestone Files',
      dgNoOfficial: '- No official or milestone files created/revised in this window.',
      dgSec3: '## 3. In-Progress Drafts (not yet finalized)',
      dgNoDrafts: '- None.',
      dgSec4: '## 4. Open Next Steps',
      dgChangedNote: 'later→current',
      hlDocs: 'Guide docs scanned',
      hlRefs: 'Explicit refs',
      hlBroken: 'Broken',
      hlSup: 'Superseded',
      hlPendingTitle: 'PENDING RECONFIRMATION',
      hlDraftWarnTitle: 'DRAFT LINK WARNING',
      hlClean: 'Ledger integrity, disk SHA-256 fingerprints, and guide-doc references are all clean.',
      hlCmd: 'Suggested command:',
    }},
  }};

  function t(key) {{
    return (I18N[state.lang] && I18N[state.lang][key]) || I18N.zh[key] || key;
  }}

  function el(tag, cls, text) {{
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }}

  function stageBadgeClass(stage) {{
    if (stage === 'milestone') return 'badge b-mile';
    if (stage === 'draft') return 'badge b-draft';
    return 'badge b-ok';
  }}

  function syncBadgeClass(sync) {{
    if (sync === 'ok') return 'badge b-ok';
    if (sync === 'archived') return 'badge b-muted';
    if (sync === 'modified_on_disk' || sync === 'moved_on_disk') return 'badge b-warn';
    return 'badge b-bad';
  }}

  document.getElementById('hdr-title').textContent = DATA.title || DATA.root_label || 'recman Workbench';
  document.getElementById('hdr-sub').textContent =
    (DATA.root || '') + '  |  exported: ' + (DATA.exported_at || '') + '  |  recman v' + (DATA.tool_version || '');
  document.getElementById('ft-left').textContent =
    'Schema v' + (DATA.schema_version || '1.0') + ' · Bridge v' + (DATA.bridge_schema_version || '1.1') +
    ' · Tx events: ' + (DATA.history_count || 0);

  document.getElementById('btn-theme').addEventListener('click', () => {{
    document.body.classList.toggle('dark');
  }});
  document.getElementById('btn-lang').addEventListener('click', () => {{
    state.lang = state.lang === 'zh' ? 'en' : 'zh';
    applyChromeI18n();
    renderKPIs();
    renderAll();
  }});

  function applyChromeI18n() {{
    document.documentElement.lang = state.lang === 'zh' ? 'zh-CN' : 'en';
    document.getElementById('btn-theme').textContent = t('themeBtn');
    document.getElementById('btn-lang').textContent = t('langBtn');
    document.getElementById('tab-timeline').textContent = t('tabTimeline');
    document.getElementById('tab-files').textContent = t('tabFiles');
    document.getElementById('tab-digest').textContent = t('tabDigest');
    document.getElementById('tab-health').textContent = t('tabHealth');
    document.getElementById('search-input').placeholder = t('searchPlaceholder');
    document.getElementById('lbl-since').textContent = t('lblSince');
    document.getElementById('lbl-until').textContent = t('lblUntil');
    document.getElementById('dg-7d').textContent = t('btn7d');
    document.getElementById('dg-14d').textContent = t('btn14d');
    document.getElementById('dg-all').textContent = t('btnAll');
    document.getElementById('dg-copy').textContent = t('btnCopy');
    document.getElementById('ft-right').textContent = t('ftRight');
  }}

  function renderKPIs() {{
    const grid = document.getElementById('kpi-grid');
    grid.textContent = '';
    const recs = DATA.records || [];
    const officialN = recs.filter(r => r.status === 'active' && (r.stage === 'official' || r.stage === 'milestone')).length;
    const draftN = recs.filter(r => r.status === 'active' && r.stage === 'draft').length;
    const logN = (DATA.entries || []).length;
    const evN = recs.filter(r => (r.evidence_ids || []).length > 0).length;
    const issues = (DATA.checkup && typeof DATA.checkup.issue_count === 'number') ? DATA.checkup.issue_count : 0;

    const cards = [
      {{ val: logN, lbl: t('kpiLogs'), tab: 'timeline', stage: 'all' }},
      {{ val: officialN, lbl: t('kpiOfficial'), tab: 'files', stage: 'official' }},
      {{ val: draftN, lbl: t('kpiDrafts'), tab: 'files', stage: 'draft' }},
      {{ val: evN, lbl: t('kpiRefs'), tab: 'files', stage: 'all' }},
      {{ val: issues, lbl: t('kpiIssues'), tab: 'health', stage: 'all' }},
    ];
    cards.forEach(c => {{
      const d = el('div', 'kpi');
      d.appendChild(el('div', 'val', c.val));
      d.appendChild(el('div', 'lbl', c.lbl));
      d.addEventListener('click', () => {{
        state.tab = c.tab;
        state.stage = c.stage;
        renderAll();
      }});
      grid.appendChild(d);
    }});
  }}

  function renderPills() {{
    const bar = document.getElementById('stage-pills');
    bar.textContent = '';
    if (state.tab !== 'files') {{
      bar.classList.add('hidden');
      return;
    }}
    bar.classList.remove('hidden');
    const opts = [
      ['all', t('pillAll')],
      ['official', t('pillOfficial')],
      ['milestone', t('pillMilestone')],
      ['draft', t('pillDraft')],
      ['archived', t('pillArchived')],
      ['attention', t('pillAttention')],
    ];
    opts.forEach(([key, label]) => {{
      const b = el('button', 'pill' + (state.stage === key ? ' active' : ''), label);
      b.type = 'button';
      b.addEventListener('click', () => {{ state.stage = key; renderFiles(); renderPills(); }});
      bar.appendChild(b);
    }});
  }}

  function matchesQuery(hay) {{
    if (!state.query) return true;
    return hay.toLowerCase().includes(state.query.toLowerCase());
  }}

  function getEntryLinkedFiles(e) {{
    if (Array.isArray(e.linked_files) && e.linked_files.length) return e.linked_files;
    return (e.file_ids || []).map(fid => {{
      const rec = recMap[fid];
      if (!rec) return {{ file_id: fid, snapshot_available: false, at_log_time: null, current: null, changed_since_log: null }};
      const cur = {{
        file_id: fid,
        rel_path: rec.rel_path || '',
        title: rec.title || '',
        version: rec.version || '',
        stage: rec.stage || 'official',
        status: rec.status || 'active',
        sha256: rec.sha256 || '',
        sha256_12: String(rec.sha256 || '').slice(0, 12),
      }};
      return {{ file_id: fid, rel_path: cur.rel_path, title: cur.title, version: cur.version, stage: cur.stage, sha256_12: cur.sha256_12, snapshot_available: false, at_log_time: null, current: cur, changed_since_log: null }};
    }});
  }}

  function formatLinkedChip(lf) {{
    const fid = lf.file_id || '';
    if (lf.snapshot_available && lf.at_log_time) {{
      const h = lf.at_log_time;
      let s = fid + ' ' + h.rel_path + ' · ' + t('atLogTime') + ': ' + h.version + ' [' + (h.stage || 'official') + '] ' + (h.sha256_12 || '');
      if (lf.changed_since_log && lf.current) {{
        const c = lf.current;
        const pathNote = (c.rel_path && c.rel_path !== h.rel_path) ? (' ' + t('pathArrow') + c.rel_path) : '';
        const archNote = (c.status && c.status !== 'active') ? ' [archived]' : '';
        s += ' → ' + t('currentLabel') + ': ' + c.version + ' [' + (c.stage || 'official') + '] ' + (c.sha256_12 || '') + pathNote + archNote;
      }}
      return s;
    }}
    const c = lf.current || recMap[fid];
    if (c) {{
      return fid + ' ' + (c.rel_path || '') + ' · ' + t('noSnapCur') + ': ' + (c.version || '') + ' [' + (c.stage || 'official') + '] ' + (c.sha256_12 || String(c.sha256 || '').slice(0, 12));
    }}
    return fid;
  }}

  function formatLinkedMd(lf) {{
    const fid = lf.file_id || '';
    if (lf.snapshot_available && lf.at_log_time) {{
      const h = lf.at_log_time;
      let s = '`' + h.rel_path + '` (`' + fid + '`, ' + t('atLogTime') + ': ' + h.version + ', ' + (h.stage || 'official') + ', `' + (h.sha256_12 || '') + '`';
      if (lf.changed_since_log && lf.current) {{
        const c = lf.current;
        const pathNote = (c.rel_path && c.rel_path !== h.rel_path) ? (', ' + t('pathArrow') + '`' + c.rel_path + '`') : '';
        const archNote = (c.status && c.status !== 'active') ? ', archived' : '';
        s += ' -> ' + t('currentLabel') + ': ' + c.version + ', ' + (c.stage || 'official') + ', `' + (c.sha256_12 || '') + '`' + pathNote + archNote;
      }}
      return s + ')';
    }}
    const c = lf.current || recMap[fid];
    if (c) {{
      return '`' + (c.rel_path || '') + '` (`' + fid + '`, ' + t('noSnapCur') + ': ' + (c.version || '') + ', ' + (c.stage || 'official') + ', `' + (c.sha256_12 || String(c.sha256 || '').slice(0, 12)) + '`)';
    }}
    return fid;
  }}

  function renderTimeline() {{
    const box = document.getElementById('view-timeline');
    box.textContent = '';
    const entries = (DATA.entries || []).slice().sort((a, b) => {{
      const d = String(b.entry_date || '').localeCompare(String(a.entry_date || ''));
      return d !== 0 ? d : String(b.log_id || '').localeCompare(String(a.log_id || ''));
    }});
    const filtered = entries.filter(e => {{
      const lfs = getEntryLinkedFiles(e);
      const linkedHay = lfs.map(lf => {{
        const h = lf.at_log_time || {{}};
        const c = lf.current || recMap[lf.file_id] || {{}};
        return [lf.file_id, h.rel_path, h.title, h.version, h.stage, h.sha256, c.rel_path, c.title, c.version, c.stage, c.sha256].filter(Boolean).join(' ');
      }}).join(' ');
      const hay = [e.log_id, e.entry_date, e.kind, e.what, e.why, e.next_step, (e.file_ids || []).join(' '), (e.cite_keys || []).join(' '), (e.evidence_ids || []).join(' '), linkedHay].join(' ');
      return matchesQuery(hay);
    }});
    if (!filtered.length) {{
      box.appendChild(el('div', 'empty', entries.length ? t('emptyLogSearch') : t('emptyLogInit')));
      return;
    }}
    filtered.forEach(e => {{
      const card = el('div', 'card');
      const head = el('div', 'card-head');
      const left = el('div', '');
      left.appendChild(el('span', 'badge b-muted', e.log_id));
      left.appendChild(document.createTextNode(' '));
      left.appendChild(el('span', 'badge b-draft', e.kind || 'note'));
      head.appendChild(left);
      head.appendChild(el('span', 'badge b-muted', e.entry_date || ''));
      card.appendChild(head);

      card.appendChild(el('div', 'log-what', e.what || ''));
      if (e.why) {{
        const r = el('div', 'log-row');
        r.appendChild(el('span', 'k', t('whyLabel')));
        r.appendChild(document.createTextNode(e.why));
        card.appendChild(r);
      }}
      if (e.next_step) {{
        const r = el('div', 'log-row');
        r.appendChild(el('span', 'k', t('nextLabel')));
        r.appendChild(document.createTextNode(e.next_step));
        card.appendChild(r);
      }}
      const chips = el('div', 'chip-row');
      getEntryLinkedFiles(e).forEach(lf => {{
        const fid = lf.file_id;
        const ch = el('span', 'chip', formatLinkedChip(lf));
        ch.addEventListener('click', () => {{
          state.selectedFileId = fid;
          state.tab = 'files';
          state.stage = 'all';
          renderAll();
        }});
        chips.appendChild(ch);
      }});
      (e.cite_keys || []).forEach(c => chips.appendChild(el('span', 'badge b-muted', 'tag:' + c)));
      (e.evidence_ids || []).forEach(ev => chips.appendChild(el('span', 'badge b-mile', 'ref:' + ev)));
      if (chips.childNodes.length) card.appendChild(chips);
      box.appendChild(card);
    }});
  }}

  function renderFileDetail() {{
    const panel = document.getElementById('file-detail');
    panel.textContent = '';
    const rec = state.selectedFileId ? recMap[state.selectedFileId] : null;
    if (!rec) {{
      panel.classList.add('hidden');
      return;
    }}
    panel.classList.remove('hidden');
    const head = el('div', 'card-head');
    const title = el('div', '');
    title.appendChild(el('strong', '', rec.file_id + ' — ' + rec.title));
    title.appendChild(document.createTextNode(' '));
    title.appendChild(el('span', stageBadgeClass(rec.stage || 'official'), rec.stage || 'official'));
    title.appendChild(document.createTextNode(' '));
    title.appendChild(el('span', syncBadgeClass(rec.sync_status || 'unknown'), rec.sync_status || 'unknown'));
    if ((rec.pending_evidence_ids || []).length) {{
      title.appendChild(document.createTextNode(' '));
      title.appendChild(el('span', 'badge b-warn', t('pendingBadge') + rec.pending_evidence_ids.join(', ')));
    }}
    head.appendChild(title);
    const closeBtn = el('button', 'btn', t('closeDetail'));
    closeBtn.type = 'button';
    closeBtn.addEventListener('click', () => {{ state.selectedFileId = null; renderFileDetail(); }});
    head.appendChild(closeBtn);
    panel.appendChild(head);

    const meta = [
      [t('metaPath'), rec.rel_path],
      [t('metaVerDateCat'), rec.version + ' | ' + rec.record_date + ' | ' + (rec.category || 'general')],
      [t('metaSha'), rec.sha256 + ' (' + rec.size_bytes + ' B)'],
      [t('metaLineage'), 'supersedes=' + (rec.supersedes || '-') + ' | superseded_by=' + ((rec.superseded_by || []).join(', ') || '-')],
      [t('metaLinks'), 'tags=' + ((rec.cite_keys || []).join(', ') || '-') + ' | refs=' + ((rec.evidence_ids || []).join(', ') || '-')],
    ];
    if ((rec.pending_evidence_ids || []).length) {{
      const tStage = (rec.approved_snapshot && rec.approved_snapshot.stage) || 'official';
      const cmdHint = state.lang === 'zh'
        ? ('（核验新版后执行 recman promote ' + rec.file_id + ' --stage ' + tStage + '）')
        : (' (verify & run: recman promote ' + rec.file_id + ' --stage ' + tStage + ')');
      meta.push([t('metaPending'), rec.pending_evidence_ids.join(', ') + cmdHint]);
    }}
    if (rec.approved_snapshot) {{
      const ap = rec.approved_snapshot;
      meta.push([t('metaApproved'), ap.version + ' [' + ap.stage + '] ' + ap.sha256_12 + ' (rev #' + ap.rev_no + ', ' + ap.record_date + ', refs=' + ((ap.evidence_ids || []).join(', ') || '-') + ')']);
    }}
    meta.push([t('metaNote'), rec.note || '-']);
    meta.forEach(([k, v]) => {{
      const r = el('div', 'log-row');
      r.appendChild(el('span', 'k', k + ':'));
      r.appendChild(el('code', '', v));
      panel.appendChild(r);
    }});

    const revs = rec.revisions || [];
    if (revs.length) {{
      const h = el('div', 'log-row');
      h.appendChild(el('span', 'k', t('revHistory') + ' (' + revs.length + ' ' + t('revUnit') + '):'));
      panel.appendChild(h);
      revs.slice().reverse().forEach(rv => {{
        const r = el('div', 'log-row');
        const stTag = rv.stage ? (' [' + rv.stage + ']') : '';
        r.appendChild(el('code', '', '#' + rv.rev_no + ' ' + rv.version + stTag + ' (' + rv.record_date + ') ' + String(rv.sha256 || '').slice(0, 12) + ' — ' + (rv.note || rv.rel_path || '')));
        panel.appendChild(r);
      }});
    }}

    const relLogs = (DATA.entries || []).filter(e => (e.file_ids || []).includes(rec.file_id));
    if (relLogs.length) {{
      const lh = el('div', 'log-row');
      lh.appendChild(el('span', 'k', t('relLogs') + ' (' + relLogs.length + ' ' + t('relLogsUnit') + '):'));
      panel.appendChild(lh);
      relLogs.forEach(e => {{
        const r = el('div', 'log-row');
        r.appendChild(el('span', 'badge b-muted', e.log_id + ' ' + e.entry_date));
        const lf = getEntryLinkedFiles(e).find(x => x.file_id === rec.file_id);
        if (lf && lf.snapshot_available && lf.at_log_time) {{
          const h = lf.at_log_time;
          r.appendChild(document.createTextNode(' '));
          r.appendChild(el('code', '', t('atLogTime') + ': ' + h.version + ' [' + h.stage + '] ' + h.sha256_12));
        }}
        r.appendChild(document.createTextNode(' ' + e.what));
        panel.appendChild(r);
      }});
    }}
  }}

  function renderFiles() {{
    renderFileDetail();
    const tbody = document.getElementById('files-tbody');
    tbody.textContent = '';
    const recs = (DATA.records || []).filter(r => {{
      const stg = r.stage || 'official';
      if (state.stage === 'official' && !(r.status === 'active' && stg === 'official')) return false;
      if (state.stage === 'milestone' && !(r.status === 'active' && stg === 'milestone')) return false;
      if (state.stage === 'draft' && !(r.status === 'active' && stg === 'draft')) return false;
      if (state.stage === 'archived' && r.status !== 'archived') return false;
      if (state.stage === 'attention') {{
        const drifted = r.sync_status && r.sync_status !== 'ok' && r.sync_status !== 'archived';
        const sup = (r.superseded_by || []).length > 0 && r.status === 'active';
        const pend = (r.pending_evidence_ids || []).length > 0 && r.status === 'active';
        if (!drifted && !sup && !pend) return false;
      }}
      const revShas = (r.revisions || []).map(rv => rv.sha256 || '').join(' ');
      const apSha = (r.approved_snapshot && r.approved_snapshot.sha256) || '';
      const hay = [r.file_id, r.title, r.rel_path, r.version, r.record_date, r.category, stg, r.sha256, revShas, apSha, r.note, (r.cite_keys || []).join(' '), (r.evidence_ids || []).join(' '), (r.pending_evidence_ids || []).join(' ')].join(' ');
      return matchesQuery(hay);
    }});

    if (!recs.length) {{
      const tr = el('tr');
      const td = el('td', '', t('emptyFiles'));
      td.colSpan = 9;
      td.style.textAlign = 'center';
      td.style.color = 'var(--muted)';
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }}

    recs.forEach(r => {{
      const tr = el('tr');
      tr.addEventListener('click', () => {{ state.selectedFileId = r.file_id; renderFileDetail(); }});
      tr.appendChild(el('td', '', r.file_id));
      const tdStg = el('td');
      tdStg.appendChild(el('span', stageBadgeClass(r.stage || 'official'), r.stage || 'official'));
      tr.appendChild(tdStg);
      const tdSync = el('td');
      tdSync.appendChild(el('span', syncBadgeClass(r.sync_status || 'unknown'), r.sync_status || 'unknown'));
      tr.appendChild(tdSync);
      tr.appendChild(el('td', '', r.title || ''));
      tr.appendChild(el('td', '', r.version || ''));
      tr.appendChild(el('td', '', r.record_date || ''));
      const tdPath = el('td');
      tdPath.appendChild(el('code', '', r.rel_path || ''));
      tr.appendChild(tdPath);
      const tdSha = el('td');
      tdSha.appendChild(el('code', '', String(r.sha256 || '').slice(0, 12)));
      tr.appendChild(tdSha);
      const linkParts = [].concat(r.cite_keys || [], r.evidence_ids || []);
      if ((r.pending_evidence_ids || []).length) {{
        linkParts.push((state.lang === 'zh' ? '待复核:' : 'pending:') + r.pending_evidence_ids.join(','));
      }}
      tr.appendChild(el('td', '', linkParts.join(', ') || '-'));
      tbody.appendChild(tr);
    }});
  }}

  function resolveWindowRecords(since, until) {{
    const allEntries = DATA.entries || [];
    const windowSnapsByFid = Object.create(null);
    const postWindowLogByFid = Object.create(null);
    allEntries.forEach(e => {{
      const d = e.entry_date || '';
      const inWin = (!since || d >= since) && (!until || d <= until);
      const afterWin = Boolean(until && d > until);
      getEntryLinkedFiles(e).forEach(lf => {{
        if (inWin && lf.snapshot_available && lf.at_log_time) {{
          (windowSnapsByFid[lf.file_id] = windowSnapsByFid[lf.file_id] || []).push({{ date: d, log_id: e.log_id, snap: lf.at_log_time }});
        }}
        if (afterWin) {{
          postWindowLogByFid[lf.file_id] = true;
        }}
      }});
    }});

    const out = [];
    (DATA.records || []).forEach(r => {{
      if (!since && !until) {{
        if (r.status !== 'active') return;
        out.push(Object.assign({{}}, r, {{ changed_since_window: false }}));
        return;
      }}
      const revs = Array.isArray(r.revisions) ? r.revisions : [];
      const inWinRevs = revs.filter(rv => {{
        const rd = rv.record_date || '';
        return (!since || rd >= since) && (!until || rd <= until);
      }});
      if (!inWinRevs.length) {{
        if (!revs.length && r.status === 'active') {{
          const rd = r.record_date || '';
          if ((!since || rd >= since) && (!until || rd <= until)) {{
            out.push(Object.assign({{}}, r, {{ changed_since_window: false }}));
          }}
        }}
        return;
      }}
      const winRev = inWinRevs[inWinRevs.length - 1];
      let wVer = winRev.version || r.version || '';
      let wStage = winRev.stage || r.stage || 'official';
      let wPath = winRev.rel_path || r.rel_path || '';
      let wSha = winRev.sha256 || r.sha256 || '';
      const wDate = winRev.record_date || r.record_date || '';
      const isLatestRev = revs.length > 0 && winRev === revs[revs.length - 1];
      const wSnaps = windowSnapsByFid[r.file_id] || [];
      if (isLatestRev && wSnaps.length && postWindowLogByFid[r.file_id]) {{
        wSnaps.sort((a, b) => String(a.date).localeCompare(String(b.date)) || String(a.log_id).localeCompare(String(b.log_id)));
        const lastSnap = wSnaps[wSnaps.length - 1].snap;
        if (lastSnap && lastSnap.sha256 === wSha) {{
          wVer = lastSnap.version || wVer;
          wStage = lastSnap.stage || wStage;
          wPath = lastSnap.rel_path || wPath;
        }}
      }}
      const curStage = r.stage || 'official';
      const changed = (wSha !== (r.sha256 || '') || wVer !== (r.version || '') || wStage !== curStage || wPath !== (r.rel_path || '') || r.status !== 'active');
      let winEv = [];
      if (wStage === 'official' || wStage === 'milestone') {{
        if (!changed) {{
          winEv = r.evidence_ids || [];
        }} else if (r.approved_snapshot && r.approved_snapshot.sha256 === wSha) {{
          winEv = r.approved_snapshot.evidence_ids || [];
        }} else {{
          winEv = r.evidence_ids || [];
        }}
      }}
      out.push({{
        file_id: r.file_id,
        title: r.title,
        stage: wStage,
        version: wVer,
        record_date: wDate,
        rel_path: wPath,
        sha256: wSha,
        sha256_12: String(wSha).slice(0, 12),
        cite_keys: r.cite_keys || [],
        evidence_ids: winEv,
        pending_evidence_ids: changed ? [] : (r.pending_evidence_ids || []),
        changed_since_window: changed,
        current_state: changed ? {{ version: r.version, stage: curStage, rel_path: r.rel_path, sha256_12: String(r.sha256 || '').slice(0, 12), status: r.status }} : null,
      }});
    }});
    return out;
  }}

  function buildDigestMarkdown(since, until) {{
    const entries = (DATA.entries || []).filter(e => (!since || e.entry_date >= since) && (!until || e.entry_date <= until));
    const recs = resolveWindowRecords(since, until);
    const official = recs.filter(r => (r.stage || 'official') !== 'draft');
    const drafts = recs.filter(r => (r.stage || 'official') === 'draft');
    const lines = [];
    lines.push('# ' + t('dgTitle') + ' (' + (DATA.root_label || 'Project') + ')');
    lines.push('');
    lines.push('- ' + t('dgWindow') + ': `' + (since || 'ALL') + '` ~ `' + (until || 'ALL') + '` | ' + t('dgLogs') + ': `' + entries.length + '` | ' + t('dgOfficial') + ': `' + official.length + '` | ' + t('dgDrafts') + ': `' + drafts.length + '`');
    lines.push('');
    lines.push(t('dgSec1'));
    if (!entries.length) {{
      lines.push(t('dgNoLogs'));
    }} else {{
      entries.slice().reverse().forEach(e => {{
        lines.push('- **[' + e.entry_date + '] [' + e.kind + '] ' + e.log_id + '**: ' + e.what);
        if (e.why) lines.push('  - ' + t('dgWhy') + ': ' + e.why);
        const lfs = getEntryLinkedFiles(e);
        if (lfs.length) {{
          lines.push('  - ' + t('dgFiles') + ': ' + lfs.map(formatLinkedMd).join(', '));
        }}
        if (e.next_step) lines.push('  - ' + t('dgNext') + ': ' + e.next_step);
      }});
    }}
    lines.push('');
    lines.push(t('dgSec2'));
    if (!official.length) {{
      lines.push(t('dgNoOfficial'));
    }} else {{
      official.forEach(r => {{
        const ev = (r.evidence_ids || []).length ? (' | refs=' + r.evidence_ids.join(',')) : '';
        const ch = (r.changed_since_window && r.current_state)
          ? (' [' + t('dgChangedNote') + ': ' + r.current_state.version + ' ' + r.current_state.stage + ' `' + r.current_state.sha256_12 + '`]')
          : '';
        lines.push('- `' + r.file_id + '` [' + (r.stage || 'official') + '] **' + r.title + '** (' + r.version + ', ' + r.record_date + ') -> `' + r.rel_path + '` (`' + String(r.sha256 || '').slice(0, 12) + '`)' + ev + ch);
      }});
    }}
    lines.push('');
    lines.push(t('dgSec3'));
    if (!drafts.length) {{
      lines.push(t('dgNoDrafts'));
    }} else {{
      drafts.forEach(r => {{
        const pend = (r.pending_evidence_ids || []).length ? (' [' + t('pendingBadge') + r.pending_evidence_ids.join(',') + ']') : '';
        const ch = (r.changed_since_window && r.current_state)
          ? (' [' + t('dgChangedNote') + ': ' + r.current_state.version + ' ' + r.current_state.stage + ' `' + r.current_state.sha256_12 + '`]')
          : '';
        lines.push('- `' + r.file_id + '` [draft] ' + r.title + ' (' + r.version + ', ' + r.record_date + ') -> `' + r.rel_path + '`' + pend + ch);
      }});
    }}
    const nexts = entries.filter(e => e.next_step).map(e => '- [' + e.entry_date + ' ' + e.log_id + '] ' + e.next_step);
    lines.push('');
    lines.push(t('dgSec4'));
    if (!nexts.length) lines.push(t('dgNoDrafts'));
    else nexts.forEach(n => lines.push(n));
    return lines.join('\\n');
  }}

  function renderDigest() {{
    const since = document.getElementById('dg-since').value;
    const until = document.getElementById('dg-until').value;
    document.getElementById('dg-preview').textContent = buildDigestMarkdown(since, until);
  }}

  function setDigestPreset(days) {{
    const dates = [].concat(
      (DATA.entries || []).map(e => e.entry_date),
      (DATA.records || []).map(r => r.record_date)
    ).filter(Boolean).sort();
    const anchor = dates.length ? dates[dates.length - 1] : new Date().toISOString().slice(0, 10);
    if (!days) {{
      document.getElementById('dg-since').value = '';
      document.getElementById('dg-until').value = '';
    }} else {{
      const dEnd = new Date(anchor + 'T00:00:00Z');
      const dStart = new Date(dEnd.getTime() - (days - 1) * 86400000);
      document.getElementById('dg-since').value = dStart.toISOString().slice(0, 10);
      document.getElementById('dg-until').value = anchor;
    }}
    renderDigest();
  }}

  document.getElementById('dg-since').addEventListener('change', renderDigest);
  document.getElementById('dg-until').addEventListener('change', renderDigest);
  document.getElementById('dg-7d').addEventListener('click', () => setDigestPreset(7));
  document.getElementById('dg-14d').addEventListener('click', () => setDigestPreset(14));
  document.getElementById('dg-all').addEventListener('click', () => setDigestPreset(0));
  document.getElementById('dg-copy').addEventListener('click', () => {{
    const txt = document.getElementById('dg-preview').textContent;
    const st = document.getElementById('dg-status');
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(txt).then(() => {{ st.textContent = t('copiedOk'); }}).catch(() => {{ st.textContent = t('copiedFail'); }});
    }} else {{
      st.textContent = t('copiedFail');
    }}
  }});

  function renderHealth() {{
    const box = document.getElementById('view-health');
    box.textContent = '';
    const chk = DATA.checkup || {{}};
    const headCard = el('div', 'card');
    const st = chk.overall_status || 'clean';
    headCard.appendChild(el('span', st === 'clean' ? 'badge b-ok' : 'badge b-warn', 'CHECKUP: ' + st.toUpperCase() + ' (' + (chk.issue_count || 0) + ' issues)'));
    const da = (chk.doc_audit && chk.doc_audit.summary) || {{}};
    headCard.appendChild(el('div', 'log-row', t('hlDocs') + ': ' + (da.docs_scanned || 0) + ' | ' + t('hlRefs') + ': ' + (da.explicit_references_checked || 0) + ' | ' + t('hlBroken') + ': ' + (da.broken_doc_references || 0) + ' | ' + t('hlSup') + ': ' + (da.superseded_doc_references || 0)));
    box.appendChild(headCard);

    const pendingEv = (DATA.records || []).filter(r => r.status === 'active' && (r.pending_evidence_ids || []).length > 0);
    if (pendingEv.length) {{
      const pCard = el('div', 'card');
      pCard.appendChild(el('span', 'badge b-warn', t('hlPendingTitle') + ' (' + pendingEv.length + ')'));
      pendingEv.forEach(r => {{
        const ap = r.approved_snapshot;
        const targetStage = (ap && ap.stage) || 'official';
        const msg = state.lang === 'zh'
          ? (r.file_id + ' (' + r.rel_path + ') 修订后已自动降回 draft 并暂挂旧标记/证据 [' + r.pending_evidence_ids.join(', ') + ']（' + (ap ? ('原已核定版 ' + ap.version + ' [' + ap.stage + '] ' + ap.sha256_12 + ' -> ') : '') + '当前草稿 ' + r.version + ' ' + String(r.sha256 || '').slice(0, 12) + '）— 核验新版后执行 recman promote ' + r.file_id + ' --stage ' + targetStage)
          : (r.file_id + ' (' + r.rel_path + ') was auto-demoted to draft after edits; suspended refs [' + r.pending_evidence_ids.join(', ') + '] — verify and run: recman promote ' + r.file_id + ' --stage ' + targetStage);
        pCard.appendChild(el('div', 'log-row', msg));
      }});
      box.appendChild(pCard);
    }}

    const unpromoted = (DATA.records || []).filter(r => r.status === 'active' && r.stage === 'draft' && (r.evidence_ids || []).length > 0);
    if (unpromoted.length) {{
      const uCard = el('div', 'card');
      uCard.appendChild(el('span', 'badge b-warn', t('hlDraftWarnTitle')));
      unpromoted.forEach(r => {{
        const msg = state.lang === 'zh'
          ? (r.file_id + ' (' + r.rel_path + ') 仍为 draft 阶段但挂接了正式标记/证据 ' + r.evidence_ids.join(', ') + ' — 定稿前请执行 recman promote ' + r.file_id + ' --stage official')
          : (r.file_id + ' (' + r.rel_path + ') is still draft with linked refs ' + r.evidence_ids.join(', ') + ' — run recman promote ' + r.file_id + ' --stage official when finalized');
        uCard.appendChild(el('div', 'log-row', msg));
      }});
      box.appendChild(uCard);
    }}

    const acts = chk.recommended_actions || [];
    if (!acts.length && !unpromoted.length && !pendingEv.length) {{
      box.appendChild(el('div', 'empty', t('hlClean')));
      return;
    }}
    acts.forEach(a => {{
      const c = el('div', 'card');
      const cls = a.priority === 'high' ? 'badge b-bad' : (a.priority === 'medium' ? 'badge b-warn' : 'badge b-muted');
      c.appendChild(el('span', cls, String(a.priority || 'info').toUpperCase() + ' · ' + (a.category || '')));
      c.appendChild(el('div', 'log-row', a.message || ''));
      if (a.suggested_command) {{
        const r = el('div', 'log-row');
        r.appendChild(el('span', 'k', t('hlCmd')));
        r.appendChild(el('code', '', a.suggested_command));
        c.appendChild(r);
      }}
      box.appendChild(c);
    }});
  }}

  function renderAll() {{
    document.querySelectorAll('#tab-bar .tab').forEach(b => {{
      b.classList.toggle('active', b.dataset.tab === state.tab);
    }});
    ['timeline', 'files', 'digest', 'health'].forEach(tname => {{
      document.getElementById('view-' + tname).classList.toggle('hidden', state.tab !== tname);
    }});
    renderPills();
    if (state.tab === 'timeline') renderTimeline();
    else if (state.tab === 'files') renderFiles();
    else if (state.tab === 'digest') renderDigest();
    else if (state.tab === 'health') renderHealth();
  }}

  document.querySelectorAll('#tab-bar .tab').forEach(b => {{
    b.addEventListener('click', () => {{ state.tab = b.dataset.tab; renderAll(); }});
  }});
  document.getElementById('search-input').addEventListener('input', (ev) => {{
    state.query = ev.target.value || '';
    if (state.tab === 'timeline') renderTimeline();
    else if (state.tab === 'files') renderFiles();
  }});

  applyChromeI18n();
  renderKPIs();
  setDigestPreset(7);
  renderAll();
}})();
</script>
</body>
</html>
"""


def _parse_bool_cell(val: Optional[str]) -> bool:
    if val is None:
        return False
    return val.strip().lower() in ("true", "1", "yes", "y", "待核对")


def _parse_paperrigor_ledger(ledger_path: Path) -> Dict[str, Any]:
    """
    Read-only parser for PaperRigor's evidence_ledger.csv (`source_ref` column).
    Extracts `recman:<id>` and `file:<rel_path>` references while gracefully ignoring
    external bibliography references (`bib:<key>`).
    """
    if not ledger_path.exists() or not ledger_path.is_file():
        raise RecmanError(
            f"指定的 PaperRigor evidence_ledger.csv 不存在: {ledger_path}",
            code="FILE_NOT_FOUND",
            exit_code=EXIT_CODES["NOT_FOUND"],
            details={"ledger_file": str(ledger_path)},
        )
    try:
        raw_text = ledger_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise RecmanError(
            f"evidence_ledger.csv 不是有效的 UTF-8 编码文件: {ledger_path} ({exc})",
            code="ENCODING_ERROR",
            exit_code=1,
            details={"ledger_file": str(ledger_path)},
        ) from exc

    reader = csv.DictReader(io.StringIO(raw_text))
    if not reader.fieldnames or "source_ref" not in reader.fieldnames:
        raise RecmanError(
            f"evidence_ledger.csv 缺少 source_ref 列，当前列: {reader.fieldnames}",
            code="VALIDATION_ERROR",
            exit_code=1,
            details={"ledger_file": str(ledger_path), "actual_columns": reader.fieldnames},
        )

    recman_tokens: List[Dict[str, str]] = []
    file_refs: List[Dict[str, str]] = []
    bare_tokens: List[Dict[str, str]] = []
    ignored_bib_refs: List[str] = []
    total_rows = 0

    for row in reader:
        if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
            continue
        total_rows += 1
        claim_id = (row.get("claim_id") or "").strip()
        raw_ref_cell = (row.get("source_ref") or "").strip()
        if not raw_ref_cell:
            continue
        # Support multiple semicolon-separated refs in one source_ref cell
        for part in [p.strip() for p in raw_ref_cell.split(";") if p.strip()]:
            low = part.lower()
            if low.startswith("bib:"):
                ignored_bib_refs.append(part)
            elif low.startswith("recman:"):
                tok = part[len("recman:") :].strip()
                if tok:
                    recman_tokens.append({"claim_id": claim_id, "raw": part, "token": tok})
            elif low.startswith("file:"):
                rel = strip_leading_dot_slash(part[len("file:") :].strip())
                if rel:
                    file_refs.append({"claim_id": claim_id, "raw": part, "rel_path": rel})
            else:
                bare_tokens.append({"claim_id": claim_id, "raw": part, "token": part})

    return {
        "ledger_file": str(ledger_path.resolve()),
        "total_rows": total_rows,
        "recman_tokens": recman_tokens,
        "file_refs": file_refs,
        "bare_tokens": bare_tokens,
        "ignored_bib_refs": sorted(set(ignored_bib_refs)),
    }


def get_schema_specification() -> Dict[str, Any]:
    """Self-describing machine-readable CLI contract for Agents."""
    return {
        "tool": "recman",
        "tool_version": __version__,
        "api_version": API_VERSION,
        "schema_version": SCHEMA_VERSION,
        "bridge_schema_version": BRIDGE_SCHEMA_VERSION,
        "invariants": {
            "offline": True,
            "zero_external_dependencies": True,
            "read_only_managed_root": True,
            "never_edits_user_docs": True,
            "never_guesses_supersedes_by_default": True,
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
            "status": {
                "mutating": False,
                "idempotent": True,
                "dry_run": False,
                "args": "[--ignore GLOB ...] [--limit N]",
                "desc": "1-second read-only snapshot of where you left off (latest log, open next steps, modified/untracked files on disk, pending reconfirmations, and 1-3 tailored next commands); works even before init",
            },
            "checkup": {
                "mutating": False,
                "idempotent": True,
                "dry_run": False,
                "args": "[--docs PATH ...] [--no-docs] [--ignore GLOB ...] [--include-unlisted]",
                "desc": "One-click daily read-only checkup (ledger verify + SHA-256 disk scan + explicit doc-reference audit for AGENTS.md / CLAUDE.md / 项目说明.md); works even before init",
            },
            "baseline-draft": {
                "mutating": False,
                "idempotent": True,
                "dry_run": True,
                "args": "[--out CSV_FILE] [--md-out MD_FILE] [--scope DIR ...] [--ignore GLOB ...] [--include-docs] [--allow-inside-root] [--dry-run]",
                "desc": "Previewable read-only scoped baseline backfill draft CSV (+ optional Markdown review index) reading native Markdown/Word/Excel/PPT/BibTeX/ipynb metadata; folds duplicates, tags rough drafts as stage=draft, and never guesses supersedes chains",
            },
            "init": {"mutating": True, "idempotent": True, "dry_run": False, "args": "[--label STR] [--idempotent]"},
            "log": {
                "mutating": True,
                "idempotent": True,
                "dry_run": True,
                "args": "[--what STR] [--why STR] [--next STR] [--date YYYY-MM-DD] [--kind STR] [--files TARGET ...] [--attach-changed] [--scope DIR ...] [--include-docs] [--stage draft|official|milestone] [--tag|--cite KEY ...] [--ref|--evidence ID ...] [--entry-key STR] [--interactive] [--dry-run] [--idempotent]",
                "desc": "Low-friction daily project work log capturing what/why/next with immutable per-file snapshots (file_snapshots) and optional read-only SHA-256 change detection (new files default to draft; modified official/milestone files automatically demote to draft and suspend approved ref/evidence links into pending_evidence_ids until explicit promote)",
            },
            "logs": {
                "mutating": False,
                "idempotent": True,
                "dry_run": False,
                "args": "[--since YYYY-MM-DD] [--until YYYY-MM-DD] [--kind STR] [--file TARGET] [--query STR] [--limit N]",
                "desc": "List or filter chronological project work-log entries separating historical at_log_time file snapshots from current live state",
            },
            "promote": {
                "mutating": True,
                "idempotent": True,
                "dry_run": False,
                "args": "<id_or_path> [--stage official|milestone|draft] [--ver STR] [--note STR] [--drop-pending-refs|--drop-pending-evidence] [--idempotent]",
                "desc": "Explicitly graduate a draft record to official or milestone (restoring any suspended pending_evidence_ids in 1 step unless --drop-pending-refs / --drop-pending-evidence is passed), or demote back to draft",
            },
            "digest": {
                "mutating": False,
                "idempotent": True,
                "dry_run": False,
                "args": "[--since YYYY-MM-DD] [--until YYYY-MM-DD] [--days N] [--all] [--scope DIR ...] [--out|--md-out MD_FILE] [--allow-inside-root]",
                "desc": "Generate a period-accurate Markdown/JSON progress digest resolving historical revisions within [since, until], separating official/milestone versions from in-progress drafts and surfacing open next steps and health alerts",
            },
            "view": {
                "mutating": False,
                "idempotent": True,
                "dry_run": False,
                "args": "--out HTML_FILE [--title STR] [--allow-inside-root]",
                "desc": "Generate a 100% offline, zero-server, zero-CDN, bilingual (中文/EN) single-file interactive HTML Workbench (search, stage filters, historical vs current timeline, file lineage, period-accurate digest builder, health checkup)",
            },
            "scan": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[--ignore GLOB ...] [--all-untracked]"},
            "duplicates": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[--ignore GLOB ...]"},
            "register": {
                "mutating": True,
                "idempotent": True,
                "dry_run": False,
                "args": "<path> --title STR [--date YYYY-MM-DD] [--ver STR] [--category STR] [--stage draft|official|milestone] [--note STR] [--file-id ID] [--tag|--cite KEY ...] [--ref|--evidence ID ...] [--supersedes ID_OR_PATH] [--allow-duplicate] [--idempotent]",
            },
            "register-batch": {
                "mutating": True,
                "idempotent": False,
                "dry_run": True,
                "args": "<csv_file> [--allow-duplicate] [--accept-reviewed] [--dry-run]",
            },
            "show": {"mutating": False, "idempotent": True, "dry_run": False, "args": "<id_or_path>"},
            "revise": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> --ver STR [--date YYYY-MM-DD] [--note STR] [--title STR] [--stage draft|official|milestone] [--force-same-hash] [--idempotent]"},
            "update": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--title STR] [--date YYYY-MM-DD] [--ver STR] [--category STR] [--stage draft|official|milestone] [--note STR] [--supersedes ID_OR_PATH | --clear-supersedes] [--idempotent]"},
            "relocate": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_old_path> <new_path> [--accept-hash-change] [--idempotent]"},
            "link": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--tag|--cite KEY ...] [--ref|--evidence ID ...] [--idempotent]"},
            "unlink": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--tag|--cite KEY ...] [--ref|--evidence ID ...] [--idempotent]"},
            "archive": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--idempotent]"},
            "restore": {"mutating": True, "idempotent": True, "dry_run": False, "args": "<id_or_path> [--idempotent]"},
            "list": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[--status all|active|archived] [--stage all|draft|official|milestone] [--category STR]"},
            "lookup": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[query] [--id ID] [--tag|--cite KEY] [--ref|--evidence ID] [--path REL] [--hash PREFIX] [--query STR] (searches both file records including historical revision hashes and pending ref/evidence IDs, plus work-log snapshots)"},
            "history": {"mutating": False, "idempotent": True, "dry_run": False, "args": "[--limit N] [--id ID]"},
            "undo": {"mutating": True, "idempotent": True, "dry_run": True, "args": "[--steps N | --to TX-XXXX] [--dry-run] [--idempotent] (idempotent supported with --to TX-XXXX; reverts both file records and work logs)"},
            "redo": {"mutating": True, "idempotent": False, "dry_run": True, "args": "[--steps N] [--dry-run]"},
            "export": {
                "mutating": False,
                "idempotent": True,
                "dry_run": False,
                "args": "--out-dir DIR [--formats all|csv,bridge,md,json,log,html] [--scope-label|--manuscript-scope STR] [--ref-only|--evidence-only] [--official-only] [--ref-filter|--evidence-filter ID_OR_PREFIX ...] [--from-ledger LEDGER_CSV] [--utf8-bom] [--no-csv-escape] [--allow-inside-root]",
            },
            "restore-backup": {"mutating": True, "idempotent": True, "dry_run": True, "args": "<bundle.json> [--force] [--idempotent] [--dry-run]"},
            "verify": {"mutating": False, "idempotent": True, "dry_run": False, "args": ""},
            "rebuild": {"mutating": True, "idempotent": True, "dry_run": True, "args": "[--salvage] [--dry-run]"},
        },
        "contracts": {
            "general_cli_aliases": {
                "--tag": "--cite",
                "--ref": "--evidence",
                "--scope-label": "--manuscript-scope",
                "--ref-only": "--evidence-only",
                "--ref-filter": "--evidence-filter",
                "--drop-pending-refs": "--drop-pending-evidence",
            },
            "stage_lifecycle": {
                "valid_stages": list(VALID_STAGES),
                "defaults": {
                    "explicit_register": "official",
                    "log_attach_changed_new_files": "draft",
                    "log_attach_changed_modified_official": "demoted_to_draft_with_pending_evidence_ids",
                    "revise_content_changed_without_stage": "demoted_to_draft_with_pending_evidence_ids",
                    "legacy_records_without_stage": "official",
                },
                "draft_guard": "Auto-attached new files default to draft, and editing an existing official/milestone file via `log --attach-changed` (or `revise` without explicit `--stage official|milestone`) automatically demotes it to draft, preserves `approved_snapshot`, and moves active `evidence_ids` into `pending_evidence_ids` so neither `--official-only` nor `--ref-only`/`--evidence-only` ever binds approved links to an unverified hash; run `promote <target> --stage official|milestone` once verified to graduate and restore pending links in 1 step.",
            },
            "work_log_entries": {
                "id_format": "LOG-0001",
                "valid_kinds": list(VALID_LOG_KINDS),
                "fields": ["log_id", "entry_date", "kind", "what", "why", "next_step", "file_ids", "file_snapshots", "cite_keys", "evidence_ids", "entry_key", "created_at"],
                "historical_vs_current": "Every new LOG-XXXX entry stores immutable `file_snapshots` at log creation time; `logs`, `lookup`, `digest`, `work_log.md`, and `workbench.html` expose both `at_log_time` and `current` states plus `changed_since_log`. Bounded `digest --since/--until` queries also resolve each record's historical revision state within the window (`changed_since_window` + `current_state`).",
                "wal_atomicity": "A single `log --attach-changed` command writes the LOG-XXXX entry plus all auto-attached draft registrations and modified-file revisions in one atomic WAL transaction so `undo --steps 1` reverts all of them cleanly.",
            },
            "baseline_draft_csv": {
                "columns": [
                    "draft_action",
                    "needs_review",
                    "rel_path",
                    "title",
                    "record_date",
                    "date_source",
                    "version",
                    "category",
                    "stage",
                    "supersedes",
                    "cite_keys",
                    "evidence_ids",
                    "note",
                    "duplicate_of",
                    "sha256_12",
                    "size_bytes",
                ],
                "valid_draft_actions": ["register", "skip_duplicate", "skip", "ignore"],
                "needs_review_gate": "register-batch fails closed with DRAFT_NEEDS_REVIEW on both --dry-run and commit if any row with draft_action=register has needs_review=true unless edited to false or --accept-reviewed is passed",
            },
            "evidence_bridge_csv_v1_1": {
                "columns": [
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
                    "bridge_ref",
                    "file_ref",
                    "manuscript_scope",
                    "exported_at",
                    "sha256",
                ],
                "from_ledger_input": "Reads PaperRigor evidence_ledger.csv read-only: requires source_ref column (optional claim_id column; multi-ref cells split on ';'); matches recman:<id> and file:<rel_path> while gracefully ignoring bib:<key>",
                "official_only_guard": "Pass `--official-only` to skip stage=draft rows; suspended `pending_evidence_ids` are never exported as active evidence even without `--official-only`, and bridge_meta reports draft_rows_skipped, draft_rows_included, pending_evidence_rows_held, pending_evidence_reconfirmations, and unpromoted_draft_evidence_warnings.",
                "bridge_meta_shapes": {
                    "matched_ledger_refs": "list of objects [{claim_id, source_ref, ...}]",
                    "unmatched_ledger_refs": "list of objects [{claim_id, source_ref}]",
                    "ignored_bib_refs": "list of strings ['bib:...']",
                },
            },
            "checkup_semantics": {
                "issue_count": "Total finding items across ledger/disk/doc checks (whereas recommended_actions deduplicates into actionable suggestions)",
                "zero_ledger_state_dir": "When ledger_initialized is false, data.state_dir shows the configured/default path only and is NOT created on disk",
            },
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
                "next_log_seq": 1,
                "entries": {},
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
                "before_next_log_seq": 1,
                "after_next_log_seq": 1,
                "changes": {},
                "log_changes": {},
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
            rebuilt_records, rebuilt_next_seq, rebuilt_entries, rebuilt_next_log_seq, _ = self._replay_events_full(events)
            if (
                reg.get("records") != rebuilt_records
                or int(reg.get("next_seq", 1)) != rebuilt_next_seq
                or (reg.get("entries") or {}) != rebuilt_entries
                or int(reg.get("next_log_seq", 1)) != rebuilt_next_log_seq
            ):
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

    def allocate_log_id(self, reg: Dict[str, Any], prefix: str = "LOG") -> str:
        entries = reg.setdefault("entries", {})
        seq = int(reg.get("next_log_seq", 1))
        while True:
            cand = f"{prefix}-{seq:04d}"
            seq += 1
            if cand not in entries:
                reg["next_log_seq"] = seq
                return cand

    def _normalize_scopes(self, scopes: Optional[Sequence[str]]) -> List[str]:
        """Validate and normalize --scope paths relative to self.root (strict boundary & symlink guard)."""
        if not scopes:
            return []
        normed: List[str] = []
        seen: Set[str] = set()
        for raw_sc in scopes:
            s = (raw_sc or "").strip()
            if not s or s == ".":
                continue
            rel = normalize_rel_path(self.root, Path(s))
            full = self.root / rel
            if not full.exists():
                raise RecmanError(
                    f"指定的授权作用域 --scope 不存在: {rel}",
                    code="FILE_NOT_FOUND",
                    exit_code=EXIT_CODES["NOT_FOUND"],
                    details={"scope": rel, "root": str(self.root)},
                )
            if rel not in seen:
                seen.add(rel)
                normed.append(rel)
        return normed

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
        log_changes: Optional[Dict[str, Dict[str, Any]]] = None,
        before_next_log_seq: Optional[int] = None,
    ) -> Dict[str, Any]:
        tx_id = self.next_tx_id(events_cache)
        targets = sorted(list(changes.keys()) + list((log_changes or {}).keys()))
        event: Dict[str, Any] = {
            "tx_id": tx_id,
            "timestamp": utc_now_iso(),
            "action": action,
            "summary": summary,
            "targets": targets,
            "reversible": reversible,
            "before_next_seq": before_next_seq,
            "after_next_seq": int(reg["next_seq"]),
            "changes": changes,
        }
        if log_changes is not None or before_next_log_seq is not None:
            eff_before_log_seq = int(before_next_log_seq if before_next_log_seq is not None else reg.get("next_log_seq", 1))
            event["before_next_log_seq"] = eff_before_log_seq
            event["after_next_log_seq"] = int(reg.get("next_log_seq", 1))
            event["log_changes"] = log_changes or {}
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

    def _walk_disk_files(
        self, extra_ignores: Optional[Sequence[str]] = None
    ) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, str]]]:
        """Strictly read-only walk of self.root returning (files_on_disk, warnings)."""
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

        return files_on_disk, warnings

    def scan_filesystem(
        self,
        extra_ignores: Optional[Sequence[str]] = None,
        _records_override: Optional[Dict[str, Dict[str, Any]]] = None,
        _disk_cache: Optional[Tuple[Dict[str, Dict[str, Any]], List[Dict[str, str]]]] = None,
    ) -> Dict[str, Any]:
        """Read-only scan of root directory; computes SHA-256 and classifies state cleanly."""
        if _disk_cache is not None:
            files_on_disk, warnings = _disk_cache
        else:
            files_on_disk, warnings = self._walk_disk_files(extra_ignores=extra_ignores)

        if _records_override is not None:
            records = _records_override
        else:
            reg = self.load_registry() if self.exists() else {"records": {}}
            records = reg.get("records", {})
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

    def _audit_doc_references(
        self,
        files_on_disk: Dict[str, Dict[str, Any]],
        records: Dict[str, Dict[str, Any]],
        scan_res: Dict[str, Any],
        explicit_docs: Optional[Sequence[str]] = None,
        include_unlisted: bool = False,
    ) -> Dict[str, Any]:
        """
        Strictly read-only audit of explicit file references inside guide docs
        (default: AGENTS.md / agents.md / 项目说明.md anywhere under root).
        Never edits documents and never guesses semantic mentions.
        """
        doc_paths: List[str] = []
        if explicit_docs:
            seen_docs: Set[str] = set()
            for raw_doc in explicit_docs:
                rel_doc = normalize_rel_path(self.root, Path(raw_doc))
                full_doc = self.root / rel_doc
                if not full_doc.exists() or not full_doc.is_file():
                    raise RecmanError(
                        f"指定的说明文档不存在: {rel_doc}",
                        code="FILE_NOT_FOUND",
                        exit_code=EXIT_CODES["NOT_FOUND"],
                        details={"doc_path": rel_doc},
                    )
                if rel_doc not in seen_docs:
                    seen_docs.add(rel_doc)
                    doc_paths.append(rel_doc)
            doc_paths.sort()
        else:
            doc_paths = sorted(rp for rp in files_on_disk if is_default_guide_doc(rp))

        # Build fast lookup maps for disk files, basenames, and ledger records
        nfc_to_disk: Dict[str, List[str]] = {}
        basename_to_disk: Dict[str, List[str]] = {}
        for rp in sorted(files_on_disk.keys()):
            nfc_to_disk.setdefault(nfc_norm(rp), []).append(rp)
            basename_to_disk.setdefault(nfc_norm(posixpath.basename(rp)), []).append(rp)

        def _match_disk_file(cand: str) -> Optional[str]:
            c = cand.rstrip("/")
            if not c:
                return None
            if c in files_on_disk:
                return c
            nfc_hits = nfc_to_disk.get(nfc_norm(c), [])
            if len(nfc_hits) == 1:
                return nfc_hits[0]
            return None

        def _match_disk_dir(cand: str) -> Optional[str]:
            c = cand.rstrip("/")
            if not c:
                return None
            full = self.root / c
            try:
                if full.exists() and full.is_dir() and not full.is_symlink():
                    full.resolve().relative_to(self.root)
                    return c
            except (OSError, ValueError):
                return None
            return None

        sup_map = build_superseded_by_map(records)
        path_to_records: Dict[str, List[Dict[str, Any]]] = {}
        basename_to_records: Dict[str, List[Dict[str, Any]]] = {}
        for fid, rec in sorted(records.items()):
            rp = rec["rel_path"]
            path_to_records.setdefault(nfc_norm(rp), []).append(rec)
            basename_to_records.setdefault(nfc_norm(posixpath.basename(rp)), []).append(rec)

        modified_by_fid: Dict[str, Dict[str, Any]] = {m["file_id"]: m for m in scan_res.get("modified", [])}
        moved_by_old_path: Dict[str, List[str]] = {}
        for mv in scan_res.get("moved", []):
            moved_by_old_path.setdefault(nfc_norm(mv["old_rel_path"]), []).extend(mv.get("candidate_paths", []))

        dup_group_by_path: Dict[str, Dict[str, Any]] = {}
        for grp in scan_res.get("duplicate_groups", []):
            for f in grp["files"]:
                dup_group_by_path[f["rel_path"]] = grp

        broken_refs: List[Dict[str, Any]] = []
        modified_refs: List[Dict[str, Any]] = []
        superseded_refs: List[Dict[str, Any]] = []
        duplicate_refs: List[Dict[str, Any]] = []
        doc_warnings: List[Dict[str, Any]] = []
        referenced_disk_files: Set[str] = set()
        total_explicit_refs = 0
        resolved_ok_refs = 0
        ignored_conceptual_mentions = 0

        for doc_rel in doc_paths:
            full_doc = self.root / doc_rel
            try:
                content = full_doc.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as exc:
                doc_warnings.append(
                    {"doc_path": doc_rel, "type": "doc_read_error", "message": str(exc)}
                )
                continue

            doc_dir = posixpath.dirname(doc_rel)
            raw_refs = extract_explicit_doc_references(doc_rel, content)

            for item in raw_refs:
                raw_ref = item["raw_ref"]
                cand_kind = item["candidate_kind"]
                line_no = item["line"]

                # Build ordered resolution candidates: doc-relative first, then root-relative
                candidates: List[str] = []
                rel_from_doc = _norm_rel_candidate(doc_dir, raw_ref)
                if rel_from_doc is not None:
                    candidates.append(rel_from_doc)
                if doc_dir and not raw_ref.startswith(("./", "../")):
                    rel_from_root = _norm_rel_candidate("", raw_ref)
                    if rel_from_root is not None and rel_from_root not in candidates:
                        candidates.append(rel_from_root)

                if not candidates:
                    doc_warnings.append(
                        {
                            "doc_path": doc_rel,
                            "line": line_no,
                            "raw_ref": raw_ref,
                            "type": "outside_root_ref_skipped",
                            "message": "引用路径指向受管根目录之外，已跳过",
                        }
                    )
                    continue

                resolved_file: Optional[str] = None
                resolved_dir: Optional[str] = None
                matched_recs: List[Dict[str, Any]] = []

                for cand in candidates:
                    hit_f = _match_disk_file(cand)
                    if hit_f is not None:
                        resolved_file = hit_f
                        break
                    hit_d = _match_disk_dir(cand)
                    if hit_d is not None:
                        resolved_dir = hit_d
                        break

                # For bare filenames, also allow unique basename resolution on disk or ledger
                if resolved_file is None and resolved_dir is None and cand_kind == "bare_filename":
                    base_nfc = nfc_norm(posixpath.basename(raw_ref))
                    disk_base_hits = basename_to_disk.get(base_nfc, [])
                    if len(disk_base_hits) == 1:
                        resolved_file = disk_base_hits[0]
                    elif len(disk_base_hits) > 1:
                        # Ambiguous bare filename on disk: prefer one in doc_dir subtree if unique
                        sub_prefix = (doc_dir + "/") if doc_dir else ""
                        sub_hits = [p for p in disk_base_hits if p.startswith(sub_prefix)] if sub_prefix else disk_base_hits
                        if len(sub_hits) == 1:
                            resolved_file = sub_hits[0]
                    if resolved_file is None:
                        rec_base_hits = basename_to_records.get(base_nfc, [])
                        if rec_base_hits:
                            matched_recs = rec_base_hits

                if resolved_dir is not None:
                    total_explicit_refs += 1
                    resolved_ok_refs += 1
                    continue

                if resolved_file is not None:
                    total_explicit_refs += 1
                    referenced_disk_files.add(resolved_file)
                    matched_recs = path_to_records.get(nfc_norm(resolved_file), [])
                    active_recs = [r for r in matched_recs if r.get("status", "active") == "active"]
                    check_recs = active_recs if active_recs else matched_recs

                    had_issue = False
                    for rec in check_recs:
                        fid = rec["file_id"]
                        if fid in modified_by_fid:
                            m_info = modified_by_fid[fid]
                            modified_refs.append(
                                {
                                    "doc_path": doc_rel,
                                    "line": line_no,
                                    "raw_ref": raw_ref,
                                    "ref_kind": cand_kind,
                                    "resolved_path": resolved_file,
                                    "file_id": fid,
                                    "version": rec.get("version", ""),
                                    "recorded_sha256_12": m_info["recorded_sha256_12"],
                                    "disk_sha256_12": m_info["disk_sha256_12"],
                                }
                            )
                            had_issue = True

                        sup_by = sup_map.get(fid, [])
                        if sup_by or rec.get("status", "active") == "archived":
                            repl_paths = [
                                records[nfid]["rel_path"]
                                for nfid in sup_by
                                if nfid in records
                            ]
                            superseded_refs.append(
                                {
                                    "doc_path": doc_rel,
                                    "line": line_no,
                                    "raw_ref": raw_ref,
                                    "ref_kind": cand_kind,
                                    "resolved_path": resolved_file,
                                    "file_id": fid,
                                    "version": rec.get("version", ""),
                                    "record_status": rec.get("status", "active"),
                                    "superseded_by": sup_by,
                                    "replacement_paths": repl_paths,
                                }
                            )
                            had_issue = True

                    if resolved_file in dup_group_by_path:
                        grp = dup_group_by_path[resolved_file]
                        other_paths = [
                            f["rel_path"]
                            for f in grp["files"]
                            if f["rel_path"] != resolved_file
                        ]
                        duplicate_refs.append(
                            {
                                "doc_path": doc_rel,
                                "line": line_no,
                                "raw_ref": raw_ref,
                                "ref_kind": cand_kind,
                                "resolved_path": resolved_file,
                                "sha256_12": grp["sha256_12"],
                                "duplicate_paths": other_paths,
                            }
                        )
                        had_issue = True

                    if not had_issue:
                        resolved_ok_refs += 1
                    continue

                # File does not exist on disk at resolved candidates
                if not matched_recs:
                    for cand in candidates:
                        r_hits = path_to_records.get(nfc_norm(cand), [])
                        if r_hits:
                            matched_recs = r_hits
                            break

                # Bare filenames that match neither disk nor ledger are treated as conceptual/external mentions (0 FP)
                if cand_kind == "bare_filename" and not matched_recs:
                    ignored_conceptual_mentions += 1
                    continue

                total_explicit_refs += 1
                primary_cand = candidates[0]
                tracked_fids = sorted({r["file_id"] for r in matched_recs})

                # Collect read-only move candidate hints (from ledger SHA-256 move detection or exact disk basename)
                move_hints: List[str] = []
                for cand in candidates:
                    move_hints.extend(moved_by_old_path.get(nfc_norm(cand), []))
                for rec in matched_recs:
                    move_hints.extend(moved_by_old_path.get(nfc_norm(rec["rel_path"]), []))
                base_hits = basename_to_disk.get(nfc_norm(posixpath.basename(primary_cand)), [])
                for bh in base_hits:
                    if bh not in move_hints:
                        move_hints.append(bh)
                move_hints = sorted(set(move_hints))

                broken_refs.append(
                    {
                        "doc_path": doc_rel,
                        "line": line_no,
                        "raw_ref": raw_ref,
                        "ref_kind": "tracked_filename" if cand_kind == "bare_filename" else cand_kind,
                        "resolved_path": primary_cand,
                        "tracked_file_ids": tracked_fids,
                        "moved_candidate_paths": move_hints,
                    }
                )

        unlisted_files: List[str] = []
        if include_unlisted:
            doc_set = set(doc_paths)
            unlisted_files = sorted(
                rp for rp in files_on_disk if rp not in referenced_disk_files and rp not in doc_set
            )

        return {
            "docs_scanned": doc_paths,
            "referenced_disk_files": sorted(referenced_disk_files),
            "summary": {
                "docs_scanned": len(doc_paths),
                "explicit_references_checked": total_explicit_refs,
                "resolved_ok": resolved_ok_refs,
                "broken_doc_references": len(broken_refs),
                "modified_doc_references": len(modified_refs),
                "superseded_doc_references": len(superseded_refs),
                "duplicate_doc_references": len(duplicate_refs),
                "ignored_conceptual_mentions": ignored_conceptual_mentions,
                "unlisted_files": len(unlisted_files) if include_unlisted else None,
            },
            "broken_doc_references": broken_refs,
            "modified_doc_references": modified_refs,
            "superseded_doc_references": superseded_refs,
            "duplicate_doc_references": duplicate_refs,
            "unlisted_files": unlisted_files if include_unlisted else [],
            "warnings": doc_warnings,
        }

    def project_status(
        self,
        extra_ignores: Optional[Sequence[str]] = None,
        limit: int = 5,
    ) -> Dict[str, Any]:
        """
        1-second read-only snapshot answering: where did I leave off, what changed on disk,
        what needs reconfirmation, and what 1-3 commands should I run next?
        Works cleanly even before `recman init` (zero-pollution, never writes to state_dir).
        """
        if not self.root.exists() or not self.root.is_dir():
            raise RecmanError(
                f"根目录不存在或不是目录: {self.root}",
                code="ROOT_NOT_FOUND",
                exit_code=EXIT_CODES["NOT_FOUND"],
                details={"root": str(self.root)},
            )

        disk_cache = self._walk_disk_files(extra_ignores=extra_ignores)
        ledger_initialized = self.registry_path.exists() or self.history_path.exists()
        reg: Optional[Dict[str, Any]] = None
        records: Dict[str, Dict[str, Any]] = {}
        ledger_integrity: Dict[str, Any]

        if ledger_initialized:
            try:
                integrity = self.inspect_integrity()
                ledger_integrity = {"initialized": True, "ok": True, **integrity}
                reg = self.load_registry()
                records = reg.get("records", {})
            except RecmanError as exc:
                ledger_integrity = {
                    "initialized": True,
                    "ok": False,
                    "status": exc.code.lower(),
                    "code": exc.code,
                    "message": exc.message,
                    "recommended_action": exc.recommended_action,
                    "details": exc.details,
                }
                reg = None
        else:
            ledger_integrity = {
                "initialized": False,
                "ok": True,
                "status": "uninitialized",
                "message": "当前目录尚未初始化 recman 账本（零侵入只读预览）。",
            }

        scan_res = self.scan_filesystem(
            extra_ignores=extra_ignores,
            _records_override=records,
            _disk_cache=disk_cache,
        )
        s = scan_res["summary"]
        active_recs = [r for r in records.values() if r.get("status", "active") == "active"]
        official_n = sum(1 for r in active_recs if (r.get("stage") or "official") in ("official", "milestone"))
        draft_n = sum(1 for r in active_recs if (r.get("stage") or "official") == "draft")
        archived_n = sum(1 for r in records.values() if r.get("status", "active") != "active")

        entries_all = self.list_work_logs(limit=0) if reg else []
        latest_log = entries_all[0] if entries_all else None
        open_next_steps = [
            {
                "log_id": e["log_id"],
                "entry_date": e["entry_date"],
                "kind": e["kind"],
                "next_step": e["next_step"],
            }
            for e in entries_all
            if e.get("next_step")
        ][: max(1, int(limit))]

        pending_reconfirmations: List[Dict[str, Any]] = []
        for fid, rec in sorted(records.items()):
            if rec.get("status", "active") != "active":
                continue
            pend = rec.get("pending_evidence_ids") or []
            if pend:
                ap = rec.get("approved_snapshot") or {}
                target_stage = ap.get("stage") if ap.get("stage") in ("official", "milestone") else "official"
                pending_reconfirmations.append(
                    {
                        "file_id": fid,
                        "rel_path": rec["rel_path"],
                        "stage": rec.get("stage") or "official",
                        "current_version": rec.get("version", ""),
                        "current_sha256_12": rec.get("sha256", "")[:12],
                        "pending_evidence_ids": list(pend),
                        "last_approved_version": ap.get("version"),
                        "last_approved_sha256_12": ap.get("sha256_12"),
                        "reconfirm_command": f"recman promote {fid} --stage {target_stage}",
                    }
                )

        next_commands: List[Dict[str, str]] = []
        if not ledger_initialized:
            next_commands.append(
                {
                    "reason": "初始化项目账本（原文件不搬家、不改动）",
                    "command": f"recman init --root \"{self.root}\"",
                }
            )
            next_commands.append(
                {
                    "reason": "记录第一条工作日志并自动附着现有文件（默认草稿态）",
                    "command": "recman log \"开始项目记录\" --attach-changed",
                }
            )
            if scan_res["total_disk_files"] > 0:
                next_commands.append(
                    {
                        "reason": "或为已有目录生成可审核的起始基线草稿",
                        "command": "recman baseline-draft --dry-run",
                    }
                )
        elif not ledger_integrity.get("ok", True):
            next_commands.append(
                {
                    "reason": "检测到账本完整性异常，先演练从 WAL 历史重建",
                    "command": "recman rebuild --dry-run",
                }
            )
        else:
            if pending_reconfirmations:
                first_pr = pending_reconfirmations[0]
                next_commands.append(
                    {
                        "reason": f"{len(pending_reconfirmations)} 个文件修改后暂挂了旧标记/证据，核验后一步定稿",
                        "command": first_pr["reconfirm_command"],
                    }
                )
            if s["modified"] > 0 or s["untracked"] > 0:
                next_commands.append(
                    {
                        "reason": f"检测到 {s['modified']} 个已改文件、{s['untracked']} 个未登记文件，一步记录进展并自动附着",
                        "command": "recman log \"记录本次进展\" --why \"...\" --next \"...\" --attach-changed",
                    }
                )
            if s["moved"] > 0:
                mv0 = scan_res["moved"][0]
                cand0 = mv0["candidate_paths"][0]
                next_commands.append(
                    {
                        "reason": f"检测到 {s['moved']} 个疑似移动/改名文件，保留原 file_id 更新路径",
                        "command": f"recman relocate {mv0['file_id']} \"{cand0}\"",
                    }
                )
            if not next_commands:
                next_commands.append(
                    {
                        "reason": "目录与账本已同步，可生成阶段摘要或打开离线浏览工作台",
                        "command": "recman digest --days 7",
                    }
                )
                next_commands.append(
                    {
                        "reason": "导出单文件离线交互视图（浏览器双击查看）",
                        "command": "recman view --out ../recman_workbench.html",
                    }
                )

        if not ledger_initialized:
            overall = "not_initialized"
        elif (
            not ledger_integrity.get("ok", True)
            or s["modified"] > 0
            or s["moved"] > 0
            or s["missing"] > 0
            or len(pending_reconfirmations) > 0
        ):
            overall = "attention"
        else:
            overall = "clean"

        guide_docs_detected = sorted(rel for rel in disk_cache[0].keys() if is_default_guide_doc(rel))
        category_counts: Dict[str, int] = {}
        for rel in disk_cache[0].keys():
            cat = _infer_category_from_path(rel)
            category_counts[cat] = category_counts.get(cat, 0) + 1

        return {
            "root": str(self.root),
            "root_label": (reg.get("root_label") if reg else self.root.name),
            "state_dir": str(self.state_dir),
            "ledger_initialized": ledger_initialized,
            "ledger_integrity": ledger_integrity,
            "overall_status": overall,
            "guide_docs_detected": guide_docs_detected,
            "category_counts": dict(sorted(category_counts.items())),
            "summary": {
                "total_disk_files": scan_res["total_disk_files"],
                "active_records": len(active_recs),
                "official_and_milestone_records": official_n,
                "draft_records": draft_n,
                "archived_records": archived_n,
                "work_logs": len(entries_all),
                "modified_on_disk": s["modified"],
                "moved_on_disk": s["moved"],
                "missing_on_disk": s["missing"],
                "untracked_files": s["untracked"],
                "duplicate_groups": s["duplicate_groups"],
                "pending_reconfirmations": len(pending_reconfirmations),
                "open_next_steps": len(open_next_steps),
            },
            "latest_log": latest_log,
            "open_next_steps": open_next_steps,
            "changes_on_disk": {
                "modified": scan_res["modified"][:10],
                "moved": scan_res["moved"][:10],
                "missing": scan_res["missing"][:10],
                "untracked_sample": [u["rel_path"] for u in scan_res["untracked"][:10]],
                "untracked_total": s["untracked"],
            },
            "pending_reconfirmations": pending_reconfirmations,
            "next_commands": next_commands[:3],
        }

    def checkup(
        self,
        docs: Optional[Sequence[str]] = None,
        check_docs: bool = True,
        extra_ignores: Optional[Sequence[str]] = None,
        include_unlisted: bool = False,
    ) -> Dict[str, Any]:
        """
        One-click daily read-only checkup combining:
          1. Ledger integrity check (if initialized; works cleanly even before `init`),
          2. Read-only SHA-256 filesystem scan (modified, moved, missing, duplicate groups),
          3. Explicit file-reference audit across AGENTS.md / CLAUDE.md / 项目说明.md (or --docs).
        Strictly read-only: never modifies user documents, project files, or ledger state.
        """
        disk_cache = self._walk_disk_files(extra_ignores=extra_ignores)
        files_on_disk, _ = disk_cache

        ledger_initialized = self.registry_path.exists() or self.history_path.exists()
        records: Dict[str, Dict[str, Any]] = {}
        ledger_integrity: Dict[str, Any]
        integrity_ok = True

        if ledger_initialized:
            try:
                integrity = self.inspect_integrity()
                ledger_integrity = {"initialized": True, "ok": True, **integrity}
                reg = self.load_registry()
                records = reg.get("records", {})
            except RecmanError as exc:
                integrity_ok = False
                ledger_integrity = {
                    "initialized": True,
                    "ok": False,
                    "status": exc.code.lower(),
                    "code": exc.code,
                    "message": exc.message,
                    "recommended_action": exc.recommended_action,
                    "details": exc.details,
                }
        else:
            ledger_integrity = {
                "initialized": False,
                "ok": True,
                "status": "uninitialized",
                "message": "当前目录尚未初始化 recman 账本，已执行零侵入只读体检（显式文档引用与重复内容检测）。",
            }

        scan_res = self.scan_filesystem(
            extra_ignores=extra_ignores,
            _records_override=records,
            _disk_cache=disk_cache,
        )

        if check_docs:
            doc_audit = self._audit_doc_references(
                files_on_disk=files_on_disk,
                records=records,
                scan_res=scan_res,
                explicit_docs=docs,
                include_unlisted=include_unlisted,
            )
        else:
            doc_audit = {
                "docs_scanned": [],
                "referenced_disk_files": [],
                "summary": {
                    "docs_scanned": 0,
                    "explicit_references_checked": 0,
                    "resolved_ok": 0,
                    "broken_doc_references": 0,
                    "modified_doc_references": 0,
                    "superseded_doc_references": 0,
                    "duplicate_doc_references": 0,
                    "ignored_conceptual_mentions": 0,
                    "unlisted_files": None,
                },
                "broken_doc_references": [],
                "modified_doc_references": [],
                "superseded_doc_references": [],
                "duplicate_doc_references": [],
                "unlisted_files": [],
                "warnings": [],
            }

        actions: List[Dict[str, Any]] = []
        if not integrity_ok:
            rec_cmd = ledger_integrity.get("recommended_action") or "rebuild"
            actions.append(
                {
                    "priority": "high",
                    "category": "ledger_integrity",
                    "message": ledger_integrity.get("message", "账本一致性校验失败"),
                    "suggested_command": f"recman {rec_cmd}",
                }
            )
        for br in doc_audit["broken_doc_references"]:
            hint = (
                f"；磁盘疑似迁移候选: {', '.join(br['moved_candidate_paths'])}"
                if br["moved_candidate_paths"]
                else ""
            )
            actions.append(
                {
                    "priority": "high",
                    "category": "broken_doc_reference",
                    "message": f"{br['doc_path']}:{br['line']} 引用了不存在的路径 `{br['raw_ref']}`{hint}（recman 不自动改文档，请人工或由 AI 确认后更新说明文档）",
                    "suggested_command": None,
                }
            )
        for sup in doc_audit["superseded_doc_references"]:
            repl = f" -> 新版 {', '.join(sup['replacement_paths'])}" if sup["replacement_paths"] else ""
            actions.append(
                {
                    "priority": "high",
                    "category": "superseded_doc_reference",
                    "message": f"{sup['doc_path']}:{sup['line']} 仍指向已替代/归档条目 {sup['file_id']} (`{sup['resolved_path']}`{repl})，请确认说明文档是否需要改引新版",
                    "suggested_command": None,
                }
            )
        for m in scan_res["modified"]:
            actions.append(
                {
                    "priority": "medium",
                    "category": "modified_on_disk",
                    "message": f"{m['file_id']} (`{m['rel_path']}`) 磁盘指纹已变更 ({m['recorded_sha256_12']} -> {m['disk_sha256_12']})",
                    "suggested_command": f"recman revise {m['file_id']} --ver <new_ver>",
                }
            )
        for mv in scan_res["moved"]:
            cand0 = mv["candidate_paths"][0]
            actions.append(
                {
                    "priority": "medium",
                    "category": "moved_on_disk",
                    "message": f"{mv['file_id']} (`{mv['old_rel_path']}`) 疑似改名或移动至 `{cand0}`",
                    "suggested_command": f"recman relocate {mv['file_id']} \"{cand0}\"",
                }
            )
        for ms in scan_res["missing"]:
            actions.append(
                {
                    "priority": "medium",
                    "category": "missing_on_disk",
                    "message": f"{ms['file_id']} (`{ms['rel_path']}`) 在磁盘上缺失",
                    "suggested_command": f"recman archive {ms['file_id']}",
                }
            )
        for grp in scan_res["duplicate_groups"]:
            paths = ", ".join(f["rel_path"] for f in grp["files"])
            actions.append(
                {
                    "priority": "low",
                    "category": "duplicate_content",
                    "message": f"检测到 {len(grp['files'])} 个完全相同内容文件 ({grp['sha256_12']}, {grp['size_bytes']} B): {paths}",
                    "suggested_command": None,
                }
            )

        pending_evidence_reconfirmations: List[Dict[str, Any]] = []
        for fid, rec in sorted(records.items()):
            if rec.get("status", "active") != "active":
                continue
            pend = rec.get("pending_evidence_ids") or []
            if pend:
                ap = rec.get("approved_snapshot")
                target_stage = (ap.get("stage") if isinstance(ap, dict) else None) or "official"
                if target_stage not in ("official", "milestone"):
                    target_stage = "official"
                suggested = f"recman promote {fid} --stage {target_stage}"
                ap_desc = (
                    f"原已核定版 {ap.get('version', '')} [{target_stage}] {ap.get('sha256_12', '')}"
                    if isinstance(ap, dict)
                    else "原已核定版"
                )
                pending_evidence_reconfirmations.append(
                    {
                        "file_id": fid,
                        "rel_path": rec.get("rel_path", ""),
                        "current_version": rec.get("version", ""),
                        "current_stage": rec.get("stage") or "draft",
                        "current_sha256_12": rec.get("sha256", "")[:12],
                        "pending_evidence_ids": list(pend),
                        "approved_snapshot": copy.deepcopy(ap) if isinstance(ap, dict) else None,
                        "suggested_command": suggested,
                    }
                )
                actions.append(
                    {
                        "priority": "medium",
                        "category": "pending_evidence_reconfirm",
                        "message": (
                            f"{fid} (`{rec.get('rel_path', '')}`) 修订后已自动降回 draft 并暂挂旧证据 {pend} "
                            f"（{ap_desc} -> 当前草稿 {rec.get('version', '')} {rec.get('sha256', '')[:12]}），"
                            f"导出桥接表不会静默绑定新哈希；核验无误后请显式定稿"
                        ),
                        "suggested_command": suggested,
                    }
                )

        issue_total = (
            (0 if integrity_ok else 1)
            + len(scan_res["modified"])
            + len(scan_res["moved"])
            + len(scan_res["missing"])
            + len(scan_res["duplicate_groups"])
            + len(pending_evidence_reconfirmations)
            + len(doc_audit["broken_doc_references"])
            + len(doc_audit["modified_doc_references"])
            + len(doc_audit["superseded_doc_references"])
            + len(doc_audit["duplicate_doc_references"])
        )

        return {
            "checked_at": utc_now_iso(),
            "root": str(self.root),
            "state_dir": str(self.state_dir),
            "ledger_initialized": ledger_initialized,
            "overall_status": "clean" if issue_total == 0 else "attention",
            "issue_count": issue_total,
            "ledger_integrity": ledger_integrity,
            "scan_summary": scan_res["summary"],
            "modified": scan_res["modified"],
            "moved": scan_res["moved"],
            "missing": scan_res["missing"],
            "duplicate_groups": scan_res["duplicate_groups"],
            "empty_files": scan_res["empty_files"],
            "pending_evidence_reconfirmations": pending_evidence_reconfirmations,
            "doc_audit": doc_audit,
            "recommended_actions": actions,
            "warnings": scan_res["warnings"] + doc_audit["warnings"],
        }

    def baseline_draft(
        self,
        out_path: Optional[Path] = None,
        md_out_path: Optional[Path] = None,
        scopes: Optional[Sequence[str]] = None,
        extra_ignores: Optional[Sequence[str]] = None,
        include_docs: bool = False,
        allow_inside_root: bool = False,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Generate a previewable legacy baseline backfill draft CSV (and optional Markdown review index)
        from the current disk snapshot.
        - Strictly read-only on `--root` and ledger.
        - Supports `--scope DIR ...` to index only explicitly authorized directories/files.
        - Reads native read-only metadata from Markdown/YAML frontmatter, OpenXML Office (.docx/.xlsx/.pptx),
          BibTeX (.bib), and Jupyter (.ipynb) without modifying any files.
        - Deterministic duplicate-group folding (doc-referenced > non-backup > shallower > lexicographic).
        - Marks draft-like paths (`drafts/`, `wip/`, `草稿`, etc.) with `stage=draft`.
        - Tracks date provenance (`filename` vs `doc_metadata` vs `mtime_inferred`) and marks inferred dates `needs_review=true`.
        - NEVER guesses `supersedes` chains by default (`supersedes` column is always left blank).
        """
        norm_scopes = self._normalize_scopes(scopes)

        def _guard_out_path(path_opt: Optional[Path], label: str) -> Optional[Path]:
            if path_opt is None:
                return None
            res_p = path_opt.resolve()
            if not dry_run and not allow_inside_root:
                try:
                    res_p.relative_to(self.root)
                    raise RecmanError(
                        f"为避免污染受管目录，默认禁止将{label}写入 --root 内: {res_p}。"
                        f"请指定外部路径，或确有必要时附加 --allow-inside-root",
                        code="EXPORT_INSIDE_ROOT",
                        exit_code=1,
                        details={"out_path": str(res_p), "root": str(self.root)},
                    )
                except ValueError:
                    pass
            return res_p

        resolved_out = _guard_out_path(out_path, "基线草稿 CSV")
        resolved_md_out = _guard_out_path(md_out_path, "基线预览 Markdown")

        disk_cache = self._walk_disk_files(extra_ignores=extra_ignores)
        files_on_disk, warnings = disk_cache

        records: Dict[str, Dict[str, Any]] = {}
        if self.exists():
            try:
                records = self.load_registry().get("records", {})
            except RecmanError:
                records = {}

        scan_res = self.scan_filesystem(
            extra_ignores=extra_ignores,
            _records_override=records,
            _disk_cache=disk_cache,
        )
        # Collect files explicitly referenced by AGENTS.md / 项目说明.md to prioritize canonical duplicate copies
        doc_audit = self._audit_doc_references(
            files_on_disk=files_on_disk,
            records=records,
            scan_res=scan_res,
            explicit_docs=None,
            include_unlisted=False,
        )
        doc_referenced_set = set(doc_audit["referenced_disk_files"])

        active_registered_paths: Set[str] = set()
        active_hash_to_reg_path: Dict[str, str] = {}
        for rec in records.values():
            if rec.get("status", "active") == "active":
                rp = rec["rel_path"]
                active_registered_paths.add(nfc_norm(rp))
                if rec.get("size_bytes", 0) > 0 and rec["sha256"] not in active_hash_to_reg_path:
                    active_hash_to_reg_path[rec["sha256"]] = rp

        excluded_docs: List[str] = []
        already_registered_skipped: List[str] = []
        out_of_scope_skipped = 0
        candidates: List[Dict[str, Any]] = []

        for rp, info in sorted(files_on_disk.items()):
            if norm_scopes and not _matches_scope(rp, norm_scopes):
                out_of_scope_skipped += 1
                continue
            if nfc_norm(rp) in active_registered_paths:
                already_registered_skipped.append(rp)
                continue
            if not include_docs and is_default_guide_doc(rp):
                excluded_docs.append(rp)
                continue
            candidates.append(info)

        # Group non-empty candidate files by SHA-256 for deterministic duplicate folding
        hash_groups: Dict[str, List[Dict[str, Any]]] = {}
        for info in candidates:
            if info["size_bytes"] > 0:
                hash_groups.setdefault(info["sha256"], []).append(info)

        def _dup_rank_key(info: Dict[str, Any]) -> Tuple[int, int, int, str]:
            rp = info["rel_path"]
            return (
                0 if rp in doc_referenced_set else 1,
                1 if _is_backup_or_copy_path(rp) else 0,
                rp.count("/"),
                rp,
            )

        duplicate_of_map: Dict[str, str] = {}
        for digest, grp_infos in hash_groups.items():
            if digest in active_hash_to_reg_path:
                canonical = active_hash_to_reg_path[digest]
                for info in grp_infos:
                    duplicate_of_map[info["rel_path"]] = canonical
            elif len(grp_infos) >= 2:
                ranked = sorted(grp_infos, key=_dup_rank_key)
                canonical = ranked[0]["rel_path"]
                for info in ranked[1:]:
                    duplicate_of_map[info["rel_path"]] = canonical

        draft_rows: List[Dict[str, Any]] = []
        register_count = 0
        skip_dup_count = 0
        needs_review_count = 0
        filename_date_count = 0
        doc_metadata_date_count = 0
        mtime_date_count = 0
        draft_stage_count = 0
        official_stage_count = 0
        metadata_enriched_count = 0

        for info in candidates:
            rp = info["rel_path"]
            dup_of = duplicate_of_map.get(rp, "")
            action = "skip_duplicate" if dup_of else "register"

            native_meta = _extract_native_metadata(self.root / rp, rp)
            if native_meta:
                metadata_enriched_count += 1

            fn_date = _extract_filename_date(rp)
            if fn_date is not None:
                rec_date = fn_date
                date_source = "filename"
                filename_date_count += 1
                needs_review = info["size_bytes"] == 0
            elif native_meta.get("date"):
                rec_date = native_meta["date"]
                date_source = "doc_metadata"
                doc_metadata_date_count += 1
                needs_review = info["size_bytes"] == 0
            else:
                rec_date = info["mtime_utc"][:10]
                date_source = "mtime_inferred"
                mtime_date_count += 1
                needs_review = True

            if action == "skip_duplicate":
                skip_dup_count += 1
                # Skipped duplicate rows do not block register-batch unless user changes draft_action to register
                needs_review_flag = False
            else:
                register_count += 1
                needs_review_flag = needs_review
                if needs_review_flag:
                    needs_review_count += 1

            stage = native_meta.get("stage") or ("draft" if _is_draft_like_path(rp) else "official")
            if action == "register":
                if stage == "draft":
                    draft_stage_count += 1
                else:
                    official_stage_count += 1

            title = native_meta.get("title") or _infer_title_from_path(rp)
            version = native_meta.get("version") or _extract_filename_version(rp)
            category = native_meta.get("category") or _infer_category_from_path(rp)
            cite_keys_str = ";".join(native_meta.get("cite_keys", []))

            note_parts: List[str] = []
            if dup_of:
                note_parts.append(f"duplicate_of:{dup_of}")
            if rp in doc_referenced_set:
                note_parts.append("referenced_in_guide_doc")
            if native_meta.get("note_hint"):
                note_parts.append(str(native_meta["note_hint"]))
            if native_meta.get("author"):
                note_parts.append(f"author:{native_meta['author']}")
            if info["size_bytes"] == 0:
                note_parts.append("empty_file_0B")

            draft_rows.append(
                {
                    "draft_action": action,
                    "needs_review": "true" if needs_review_flag else "false",
                    "rel_path": rp,
                    "title": title,
                    "record_date": rec_date,
                    "date_source": date_source,
                    "version": version,
                    "category": category,
                    "stage": stage,
                    "supersedes": "",
                    "cite_keys": cite_keys_str,
                    "evidence_ids": "",
                    "note": "; ".join(note_parts),
                    "duplicate_of": dup_of,
                    "sha256_12": info["sha256_12"],
                    "size_bytes": info["size_bytes"],
                }
            )

        written_path: Optional[str] = None
        if resolved_out is not None and not dry_run:
            cols = [
                "draft_action",
                "needs_review",
                "rel_path",
                "title",
                "record_date",
                "date_source",
                "version",
                "category",
                "stage",
                "supersedes",
                "cite_keys",
                "evidence_ids",
                "note",
                "duplicate_of",
                "sha256_12",
                "size_bytes",
            ]
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(cols)
            for row in draft_rows:
                w.writerow([sanitize_csv_cell(row[c], escape_formulas=True) for c in cols])
            atomic_write_text(resolved_out, buf.getvalue(), encoding="utf-8")
            written_path = str(resolved_out)

        written_md_path: Optional[str] = None
        if resolved_md_out is not None and not dry_run:
            md_lines = [
                f"# 起始基线可审核索引预览 ({sanitize_md_cell(self.root.name)})",
                "",
                f"- 生成时间 (UTC): `{utc_now_iso()}` | 工具版本: `recman v{__version__}`",
                f"- 授权扫描范围 (`--scope`): `{', '.join(norm_scopes) if norm_scopes else '(整个根目录)'}`",
                f"- 待登记: `{register_count}`（其中正式/里程碑: `{official_stage_count}`，草稿 `draft`: `{draft_stage_count}`，需核对 `needs_review`: `{needs_review_count}`） | 折叠重复副本: `{skip_dup_count}` | 已读取原生文档元数据: `{metadata_enriched_count}`",
                "",
                "| 动作 | 阶段 | 需核对 | 标题 | 日期 (来源) | 版本 | 相对路径 | 备注 |",
                "|---|---|---|---|---|---|---|---|",
            ]
            for row in draft_rows:
                md_lines.append(
                    f"| {sanitize_md_cell(row['draft_action'])} | {sanitize_md_cell(row['stage'])} | "
                    f"{sanitize_md_cell(row['needs_review'])} | {sanitize_md_cell(row['title'])} | "
                    f"{sanitize_md_cell(row['record_date'])} ({sanitize_md_cell(row['date_source'])}) | "
                    f"{sanitize_md_cell(row['version'])} | `{sanitize_md_cell(row['rel_path'])}` | "
                    f"{sanitize_md_cell(row['note'] or '-')} |"
                )
            md_lines.extend(
                [
                    "",
                    "> 说明：本预览严格只读，未修改任何研究原件，也未默认猜测 `supersedes` 替代链。确认无误后通过 `recman register-batch <draft.csv> --accept-reviewed` 一次性原子建账。",
                ]
            )
            atomic_write_text(resolved_md_out, "\n".join(md_lines) + "\n", encoding="utf-8")
            written_md_path = str(resolved_md_out)

        return {
            "generated_at": utc_now_iso(),
            "root": str(self.root),
            "scopes_applied": norm_scopes,
            "dry_run": dry_run or (resolved_out is None and resolved_md_out is None),
            "out_file": written_path,
            "md_out_file": written_md_path,
            "supersedes_guessed": False,
            "honesty_boundary": (
                "baseline-draft 仅基于当前磁盘快照生成可预览的起始基线，无法还原历史上已覆盖的文件旧版或 Git 历史，"
                "也不会默认猜测 supersedes 替代链；标记为 needs_review=true 的行需人工/AI 核对日期与标题后再提交。"
            ),
            "summary": {
                "total_disk_files": len(files_on_disk),
                "out_of_scope_skipped": out_of_scope_skipped,
                "already_registered_skipped": len(already_registered_skipped),
                "excluded_docs": len(excluded_docs),
                "draft_rows_total": len(draft_rows),
                "to_register": register_count,
                "skip_duplicate": skip_dup_count,
                "needs_review": needs_review_count,
                "date_from_filename": filename_date_count,
                "date_from_doc_metadata": doc_metadata_date_count,
                "date_from_mtime_inferred": mtime_date_count,
                "draft_stage_count": draft_stage_count,
                "official_stage_count": official_stage_count,
                "metadata_enriched_count": metadata_enriched_count,
            },
            "excluded_docs": excluded_docs,
            "already_registered_skipped": already_registered_skipped,
            "rows": draft_rows,
            "warnings": warnings,
        }

    def register(
        self,
        rel_or_path: str,
        title: str,
        record_date: Optional[str] = None,
        version: Optional[str] = None,
        category: str = "general",
        stage: str = "official",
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
            eff_stage = validate_stage(stage)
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
                        if (existing.get("stage") or "official") != eff_stage:
                            conflicts["stage"] = {"existing": existing.get("stage") or "official", "requested": eff_stage}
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
                "stage": eff_stage,
                "status": "active",
                "sha256": digest,
                "size_bytes": size,
                "mtime_utc": mtime_utc,
                "note": note.strip(),
                "cite_keys": cites,
                "evidence_ids": evids,
                "pending_evidence_ids": [],
                "approved_snapshot": None,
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
                        "stage": eff_stage,
                        "note": note.strip(),
                        "timestamp": now,
                    }
                ],
            }
            if eff_stage in ("official", "milestone"):
                rec["approved_snapshot"] = _make_approved_snapshot(rec, confirmed_at=now)
            reg["records"][fid] = rec
            event = self.commit_transaction(
                reg=reg,
                action="register",
                summary=f"登记 {fid} [{eff_ver}|{eff_stage}] {title} -> {rel_posix}",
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
        stage: Optional[str] = None,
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
            explicit_stage = validate_stage(stage) if stage is not None else None
            digest, size = sha256_file(full_path)

            if digest == rec["sha256"] and not force_same_hash:
                if idempotent and rec["version"] == version:
                    cur_stage = rec.get("stage") or "official"
                    if (
                        (new_title is None or rec["title"] == new_title)
                        and (explicit_date is None or rec["record_date"] == explicit_date)
                        and (explicit_stage is None or cur_stage == explicit_stage)
                    ):
                        sup_map = build_superseded_by_map(reg["records"])
                        return decorate_record(rec, sup_map), None, False
                    raise RecmanError(
                        f"幂等修订冲突：{file_id} 已处于版本 {version} 且内容一致，但标题、日期或阶段与请求不一致",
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

            content_changed = digest != rec["sha256"]
            demote_info: Dict[str, Any] = {
                "demoted": False,
                "old_stage": rec.get("stage") or "official",
                "suspended_evidence_ids": [],
                "approved_snapshot": rec.get("approved_snapshot"),
            }
            if content_changed:
                if explicit_stage is None:
                    # Never silently carry official/milestone & approved evidence onto unverified new bytes
                    demote_info = _demote_official_on_content_change(rec, now)
                elif explicit_stage == "draft":
                    demote_info = _demote_official_on_content_change(rec, now)
                    rec["stage"] = "draft"
                else:
                    # Explicit --stage official|milestone confirms the new bytes in one step
                    rec["stage"] = explicit_stage
                    if rec.get("pending_evidence_ids"):
                        rec["evidence_ids"] = sorted(
                            set(rec.get("evidence_ids", [])) | set(rec.get("pending_evidence_ids", []))
                        )
                        rec["pending_evidence_ids"] = []
            elif explicit_stage is not None:
                if explicit_stage == "draft":
                    demote_info = _demote_official_on_content_change(rec, now)
                    rec["stage"] = "draft"
                else:
                    rec["stage"] = explicit_stage
                    if rec.get("pending_evidence_ids"):
                        rec["evidence_ids"] = sorted(
                            set(rec.get("evidence_ids", [])) | set(rec.get("pending_evidence_ids", []))
                        )
                        rec["pending_evidence_ids"] = []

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
            eff_rev_stage = rec.get("stage") or "official"
            rev_no = len(rec.get("revisions", [])) + 1
            rec.setdefault("revisions", []).append(
                {
                    "rev_no": rev_no,
                    "version": version,
                    "record_date": new_date,
                    "rel_path": rec["rel_path"],
                    "sha256": digest,
                    "size_bytes": size,
                    "stage": eff_rev_stage,
                    "note": note.strip(),
                    "timestamp": now,
                }
            )
            if eff_rev_stage in ("official", "milestone"):
                rec["approved_snapshot"] = _make_approved_snapshot(rec, confirmed_at=now)

            demote_note = ""
            if demote_info["demoted"]:
                ev_part = (
                    f"，暂挂待复核证据 {demote_info['suspended_evidence_ids']}"
                    if demote_info["suspended_evidence_ids"]
                    else ""
                )
                demote_note = f" [自动降回 draft{ev_part}]"

            event = self.commit_transaction(
                reg=reg,
                action="revise",
                summary=f"修订 {file_id} {before['version']} -> {version} (sha256 {before['sha256'][:8]} -> {digest[:8]}){demote_note}",
                changes={file_id: {"before": before, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            sup_map = build_superseded_by_map(reg["records"])
            dec = decorate_record(rec, sup_map)
            self._last_revise_meta = {
                "demoted_from_stage": demote_info["old_stage"] if demote_info["demoted"] else None,
                "suspended_evidence_ids": demote_info["suspended_evidence_ids"],
                "reconfirm_command": (
                    f"recman promote {file_id} --stage {demote_info['old_stage']}" if demote_info["demoted"] else None
                ),
            }
            return dec, event, True

    def update_metadata(
        self,
        target: str,
        title: Optional[str] = None,
        record_date: Optional[str] = None,
        version: Optional[str] = None,
        category: Optional[str] = None,
        stage: Optional[str] = None,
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
            now = utc_now_iso()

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
            if stage is not None:
                requested_any = True
                val = validate_stage(stage)
                old_stage = rec.get("stage") or "official"
                if val != old_stage:
                    if val == "draft" and old_stage in ("official", "milestone"):
                        _demote_official_on_content_change(rec, now)
                        rec["stage"] = "draft"
                    else:
                        rec["stage"] = val
                        if val in ("official", "milestone") and rec.get("pending_evidence_ids"):
                            rec["evidence_ids"] = sorted(
                                set(rec.get("evidence_ids", [])) | set(rec.get("pending_evidence_ids", []))
                            )
                            rec["pending_evidence_ids"] = []
                    changed_fields.append("stage")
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
                if stage is not None and latest.get("stage") != rec.get("stage"):
                    latest["stage"] = rec.get("stage")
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

            rec["updated_at"] = now
            if (rec.get("stage") or "official") in ("official", "milestone"):
                rec["approved_snapshot"] = _make_approved_snapshot(rec, confirmed_at=now)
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

    def promote(
        self,
        target: str,
        stage: str = "official",
        version: Optional[str] = None,
        note: Optional[str] = None,
        drop_pending_evidence: bool = False,
        idempotent: bool = False,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
        """Explicitly promote/set lifecycle stage (draft -> official | milestone) without editing disk files.
        When graduating to official/milestone, restores any suspended `pending_evidence_ids` in one low-friction step
        unless `--drop-pending-evidence` is passed, and updates `approved_snapshot` to the newly verified hash.
        """
        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            before_next_seq = int(reg["next_seq"])
            file_id = self.resolve_file_id(reg, target)
            rec = reg["records"][file_id]
            if rec.get("status", "active") != "active":
                raise RecmanError(
                    f"{file_id} 当前处于归档(archived)状态，请先执行 restore 后再 promote",
                    code="STATUS_CONFLICT",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action=f"restore {file_id}",
                    details={"file_id": file_id, "status": rec.get("status")},
                )
            eff_stage = validate_stage(stage)
            old_stage = rec.get("stage") or "official"
            new_ver = validate_non_empty(version, "版本号(version)") if version is not None else None
            new_note = note.strip() if note is not None else None
            pending_ev = sorted(set(rec.get("pending_evidence_ids", [])))

            stage_changed = old_stage != eff_stage
            ver_changed = new_ver is not None and new_ver != rec.get("version")
            note_changed = new_note is not None and new_note != rec.get("note", "")
            pending_will_change = bool(pending_ev) and (eff_stage in ("official", "milestone") or drop_pending_evidence)

            if not (stage_changed or ver_changed or note_changed or pending_will_change):
                self._last_promote_meta = {
                    "restored_evidence_ids": [],
                    "dropped_evidence_ids": [],
                    "suspended_evidence_ids": [],
                }
                if idempotent:
                    sup_map = build_superseded_by_map(reg["records"])
                    return decorate_record(rec, sup_map), None, False
                raise RecmanError(
                    f"{file_id} 当前已处于 {old_stage} 阶段且无其他字段变更",
                    code="NO_CHANGE",
                    exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                    recommended_action="如需安全重试请附加 --idempotent",
                    details={"file_id": file_id, "current_stage": old_stage},
                )

            before = copy.deepcopy(rec)
            now = utc_now_iso()
            restored_evids: List[str] = []
            dropped_evids: List[str] = []
            suspended_evids: List[str] = []

            if eff_stage == "draft":
                if old_stage in ("official", "milestone"):
                    dinfo = _demote_official_on_content_change(rec, now)
                    suspended_evids = dinfo["suspended_evidence_ids"]
                rec["stage"] = "draft"
                if drop_pending_evidence and rec.get("pending_evidence_ids"):
                    dropped_evids = list(rec.get("pending_evidence_ids", []))
                    rec["pending_evidence_ids"] = []
            else:
                rec["stage"] = eff_stage
                if pending_ev:
                    if drop_pending_evidence:
                        dropped_evids = list(pending_ev)
                        rec["pending_evidence_ids"] = []
                    else:
                        restored_evids = list(pending_ev)
                        rec["evidence_ids"] = sorted(set(rec.get("evidence_ids", [])) | set(pending_ev))
                        rec["pending_evidence_ids"] = []

            if new_ver is not None:
                rec["version"] = new_ver
                if rec.get("revisions"):
                    rec["revisions"][-1]["version"] = new_ver
            if new_note is not None:
                rec["note"] = new_note
                if rec.get("revisions"):
                    rec["revisions"][-1]["note"] = new_note
            if rec.get("revisions"):
                rec["revisions"][-1]["stage"] = eff_stage
            rec["updated_at"] = now
            if eff_stage in ("official", "milestone"):
                rec["approved_snapshot"] = _make_approved_snapshot(rec, confirmed_at=now)

            extra_sum = ""
            if restored_evids:
                extra_sum += f" [复核恢复证据: {','.join(restored_evids)}]"
            if dropped_evids:
                extra_sum += f" [弃用暂挂证据: {','.join(dropped_evids)}]"
            if suspended_evids:
                extra_sum += f" [暂挂证据: {','.join(suspended_evids)}]"

            event = self.commit_transaction(
                reg=reg,
                action="promote",
                summary=f"阶段定稿 {file_id}: {old_stage} -> {eff_stage}" + (f" ({new_ver})" if new_ver else "") + extra_sum,
                changes={file_id: {"before": before, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            self._last_promote_meta = {
                "restored_evidence_ids": restored_evids,
                "dropped_evidence_ids": dropped_evids,
                "suspended_evidence_ids": suspended_evids,
            }
            sup_map = build_superseded_by_map(reg["records"])
            return decorate_record(rec, sup_map), event, True

    def record_work_log(
        self,
        what: str,
        why: str = "",
        next_step: str = "",
        entry_date: Optional[str] = None,
        kind: str = "note",
        files: Optional[Sequence[str]] = None,
        attach_changed: bool = False,
        scopes: Optional[Sequence[str]] = None,
        include_docs: bool = False,
        stage: str = "draft",
        cite_keys: Optional[Sequence[str]] = None,
        evidence_ids: Optional[Sequence[str]] = None,
        entry_key: Optional[str] = None,
        extra_ignores: Optional[Sequence[str]] = None,
        dry_run: bool = False,
        idempotent: bool = False,
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
        """
        Low-friction daily research work-log capture (`recman log`):
        - Records what/why/next plus immutable per-file snapshots (`file_snapshots`) in `LOG-XXXX`.
        - With `--attach-changed` (strictly read-only SHA-256 scan), automatically creates a new
          revision for modified tracked files and registers newly created files as `stage=draft`
          in ONE atomic WAL transaction so `undo --steps 1` rolls back both the log entry and all
          auto-attached file changes.
        - Modifying an existing `official`/`milestone` file via `--attach-changed` NEVER silently
          inherits `official`/`milestone` or old approved `evidence_ids`: it automatically demotes
          the new working revision to `draft`, preserves `approved_snapshot`, and suspends active
          `evidence_ids` into `pending_evidence_ids` until explicit `promote`.
        """
        with self.acquire_lock():
            reg = self.load_registry()
            events_cache = self._ensure_wal_synced(reg)
            norm_scopes = self._normalize_scopes(scopes)

            what_clean = validate_non_empty(what, "工作内容(--what)")
            why_clean = (why or "").strip()
            next_clean = (next_step or "").strip()
            eff_date = validate_date(entry_date) if entry_date is not None else today_local_iso()
            eff_kind = validate_log_kind(kind)
            eff_stage = validate_stage(stage)
            cites = sorted({c.strip() for c in (cite_keys or []) if c.strip()})
            evids = sorted({e.strip() for e in (evidence_ids or []) if e.strip()})
            ekey = entry_key.strip() if entry_key and entry_key.strip() else None

            existing_entries: Dict[str, Dict[str, Any]] = reg.get("entries") or {}

            # Idempotency check by explicit --entry-key (preferred for Agents) or exact semantic match
            if ekey is not None:
                for lid, ent in existing_entries.items():
                    if ent.get("entry_key") == ekey:
                        if idempotent:
                            conflicts: Dict[str, Any] = {}
                            if ent.get("what") != what_clean:
                                conflicts["what"] = {"existing": ent.get("what"), "requested": what_clean}
                            if ent.get("why", "") != why_clean:
                                conflicts["why"] = {"existing": ent.get("why", ""), "requested": why_clean}
                            if ent.get("next_step", "") != next_clean:
                                conflicts["next_step"] = {"existing": ent.get("next_step", ""), "requested": next_clean}
                            if ent.get("entry_date") != eff_date:
                                conflicts["entry_date"] = {"existing": ent.get("entry_date"), "requested": eff_date}
                            if ent.get("kind") != eff_kind:
                                conflicts["kind"] = {"existing": ent.get("kind"), "requested": eff_kind}
                            if not conflicts:
                                return {
                                    "dry_run": dry_run,
                                    "tx_id": None,
                                    "entry": copy.deepcopy(ent),
                                    "attached_new": [],
                                    "revised_modified": [],
                                    "demoted_official_revisions": [],
                                    "skipped_duplicates": [],
                                    "moved_detected": [],
                                }, None, False
                            raise RecmanError(
                                f"幂等日志冲突：entry_key='{ekey}' 已存在于 {lid}，但内容不一致",
                                code="IDEMPOTENCY_CONFLICT",
                                exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                                details={"existing_log_id": lid, "entry_key": ekey, "conflicts": conflicts},
                            )
                        raise RecmanError(
                            f"指定的 --entry-key 已存在: '{ekey}' ({lid})",
                            code="ALREADY_EXISTS",
                            exit_code=EXIT_CODES["CONFLICT_OR_NOOP"],
                            recommended_action="如需安全重试请附加 --idempotent",
                            details={"existing_log_id": lid, "entry_key": ekey},
                        )

            work_reg = copy.deepcopy(reg)
            work_reg.setdefault("entries", {})
            work_reg.setdefault("next_log_seq", 1)
            before_next_seq = int(work_reg["next_seq"])
            before_next_log_seq = int(work_reg["next_log_seq"])

            log_id = self.allocate_log_id(work_reg)
            now = utc_now_iso()

            file_changes: Dict[str, Dict[str, Any]] = {}
            linked_fids: List[str] = []
            linked_set: Set[str] = set()
            link_actions: Dict[str, str] = {}
            attached_new: List[Dict[str, Any]] = []
            revised_modified: List[Dict[str, Any]] = []
            demoted_official_revisions: List[Dict[str, Any]] = []
            skipped_duplicates: List[Dict[str, Any]] = []
            moved_detected: List[Dict[str, Any]] = []

            def _add_link(fid: str, action: str = "linked_existing") -> None:
                if fid not in linked_set:
                    linked_set.add(fid)
                    linked_fids.append(fid)
                if action in ("attached_new", "revised_modified") or fid not in link_actions:
                    link_actions[fid] = action

            def _auto_register_disk_file(rel_posix: str, digest: str, size: int, mtime_utc: str) -> Tuple[Optional[str], str]:
                if size > 0:
                    for eid, erec in work_reg["records"].items():
                        if erec["sha256"] == digest and erec.get("status", "active") == "active":
                            skipped_duplicates.append(
                                {"rel_path": rel_posix, "duplicate_of": eid, "duplicate_rel_path": erec["rel_path"], "sha256_12": digest[:12]}
                            )
                            return eid, "linked_existing"
                full_p = self.root / rel_posix
                native = _extract_native_metadata(full_p, rel_posix)
                new_fid = self.allocate_file_id(work_reg)
                new_title = native.get("title") or _infer_title_from_path(rel_posix)
                new_ver = native.get("version") or _extract_filename_version(rel_posix)
                new_cat = native.get("category") or _infer_category_from_path(rel_posix)
                new_cites = sorted(set(native.get("cite_keys", [])))
                note_text = f"via {log_id}: {what_clean}"
                rec = {
                    "file_id": new_fid,
                    "rel_path": rel_posix,
                    "title": new_title,
                    "record_date": eff_date,
                    "version": new_ver,
                    "category": new_cat,
                    "stage": eff_stage,
                    "status": "active",
                    "sha256": digest,
                    "size_bytes": size,
                    "mtime_utc": mtime_utc,
                    "note": note_text,
                    "cite_keys": new_cites,
                    "evidence_ids": [],
                    "pending_evidence_ids": [],
                    "approved_snapshot": None,
                    "supersedes": None,
                    "registered_at": now,
                    "updated_at": now,
                    "revisions": [
                        {
                            "rev_no": 1,
                            "version": new_ver,
                            "record_date": eff_date,
                            "rel_path": rel_posix,
                            "sha256": digest,
                            "size_bytes": size,
                            "stage": eff_stage,
                            "note": note_text,
                            "timestamp": now,
                        }
                    ],
                }
                if eff_stage in ("official", "milestone"):
                    rec["approved_snapshot"] = _make_approved_snapshot(rec, confirmed_at=now)
                work_reg["records"][new_fid] = rec
                file_changes[new_fid] = {"before": None, "after": copy.deepcopy(rec)}
                attached_new.append(
                    {
                        "file_id": new_fid,
                        "rel_path": rel_posix,
                        "title": new_title,
                        "version": new_ver,
                        "stage": eff_stage,
                        "sha256_12": digest[:12],
                    }
                )
                return new_fid, "attached_new"

            # 1) Process explicit --files targets
            for raw_target in (files or []):
                t = raw_target.strip()
                if not t:
                    continue
                try:
                    existing_fid = self.resolve_file_id(work_reg, t)
                    _add_link(existing_fid, "linked_existing")
                    continue
                except RecmanError as exc:
                    if exc.code != "NOT_FOUND":
                        raise
                rel_posix = normalize_rel_path(self.root, Path(t))
                full_p = self.root / rel_posix
                if not full_p.exists() or not full_p.is_file():
                    raise RecmanError(
                        f"日志关联的目标文件不存在: {rel_posix}",
                        code="FILE_NOT_FOUND",
                        exit_code=EXIT_CODES["NOT_FOUND"],
                        details={"target": t, "rel_path": rel_posix},
                    )
                if full_p.is_symlink():
                    raise RecmanError(
                        f"不支持关联符号链接文件: {rel_posix}",
                        code="SYMLINK_REJECTED",
                        exit_code=1,
                        details={"rel_path": rel_posix},
                    )
                digest, size = sha256_file(full_p)
                st = full_p.stat()
                mtime_utc = dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                assigned_fid, assigned_action = _auto_register_disk_file(rel_posix, digest, size, mtime_utc)
                if assigned_fid:
                    _add_link(assigned_fid, assigned_action)

            # 2) Optional read-only SHA-256 change detection (--attach-changed)
            if attach_changed:
                scan_res = self.scan_filesystem(extra_ignores=extra_ignores, _records_override=work_reg["records"])
                for m in scan_res["modified"]:
                    rp = m["rel_path"]
                    if norm_scopes and not _matches_scope(rp, norm_scopes):
                        continue
                    fid = m["file_id"]
                    rec = work_reg["records"][fid]
                    before_rec = copy.deepcopy(rec)
                    # Guard: NEVER silently inherit official/milestone or old approved evidence_ids onto unverified edits
                    demote_info = _demote_official_on_content_change(rec, now)
                    new_ver = _bump_auto_version(rec.get("version", "v1.0"))
                    full_p = self.root / rp
                    st = full_p.stat()
                    mtime_utc = dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    note_text = f"via {log_id}: {what_clean}"
                    rec["version"] = new_ver
                    rec["record_date"] = eff_date
                    rec["sha256"] = m["disk_sha256"]
                    rec["size_bytes"] = m["disk_size_bytes"]
                    rec["mtime_utc"] = mtime_utc
                    rec["note"] = note_text
                    rec["updated_at"] = now
                    new_stage = rec.get("stage") or "draft"
                    rev_no = len(rec.get("revisions", [])) + 1
                    rec.setdefault("revisions", []).append(
                        {
                            "rev_no": rev_no,
                            "version": new_ver,
                            "record_date": eff_date,
                            "rel_path": rp,
                            "sha256": m["disk_sha256"],
                            "size_bytes": m["disk_size_bytes"],
                            "stage": new_stage,
                            "note": note_text,
                            "timestamp": now,
                        }
                    )
                    file_changes[fid] = {"before": before_rec, "after": copy.deepcopy(rec)}
                    ap_snap = demote_info["approved_snapshot"]
                    reconfirm_cmd = f"recman promote {fid} --stage {demote_info['old_stage']}" if demote_info["demoted"] else None
                    rev_item = {
                        "file_id": fid,
                        "rel_path": rp,
                        "old_version": before_rec["version"],
                        "new_version": new_ver,
                        "old_stage": demote_info["old_stage"],
                        "new_stage": new_stage,
                        "stage": new_stage,
                        "sha256_12": m["disk_sha256_12"],
                        "demoted_from_stage": demote_info["old_stage"] if demote_info["demoted"] else None,
                        "suspended_evidence_ids": demote_info["suspended_evidence_ids"],
                        "previous_approved_sha256_12": ap_snap["sha256_12"] if isinstance(ap_snap, dict) else None,
                        "reconfirm_command": reconfirm_cmd,
                    }
                    revised_modified.append(rev_item)
                    if demote_info["demoted"]:
                        demoted_official_revisions.append(rev_item)
                    _add_link(fid, "revised_modified")

                for u in scan_res["untracked"]:
                    rp = u["rel_path"]
                    if norm_scopes and not _matches_scope(rp, norm_scopes):
                        continue
                    if not include_docs and is_default_guide_doc(rp):
                        continue
                    assigned_fid, assigned_action = _auto_register_disk_file(rp, u["sha256"], u["size_bytes"], u["mtime_utc"])
                    if assigned_fid:
                        _add_link(assigned_fid, assigned_action)

                for mv in scan_res["moved"]:
                    if norm_scopes and not _matches_scope(mv["old_rel_path"], norm_scopes):
                        continue
                    moved_detected.append(
                        {
                            "file_id": mv["file_id"],
                            "old_rel_path": mv["old_rel_path"],
                            "candidate_paths": mv["candidate_paths"],
                        }
                    )

            # Fallback idempotency check when no --entry-key was passed
            if idempotent and ekey is None and not file_changes:
                for ent in existing_entries.values():
                    if (
                        ent.get("entry_date") == eff_date
                        and ent.get("kind") == eff_kind
                        and ent.get("what") == what_clean
                        and ent.get("why", "") == why_clean
                        and ent.get("next_step", "") == next_clean
                        and ent.get("cite_keys", []) == cites
                        and ent.get("evidence_ids", []) == evids
                        and set(linked_fids).issubset(set(ent.get("file_ids", [])))
                    ):
                        return {
                            "dry_run": dry_run,
                            "tx_id": None,
                            "entry": copy.deepcopy(ent),
                            "attached_new": [],
                            "revised_modified": [],
                            "demoted_official_revisions": [],
                            "skipped_duplicates": skipped_duplicates,
                            "moved_detected": moved_detected,
                        }, None, False

            # Capture immutable at-log-time file snapshots so future revisions/promotions never overwrite history
            file_snapshots = [
                _make_log_file_snapshot(work_reg["records"][fid], link_actions.get(fid, "linked_existing"))
                for fid in linked_fids
                if fid in work_reg["records"]
            ]

            entry = {
                "log_id": log_id,
                "entry_date": eff_date,
                "kind": eff_kind,
                "what": what_clean,
                "why": why_clean,
                "next_step": next_clean,
                "file_ids": linked_fids,
                "file_snapshots": file_snapshots,
                "cite_keys": cites,
                "evidence_ids": evids,
                "entry_key": ekey,
                "scopes_used": norm_scopes,
                "created_at": now,
            }
            work_reg["entries"][log_id] = entry
            log_changes = {log_id: {"before": None, "after": copy.deepcopy(entry)}}

            out: Dict[str, Any] = {
                "dry_run": dry_run,
                "tx_id": None,
                "entry": entry,
                "attached_new": attached_new,
                "revised_modified": revised_modified,
                "demoted_official_revisions": demoted_official_revisions,
                "skipped_duplicates": skipped_duplicates,
                "moved_detected": moved_detected,
            }
            if dry_run:
                return out, None, False

            summary_parts = [f"记录日志 {log_id} [{eff_kind}] {what_clean[:48]}"]
            if attached_new or revised_modified:
                extra_dem = f" / 原正式版降回草稿 {len(demoted_official_revisions)}" if demoted_official_revisions else ""
                summary_parts.append(f"(附着新草稿 {len(attached_new)} / 自动修订 {len(revised_modified)}{extra_dem})")
            event = self.commit_transaction(
                reg=work_reg,
                action="log",
                summary=" ".join(summary_parts),
                changes=file_changes,
                before_next_seq=before_next_seq,
                log_changes=log_changes,
                before_next_log_seq=before_next_log_seq,
                events_cache=events_cache,
            )
            out["tx_id"] = event["tx_id"]
            return out, event, True

    def list_work_logs(
        self,
        since: Optional[str] = None,
        until: Optional[str] = None,
        kind: Optional[str] = None,
        target_file: Optional[str] = None,
        query: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """Read-only query of chronological research work-log entries separating historical snapshots from current state."""
        reg = self.load_registry()
        since_d = validate_date(since) if since else None
        until_d = validate_date(until) if until else None
        kind_f = kind.strip().lower() if kind else None
        target_fid = self.resolve_file_id(reg, target_file) if target_file else None
        q_low = nfc_norm(query).lower() if query else None

        entries_map: Dict[str, Dict[str, Any]] = reg.get("entries") or {}
        records = reg.get("records") or {}
        matched: List[Dict[str, Any]] = []

        for lid, ent in sorted(
            entries_map.items(),
            key=lambda kv: (kv[1].get("entry_date", ""), kv[0]),
            reverse=True,
        ):
            edate = ent.get("entry_date", "")
            if since_d and edate < since_d:
                continue
            if until_d and edate > until_d:
                continue
            if kind_f and ent.get("kind", "").lower() != kind_f:
                continue
            if target_fid and target_fid not in ent.get("file_ids", []):
                continue

            linked_files = _resolve_log_linked_files(ent, records)

            if q_low:
                lf_terms: List[str] = []
                for lf in linked_files:
                    hist = lf.get("at_log_time") or {}
                    cur = lf.get("current") or {}
                    lf_terms.extend(
                        [
                            lf.get("file_id", ""),
                            hist.get("rel_path", ""),
                            hist.get("title", ""),
                            hist.get("version", ""),
                            hist.get("stage", ""),
                            hist.get("sha256", ""),
                            cur.get("rel_path", ""),
                            cur.get("title", ""),
                            cur.get("version", ""),
                            cur.get("stage", ""),
                            cur.get("sha256", ""),
                            " ".join(hist.get("evidence_ids", [])),
                            " ".join(cur.get("evidence_ids", [])),
                            " ".join(cur.get("pending_evidence_ids", [])),
                        ]
                    )
                hay = nfc_norm(
                    " ".join(
                        [
                            lid,
                            edate,
                            ent.get("kind", ""),
                            ent.get("what", ""),
                            ent.get("why", ""),
                            ent.get("next_step", ""),
                            ent.get("entry_key") or "",
                            " ".join(ent.get("file_ids", [])),
                            " ".join(ent.get("cite_keys", [])),
                            " ".join(ent.get("evidence_ids", [])),
                            " ".join(lf_terms),
                        ]
                    )
                ).lower()
                if q_low not in hay:
                    continue

            enriched = copy.deepcopy(ent)
            enriched["linked_files"] = linked_files
            matched.append(enriched)

        if limit > 0:
            matched = matched[:limit]
        return matched

    def generate_digest(
        self,
        since: Optional[str] = None,
        until: Optional[str] = None,
        days: int = 7,
        include_all: bool = False,
        scopes: Optional[Sequence[str]] = None,
        out_path: Optional[Path] = None,
        allow_inside_root: bool = False,
    ) -> Dict[str, Any]:
        """Generate a period-accurate Markdown & structured JSON progress digest."""
        norm_scopes = self._normalize_scopes(scopes)
        resolved_out: Optional[Path] = None
        if out_path is not None:
            resolved_out = out_path.resolve()
            if not allow_inside_root:
                try:
                    resolved_out.relative_to(self.root)
                    raise RecmanError(
                        f"为避免污染受管目录，默认禁止将阶段摘要写入 --root 内: {resolved_out}。"
                        f"请指定外部路径，或确有必要时附加 --allow-inside-root",
                        code="EXPORT_INSIDE_ROOT",
                        exit_code=1,
                        details={"out_path": str(resolved_out), "root": str(self.root)},
                    )
                except ValueError:
                    pass

        reg = self.load_registry()
        sup_map = build_superseded_by_map(reg["records"])
        chk = self.checkup()

        if include_all:
            since_d = None
            until_d = None
        else:
            until_d = validate_date(until) if until else None
            since_d = validate_date(since) if since else None
            if since_d is None and until_d is None:
                all_dates = [
                    e.get("entry_date", "") for e in (reg.get("entries") or {}).values() if e.get("entry_date")
                ] + [
                    r.get("record_date", "") for r in reg["records"].values() if r.get("record_date")
                ]
                anchor_str = max(all_dates) if all_dates else today_local_iso()
                anchor_dt = dt.date.fromisoformat(anchor_str)
                span = max(1, int(days))
                since_d = (anchor_dt - dt.timedelta(days=span - 1)).isoformat()
                until_d = anchor_str
            elif since_d is not None and until_d is None:
                until_d = today_local_iso()
            elif until_d is not None and since_d is None:
                span = max(1, int(days))
                since_d = (dt.date.fromisoformat(until_d) - dt.timedelta(days=span - 1)).isoformat()

        entries = self.list_work_logs(since=since_d, until=until_d, limit=0)
        if norm_scopes:
            filtered_entries = []
            for ent in entries:
                lfs = ent.get("linked_files", [])
                if not lfs or any(
                    _matches_scope(lf["rel_path"], norm_scopes)
                    or (lf.get("current") and _matches_scope(lf["current"]["rel_path"], norm_scopes))
                    for lf in lfs
                ):
                    filtered_entries.append(ent)
            entries = filtered_entries

        # Pre-index in-window and post-window log snapshots so historical periods stay accurate
        # even when a file was later edited, promoted, relocated, or archived.
        window_snaps_by_fid: Dict[str, List[Tuple[str, str, Dict[str, Any]]]] = {}
        post_window_log_fids: Set[str] = set()
        if since_d is not None or until_d is not None:
            for ent in (reg.get("entries") or {}).values():
                edate = ent.get("entry_date", "")
                in_win = (not since_d or edate >= since_d) and (not until_d or edate <= until_d)
                after_win = bool(until_d and edate > until_d)
                for lf in _resolve_log_linked_files(ent, reg["records"]):
                    fid_k = lf["file_id"]
                    if in_win and lf.get("snapshot_available") and isinstance(lf.get("at_log_time"), dict):
                        window_snaps_by_fid.setdefault(fid_k, []).append(
                            (edate, ent.get("log_id", ""), lf["at_log_time"])
                        )
                    if after_win:
                        post_window_log_fids.add(fid_k)

        official_records: List[Dict[str, Any]] = []
        draft_records: List[Dict[str, Any]] = []
        for fid, rec in sorted(reg["records"].items()):
            if since_d is None and until_d is None:
                if rec.get("status", "active") != "active":
                    continue
                if norm_scopes and not _matches_scope(rec["rel_path"], norm_scopes):
                    continue
                dec = decorate_record(rec, sup_map)
                dec["changed_since_window"] = False
                if dec["stage"] == "draft":
                    draft_records.append(dec)
                else:
                    official_records.append(dec)
                continue

            revs = rec.get("revisions") or []
            in_win_revs = [
                rv
                for rv in revs
                if (not since_d or rv.get("record_date", "") >= since_d)
                and (not until_d or rv.get("record_date", "") <= until_d)
            ]
            if not in_win_revs:
                if not revs and rec.get("status", "active") == "active":
                    rdate = rec.get("record_date", "")
                    if (not since_d or rdate >= since_d) and (not until_d or rdate <= until_d):
                        if norm_scopes and not _matches_scope(rec["rel_path"], norm_scopes):
                            continue
                        dec = decorate_record(rec, sup_map)
                        dec["changed_since_window"] = False
                        if dec["stage"] == "draft":
                            draft_records.append(dec)
                        else:
                            official_records.append(dec)
                continue

            win_rev = in_win_revs[-1]
            w_ver = win_rev.get("version") or rec.get("version", "")
            w_stage = win_rev.get("stage") or rec.get("stage") or "official"
            w_path = win_rev.get("rel_path") or rec.get("rel_path", "")
            w_sha = win_rev.get("sha256") or rec.get("sha256", "")
            w_date = win_rev.get("record_date") or rec.get("record_date", "")
            w_size = win_rev.get("size_bytes", rec.get("size_bytes", 0))

            # If promote updated revs[-1] in place after `until_d`, prefer the in-window immutable snapshot
            is_latest_rev = bool(revs) and (win_rev is revs[-1])
            w_snaps = window_snaps_by_fid.get(fid, [])
            if is_latest_rev and w_snaps and fid in post_window_log_fids:
                w_snaps.sort(key=lambda t: (t[0], t[1]))
                last_snap = w_snaps[-1][2]
                if last_snap.get("sha256") == w_sha:
                    w_ver = last_snap.get("version") or w_ver
                    w_stage = last_snap.get("stage") or w_stage
                    w_path = last_snap.get("rel_path") or w_path

            if norm_scopes and not (_matches_scope(w_path, norm_scopes) or _matches_scope(rec["rel_path"], norm_scopes)):
                continue

            dec = decorate_record(rec, sup_map)
            cur_stage = rec.get("stage") or "official"
            changed_since_window = (
                w_sha != rec.get("sha256", "")
                or w_ver != rec.get("version", "")
                or w_stage != cur_stage
                or w_path != rec.get("rel_path", "")
                or rec.get("status", "active") != "active"
            )
            dec["version"] = w_ver
            dec["stage"] = w_stage
            dec["record_date"] = w_date
            dec["rel_path"] = w_path
            dec["sha256"] = w_sha
            dec["sha256_12"] = w_sha[:12]
            dec["size_bytes"] = w_size
            dec["window_rev_no"] = win_rev.get("rev_no")
            dec["changed_since_window"] = changed_since_window
            if changed_since_window:
                dec["current_state"] = {
                    "version": rec.get("version", ""),
                    "stage": cur_stage,
                    "record_date": rec.get("record_date", ""),
                    "rel_path": rec.get("rel_path", ""),
                    "sha256": rec.get("sha256", ""),
                    "sha256_12": rec.get("sha256", "")[:12],
                    "status": rec.get("status", "active"),
                }
                dec["pending_evidence_ids"] = []
                if w_stage == "draft":
                    dec["evidence_ids"] = []
                else:
                    ap = rec.get("approved_snapshot")
                    if isinstance(ap, dict) and ap.get("sha256") == w_sha:
                        dec["evidence_ids"] = list(ap.get("evidence_ids") or [])

            if dec["stage"] == "draft":
                draft_records.append(dec)
            else:
                official_records.append(dec)

        next_steps = [
            {"log_id": e["log_id"], "entry_date": e["entry_date"], "next_step": e["next_step"]}
            for e in entries
            if e.get("next_step")
        ]

        window_label = f"{since_d or 'START'} ~ {until_d or 'LATEST'}"
        lines = [
            f"# 项目进展与阶段摘要 ({sanitize_md_cell(reg.get('root_label', self.root.name))})",
            "",
            f"- 统计区间: `{window_label}` | 生成时间 (UTC): `{utc_now_iso()}` | 工具版本: `recman v{__version__}`",
            f"- 工作日志: `{len(entries)}` 条 | 正式/里程碑版本文件: `{len(official_records)}` | 进行中草稿: `{len(draft_records)}` | 健康体检问题: `{chk['issue_count']}`",
            "",
            "## 1. 进展与关键决策（做了什么 / 为什么）",
            "",
        ]
        if not entries:
            lines.append("- 本区间暂无工作日志记录。")
        else:
            for e in reversed(entries):  # chronological within the digest window
                lines.append(f"- **[{e['entry_date']}] [{e['kind']}] `{e['log_id']}`**: {sanitize_md_cell(e['what'])}")
                if e.get("why"):
                    lines.append(f"  - 原因/判断: {sanitize_md_cell(e['why'])}")
                if e.get("linked_files"):
                    fl = ", ".join(_format_linked_file_label(lf, markdown=True) for lf in e["linked_files"])
                    lines.append(f"  - 关联文件: {fl}")
                if e.get("cite_keys") or e.get("evidence_ids"):
                    ce_parts = []
                    if e.get("cite_keys"):
                        ce_parts.append("标签/引文: " + ", ".join(sanitize_md_cell(c) for c in e["cite_keys"]))
                    if e.get("evidence_ids"):
                        ce_parts.append("关联标记/证据: " + ", ".join(sanitize_md_cell(ev) for ev in e["evidence_ids"]))
                    lines.append(f"  - {' | '.join(ce_parts)}")
                if e.get("next_step"):
                    lines.append(f"  - 下一步: {sanitize_md_cell(e['next_step'])}")

        lines.extend(["", "## 2. 正式与里程碑版本文件（已定稿，可直接交付或追溯）", ""])
        if not official_records:
            lines.append("- 本区间无新增或修订的正式/里程碑文件。")
        else:
            lines.append("| 文件ID | 阶段 | 版本 | 日期 | 标题 | 相对路径 | SHA256(12) | 标签/标记 |")
            lines.append("|---|---|---|---|---|---|---|---|")
            for rec in official_records:
                links = sanitize_md_cell(", ".join(rec.get("evidence_ids", []) + rec.get("cite_keys", [])) or "-")
                ver_cell = sanitize_md_cell(rec["version"])
                if rec.get("changed_since_window") and isinstance(rec.get("current_state"), dict):
                    cs = rec["current_state"]
                    ver_cell += f" (后续→当前 {sanitize_md_cell(cs['version'])} {cs['stage']} `{cs['sha256_12']}`)"
                lines.append(
                    f"| `{rec['file_id']}` | {rec['stage']} | {ver_cell} | "
                    f"{rec['record_date']} | {sanitize_md_cell(rec['title'])} | `{sanitize_md_cell(rec['rel_path'])}` | "
                    f"`{rec['sha256_12']}` | {links} |"
                )

        lines.extend(["", "## 3. 进行中草稿（未定稿，不作为正式交付/外部引用）", ""])
        if not draft_records:
            lines.append("- 本区间无待定稿草稿。")
        else:
            for rec in draft_records:
                pend_s = (
                    f" [暂挂待复核标记/证据: {','.join(rec['pending_evidence_ids'])}]"
                    if rec.get("pending_evidence_ids")
                    else ""
                )
                ch_s = ""
                if rec.get("changed_since_window") and isinstance(rec.get("current_state"), dict):
                    cs = rec["current_state"]
                    ch_s = f" [后续→当前: {cs['version']} {cs['stage']} `{cs['sha256_12']}`]"
                lines.append(
                    f"- `{rec['file_id']}` [draft] {sanitize_md_cell(rec['title'])} ({rec['version']}, {rec['record_date']}) -> `{rec['rel_path']}` (`{rec['sha256_12']}`){pend_s}{ch_s}"
                )

        lines.extend(["", "## 4. 待办下一步", ""])
        if not next_steps:
            lines.append("- 暂无未关闭下一步。")
        else:
            for ns in reversed(next_steps):
                lines.append(f"- [{ns['entry_date']} `{ns['log_id']}`] {sanitize_md_cell(ns['next_step'])}")

        lines.extend(["", "## 5. 目录健康与风险提示（只读体检）", ""])
        if chk["issue_count"] == 0:
            lines.append("- 目录指纹与说明文档显式引用均健康无告警。")
        else:
            for act in chk["recommended_actions"][:15]:
                lines.append(f"- [{act['priority'].upper()}] {sanitize_md_cell(act['message'])}")

        md_text = "\n".join(lines) + "\n"
        written_path: Optional[str] = None
        if resolved_out is not None:
            atomic_write_text(resolved_out, md_text, encoding="utf-8")
            written_path = str(resolved_out)

        return {
            "generated_at": utc_now_iso(),
            "root": str(self.root),
            "root_label": reg.get("root_label", self.root.name),
            "window": {"since": since_d, "until": until_d, "all": include_all},
            "scopes_applied": norm_scopes,
            "out_file": written_path,
            "summary": {
                "work_logs": len(entries),
                "official_and_milestone_files": len(official_records),
                "draft_files": len(draft_records),
                "open_next_steps": len(next_steps),
                "health_issue_count": chk["issue_count"],
            },
            "work_logs": entries,
            "official_and_milestone_files": official_records,
            "draft_files": draft_records,
            "next_steps": next_steps,
            "health_status": chk["overall_status"],
            "markdown": md_text,
        }

    def _build_workbench_payload(self, title: Optional[str] = None) -> Dict[str, Any]:
        """Collect read-only snapshot payload for the single-file offline HTML Workbench."""
        reg = self.load_registry()
        events = self.load_history()
        chk = self.checkup()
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

        decorated_records = []
        for fid in sorted(reg["records"].keys()):
            d = decorate_record(reg["records"][fid], sup_map)
            d["sync_status"] = sync_map.get(fid, "unknown")
            decorated_records.append(d)

        entries_list = []
        for _, ent in sorted(
            (reg.get("entries") or {}).items(),
            key=lambda kv: (kv[1].get("entry_date", ""), kv[0]),
            reverse=True,
        ):
            e_copy = copy.deepcopy(ent)
            e_copy["linked_files"] = _resolve_log_linked_files(ent, reg["records"])
            entries_list.append(e_copy)

        return {
            "title": (title or reg.get("root_label") or self.root.name).strip(),
            "root_label": reg.get("root_label", self.root.name),
            "root": str(self.root),
            "exported_at": utc_now_iso(),
            "tool_version": __version__,
            "schema_version": SCHEMA_VERSION,
            "bridge_schema_version": BRIDGE_SCHEMA_VERSION,
            "history_count": len(events),
            "records": decorated_records,
            "entries": entries_list,
            "checkup": chk,
        }

    def generate_workbench_html(
        self,
        out_path: Path,
        title: Optional[str] = None,
        allow_inside_root: bool = False,
    ) -> Dict[str, Any]:
        """Generate a 100% offline, zero-server single-file interactive HTML Workbench."""
        resolved_out = out_path.resolve()
        if not allow_inside_root:
            try:
                resolved_out.relative_to(self.root)
                raise RecmanError(
                    f"为避免污染受管目录，默认禁止将交互视图 HTML 写入 --root 内: {resolved_out}。"
                    f"请指定外部路径，或确有必要时附加 --allow-inside-root",
                    code="EXPORT_INSIDE_ROOT",
                    exit_code=1,
                    details={"out_path": str(resolved_out), "root": str(self.root)},
                )
            except ValueError:
                pass
        payload = self._build_workbench_payload(title=title)
        html_text = _render_offline_workbench_html(payload)
        atomic_write_text(resolved_out, html_text, encoding="utf-8")
        return {
            "out_file": str(resolved_out),
            "size_bytes": resolved_out.stat().st_size,
            "offline": True,
            "external_dependencies": 0,
            "records_count": len(payload["records"]),
            "work_logs_count": len(payload["entries"]),
            "health_issue_count": payload["checkup"]["issue_count"],
        }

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
            content_changed = digest != rec["sha256"]
            demote_info = {"demoted": False, "old_stage": rec.get("stage") or "official", "suspended_evidence_ids": []}
            if content_changed:
                demote_info = _demote_official_on_content_change(rec, now)

            rec["rel_path"] = rel_posix
            rec["updated_at"] = now
            if content_changed:
                rec["sha256"] = digest
                rec["size_bytes"] = size
                eff_rev_stage = rec.get("stage") or "official"
                rev_no = len(rec.get("revisions", [])) + 1
                rec.setdefault("revisions", []).append(
                    {
                        "rev_no": rev_no,
                        "version": rec["version"],
                        "record_date": rec["record_date"],
                        "rel_path": rel_posix,
                        "sha256": digest,
                        "size_bytes": size,
                        "stage": eff_rev_stage,
                        "note": f"relocated from {old_path} with content update",
                        "timestamp": now,
                    }
                )
            else:
                if rec.get("revisions"):
                    rec["revisions"][-1]["rel_path"] = rel_posix
                if isinstance(rec.get("approved_snapshot"), dict) and rec["approved_snapshot"].get("sha256") == rec["sha256"]:
                    rec["approved_snapshot"]["rel_path"] = rel_posix

            demote_note = ""
            if demote_info["demoted"]:
                ev_part = (
                    f"，暂挂待复核证据 {demote_info['suspended_evidence_ids']}"
                    if demote_info["suspended_evidence_ids"]
                    else ""
                )
                demote_note = f" [自动降回 draft{ev_part}]"

            event = self.commit_transaction(
                reg=reg,
                action="relocate",
                summary=f"更新路径 {file_id}: {old_path} -> {rel_posix}{demote_note}",
                changes={file_id: {"before": before, "after": copy.deepcopy(rec)}},
                before_next_seq=before_next_seq,
                events_cache=events_cache,
            )
            self._last_relocate_meta = {
                "demoted_from_stage": demote_info["old_stage"] if demote_info["demoted"] else None,
                "suspended_evidence_ids": demote_info["suspended_evidence_ids"],
                "reconfirm_command": (
                    f"recman promote {file_id} --stage {demote_info['old_stage']}" if demote_info["demoted"] else None
                ),
            }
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
            p_set = set(rec.get("pending_evidence_ids", []))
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
                p_set -= e_in
                action = "unlink"
                verb = "解除关联"
            else:
                c_set |= c_in
                e_set |= e_in
                p_set -= e_in
                action = "link"
                verb = "添加关联"

            new_cites = sorted(c_set)
            new_evids = sorted(e_set)
            new_pending = sorted(p_set)

            if (
                new_cites == before.get("cite_keys", [])
                and new_evids == before.get("evidence_ids", [])
                and new_pending == before.get("pending_evidence_ids", [])
            ):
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
                        "pending_evidence_ids": before.get("pending_evidence_ids", []),
                    },
                )

            now = utc_now_iso()
            rec["cite_keys"] = new_cites
            rec["evidence_ids"] = new_evids
            rec["pending_evidence_ids"] = new_pending
            rec["updated_at"] = now
            if (rec.get("stage") or "official") in ("official", "milestone"):
                rec["approved_snapshot"] = _make_approved_snapshot(rec, confirmed_at=now)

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
        self,
        csv_path: Path,
        allow_duplicate: bool = False,
        dry_run: bool = False,
        accept_reviewed: bool = False,
    ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], bool]:
        """
        Atomically register multiple records from a CSV file (with --dry-run preflight).
        Backward-compatible with plain CSVs; also supports `baseline-draft` columns:
          - `draft_action`: `register` (or empty) registers; `skip_duplicate`/`skip`/`ignore` skips.
          - `needs_review`: truthy rows fail closed with `DRAFT_NEEDS_REVIEW` unless cleared or `--accept-reviewed`.
        """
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
            unreviewed_rows: List[Dict[str, Any]] = []
            skipped_rows: List[Dict[str, Any]] = []
            created: List[Dict[str, Any]] = []
            changes: Dict[str, Dict[str, Any]] = {}
            now = utc_now_iso()

            for row_idx, row in indexed_rows:
                action_raw = (row.get("draft_action") or "").strip().lower()
                if action_raw in ("skip_duplicate", "skip", "ignore"):
                    skipped_rows.append(
                        {
                            "row": row_idx,
                            "rel_path": (row.get("rel_path") or "").strip(),
                            "draft_action": action_raw,
                            "duplicate_of": (row.get("duplicate_of") or "").strip(),
                        }
                    )
                    continue
                if action_raw not in ("", "register"):
                    errors.append(
                        {
                            "row": row_idx,
                            "code": "INVALID_DRAFT_ACTION",
                            "message": f"未知的 draft_action 值: '{action_raw}'（仅支持 register / skip_duplicate / skip / ignore）",
                        }
                    )
                    continue

                if _parse_bool_cell(row.get("needs_review")) and not accept_reviewed:
                    unreviewed_rows.append(
                        {
                            "row": row_idx,
                            "rel_path": (row.get("rel_path") or "").strip(),
                            "date_source": (row.get("date_source") or "").strip(),
                            "record_date": (row.get("record_date") or "").strip(),
                        }
                    )

            if unreviewed_rows:
                preview_lines = "\n  - ".join(
                    f"第 {u['row']} 行: {u['rel_path']} (record_date={u['record_date']}, date_source={u['date_source'] or 'unknown'})"
                    for u in unreviewed_rows[:15]
                )
                extra_msg = (
                    f"\n  ... 其余 {len(unreviewed_rows) - 15} 行"
                    if len(unreviewed_rows) > 15
                    else ""
                )
                raise RecmanError(
                    f"批量登记已拦截：草稿中仍有 {len(unreviewed_rows)} 行标记为 needs_review=true（原子回滚，未写入任何记录）：\n  - "
                    f"{preview_lines}{extra_msg}",
                    code="DRAFT_NEEDS_REVIEW",
                    exit_code=1,
                    recommended_action="请先核对这些行的 title/record_date/version 并改为 needs_review=false，或确认已审核后附加 --accept-reviewed",
                    details={"unreviewed_count": len(unreviewed_rows), "unreviewed_rows": unreviewed_rows},
                )

            if not any(
                (row.get("draft_action") or "").strip().lower() in ("", "register")
                for _, row in indexed_rows
            ) and not errors:
                raise RecmanError(
                    "批量登记表中所有行均被标记为跳过（skip_duplicate/skip/ignore），无待登记记录",
                    code="VALIDATION_ERROR",
                    exit_code=1,
                    details={"skipped_count": len(skipped_rows)},
                )

            for row_idx, row in indexed_rows:
                action_raw = (row.get("draft_action") or "").strip().lower()
                if action_raw in ("skip_duplicate", "skip", "ignore") or action_raw not in ("", "register"):
                    continue
                try:
                    rel_raw = (row.get("rel_path") or "").strip()
                    title = validate_non_empty(row.get("title") or "", "title")
                    rdate = validate_date(row.get("record_date") or "")
                    version = validate_non_empty(row.get("version") or "", "version")
                    category = (row.get("category") or "general").strip() or "general"
                    stage_raw = (row.get("stage") or "").strip()
                    eff_stage = validate_stage(stage_raw) if stage_raw else "official"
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
                        "stage": eff_stage,
                        "status": "active",
                        "sha256": digest,
                        "size_bytes": size,
                        "mtime_utc": mtime_utc,
                        "note": note,
                        "cite_keys": sorted(set(cites)),
                        "evidence_ids": sorted(set(evids)),
                        "pending_evidence_ids": [],
                        "approved_snapshot": None,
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
                                "stage": eff_stage,
                                "note": note,
                                "timestamp": now,
                            }
                        ],
                    }
                    if eff_stage in ("official", "milestone"):
                        rec["approved_snapshot"] = _make_approved_snapshot(rec, confirmed_at=now)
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

            self._last_batch_skipped = skipped_rows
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
    def _replay_events_full(
        events: Sequence[Dict[str, Any]],
    ) -> Tuple[Dict[str, Any], int, Dict[str, Any], int, Dict[str, Any]]:
        rebuilt_records: Dict[str, Any] = {}
        rebuilt_next_seq = 1
        rebuilt_entries: Dict[str, Any] = {}
        rebuilt_next_log_seq = 1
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

            log_changes = ev.get("log_changes", {})
            if log_changes is not None:
                if not isinstance(log_changes, dict):
                    raise RecmanError(
                        f"事务重放失败：事件 {ev.get('tx_id', idx)} 的 log_changes 字段格式无效",
                        code="HISTORY_CORRUPT",
                        exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                        recommended_action="rebuild --salvage",
                    )
                for lid, lch in log_changes.items():
                    if not isinstance(lch, dict):
                        raise RecmanError(
                            f"事务重放失败：事件 {ev.get('tx_id', idx)} 中日志 {lid} 变更结构无效",
                            code="HISTORY_CORRUPT",
                            exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                            recommended_action="rebuild --salvage",
                        )
                    after_log = lch.get("after")
                    if after_log is None:
                        rebuilt_entries.pop(lid, None)
                    else:
                        rebuilt_entries[lid] = copy.deepcopy(after_log)
            if "after_next_log_seq" in ev:
                try:
                    rebuilt_next_log_seq = int(ev["after_next_log_seq"])
                except (TypeError, ValueError) as exc:
                    raise RecmanError(
                        f"事务重放失败：事件 {ev.get('tx_id', idx)} 的 after_next_log_seq 无效",
                        code="HISTORY_CORRUPT",
                        exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                        recommended_action="rebuild --salvage",
                    ) from exc
        return rebuilt_records, rebuilt_next_seq, rebuilt_entries, rebuilt_next_log_seq, meta

    @staticmethod
    def _replay_events(events: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, Any], int, Dict[str, Any]]:
        rebuilt_records, rebuilt_next_seq, _, _, meta = RecordLedger._replay_events_full(events)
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
            work_reg.setdefault("entries", {})
            work_reg.setdefault("next_log_seq", 1)
            before_next_seq = int(work_reg["next_seq"])
            before_next_log_seq = int(work_reg["next_log_seq"])
            cur_entries = reg.get("entries") or {}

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
                (
                    target_records,
                    target_next_seq,
                    target_entries,
                    target_next_log_seq,
                    _,
                ) = self._replay_events_full(events[: target_idx + 1])
                if (
                    target_records == reg["records"]
                    and target_next_seq == before_next_seq
                    and target_entries == cur_entries
                    and target_next_log_seq == before_next_log_seq
                ):
                    if idempotent:
                        return {
                            "dry_run": dry_run,
                            "mode": "to_tx",
                            "target_tx_id": to_tx,
                            "reverted_tx_ids": [],
                            "affected_file_ids": [],
                            "affected_log_ids": [],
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
                all_lids = sorted(set(cur_entries.keys()) | set(target_entries.keys()))
                undo_log_changes = {
                    lid: {
                        "before": copy.deepcopy(cur_entries.get(lid)),
                        "after": copy.deepcopy(target_entries.get(lid)),
                    }
                    for lid in all_lids
                    if cur_entries.get(lid) != target_entries.get(lid)
                }
                work_reg["records"] = target_records
                work_reg["next_seq"] = target_next_seq
                work_reg["entries"] = target_entries
                work_reg["next_log_seq"] = target_next_log_seq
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
                    "affected_log_ids": sorted(undo_log_changes.keys()),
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
                    log_changes=undo_log_changes or None,
                    before_next_log_seq=before_next_log_seq if (undo_log_changes or target_next_log_seq != before_next_log_seq) else None,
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
            aggregate_log_before: Dict[str, Any] = {}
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
                for lid, lch in (ev.get("log_changes") or {}).items():
                    if lid not in aggregate_log_before:
                        aggregate_log_before[lid] = copy.deepcopy(work_reg["entries"].get(lid))
                    prev_log = lch.get("before")
                    if prev_log is None:
                        work_reg["entries"].pop(lid, None)
                    else:
                        work_reg["entries"][lid] = copy.deepcopy(prev_log)
                if "before_next_log_seq" in ev:
                    work_reg["next_log_seq"] = int(ev["before_next_log_seq"])

            undo_changes = {
                fid: {
                    "before": aggregate_before[fid],
                    "after": copy.deepcopy(work_reg["records"].get(fid)),
                }
                for fid in sorted(aggregate_before.keys())
            }
            undo_log_changes = {
                lid: {
                    "before": aggregate_log_before[lid],
                    "after": copy.deepcopy(work_reg["entries"].get(lid)),
                }
                for lid in sorted(aggregate_log_before.keys())
            }

            preview = {
                "dry_run": dry_run,
                "mode": "steps",
                "reverted_tx_ids": reverted_ids,
                "affected_file_ids": sorted(undo_changes.keys()),
                "affected_log_ids": sorted(undo_log_changes.keys()),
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
                log_changes=undo_log_changes or None,
                before_next_log_seq=before_next_log_seq if (undo_log_changes or work_reg["next_log_seq"] != before_next_log_seq) else None,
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
            work_reg.setdefault("entries", {})
            work_reg.setdefault("next_log_seq", 1)
            before_next_seq = int(work_reg["next_seq"])
            before_next_log_seq = int(work_reg["next_log_seq"])
            aggregate_before: Dict[str, Any] = {}
            aggregate_log_before: Dict[str, Any] = {}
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
                for lid, lch in (ev.get("log_changes") or {}).items():
                    if lid not in aggregate_log_before:
                        aggregate_log_before[lid] = copy.deepcopy(work_reg["entries"].get(lid))
                    after_log = lch.get("after")
                    if after_log is None:
                        work_reg["entries"].pop(lid, None)
                    else:
                        work_reg["entries"][lid] = copy.deepcopy(after_log)
                if "after_next_log_seq" in ev:
                    work_reg["next_log_seq"] = int(ev["after_next_log_seq"])

            redo_changes = {
                fid: {
                    "before": aggregate_before[fid],
                    "after": copy.deepcopy(work_reg["records"].get(fid)),
                }
                for fid in sorted(aggregate_before.keys())
            }
            redo_log_changes = {
                lid: {
                    "before": aggregate_log_before[lid],
                    "after": copy.deepcopy(work_reg["entries"].get(lid)),
                }
                for lid in sorted(aggregate_log_before.keys())
            }

            preview: Dict[str, Any] = {
                "dry_run": dry_run,
                "redone_tx_ids": redone_ids,
                "affected_file_ids": sorted(redo_changes.keys()),
                "affected_log_ids": sorted(redo_log_changes.keys()),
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
                log_changes=redo_log_changes or None,
                before_next_log_seq=before_next_log_seq if (redo_log_changes or work_reg["next_log_seq"] != before_next_log_seq) else None,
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
        hp_low = hash_prefix.lower() if hash_prefix else None
        for fid, rec in sorted(reg["records"].items()):
            if file_id and fid != file_id:
                continue
            if cite_key and cite_key not in rec.get("cite_keys", []):
                continue
            if evidence_id and (
                evidence_id not in rec.get("evidence_ids", [])
                and evidence_id not in rec.get("pending_evidence_ids", [])
            ):
                continue
            if norm_rel:
                rec_rp = rec.get("rel_path", "")
                rev_paths = [rv.get("rel_path", "") for rv in rec.get("revisions", [])]
                if not any(p == norm_rel or nfc_norm(p) == norm_rel_nfc for p in [rec_rp, *rev_paths]):
                    continue
            matched_revs: List[Dict[str, Any]] = []
            if hp_low:
                cur_hit = rec.get("sha256", "").lower().startswith(hp_low)
                for rv in rec.get("revisions", []):
                    if rv.get("sha256", "").lower().startswith(hp_low):
                        matched_revs.append(
                            {
                                "rev_no": rv.get("rev_no"),
                                "version": rv.get("version"),
                                "stage": rv.get("stage"),
                                "record_date": rv.get("record_date"),
                                "sha256_12": rv.get("sha256", "")[:12],
                                "rel_path": rv.get("rel_path"),
                            }
                        )
                if not cur_hit and not matched_revs:
                    continue
            if q_low:
                rev_tokens = " ".join(
                    f"{rv.get('version', '')} {rv.get('sha256', '')} {rv.get('rel_path', '')}"
                    for rv in rec.get("revisions", [])
                )
                haystack = nfc_norm(
                    " ".join(
                        [
                            fid,
                            rec.get("title", ""),
                            rec.get("rel_path", ""),
                            rec.get("note", ""),
                            rec.get("version", ""),
                            rec.get("category", ""),
                            rec.get("stage", "official"),
                            rec.get("sha256", ""),
                            " ".join(rec.get("cite_keys", [])),
                            " ".join(rec.get("evidence_ids", [])),
                            " ".join(rec.get("pending_evidence_ids", [])),
                            rev_tokens,
                        ]
                    )
                ).lower()
                if q_low not in haystack:
                    continue
            dec = decorate_record(rec, sup_map)
            if hp_low and matched_revs:
                dec["matched_revisions"] = matched_revs
            results.append(dec)
        return results

    def lookup_logs(
        self,
        file_id: Optional[str] = None,
        cite_key: Optional[str] = None,
        evidence_id: Optional[str] = None,
        rel_path: Optional[str] = None,
        hash_prefix: Optional[str] = None,
        query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search research work-log entries matching the same lookup facets, including historical file snapshots."""
        reg = self.load_registry()
        entries_map = reg.get("entries") or {}
        if not entries_map:
            return []
        records = reg.get("records") or {}
        q_low = nfc_norm(query).lower() if query else None
        norm_rel = strip_leading_dot_slash(rel_path) if rel_path else None
        norm_rel_nfc = nfc_norm(norm_rel) if norm_rel else None
        hp_low = hash_prefix.lower() if hash_prefix else None

        matches: List[Dict[str, Any]] = []
        for lid, ent in sorted(
            entries_map.items(),
            key=lambda kv: (kv[1].get("entry_date", ""), kv[0]),
            reverse=True,
        ):
            linked_files = _resolve_log_linked_files(ent, records)
            if file_id and file_id not in ent.get("file_ids", []) and not any(
                lf["file_id"] == file_id for lf in linked_files
            ):
                continue
            if cite_key and cite_key not in ent.get("cite_keys", []):
                continue
            if evidence_id:
                ev_hit = evidence_id in ent.get("evidence_ids", [])
                if not ev_hit:
                    for lf in linked_files:
                        hist_ev = (lf.get("at_log_time") or {}).get("evidence_ids", [])
                        hist_pev = (lf.get("at_log_time") or {}).get("pending_evidence_ids", [])
                        cur_ev = (lf.get("current") or {}).get("evidence_ids", [])
                        cur_pev = (lf.get("current") or {}).get("pending_evidence_ids", [])
                        if evidence_id in hist_ev or evidence_id in hist_pev or evidence_id in cur_ev or evidence_id in cur_pev:
                            ev_hit = True
                            break
                if not ev_hit:
                    continue
            if norm_rel:
                rel_hit = False
                for lf in linked_files:
                    cand_paths = [lf.get("rel_path", "")]
                    if lf.get("current"):
                        cand_paths.append(lf["current"].get("rel_path", ""))
                    if any(p == norm_rel or nfc_norm(p) == norm_rel_nfc for p in cand_paths):
                        rel_hit = True
                        break
                if not rel_hit:
                    continue
            if hp_low:
                hp_hit = False
                for lf in linked_files:
                    cand_shas = [lf.get("sha256", "")]
                    if lf.get("current"):
                        cand_shas.append(lf["current"].get("sha256", ""))
                    if any(s.lower().startswith(hp_low) for s in cand_shas if s):
                        hp_hit = True
                        break
                if not hp_hit:
                    continue
            if q_low:
                lf_terms: List[str] = []
                for lf in linked_files:
                    lf_terms.extend(
                        [
                            lf.get("file_id", ""),
                            lf.get("rel_path", ""),
                            lf.get("title", ""),
                            lf.get("version", ""),
                            lf.get("stage", ""),
                            lf.get("sha256", ""),
                            " ".join(lf.get("evidence_ids", [])),
                            " ".join(lf.get("pending_evidence_ids", [])),
                        ]
                    )
                    cur = lf.get("current")
                    if cur:
                        lf_terms.extend(
                            [
                                cur.get("rel_path", ""),
                                cur.get("title", ""),
                                cur.get("version", ""),
                                cur.get("stage", ""),
                                cur.get("sha256", ""),
                                " ".join(cur.get("evidence_ids", [])),
                                " ".join(cur.get("pending_evidence_ids", [])),
                            ]
                        )
                hay = nfc_norm(
                    " ".join(
                        [
                            lid,
                            ent.get("entry_date", ""),
                            ent.get("kind", ""),
                            ent.get("what", ""),
                            ent.get("why", ""),
                            ent.get("next_step", ""),
                            " ".join(ent.get("file_ids", [])),
                            " ".join(ent.get("cite_keys", [])),
                            " ".join(ent.get("evidence_ids", [])),
                            " ".join(lf_terms),
                        ]
                    )
                ).lower()
                if q_low not in hay:
                    continue
            enriched = copy.deepcopy(ent)
            enriched["linked_files"] = linked_files
            matches.append(enriched)
        return matches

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
        (
            rebuilt_records,
            rebuilt_next_seq,
            rebuilt_entries,
            rebuilt_next_log_seq,
            _,
        ) = self._replay_events_full(events)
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
                and (reg.get("entries") or {}) == rebuilt_entries
                and int(reg.get("next_log_seq", 1)) == rebuilt_next_log_seq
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
                "registry_entries": len((reg.get("entries") or {})) if reg else 0,
                "replayed_entries": len(rebuilt_entries),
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
                "registry_entries": len((reg.get("entries") or {})) if reg else 0,
                "replayed_entries": len(rebuilt_entries),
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

            (
                rebuilt_records,
                rebuilt_next_seq,
                rebuilt_entries,
                rebuilt_next_log_seq,
                meta,
            ) = self._replay_events_full(events)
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
                "entries_count": len(rebuilt_entries),
                "next_seq": rebuilt_next_seq,
                "next_log_seq": rebuilt_next_log_seq,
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
                "next_log_seq": rebuilt_next_log_seq,
                "records": rebuilt_records,
                "entries": rebuilt_entries,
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
            (
                replayed_records,
                replayed_next_seq,
                replayed_entries,
                replayed_next_log_seq,
                _,
            ) = self._replay_events_full(history)
        except RecmanError as exc:
            raise RecmanError(
                f"备份包 history 事件结构损坏，无法重放: {exc.message}",
                code="BACKUP_INVALID",
                exit_code=EXIT_CODES["LEDGER_INTEGRITY_ERROR"],
                details={"bundle_file": str(bundle_path)},
            ) from exc
        if (
            replayed_records != reg["records"]
            or replayed_next_seq != int(reg["next_seq"])
            or replayed_entries != (reg.get("entries") or {})
            or replayed_next_log_seq != int(reg.get("next_log_seq", 1))
        ):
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
                        if (
                            cur_reg.get("records") == reg["records"]
                            and (cur_reg.get("entries") or {}) == (reg.get("entries") or {})
                            and cur_hist == history
                        ):
                            scan = self.scan_filesystem()
                            return {
                                "dry_run": dry_run,
                                "status": "already_restored",
                                "state_dir": str(self.state_dir),
                                "root_label": cur_reg.get("root_label", self.root.name),
                                "records_restored": len(cur_reg["records"]),
                                "entries_restored": len(cur_reg.get("entries") or {}),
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
                    "entries_restored": len(reg.get("entries") or {}),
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
            restored_reg.setdefault("entries", {})
            restored_reg.setdefault("next_log_seq", 1)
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
                "entries_restored": len(restored_reg.get("entries") or {}),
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
        formats: Sequence[str] = ("csv", "bridge", "md", "json", "log", "html"),
        utf8_bom: bool = False,
        escape_csv_formulas: bool = True,
        allow_inside_root: bool = False,
        manuscript_scope: Optional[str] = None,
        evidence_only: bool = False,
        evidence_filter: Optional[Sequence[str]] = None,
        from_ledger: Optional[Path] = None,
        official_only: bool = False,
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

        ledger_spec = _parse_paperrigor_ledger(from_ledger) if from_ledger is not None else None

        reg = self.load_registry()
        events = self.load_history()
        scan_res = self.scan_filesystem()
        sup_map = build_superseded_by_map(reg["records"])
        export_ts = utc_now_iso()
        scope_label = (manuscript_scope or "").strip()
        ev_filters = [f.strip() for f in (evidence_filter or []) if f and f.strip()]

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
        self._last_bridge_meta: Optional[Dict[str, Any]] = None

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
                "stage",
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
                    rec.get("stage") or "official",
                ]
                w.writerow([sanitize_csv_cell(v, escape_csv_formulas) for v in row])
            p = out_dir / "manifest.csv"
            atomic_write_text(p, buf.getvalue(), encoding=encoding)
            written["csv"] = str(p)

        if "bridge" in fmt_list:
            # Resolve optional --from-ledger scope against current ledger records
            ledger_allowed_pairs: Optional[Set[Tuple[str, str]]] = None
            ledger_allowed_fids: Set[str] = set()
            matched_ledger_refs: List[Dict[str, Any]] = []
            unmatched_ledger_refs: List[Dict[str, Any]] = []
            ignored_bib_refs: List[str] = []

            if ledger_spec is not None:
                ledger_allowed_pairs = set()
                ignored_bib_refs = list(ledger_spec["ignored_bib_refs"])
                evid_to_fids: Dict[str, List[str]] = {}
                pending_evid_to_fids: Dict[str, List[str]] = {}
                path_to_fids: Dict[str, List[str]] = {}
                for rec in records_sorted:
                    fid = rec["file_id"]
                    path_to_fids.setdefault(nfc_norm(rec["rel_path"]), []).append(fid)
                    for ev in rec.get("evidence_ids", []):
                        evid_to_fids.setdefault(ev, []).append(fid)
                    for pev in rec.get("pending_evidence_ids", []):
                        pending_evid_to_fids.setdefault(pev, []).append(fid)

                for item in ledger_spec["recman_tokens"]:
                    tok = item["token"]
                    hit_fids: List[str] = []
                    if tok in evid_to_fids:
                        for fid in evid_to_fids[tok]:
                            ledger_allowed_pairs.add((fid, tok))
                            hit_fids.append(fid)
                    if tok in reg["records"]:
                        ledger_allowed_fids.add(tok)
                        hit_fids.append(tok)
                    if hit_fids:
                        matched_ledger_refs.append(
                            {"claim_id": item["claim_id"], "source_ref": item["raw"], "matched_file_ids": sorted(set(hit_fids))}
                        )
                    elif tok in pending_evid_to_fids:
                        pfids = sorted(set(pending_evid_to_fids[tok]))
                        unmatched_ledger_refs.append(
                            {
                                "claim_id": item["claim_id"],
                                "source_ref": item["raw"],
                                "reason": "pending_evidence_reconfirmation",
                                "pending_file_ids": pfids,
                                "suggested_command": f"recman promote {pfids[0]} --stage official",
                            }
                        )
                    else:
                        unmatched_ledger_refs.append({"claim_id": item["claim_id"], "source_ref": item["raw"]})

                for item in ledger_spec["file_refs"]:
                    rel_nfc = nfc_norm(item["rel_path"])
                    fids = path_to_fids.get(rel_nfc, [])
                    if fids:
                        ledger_allowed_fids.update(fids)
                        matched_ledger_refs.append(
                            {"claim_id": item["claim_id"], "source_ref": item["raw"], "matched_file_ids": sorted(set(fids))}
                        )
                    else:
                        unmatched_ledger_refs.append({"claim_id": item["claim_id"], "source_ref": item["raw"]})

                for item in ledger_spec["bare_tokens"]:
                    tok = item["token"]
                    hit_fids = []
                    if tok in evid_to_fids:
                        for fid in evid_to_fids[tok]:
                            ledger_allowed_pairs.add((fid, tok))
                            hit_fids.append(fid)
                    elif tok in reg["records"]:
                        ledger_allowed_fids.add(tok)
                        hit_fids.append(tok)
                    if hit_fids:
                        matched_ledger_refs.append(
                            {"claim_id": item["claim_id"], "source_ref": item["raw"], "matched_file_ids": sorted(set(hit_fids))}
                        )
                    elif tok in pending_evid_to_fids:
                        pfids = sorted(set(pending_evid_to_fids[tok]))
                        unmatched_ledger_refs.append(
                            {
                                "claim_id": item["claim_id"],
                                "source_ref": item["raw"],
                                "reason": "pending_evidence_reconfirmation",
                                "pending_file_ids": pfids,
                                "suggested_command": f"recman promote {pfids[0]} --stage official",
                            }
                        )

            buf = io.StringIO()
            # Columns 0..11 preserved verbatim from v1.0.0rc1; columns 12..16 added for PaperRigor alignment (v1.1)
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
                "bridge_ref",
                "file_ref",
                "manuscript_scope",
                "exported_at",
                "sha256",
            ]
            w = csv.writer(buf)
            w.writerow(cols)

            bridge_rows_exported = 0
            active_bridge_rows = 0
            drifted_active_rows = 0
            superseded_active_rows = 0
            draft_rows_skipped = 0
            draft_rows_included = 0
            unpromoted_draft_evidence_warnings: List[Dict[str, Any]] = []
            pending_evidence_reconfirmations: List[Dict[str, Any]] = []

            for rec in records_sorted:
                fid = rec["file_id"]
                ev_list = rec.get("evidence_ids") or [""]
                pending_evs = list(rec.get("pending_evidence_ids") or [])
                sup_by_list = sup_map.get(fid, [])
                sup_by_str = ";".join(sup_by_list)
                rec_status = rec.get("status", "active")
                rec_stage = rec.get("stage") or "official"
                sync_st = sync_map.get(fid, "unknown")
                full_sha = rec.get("sha256", "")
                rel_p = rec.get("rel_path", "")

                if rec_status == "active" and pending_evs:
                    matched_pevs = (
                        [pev for pev in pending_evs if any(pev == f or pev.startswith(f) for f in ev_filters)]
                        if ev_filters
                        else pending_evs
                    )
                    if matched_pevs:
                        ap = rec.get("approved_snapshot") or {}
                        target_stage = ap.get("stage") if ap.get("stage") in ("official", "milestone") else "official"
                        pending_evidence_reconfirmations.append(
                            {
                                "file_id": fid,
                                "rel_path": rel_p,
                                "stage": rec_stage,
                                "current_version": rec.get("version", ""),
                                "current_sha256_12": full_sha[:12],
                                "pending_evidence_ids": matched_pevs,
                                "last_approved_version": ap.get("version"),
                                "last_approved_stage": ap.get("stage"),
                                "last_approved_sha256_12": ap.get("sha256_12"),
                                "suggested_command": f"recman promote {fid} --stage {target_stage}",
                            }
                        )

                for evid in ev_list:
                    if evidence_only and not evid:
                        continue
                    if ev_filters:
                        if not evid or not any(evid == f or evid.startswith(f) for f in ev_filters):
                            continue
                    if ledger_allowed_pairs is not None:
                        if fid not in ledger_allowed_fids and (fid, evid) not in ledger_allowed_pairs:
                            continue
                    if official_only and rec_stage == "draft":
                        draft_rows_skipped += 1
                        continue

                    bridge_ref = f"recman:{evid}" if evid else f"recman:{fid}"
                    file_ref = f"file:{rel_p}"
                    row = [
                        fid,
                        evid,
                        ";".join(rec.get("cite_keys", [])),
                        rec.get("title", ""),
                        rec.get("version", ""),
                        rec.get("record_date", ""),
                        rel_p,
                        full_sha[:12],
                        rec.get("supersedes") or "",
                        rec_status,
                        sync_st,
                        sup_by_str,
                        bridge_ref,
                        file_ref,
                        scope_label,
                        export_ts,
                        full_sha,
                    ]
                    w.writerow([sanitize_csv_cell(v, escape_csv_formulas) for v in row])
                    bridge_rows_exported += 1
                    if rec_stage == "draft":
                        draft_rows_included += 1
                        if evid:
                            unpromoted_draft_evidence_warnings.append(
                                {
                                    "file_id": fid,
                                    "evidence_id": evid,
                                    "rel_path": rel_p,
                                    "stage": rec_stage,
                                    "suggested_command": f"recman promote {fid} --stage official",
                                }
                            )
                    if rec_status == "active":
                        active_bridge_rows += 1
                        if sync_st in ("modified_on_disk", "moved_on_disk", "missing_on_disk"):
                            drifted_active_rows += 1
                        if sup_by_list:
                            superseded_active_rows += 1

            p = out_dir / "evidence_bridge.csv"
            atomic_write_text(p, buf.getvalue(), encoding=encoding)
            written["bridge"] = str(p)
            self._last_bridge_meta = {
                "bridge_schema_version": BRIDGE_SCHEMA_VERSION,
                "manuscript_scope": scope_label or None,
                "exported_at": export_ts,
                "total_records_in_ledger": len(records_sorted),
                "bridge_rows_exported": bridge_rows_exported,
                "active_bridge_rows": active_bridge_rows,
                "drifted_active_rows": drifted_active_rows,
                "superseded_active_rows": superseded_active_rows,
                "draft_rows_skipped": draft_rows_skipped,
                "draft_rows_included": draft_rows_included,
                "pending_evidence_rows_held": sum(
                    len(x["pending_evidence_ids"]) for x in pending_evidence_reconfirmations
                ),
                "pending_evidence_reconfirmations": pending_evidence_reconfirmations,
                "unpromoted_draft_evidence_warnings": unpromoted_draft_evidence_warnings,
                "filters_applied": {
                    "evidence_only": evidence_only,
                    "official_only": official_only,
                    "evidence_filter": ev_filters,
                    "from_ledger": ledger_spec["ledger_file"] if ledger_spec else None,
                },
                "matched_ledger_refs": matched_ledger_refs,
                "unmatched_ledger_refs": unmatched_ledger_refs,
                "ignored_bib_refs": ignored_bib_refs,
            }

        if "md" in fmt_list:
            entries_count = len(reg.get("entries") or {})
            lines = [
                f"# 项目记录与文件版本履历 ({sanitize_md_cell(reg.get('root_label', ''))})",
                "",
                f"- 导出时间 (UTC): `{export_ts}` | 工具版本: `recman v{__version__}`",
                f"- 已登记条目数: `{len(records_sorted)}`（磁盘正常: `{scan_res['summary']['ok']}`，内容变更: `{scan_res['summary']['modified']}`，疑似移动: `{scan_res['summary']['moved']}`，缺失: `{scan_res['summary']['missing']}`，未登记新文件: `{scan_res['summary']['untracked']}`）| 工作日志: `{entries_count}` 条",
                f"- 重复内容组数 (非空文件): `{scan_res['summary']['duplicate_groups']}`",
                "",
                "## 1. 当前登记清单",
                "",
                "| 文件ID | 状态 | 阶段 | 同步状态 | 标题 | 日期 | 版本 | 相对路径 | SHA256(12) | 版本谱系 | 标签/标记关联 |",
                "|---|---|---|---|---|---|---|---|---|---|---|",
            ]
            for rec in records_sorted:
                fid = rec["file_id"]
                link_items = list(rec.get("cite_keys", [])) + list(rec.get("evidence_ids", []))
                if rec.get("pending_evidence_ids"):
                    link_items.append("待复核:" + ",".join(rec["pending_evidence_ids"]))
                links = sanitize_md_cell(", ".join(link_items) or "-")
                lineage_parts = []
                if rec.get("supersedes"):
                    lineage_parts.append(f"替代 {rec['supersedes']}")
                if sup_map.get(fid):
                    lineage_parts.append(f"已被 {','.join(sup_map[fid])} 替代")
                lineage = sanitize_md_cell("；".join(lineage_parts) or "-")
                lines.append(
                    f"| {sanitize_md_cell(fid)} | {sanitize_md_cell(rec.get('status','active'))} | {sanitize_md_cell(rec.get('stage') or 'official')} | {sanitize_md_cell(sync_map.get(fid,'unknown'))} | "
                    f"{sanitize_md_cell(rec.get('title',''))} | {sanitize_md_cell(rec.get('record_date',''))} | "
                    f"{sanitize_md_cell(rec.get('version',''))} | `{sanitize_md_cell(rec.get('rel_path',''))}` | "
                    f"`{rec.get('sha256','')[:12]}` | {lineage} | {links} |"
                )

            lines.extend(["", "## 2. 重复内容、漂移、待复核标记与旧版引用告警", ""])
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
                if rec.get("status", "active") == "active" and rec.get("pending_evidence_ids"):
                    any_alert = True
                    ap = rec.get("approved_snapshot") or {}
                    target_stage = ap.get("stage") if ap.get("stage") in ("official", "milestone") else "official"
                    prev_s = (
                        f"上次已核定 `{ap.get('version')}` (`{ap.get('sha256_12')}`)"
                        if ap.get("sha256_12")
                        else "上次已核定正式版"
                    )
                    lines.append(
                        f"- 正式版修改后旧标记/证据已暂挂 `{fid}` [draft] (`{rec['rel_path']}`, 当前 `{rec['version']}` `{rec['sha256'][:12]}`；{prev_s}): "
                        f"待复核标记 `{rec['pending_evidence_ids']}` 不会随草稿导出，请核验后执行 `recman promote {fid} --stage {target_stage}`"
                    )
                if rec.get("status", "active") == "active" and sup_map.get(fid) and rec.get("evidence_ids"):
                    any_alert = True
                    lines.append(
                        f"- 旧版仍挂接标记/证据 `{fid}` ({rec['version']}，已被 `{','.join(sup_map[fid])}` 替代): 关联标记 `{rec['evidence_ids']}`，请确认是否归档或改引新版"
                    )
                if rec.get("status", "active") == "active" and (rec.get("stage") or "official") == "draft" and rec.get("evidence_ids"):
                    any_alert = True
                    lines.append(
                        f"- 未定稿草稿已挂接标记/证据 `{fid}` [draft] (`{rec['rel_path']}`): 关联标记 `{rec['evidence_ids']}`，建议审核后执行 `recman promote {fid} --stage official`"
                    )
            if not any_alert:
                lines.append("- 未检测到重复、漂移、待复核标记、旧版引用或未定稿挂接告警。")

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

        if "log" in fmt_list:
            all_logs = self.list_work_logs(limit=0)
            log_lines = [
                f"# 项目工作日志台账 ({sanitize_md_cell(reg.get('root_label', ''))})",
                "",
                f"- 导出时间 (UTC): `{export_ts}` | 工具版本: `recman v{__version__}` | 日志总数: `{len(all_logs)}` 条",
                "- 说明：本台账由 `recman` 只读导出，记录“做了什么 / 为什么 / 涉及文件（区分记录当时版本与当前最新状态）/ 下一步”，无需 CLI 即可在任意 Markdown 工具阅读或打印存档。",
                "",
            ]
            if not all_logs:
                log_lines.append("（当前尚无工作日志条目，可使用 `recman log --what ... --why ... --attach-changed` 记录。）")
            else:
                for ent in all_logs:
                    log_lines.append(
                        f"## [{ent['entry_date']}] {ent['log_id']} · `{ent['kind']}` — {sanitize_md_cell(ent['what'])}"
                    )
                    log_lines.append("")
                    if ent.get("why"):
                        log_lines.append(f"- **为什么 / 判断依据**: {sanitize_md_cell(ent['why'])}")
                    if ent.get("linked_files"):
                        fl = "; ".join(
                            _format_linked_file_label(lf, markdown=True)
                            for lf in ent["linked_files"]
                        )
                        log_lines.append(f"- **关联原件**: {fl}")
                    if ent.get("cite_keys") or ent.get("evidence_ids"):
                        ce_parts = []
                        if ent.get("cite_keys"):
                            ce_parts.append("标签/引文: " + ", ".join(f"`{sanitize_md_cell(c)}`" for c in ent["cite_keys"]))
                        if ent.get("evidence_ids"):
                            ce_parts.append("关联标记/证据: " + ", ".join(f"`{sanitize_md_cell(ev)}`" for ev in ent["evidence_ids"]))
                        log_lines.append(f"- **标签 / 关联标记**: {' | '.join(ce_parts)}")
                    if ent.get("next_step"):
                        log_lines.append(f"- **下一步**: {sanitize_md_cell(ent['next_step'])}")
                    log_lines.append("")
            p = out_dir / "work_log.md"
            atomic_write_text(p, "\n".join(log_lines).rstrip() + "\n", encoding="utf-8")
            written["log"] = str(p)

        if "html" in fmt_list:
            payload = self._build_workbench_payload()
            html_text = _render_offline_workbench_html(payload)
            p = out_dir / "workbench.html"
            atomic_write_text(p, html_text, encoding="utf-8")
            written["html"] = str(p)

        if "json" in fmt_list:
            bundle: Dict[str, Any] = {
                "exported_at": export_ts,
                "tool_version": __version__,
                "schema_version": SCHEMA_VERSION,
                "bridge_schema_version": BRIDGE_SCHEMA_VERSION,
                "registry": reg,
                "scan_summary": scan_res["summary"],
                "history": events,
            }
            if self._last_bridge_meta is not None:
                bundle["bridge_meta"] = self._last_bridge_meta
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
        description=f"轻量离线本地项目记录与文件版本管理工具（v{__version__}：零依赖、JSON CLI、原文件不搬家、工作日志/阶段摘要/离线视图）",
    )
    p.add_argument(
        "--root",
        default=None,
        help="受管项目根目录（可设环境变量 RECMAN_ROOT，或在已初始化子目录内自动发现；可置于子命令前或后）",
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

    sp = sub.add_parser(
        "status",
        parents=[common],
        help="一秒只读概览：上次做到哪、待办下一步、磁盘变更、待复核标记与 1-3 条下一步建议（免建账本也可运行）",
    )
    sp.add_argument("--ignore", action="append", default=[], help="附加忽略通配符（可重复）")
    sp.add_argument("--limit", type=int, default=5, help="最多显示多少条待办下一步（默认 5）")

    sp = sub.add_parser(
        "checkup",
        parents=[common],
        help="一键日常只读体检：账本校验 + SHA-256 漂移/重复扫描 + AGENTS.md/CLAUDE.md/项目说明.md 显式引用核对（免建账本也可运行）",
    )
    sp.add_argument("--docs", action="append", default=[], help="显式指定待核对说明文档（可重复；省略则自动发现 AGENTS.md/CLAUDE.md/项目说明.md）")
    sp.add_argument("--no-docs", action="store_true", help="跳过说明文档引用核对，仅执行账本校验与磁盘扫描")
    sp.add_argument("--ignore", action="append", default=[], help="附加忽略通配符（可重复）")
    sp.add_argument("--include-unlisted", action="store_true", help="额外列出未被说明文档显式提及的磁盘文件（默认关闭以避免噪音）")

    sp = sub.add_parser(
        "baseline-draft",
        parents=[common],
        help="为已有项目目录生成可审核的起始基线草稿 CSV/Markdown（支持 --scope 范围授权与原生格式元数据只读提取，不猜替代链）",
    )
    sp.add_argument("--out", default=None, help="草稿 CSV 输出路径（建议放在 --root 之外；省略则仅预览）")
    sp.add_argument("--md-out", default=None, help="可选：同步输出人类可读的 Markdown 审核清单（建议放在 --root 之外）")
    sp.add_argument("--scope", action="append", default=[], help="仅索引显式授权的子目录或路径前缀（可重复）")
    sp.add_argument("--ignore", action="append", default=[], help="附加忽略通配符（可重复）")
    sp.add_argument("--include-docs", action="store_true", help="将 AGENTS.md / CLAUDE.md / 项目说明.md 也纳入草稿（默认排除）")
    sp.add_argument("--allow-inside-root", action="store_true", help="允许将草稿文件写入 --root 内（默认禁止）")
    sp.add_argument("--dry-run", action="store_true", help="仅预览草稿行与统计，不写入任何文件")

    sp = sub.add_parser(
        "log",
        parents=[common],
        help="低摩擦项目工作日志：记录做了什么/为什么/改了哪些文件/下一步（支持 --attach-changed 只读自动附着变更，默认草稿态）",
    )
    sp.add_argument("what_pos", nargs="?", default=None, help="可选快捷写法：直接填写做了什么（等同 --what）")
    sp.add_argument("--what", default=None, help="今天做了什么（简明一句话；支持位置参数或 -i 交互输入）")
    sp.add_argument("--why", default="", help="为什么这么做 / 关键判断依据")
    sp.add_argument("--next", dest="next_step", default="", help="下一步计划或待办事项")
    sp.add_argument("--date", default=None, help="日志日期 (YYYY-MM-DD，省略则用宿主系统当天日期)")
    sp.add_argument("--kind", choices=list(VALID_LOG_KINDS), default="note", help="日志类型（默认 note；支持 dev/writing/design/study/decision/meeting/review/release 等）")
    sp.add_argument("--files", action="append", default=[], help="显式关联的文件ID或相对路径（可重复）")
    sp.add_argument("--attach-changed", action="store_true", help="只读扫描 SHA-256 变更：已登记修改自动打新修订，新文件自动登记为草稿(draft)并关联本条日志")
    sp.add_argument("--scope", action="append", default=[], help="配合 --attach-changed：仅附着显式授权子目录/路径前缀内的变更（可重复）")
    sp.add_argument("--include-docs", action="store_true", help="配合 --attach-changed：连同 AGENTS.md/CLAUDE.md/项目说明.md 的新建一并附着（默认跳过）")
    sp.add_argument("--stage", choices=list(VALID_STAGES), default="draft", help="自动登记新文件时的阶段标签（默认 draft，防草稿误当正式定稿）")
    sp.add_argument("--tag", "--cite", dest="cite", action="append", default=[], help="关联主题标签或参考键（--cite 为兼容别名，可重复）")
    sp.add_argument("--ref", "--evidence", dest="evidence", action="append", default=[], help="关联交付物/任务/证据编号（--evidence 为兼容别名，可重复）")
    sp.add_argument("--entry-key", default=None, help="可选外部幂等键（供 Agent 安全重试避免重复写入）")
    sp.add_argument("--ignore", action="append", default=[], help="配合 --attach-changed 的附加忽略通配符（可重复）")
    sp.add_argument("-i", "--interactive", action="store_true", help="面向新手的4步问答引导记录模式（仅限终端交互使用）")
    sp.add_argument("--dry-run", action="store_true", help="仅预演本次日志将附着/修订哪些文件，不写入账本")
    sp.add_argument("--idempotent", action="store_true", help="若同 entry_key（或完全相同的日志）已存在，返回 ok=true, changed=false")

    sp = sub.add_parser("logs", parents=[common], help="按日期/类型/文件/关键词检索项目工作日志")
    sp.add_argument("--since", default=None, help="起始日期 (YYYY-MM-DD)")
    sp.add_argument("--until", default=None, help="截止日期 (YYYY-MM-DD)")
    sp.add_argument("--kind", choices=list(VALID_LOG_KINDS), default=None, help="按日志类型过滤")
    sp.add_argument("--file", dest="target_file", default=None, help="按关联的 file_id 或相对路径过滤")
    sp.add_argument("--query", default=None, help="全文关键词搜索（含 what/why/next/关联文件）")
    sp.add_argument("--limit", type=int, default=20, help="最多返回条数（默认 20；0 表示不限）")

    sp = sub.add_parser("promote", parents=[common], help="将草稿文件显式定稿为 official 或 milestone（若存在因修改而暂挂的旧标记/证据则一步恢复；不改原件）")
    sp.add_argument("target", help="文件ID（如 REC-0001）或相对路径")
    sp.add_argument("--stage", choices=list(VALID_STAGES), default="official", help="目标阶段：official / milestone / draft（默认 official）")
    sp.add_argument("--ver", default=None, dest="ver", help="可选：同步指定定稿版本号（如 v1.0）")
    sp.add_argument("--note", default=None, help="可选：更新定稿备注")
    sp.add_argument("--drop-pending-refs", "--drop-pending-evidence", dest="drop_pending_evidence", action="store_true", help="定稿时清空而不恢复之前暂挂的旧标记/证据ID")
    sp.add_argument("--idempotent", action="store_true", help="若已处于目标阶段且无其他变更，返回 ok=true, changed=false")

    sp = sub.add_parser("digest", parents=[common], help="生成周期精确的阶段摘要与交接 Markdown（含进展/原因/正式产出/草稿/下一步/健康体检）")
    sp.add_argument("--since", default=None, help="起始日期 (YYYY-MM-DD)")
    sp.add_argument("--until", default=None, help="截止日期 (YYYY-MM-DD)")
    sp.add_argument("--days", type=int, default=7, help="未指定 --since/--until 时的回看天数（默认 7 天，锚定最近记录日期）")
    sp.add_argument("--all", dest="include_all", action="store_true", help="汇总全部历史周期而非仅最近 N 天")
    sp.add_argument("--scope", action="append", default=[], help="仅汇总指定子目录/路径前缀内的记录与日志（可重复）")
    sp.add_argument("--out", "--md-out", dest="out", default=None, help="可选：将阶段摘要 Markdown 写入外部文件（省略则直接输出）")
    sp.add_argument("--allow-inside-root", action="store_true", help="允许将摘要文件写入 --root 内（默认禁止）")

    sp = sub.add_parser("view", parents=[common], help="生成零依赖、完全离线的单文件双语交互工作台 HTML（免装环境、浏览器双击即可搜索/看时间线/复制摘要）")
    sp.add_argument("--out", required=True, help="输出 HTML 路径（建议放在 --root 之外，如 ../recman_workbench.html）")
    sp.add_argument("--title", default=None, help="可选：自定义页面标题")
    sp.add_argument("--allow-inside-root", action="store_true", help="允许将 HTML 写入 --root 内（默认禁止）")

    sp = sub.add_parser("init", parents=[common], help="初始化项目登记账本")
    sp.add_argument("--label", default=None, help="项目/资料集显示名称")
    sp.add_argument("--idempotent", action="store_true", help="若账本已存在且健康，返回 ok=true, changed=false")

    sp = sub.add_parser("scan", parents=[common], help="只读扫描目录并列出变更/移动/重复/未登记新文件")
    sp.add_argument("--ignore", action="append", default=[], help="附加忽略通配符（可重复）")
    sp.add_argument("--all-untracked", action="store_true", help="显示全部未登记文件（默认最多显示前20条）")

    sp = sub.add_parser("duplicates", parents=[common], help="仅显示重复内容文件组")
    sp.add_argument("--ignore", action="append", default=[], help="附加忽略通配符")

    sp = sub.add_parser("register", parents=[common], help="主动登记一个本地文件（日期默认系统当天，版本默认 v1.0，阶段默认 official）")
    sp.add_argument("path", help="相对 --root 的文件路径")
    sp.add_argument("--title", required=True, help="文件登记标题")
    sp.add_argument("--date", default=None, help="登记日期 (YYYY-MM-DD，省略则用宿主系统当天日期)")
    sp.add_argument("--ver", default=None, dest="ver", help="版本号（默认 v1.0）")
    sp.add_argument("--category", default="general", help="文件类别（如 code/doc/design/study/draft/table/figure/media 等）")
    sp.add_argument("--stage", choices=list(VALID_STAGES), default="official", help="文件阶段（draft/official/milestone，默认 official）")
    sp.add_argument("--note", default="", help="变更或用途备注")
    sp.add_argument("--file-id", default=None, help="自定义文件ID（省略则自动生成 REC-0001）")
    sp.add_argument("--tag", "--cite", dest="cite", action="append", default=[], help="关联主题标签或参考键（--cite 为兼容别名，可多次指定）")
    sp.add_argument("--ref", "--evidence", dest="evidence", action="append", default=[], help="关联交付物/任务/证据编号（--evidence 为兼容别名，可多次指定）")
    sp.add_argument("--supersedes", default=None, help="声明本文件替代哪个旧 file_id 或路径")
    sp.add_argument("--allow-duplicate", action="store_true", help="允许登记与已有条目内容指纹相同的副本")
    sp.add_argument("--idempotent", action="store_true", help="若同路径已登记且内容与参数一致，返回 ok=true, changed=false")

    sp = sub.add_parser("register-batch", parents=[common], help="从 CSV 模板或 baseline-draft 草稿原子批量登记")
    sp.add_argument("csv_file", help="CSV 路径（需含 rel_path,title,record_date,version 列）")
    sp.add_argument("--allow-duplicate", action="store_true", help="允许内容指纹重复")
    sp.add_argument("--accept-reviewed", action="store_true", help="确认草稿中 needs_review=true 的行已完成人工/AI审核并允许提交")
    sp.add_argument("--dry-run", action="store_true", help="仅预演校验全部行，不写入账本")

    sp = sub.add_parser("show", parents=[common], help="查看单条记录的完整详情、阶段、实时同步状态、修订时间线与替代谱系")
    sp.add_argument("target", help="文件ID（如 REC-0001）或相对路径")

    sp = sub.add_parser("revise", parents=[common], help="当已登记文件内容更新后，记录新版本快照（正式版内容变动默认自动降回 draft 并暂挂旧标记/证据，除非显式指定 --stage official/milestone）")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--ver", required=True, dest="ver", help="新版本号")
    sp.add_argument("--date", default=None, help="修订日期 (YYYY-MM-DD，默认系统当天)")
    sp.add_argument("--note", default="", help="修订说明")
    sp.add_argument("--title", default=None, help="可选：同步更新标题")
    sp.add_argument("--stage", choices=list(VALID_STAGES), default=None, help="可选：显式指定修订后的阶段（省略时正式版内容变动自动降回 draft 并暂挂旧标记/证据）")
    sp.add_argument("--force-same-hash", action="store_true", help="允许内容未变时仍打新版本快照")
    sp.add_argument("--idempotent", action="store_true", help="若当前版本与磁盘指纹已匹配，返回 ok=true, changed=false")

    sp = sub.add_parser("update", parents=[common], help="更新已登记条目的元数据（同步最新修订快照，杜绝空事务）")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--title", default=None)
    sp.add_argument("--date", default=None)
    sp.add_argument("--ver", default=None, dest="ver")
    sp.add_argument("--category", default=None)
    sp.add_argument("--stage", choices=list(VALID_STAGES), default=None)
    sp.add_argument("--note", default=None)
    sp.add_argument("--supersedes", default=None)
    sp.add_argument("--clear-supersedes", action="store_true")
    sp.add_argument("--idempotent", action="store_true", help="若字段值均未变化，返回 ok=true, changed=false")

    sp = sub.add_parser("relocate", parents=[common], help="登记文件改名或移动后的新路径（保留 file_id 与引用关联）")
    sp.add_argument("target", help="文件ID 或旧相对路径")
    sp.add_argument("new_path", help="新的相对路径")
    sp.add_argument("--accept-hash-change", action="store_true", help="若移动同时修改了内容，允许一并更新指纹")
    sp.add_argument("--idempotent", action="store_true", help="若记录已位于 new_path 且指纹匹配，返回 ok=true, changed=false")

    sp = sub.add_parser("link", parents=[common], help="为文件添加主题标签或交付物/任务/证据编号关联")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--tag", "--cite", dest="cite", action="append", default=[])
    sp.add_argument("--ref", "--evidence", dest="evidence", action="append", default=[])
    sp.add_argument("--idempotent", action="store_true", help="若关联均已存在，返回 ok=true, changed=false")

    sp = sub.add_parser("unlink", parents=[common], help="从文件移除主题标签或交付物/任务/证据编号关联")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--tag", "--cite", dest="cite", action="append", default=[])
    sp.add_argument("--ref", "--evidence", dest="evidence", action="append", default=[])
    sp.add_argument("--idempotent", action="store_true", help="若关联均已不存在，返回 ok=true, changed=false")

    sp = sub.add_parser("archive", parents=[common], help="软归档条目（不删除历史，不改动本地文件）")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--idempotent", action="store_true", help="若已归档，返回 ok=true, changed=false")

    sp = sub.add_parser("restore", parents=[common], help="将已归档条目恢复为 active")
    sp.add_argument("target", help="文件ID 或相对路径")
    sp.add_argument("--idempotent", action="store_true", help="若已处于 active，返回 ok=true, changed=false")

    sp = sub.add_parser("list", parents=[common], help="列出已登记条目（含阶段标签与已被新版替代提示）")
    sp.add_argument("--status", choices=["all", "active", "archived"], default="all")
    sp.add_argument("--stage", choices=["all", "draft", "official", "milestone"], default="all")
    sp.add_argument("--category", default=None)

    sp = sub.add_parser("lookup", parents=[common], help="按关键词/文件ID/标签/关联编号/路径/指纹前缀反查（同时匹配文件记录与工作日志）")
    sp.add_argument("query_pos", nargs="?", default=None, help="可选快捷模糊查询词（等同 --query）")
    sp.add_argument("--id", dest="file_id", default=None)
    sp.add_argument("--tag", "--cite", dest="cite", default=None)
    sp.add_argument("--ref", "--evidence", dest="evidence", default=None)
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

    sp = sub.add_parser("export", parents=[common], help="导出清单CSV、关联桥接表CSV、Markdown履历、可读日志台账、离线HTML工作台与JSON备份包")
    sp.add_argument("--out-dir", required=True, help="导出目录（建议放在受管目录之外）")
    sp.add_argument("--formats", default="all", help="逗号分隔: csv,bridge,md,json,log,html 或 all")
    sp.add_argument("--scope-label", "--manuscript-scope", dest="manuscript_scope", default=None, help="可选：标注本次桥接导出所属交付/项目作用域（如 release-v2 或 paper-1）")
    sp.add_argument("--ref-only", "--evidence-only", dest="evidence_only", action="store_true", help="桥接表仅导出挂接了关联编号/evidence_id 的条目")
    sp.add_argument("--official-only", action="store_true", help="桥接表仅导出已定稿(official/milestone)条目，过滤未定稿草稿(draft)")
    sp.add_argument("--ref-filter", "--evidence-filter", dest="evidence_filter", action="append", default=[], help="仅导出关联编号/evidence_id 匹配指定ID或前缀的桥接行（可重复）")
    sp.add_argument("--from-ledger", default=None, help="可选科研桥接：按外部 evidence_ledger.csv (source_ref) 自动反筛关联桥接行（兼容 PaperRigor）")
    sp.add_argument("--utf8-bom", action="store_true", help="CSV使用UTF-8-BOM以便Excel直接打开")
    sp.add_argument("--no-csv-escape", action="store_true", help="关闭CSV公式前缀转义")
    sp.add_argument("--allow-inside-root", action="store_true", help="允许导出到受管目录内（默认禁止）")

    sp = sub.add_parser("restore-backup", parents=[common], help="从导出的 bundle.json 备份包完整恢复账本与操作履历")
    sp.add_argument("bundle_file", help="导出的 bundle.json 路径")
    sp.add_argument("--force", action="store_true", help="允许覆盖目标状态目录中已有的账本")
    sp.add_argument("--idempotent", action="store_true", help="若目标目录已与该备份包一致，返回 ok=true, changed=false")
    sp.add_argument("--dry-run", action="store_true", help="仅校验备份包完整性，不写入状态目录")

    sub.add_parser("verify", parents=[common], help="校验 registry.json 与 history.jsonl 一致性并给出结构化修复建议")
    sp = sub.add_parser("rebuild", parents=[common], help="从 history.jsonl 重建损坏的 registry.json（保留自定义标签与工作日志）")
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
                print(
                    f"recman v{__version__} (api_version={API_VERSION}, "
                    f"schema_version={SCHEMA_VERSION}, bridge_schema_version={BRIDGE_SCHEMA_VERSION})"
                )
                print("Commands:", ", ".join(spec["commands"].keys()))
                print("Tip: run `recman schema --json` for full machine-readable contract.")
            return 0

        root_path, state_dir = discover_root_and_state(args.root, args.state_dir, args.cmd)
        ledger = RecordLedger(root_path, state_dir=state_dir, lock_timeout=args.lock_timeout)

        if args.cmd == "status":
            res = ledger.project_status(
                extra_ignores=args.ignore,
                limit=args.limit,
            )
            if wants_json:
                emit_json_success("status", res, changed=False)
            else:
                sm = res["summary"]
                init_tag = "已建账本" if res["ledger_initialized"] else "未初始化(零侵入预览)"
                print(
                    f"[STATUS:{res['overall_status'].upper()}] {res['root_label']} ({res['root']}) | {init_tag}"
                )
                print(
                    f"  [概览] 磁盘文件: {sm['total_disk_files']} | 正式/里程碑: {sm['official_and_milestone_records']} | "
                    f"草稿: {sm['draft_records']} | 日志: {sm['work_logs']} | "
                    f"磁盘变更: {sm['modified_on_disk']} | 疑似移动: {sm['moved_on_disk']} | "
                    f"未登记: {sm['untracked_files']} | 待复核标记: {sm['pending_reconfirmations']}"
                )
                latest = res.get("latest_log")
                if latest:
                    print(
                        f"  [最近记录] [{latest['entry_date']}] {latest['log_id']} [{latest['kind']}] {latest['what']}"
                    )
                if res.get("open_next_steps"):
                    print("  [待办下一步]")
                    for ns in res["open_next_steps"]:
                        print(f"    - [{ns['entry_date']} {ns['log_id']}] {ns['next_step']}")
                if res.get("pending_reconfirmations"):
                    for pr in res["pending_reconfirmations"]:
                        print(
                            f"  [待复核] {pr['file_id']} `{pr['rel_path']}` 暂挂 {pr['pending_evidence_ids']} "
                            f"-> {pr['reconfirm_command']}"
                        )
                if res.get("next_commands"):
                    print("  [建议下一步]")
                    for nc in res["next_commands"]:
                        print(f"    - {nc['reason']}: {nc['command']}")

        elif args.cmd == "checkup":
            res = ledger.checkup(
                docs=args.docs if args.docs else None,
                check_docs=not args.no_docs,
                extra_ignores=args.ignore,
                include_unlisted=args.include_unlisted,
            )
            if wants_json:
                emit_json_success("checkup", res, changed=False)
            else:
                s = res["scan_summary"]
                da = res["doc_audit"]
                ds = da["summary"]
                ledger_tag = "已建账本" if res["ledger_initialized"] else "零账本只读模式"
                print(
                    f"[CHECKUP:{res['overall_status'].upper()}] 根目录: {res['root']} | {ledger_tag} | "
                    f"问题总数: {res['issue_count']}"
                )
                if not res["ledger_integrity"].get("ok", True):
                    print(f"  [账本异常] {res['ledger_integrity'].get('message')}")
                print(
                    f"  [磁盘] 文件: {s['ok'] + s['modified'] + s['moved'] + s['untracked'] + s['moved_candidates']} | "
                    f"变更: {s['modified']} | 疑似移动: {s['moved']} | 缺失: {s['missing']} | 重复组: {s['duplicate_groups']}"
                )
                print(
                    f"  [文档] 已检: {ds['docs_scanned']} 份 | 显式引用: {ds['explicit_references_checked']} | "
                    f"断链: {ds['broken_doc_references']} | 变更: {ds['modified_doc_references']} | "
                    f"旧版引用: {ds['superseded_doc_references']} | 重复引用: {ds['duplicate_doc_references']}"
                )
                for br in da["broken_doc_references"]:
                    hint = f" -> 疑似候选: {', '.join(br['moved_candidate_paths'])}" if br["moved_candidate_paths"] else ""
                    print(f"    [文档断链] {br['doc_path']}:{br['line']} `{br['raw_ref']}`{hint}")
                for mr in da["modified_doc_references"]:
                    print(
                        f"    [文档引用已改] {mr['doc_path']}:{mr['line']} `{mr['resolved_path']}` "
                        f"({mr['file_id']} {mr['recorded_sha256_12']} -> {mr['disk_sha256_12']})"
                    )
                for sr in da["superseded_doc_references"]:
                    repl = f" -> 新版: {', '.join(sr['replacement_paths'])}" if sr["replacement_paths"] else ""
                    print(
                        f"    [文档引旧版] {sr['doc_path']}:{sr['line']} `{sr['resolved_path']}` "
                        f"({sr['file_id']} {sr['record_status']}{repl})"
                    )
                for dr in da["duplicate_doc_references"]:
                    print(
                        f"    [文档引重复] {dr['doc_path']}:{dr['line']} `{dr['resolved_path']}` "
                        f"({dr['sha256_12']}) 副本: {', '.join(dr['duplicate_paths'])}"
                    )
                for pr in res.get("pending_evidence_reconfirmations") or []:
                    prev_s = (
                        f"（上次已核定 {pr['last_approved_version']} {pr['last_approved_sha256_12']}）"
                        if pr.get("last_approved_sha256_12")
                        else ""
                    )
                    print(
                        f"  [待复核证据] {pr['file_id']} `{pr['rel_path']}` [{pr['stage']} {pr['current_version']} "
                        f"{pr['current_sha256_12']}]{prev_s} 暂挂: {', '.join(pr['pending_evidence_ids'])}"
                    )
                for act in res["recommended_actions"]:
                    cmd_part = f" | 建议命令: {act['suggested_command']}" if act.get("suggested_command") else ""
                    print(f"  [建议:{act['priority']}] {act['message']}{cmd_part}")
                if args.include_unlisted and da["unlisted_files"]:
                    print(f"  [未提及文件 ({len(da['unlisted_files'])})]: {', '.join(da['unlisted_files'][:20])}")

        elif args.cmd == "baseline-draft":
            res = ledger.baseline_draft(
                out_path=Path(args.out) if args.out else None,
                md_out_path=Path(args.md_out) if args.md_out else None,
                scopes=args.scope if args.scope else None,
                extra_ignores=args.ignore,
                include_docs=args.include_docs,
                allow_inside_root=args.allow_inside_root,
                dry_run=args.dry_run,
            )
            if wants_json:
                emit_json_success("baseline-draft", res, changed=False)
            else:
                s = res["summary"]
                mode_parts = []
                if res["out_file"]:
                    mode_parts.append(f"CSV={res['out_file']}")
                if res["md_out_file"]:
                    mode_parts.append(f"MD={res['md_out_file']}")
                mode_tag = "DRY-RUN 预览" if res["dry_run"] else f"已写入 {' | '.join(mode_parts)}"
                scope_s = f" | 范围={','.join(res['scopes_applied'])}" if res["scopes_applied"] else ""
                print(
                    f"[BASELINE-DRAFT] {mode_tag}{scope_s} | 磁盘文件: {s['total_disk_files']} | "
                    f"待登记: {s['to_register']} (正式:{s['official_stage_count']}/草稿:{s['draft_stage_count']}) | "
                    f"折叠重复: {s['skip_duplicate']} | 待核对(needs_review): {s['needs_review']} | 原生元数据提取: {s['metadata_enriched_count']}"
                )
                for row in res["rows"][:25]:
                    flag = " [需核对]" if row["needs_review"] == "true" else ""
                    dup_s = f" (duplicate_of={row['duplicate_of']})" if row["duplicate_of"] else ""
                    print(
                        f"  [{row['draft_action']}|{row['stage']}] {row['rel_path']} | date={row['record_date']}({row['date_source']}) "
                        f"| ver={row['version']} | cat={row['category']}{flag}{dup_s}"
                    )
                if len(res["rows"]) > 25:
                    print(f"  ... 其余 {len(res['rows']) - 25} 行（使用 --out 导出或 --json 查看完整预览）")
                print(f"[说明] {res['honesty_boundary']}")

        elif args.cmd == "log":
            eff_what = args.what if args.what is not None else args.what_pos
            eff_why = args.why
            eff_next = args.next_step
            eff_attach = args.attach_changed
            eff_kind = args.kind
            if args.interactive:
                if wants_json:
                    raise RecmanError(
                        "`--interactive` 问答引导模式仅适用于人类终端，不能与 `--json` 合用；请改用 `--what` 参数",
                        code="VALIDATION_ERROR",
                        exit_code=1,
                    )
                print("=== recman 项目工作日志引导记录（原件严格只读，直接回车可跳过可选项） ===")
                if not eff_what:
                    eff_what = input("1/4 今天做了什么（必填）: ").strip()
                if not eff_why:
                    eff_why = input("2/4 为什么这么做 / 关键判断依据（可选）: ").strip()
                if not eff_next:
                    eff_next = input("3/4 下一步计划（可选）: ").strip()
                if not eff_attach:
                    ans = input("4/4 自动附着目录内变更/新建文件为草稿? [Y/n]: ").strip().lower()
                    eff_attach = ans in ("", "y", "yes", "是")
            if not eff_what or not eff_what.strip():
                raise RecmanError(
                    "请提供工作内容（`recman log --what \"...\"` 或 `recman log \"...\"` 或 `recman log -i`）",
                    code="VALIDATION_ERROR",
                    exit_code=1,
                )
            res, ev, changed = ledger.record_work_log(
                what=eff_what,
                why=eff_why,
                next_step=eff_next,
                entry_date=args.date,
                kind=eff_kind,
                files=args.files,
                attach_changed=eff_attach,
                scopes=args.scope if args.scope else None,
                include_docs=args.include_docs,
                stage=args.stage,
                cite_keys=args.cite,
                evidence_ids=args.evidence,
                entry_key=args.entry_key,
                extra_ignores=args.ignore,
                dry_run=args.dry_run,
                idempotent=args.idempotent,
            )
            if wants_json:
                emit_json_success("log", res, changed=changed)
            else:
                ent = res["entry"]
                tag = "DRY-RUN 预览" if res["dry_run"] else f"已记录 {ent['log_id']} (tx={res['tx_id'] or 'NOOP'})"
                print(f"[LOG] {tag} | {ent['entry_date']} [{ent['kind']}] {ent['what']}")
                if ent.get("why"):
                    print(f"  原因: {ent['why']}")
                if ent.get("next_step"):
                    print(f"  下一步: {ent['next_step']}")
                if res["attached_new"]:
                    print(
                        "  自动登记新草稿: "
                        + ", ".join(f"{x['file_id']}:{x['rel_path']} [{x['stage']}]" for x in res["attached_new"])
                    )
                if res["revised_modified"]:
                    print(
                        "  自动记录修订: "
                        + ", ".join(
                            f"{x['file_id']}:{x['rel_path']} ({x['old_version']}->{x['new_version']}, {x.get('stage', '')})"
                            for x in res["revised_modified"]
                        )
                    )
                for dm in res.get("demoted_official_revisions") or []:
                    ev_s = (
                        f"，已暂挂旧证据 {dm['suspended_evidence_ids']}"
                        if dm.get("suspended_evidence_ids")
                        else ""
                    )
                    print(
                        f"  [保护] {dm['file_id']}:{dm['rel_path']} 由 {dm['old_stage']} 自动降回 draft{ev_s}；"
                        f"复核后定稿: {dm['reconfirm_command']}"
                    )
                if res["skipped_duplicates"]:
                    print(f"  跳过重复副本: {len(res['skipped_duplicates'])} 个（已复用原 file_id）")
                if res["moved_detected"]:
                    print(f"  [提示] 检测到 {len(res['moved_detected'])} 个疑似移动文件，请确认后用 relocate 更新路径")

        elif args.cmd == "logs":
            entries = ledger.list_work_logs(
                since=args.since,
                until=args.until,
                kind=args.kind,
                target_file=args.target_file,
                query=args.query,
                limit=args.limit,
            )
            if wants_json:
                emit_json_success("logs", {"count": len(entries), "entries": entries}, changed=False)
            else:
                print(f"工作日志条数: {len(entries)}")
                for ent in entries:
                    print(f"  [{ent['entry_date']}] {ent['log_id']} [{ent['kind']}] {ent['what']}")
                    if ent.get("why"):
                        print(f"    原因: {ent['why']}")
                    if ent.get("linked_files"):
                        fl = "; ".join(
                            _format_linked_file_label(lf, markdown=False)
                            for lf in ent["linked_files"]
                        )
                        print(f"    文件: {fl}")
                    if ent.get("next_step"):
                        print(f"    下一步: {ent['next_step']}")

        elif args.cmd == "promote":
            rec, ev, changed = ledger.promote(
                target=args.target,
                stage=args.stage,
                version=args.ver,
                note=args.note,
                drop_pending_evidence=args.drop_pending_evidence,
                idempotent=args.idempotent,
            )
            pmeta = getattr(ledger, "_last_promote_meta", None) or {
                "restored_evidence_ids": [],
                "dropped_evidence_ids": [],
                "suspended_evidence_ids": [],
            }
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "stage": rec["stage"],
                "version": rec["version"],
                "rel_path": rec["rel_path"],
                "restored_evidence_ids": pmeta["restored_evidence_ids"],
                "dropped_evidence_ids": pmeta["dropped_evidence_ids"],
                "suspended_evidence_ids": pmeta["suspended_evidence_ids"],
                "record": rec,
            }
            if wants_json:
                emit_json_success("promote", out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd == "digest":
            res = ledger.generate_digest(
                since=args.since,
                until=args.until,
                days=args.days,
                include_all=args.include_all,
                scopes=args.scope if args.scope else None,
                out_path=Path(args.out) if args.out else None,
                allow_inside_root=args.allow_inside_root,
            )
            if wants_json:
                emit_json_success("digest", res, changed=False)
            else:
                print(res["markdown"], end="")
                if res["out_file"]:
                    print(f"\n[已保存进度摘要] {res['out_file']}", file=sys.stderr)

        elif args.cmd == "view":
            res = ledger.generate_workbench_html(
                out_path=Path(args.out),
                title=args.title,
                allow_inside_root=args.allow_inside_root,
            )
            if wants_json:
                emit_json_success("view", res, changed=False)
            else:
                print_kv_human(res)
                print("提示：请直接在本地浏览器双击打开上述 HTML 文件（100% 离线，无需联网或启动服务）。")

        elif args.cmd == "init":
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
                stage=args.stage,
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
                "stage": rec["stage"],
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
                Path(args.csv_file),
                allow_duplicate=args.allow_duplicate,
                dry_run=args.dry_run,
                accept_reviewed=args.accept_reviewed,
            )
            skipped = getattr(ledger, "_last_batch_skipped", [])
            out = {
                "dry_run": args.dry_run,
                "tx_id": ev["tx_id"] if ev else None,
                "count": len(created),
                "skipped_count": len(skipped),
                "file_ids": [r["file_id"] for r in created],
            }
            if skipped:
                out["skipped_rows"] = skipped
            if wants_json:
                emit_json_success("register-batch", out, changed=changed)
            else:
                print_kv_human(out)

        elif args.cmd == "show":
            rec = ledger.show_record(args.target)
            if wants_json:
                emit_json_success("show", {"record": rec}, changed=False)
            else:
                print(f"=== {rec['file_id']} [{rec['status']} | 阶段:{rec['stage']} | 磁盘:{rec['sync_status']}] ===")
                if rec.get("superseded_by"):
                    print(f"[注意] 本版本已被新版替代: {', '.join(rec['superseded_by'])}")
                print(f"标题: {rec['title']}")
                print(f"路径: {rec['rel_path']}")
                print(f"当前版本: {rec['version']} | 日期: {rec['record_date']} | 分类: {rec['category']} | 阶段: {rec['stage']}")
                print(f"指纹: {rec['sha256'][:12]} ({rec['size_bytes']} B)")
                if rec.get("supersedes"):
                    print(f"替代旧版: {rec['supersedes']}")
                if rec.get("cite_keys"):
                    print(f"引文键: {', '.join(rec['cite_keys'])}")
                if rec.get("evidence_ids"):
                    print(f"证据槽位: {', '.join(rec['evidence_ids'])}")
                if rec.get("pending_evidence_ids"):
                    ap = rec.get("approved_snapshot") or {}
                    target_stage = ap.get("stage") if ap.get("stage") in ("official", "milestone") else "official"
                    print(
                        f"[待复核证据] {', '.join(rec['pending_evidence_ids'])} "
                        f"（核验后执行: recman promote {rec['file_id']} --stage {target_stage}）"
                    )
                if isinstance(rec.get("approved_snapshot"), dict) and rec["approved_snapshot"].get("sha256_12"):
                    ap = rec["approved_snapshot"]
                    ap_evs = f" | 证据: {', '.join(ap['evidence_ids'])}" if ap.get("evidence_ids") else ""
                    print(
                        f"上次已核定正式版: {ap.get('version')} [{ap.get('stage')}] "
                        f"sha256={ap.get('sha256_12')} ({ap.get('record_date')}){ap_evs}"
                    )
                if rec.get("note"):
                    print(f"备注: {rec['note']}")
                print(f"修订历史 ({len(rec.get('revisions', []))} 版):")
                for rv in rec.get("revisions", []):
                    note_s = f" | {rv['note']}" if rv.get("note") else ""
                    st_s = f" [{rv['stage']}]" if rv.get("stage") else ""
                    print(
                        f"  #{rv['rev_no']} {rv['version']}{st_s} ({rv['record_date']}) "
                        f"sha256={rv['sha256'][:12]} path={rv['rel_path']}{note_s}"
                    )

        elif args.cmd == "revise":
            rec, ev, changed = ledger.revise(
                target=args.target,
                version=args.ver,
                record_date=args.date,
                note=args.note,
                title=args.title,
                stage=args.stage,
                force_same_hash=args.force_same_hash,
                idempotent=args.idempotent,
            )
            rmeta = getattr(ledger, "_last_revise_meta", None) or {
                "demoted_from_stage": None,
                "suspended_evidence_ids": [],
                "reconfirm_command": None,
            }
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "version": rec["version"],
                "stage": rec["stage"],
                "sha256": rec["sha256"],
                "sha256_12": rec["sha256_12"],
                "demoted_from_stage": rmeta["demoted_from_stage"],
                "suspended_evidence_ids": rmeta["suspended_evidence_ids"],
                "reconfirm_command": rmeta["reconfirm_command"],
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
                stage=args.stage,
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
            rel_meta = getattr(ledger, "_last_relocate_meta", None) or {
                "demoted_from_stage": None,
                "suspended_evidence_ids": [],
                "reconfirm_command": None,
            }
            out = {
                "tx_id": ev["tx_id"] if ev else None,
                "file_id": rec["file_id"],
                "rel_path": rec["rel_path"],
                "stage": rec["stage"],
                "demoted_from_stage": rel_meta["demoted_from_stage"],
                "suspended_evidence_ids": rel_meta["suspended_evidence_ids"],
                "reconfirm_command": rel_meta["reconfirm_command"],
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
                "pending_evidence_ids": rec.get("pending_evidence_ids", []),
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
                if args.stage != "all" and (rec.get("stage") or "official") != args.stage:
                    continue
                if args.category and rec.get("category") != args.category:
                    continue
                items.append(decorate_record(rec, sup_map))
            if wants_json:
                emit_json_success("list", {"count": len(items), "records": items}, changed=False)
            else:
                for rec in items:
                    sup_tag = f" [已被 {','.join(rec['superseded_by'])} 替代]" if rec.get("superseded_by") else ""
                    pend_tag = (
                        f" [待复核证据:{','.join(rec['pending_evidence_ids'])}]"
                        if rec.get("pending_evidence_ids")
                        else ""
                    )
                    print(
                        f"{rec['file_id']} [{rec['status']}/{rec['stage']}] {rec['version']} ({rec['record_date']}) "
                        f"{rec['title']} -> {rec['rel_path']} ({rec['sha256'][:12]}){sup_tag}{pend_tag}"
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
            log_matches = ledger.lookup_logs(
                file_id=args.file_id,
                cite_key=args.cite,
                evidence_id=args.evidence,
                rel_path=args.path,
                hash_prefix=args.hash_prefix,
                query=eff_query,
            )
            if wants_json:
                emit_json_success(
                    "lookup",
                    {
                        "count": len(items),
                        "records": items,
                        "log_count": len(log_matches),
                        "log_matches": log_matches,
                    },
                    changed=False,
                )
            else:
                print(f"匹配文件条目: {len(items)} | 匹配工作日志: {len(log_matches)}")
                for rec in items:
                    sup_tag = f" [已被 {','.join(rec['superseded_by'])} 替代]" if rec.get("superseded_by") else ""
                    pend_tag = (
                        f" | pending_evidence={rec['pending_evidence_ids']}"
                        if rec.get("pending_evidence_ids")
                        else ""
                    )
                    mrev_tag = ""
                    if rec.get("matched_revisions"):
                        mrev_tag = " | matched_revs=" + ",".join(
                            f"#{rv['rev_no']}:{rv['version']}({rv['sha256_12']})" for rv in rec["matched_revisions"]
                        )
                    print(
                        f"  {rec['file_id']} [{rec['version']}/{rec['stage']}] {rec['title']} -> {rec['rel_path']} "
                        f"| cite={rec['cite_keys']} | evidence={rec['evidence_ids']}{pend_tag}{mrev_tag}{sup_tag}"
                    )
                for ent in log_matches:
                    print(f"  [LOG:{ent['log_id']}] {ent['entry_date']} [{ent['kind']}] {ent['what']}")
                    if ent.get("why"):
                        print(f"    原因: {ent['why']}")
                    if ent.get("linked_files"):
                        fl = "; ".join(
                            _format_linked_file_label(lf, markdown=False)
                            for lf in ent["linked_files"]
                        )
                        print(f"    文件: {fl}")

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
                SUPPORTED_EXPORT_FORMATS
                if args.formats.strip().lower() == "all"
                else tuple(x.strip().lower() for x in args.formats.split(",") if x.strip())
            )
            written = ledger.export_all(
                out_dir=Path(args.out_dir),
                formats=fmts,
                utf8_bom=args.utf8_bom,
                escape_csv_formulas=not args.no_csv_escape,
                allow_inside_root=args.allow_inside_root,
                manuscript_scope=args.manuscript_scope,
                evidence_only=args.evidence_only,
                evidence_filter=args.evidence_filter,
                from_ledger=Path(args.from_ledger) if args.from_ledger else None,
                official_only=args.official_only,
            )
            bridge_meta = getattr(ledger, "_last_bridge_meta", None)
            export_out: Dict[str, Any] = {"files": written}
            if bridge_meta is not None:
                export_out["bridge_meta"] = bridge_meta
            if wants_json:
                emit_json_success("export", export_out, changed=False)
            else:
                print_kv_human(written)
                if bridge_meta is not None:
                    scope_s = bridge_meta["manuscript_scope"] or "(unscoped)"
                    print(
                        f"bridge_meta: schema=v{bridge_meta['bridge_schema_version']} | scope={scope_s} | "
                        f"rows={bridge_meta['bridge_rows_exported']} | draft_skipped={bridge_meta['draft_rows_skipped']} | "
                        f"pending_evidence_held={bridge_meta['pending_evidence_rows_held']} | "
                        f"drifted={bridge_meta['drifted_active_rows']} | "
                        f"superseded_active={bridge_meta['superseded_active_rows']} | "
                        f"unpromoted_draft_warnings={len(bridge_meta['unpromoted_draft_evidence_warnings'])} | "
                        f"unmatched_ledger_refs={len(bridge_meta['unmatched_ledger_refs'])}"
                    )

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
