#!/usr/bin/env python3
"""
Release, installation, cross-platform, recovery, concurrency, and Agent contract
verification tests for Kralie/recman v1.0.0rc2.

Uses ONLY newly created fictional synthetic data in isolated temporary directories
and runs 100% offline.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

REPO_DIR = Path(__file__).resolve().parent.parent
RECMAN_PY = REPO_DIR / "recman.py"
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

import recman  # noqa: E402


def run_recman(
    args: List[str],
    root: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    cwd: Optional[Path] = None,
    as_json: bool = True,
    extra_env: Optional[Dict[str, str]] = None,
) -> Tuple[int, Optional[Dict[str, Any]], str, str]:
    env = os.environ.copy()
    env.pop("RECMAN_ROOT", None)
    env.pop("RECMAN_STATE_DIR", None)
    if root is not None:
        env["RECMAN_ROOT"] = str(root)
    if state_dir is not None:
        env["RECMAN_STATE_DIR"] = str(state_dir)
    if extra_env:
        env.update(extra_env)
    cmd = [sys.executable, str(RECMAN_PY), *args]
    if as_json and "--json" not in args:
        cmd.append("--json")
    proc = subprocess.run(cmd, env=env, cwd=str(cwd) if cwd else None, text=True, capture_output=True)
    parsed = json.loads(proc.stdout) if as_json else None
    return proc.returncode, parsed, proc.stdout, proc.stderr


class TestReleaseCrossPlatformAndAgent(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="recman_release_test_"))
        self.docs = self.tmp / "docs"
        self.state = self.tmp / "state"
        self.exports = self.tmp / "exports"
        self.docs.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_json_envelope_version_and_cli_syntax_error(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(RECMAN_PY), "--version"], text=True, capture_output=True, check=True
        )
        self.assertEqual(proc.stdout.strip(), f"recman {recman.__version__}")

        # Global --json BEFORE subcommand
        rc, sch, _, stderr = run_recman(["--json", "schema"], as_json=True)
        self.assertEqual(rc, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(sch["tool_version"], recman.__version__)
        self.assertTrue(sch["ok"] and not sch["changed"])

        # CLI argument error still returns valid JSON envelope on stdout with exit 2
        rc, bad, _, _ = run_recman(["register", "--unknown-flag-xyz"], self.docs, self.state)
        self.assertEqual(rc, 2)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"]["code"], "INVALID_ARGUMENTS")

    def test_dot_path_and_unicode_nfc_nfd_interoperability(self) -> None:
        # 1. Leading-dot directory path (.github/note.md) must NOT lose its leading dot
        dot_dir = self.docs / ".github"
        dot_dir.mkdir()
        (dot_dir / "note.md").write_text("# Dot-path fictional note\n", encoding="utf-8")

        run_recman(["init", "--label", "Dot-NFC"], self.docs, self.state)
        rc, r_dot, _, _ = run_recman(
            ["register", ".github/note.md", "--title", "Dot Path Note", "--date", "2026-12-20"],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 0)
        fid_dot = r_dot["data"]["file_id"]
        self.assertEqual(r_dot["data"]["rel_path"], ".github/note.md")

        # Resolve with './.github/note.md' and Windows-style '.github\note.md'
        for target_form in ("./.github/note.md", ".github\\note.md", ".github/note.md"):
            rc, sh, _, _ = run_recman(["show", target_form], self.docs, self.state)
            self.assertEqual(rc, 0, msg=f"Failed show for {target_form}")
            self.assertEqual(sh["data"]["record"]["file_id"], fid_dot)
            self.assertEqual(sh["data"]["record"]["sync_status"], "ok")

            rc, lk, _, _ = run_recman(["lookup", "--path", target_form], self.docs, self.state)
            self.assertEqual(rc, 0, msg=f"Failed lookup --path for {target_form}")
            self.assertEqual(lk["data"]["count"], 1)

        # 2. Simulate macOS APFS NFD filename on disk vs NFC path in ledger
        nfd_name = unicodedata.normalize("NFD", "café_report.md")
        nfc_name = unicodedata.normalize("NFC", "café_report.md")
        self.assertNotEqual(nfd_name, nfc_name)

        (self.docs / nfd_name).write_text("# Fictional Café Report\n", encoding="utf-8")
        rc, r_u, _, _ = run_recman(
            ["register", nfd_name, "--title", "Café Note", "--date", "2026-12-21"],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 0)
        fid_u = r_u["data"]["file_id"]

        # Modify stored rel_path in registry+history to NFC to simulate cross-OS sync (Linux NFC -> macOS NFD)
        reg_path = self.state / "registry.json"
        reg_obj = json.loads(reg_path.read_text(encoding="utf-8"))
        reg_obj["records"][fid_u]["rel_path"] = nfc_name
        reg_path.write_text(json.dumps(reg_obj, ensure_ascii=False, indent=2), encoding="utf-8")

        # Scan, show, and lookup with NFC/NFD must match cleanly without false missing/moved!
        rc, sc, _, _ = run_recman(["scan"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(sc["data"]["summary"]["missing"], 0)
        self.assertEqual(sc["data"]["summary"]["moved"], 0)
        self.assertEqual(sc["data"]["summary"]["ok"], 2)

        rc, sh_nfc, _, _ = run_recman(["show", nfc_name], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(sh_nfc["data"]["record"]["sync_status"], "ok")

        rc, sh_nfd, _, _ = run_recman(["show", nfd_name], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(sh_nfd["data"]["record"]["file_id"], fid_u)

        rc, lk_nfc, _, _ = run_recman(["lookup", "--path", nfc_name], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(lk_nfc["data"]["count"], 1)

    def test_blank_env_vars_do_not_break_parent_auto_discovery(self) -> None:
        sub = self.docs / "sub_a" / "sub_b"
        sub.mkdir(parents=True)
        (sub / "memo.md").write_text("# Sub memo\n", encoding="utf-8")

        # Initialize internal .recman inside docs
        rc, _, _, _ = run_recman(["init", "--label", "AutoDisc"], root=self.docs, state_dir=None)
        self.assertEqual(rc, 0)

        # Invoke from nested subdir with blank/whitespace RECMAN_ROOT & RECMAN_STATE_DIR
        rc, sc, _, _ = run_recman(
            ["scan"],
            root=None,
            state_dir=None,
            cwd=sub,
            extra_env={"RECMAN_ROOT": "   ", "RECMAN_STATE_DIR": ""},
        )
        self.assertEqual(rc, 0)
        self.assertEqual(Path(sc["data"]["root"]).resolve(), self.docs.resolve())
        self.assertEqual(sc["data"]["summary"]["untracked"], 1)

    def test_binary_corrupt_wal_verify_and_salvage(self) -> None:
        f1 = self.docs / "doc1.md"
        f1.write_text("# Binary WAL Recovery Test\n", encoding="utf-8")
        run_recman(["init", "--label", "WAL-Bin"], self.docs, self.state)
        run_recman(["register", "doc1.md", "--title", "Doc 1", "--date", "2026-12-20"], self.docs, self.state)

        # Append invalid UTF-8 + NUL binary garbage to history.jsonl
        corrupt_tail = b"\xff\xfe\x00\x80{\"partial_power_loss\": true\n"
        hist_path = self.state / "history.jsonl"
        original_plus_corrupt = hist_path.read_bytes() + corrupt_tail
        hist_path.write_bytes(original_plus_corrupt)

        # verify must NOT crash with UnicodeDecodeError; must return structured exit 5
        rc, ver, _, _ = run_recman(["verify"], self.docs, self.state)
        self.assertEqual(rc, 5)
        self.assertEqual(ver["error"]["code"], "HISTORY_CORRUPT")
        self.assertEqual(ver["error"]["recommended_action"], "rebuild --salvage")

        # Dry-run salvage
        rc, dry, _, _ = run_recman(["rebuild", "--salvage", "--dry-run"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertFalse(dry["changed"])
        self.assertEqual(dry["data"]["corrupt_lines_skipped"], 1)

        # Real salvage preserves exact raw corrupt bytes
        rc, reb, _, _ = run_recman(["rebuild", "--salvage"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertTrue(reb["changed"])
        self.assertEqual(reb["data"]["records_count"], 1)
        backup_file = Path(reb["data"]["corrupt_history_backup"])
        self.assertTrue(backup_file.is_file())
        self.assertEqual(backup_file.read_bytes(), original_plus_corrupt)

        rc, ver_ok, _, _ = run_recman(["verify"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(ver_ok["data"]["status"], "ok")

    def test_wal_lag_guard_and_restore_force_pre_overwrite_snapshot(self) -> None:
        f1 = self.docs / "a.md"
        f2 = self.docs / "b.md"
        f1.write_text("File A\n", encoding="utf-8")
        f2.write_text("File B\n", encoding="utf-8")

        run_recman(["init", "--label", "Snapshot-Test"], self.docs, self.state)
        run_recman(["register", "a.md", "--title", "Doc A", "--date", "2026-12-20"], self.docs, self.state)

        # Export earlier bundle (1 record)
        rc, exp, _, _ = run_recman(
            ["export", "--out-dir", str(self.exports), "--formats", "json"], self.docs, self.state
        )
        self.assertEqual(rc, 0)
        old_bundle = Path(exp["data"]["files"]["json"])

        # Add second record -> now ledger has 2 records
        run_recman(["register", "b.md", "--title", "Doc B", "--date", "2026-12-21"], self.docs, self.state)

        # Simulate WAL lag (registry has old last_tx_id) -> write must be blocked with exit 5
        reg_path = self.state / "registry.json"
        reg_snap = json.loads(reg_path.read_text(encoding="utf-8"))
        reg_snap["last_tx_id"] = "TX-0001"
        reg_path.write_text(json.dumps(reg_snap, ensure_ascii=False, indent=2), encoding="utf-8")
        rc, lag_err, _, _ = run_recman(["link", "REC-0001", "--cite", "LagTest"], self.docs, self.state)
        self.assertEqual(rc, 5)
        self.assertEqual(lag_err["error"]["code"], "LEDGER_OUT_OF_SYNC")
        rc, _, _, _ = run_recman(["rebuild"], self.docs, self.state)
        self.assertEqual(rc, 0)

        # Force-restore older 1-record bundle over existing 2-record ledger -> must snapshot existing state first!
        rc, dry, _, _ = run_recman(
            ["restore-backup", str(old_bundle), "--force", "--dry-run"], self.docs, self.state
        )
        self.assertEqual(rc, 0)
        self.assertTrue(dry["data"]["would_backup_existing"])

        rc, rst, _, _ = run_recman(
            ["restore-backup", str(old_bundle), "--force"], self.docs, self.state
        )
        self.assertEqual(rc, 0)
        self.assertEqual(rst["data"]["records_restored"], 1)
        prev_dir = Path(rst["data"]["previous_state_backup"])
        self.assertTrue((prev_dir / "registry.json").is_file())
        self.assertTrue((prev_dir / "history.jsonl").is_file())
        saved_prev_reg = json.loads((prev_dir / "registry.json").read_text(encoding="utf-8"))
        self.assertEqual(len(saved_prev_reg["records"]), 2)

    def test_concurrent_writes_serialized_and_lock_timeout(self) -> None:
        run_recman(["init", "--label", "Concurrency"], self.docs, self.state)
        n = 12
        for i in range(n):
            (self.docs / f"c_{i:02d}.md").write_text(f"Synthetic file {i}\n", encoding="utf-8")

        def _worker(idx: int) -> Tuple[int, Optional[Dict[str, Any]]]:
            rc, out, _, _ = run_recman(
                [
                    "register",
                    f"c_{idx:02d}.md",
                    "--title",
                    f"Concurrent {idx}",
                    "--date",
                    "2026-12-26",
                    "--lock-timeout",
                    "15",
                ],
                self.docs,
                self.state,
            )
            return rc, out

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(_worker, range(n)))

        for rc, out in results:
            self.assertEqual(rc, 0, msg=f"Concurrent worker failed: {out}")
            self.assertTrue(out["ok"])

        _, lst, _, _ = run_recman(["list"], self.docs, self.state)
        self.assertEqual(lst["data"]["count"], n)
        rc, ver, _, _ = run_recman(["verify"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(ver["data"]["status"], "ok")

        # Hold advisory lock in parent and verify child exits 6 (LOCK_TIMEOUT, retryable=True)
        ledger = recman.RecordLedger(self.docs, state_dir=self.state, lock_timeout=5.0)
        with ledger.acquire_lock():
            rc_t, err_t, _, _ = run_recman(
                ["update", "REC-0001", "--note", "Blocked", "--lock-timeout", "0.2"],
                self.docs,
                self.state,
            )
        self.assertEqual(rc_t, 6)
        self.assertEqual(err_t["error"]["code"], "LOCK_TIMEOUT")
        self.assertTrue(err_t["error"]["retryable"])

    def test_atomic_replace_retries_transient_permission_error(self) -> None:
        target = self.tmp / "retry_target.txt"
        real_replace = os.replace
        attempts = {"count": 0}

        def flaky_replace(src: str, dst: Any) -> None:
            attempts["count"] += 1
            if attempts["count"] <= 2:
                raise PermissionError("Simulated Windows AV handle")
            real_replace(src, dst)

        with mock.patch("os.replace", side_effect=flaky_replace):
            recman.atomic_write_text(target, "atomic ok\n")

        self.assertEqual(attempts["count"], 3)
        self.assertEqual(target.read_text(encoding="utf-8"), "atomic ok\n")
        leftovers = [p for p in self.tmp.iterdir() if p.name.startswith(".tmp_")]
        self.assertEqual(leftovers, [])

    def test_skill_docs_and_packaging_metadata_sync(self) -> None:
        rc, sch, _, _ = run_recman(["schema"], as_json=True)
        self.assertEqual(rc, 0)
        skill_text = (REPO_DIR / "SKILL.md").read_text(encoding="utf-8")
        for cmd_name in sch["data"]["commands"]:
            self.assertIn(cmd_name, skill_text, msg=f"Command '{cmd_name}' missing from SKILL.md")

        pyproject_text = (REPO_DIR / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn(f'version = "{recman.__version__}"', pyproject_text)
        self.assertIn("PolyForm-Noncommercial-1.0.0", pyproject_text)
        self.assertIn('name = "Kralie"', pyproject_text)

        for req_file in ("LICENSE", "LICENSE-DOCS", "THIRD_PARTY_NOTICES.md", "README.md", "README.zh-CN.md", "CHANGELOG.md"):
            self.assertTrue((REPO_DIR / req_file).is_file(), msg=f"Missing required release file: {req_file}")

    def test_offline_pip_install_entrypoint_and_module_mode(self) -> None:
        pkg_src = self.tmp / "pkg_src"
        shutil.copytree(
            REPO_DIR,
            pkg_src,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "build", "dist", "*.egg-info", ".git"),
        )
        install_prefix = self.tmp / "installed_prefix"
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--no-deps",
                "--no-build-isolation",
                "--prefix",
                str(install_prefix),
                str(pkg_src),
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, msg=f"Offline pip install failed:\n{proc.stdout}\n{proc.stderr}")

        # Locate console script (POSIX bin/recman or Windows Scripts/recman.exe)
        bin_dir = install_prefix / ("Scripts" if os.name == "nt" else "bin")
        exe_candidates = [bin_dir / "recman", bin_dir / "recman.exe"]
        recman_bin = next((p for p in exe_candidates if p.exists()), None)
        self.assertIsNotNone(recman_bin, msg=f"Console script not created in {bin_dir}")

        # Locate installed site-packages for PYTHONPATH
        site_dirs = list(install_prefix.rglob("site-packages"))
        self.assertTrue(site_dirs, msg="site-packages not found under install prefix")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(site_dirs[0])

        # 1. Test installed `recman --version` and `recman schema --json`
        p1 = subprocess.run([str(recman_bin), "--version"], env=env, text=True, capture_output=True, check=True)
        self.assertEqual(p1.stdout.strip(), f"recman {recman.__version__}")

        p2 = subprocess.run([str(recman_bin), "schema", "--json"], env=env, text=True, capture_output=True, check=True)
        sch = json.loads(p2.stdout)
        self.assertTrue(sch["ok"] and sch["tool_version"] == recman.__version__)

        # 2. Test `python -m recman --version`
        p3 = subprocess.run(
            [sys.executable, "-m", "recman", "--version"], env=env, text=True, capture_output=True, check=True
        )
        self.assertEqual(p3.stdout.strip(), f"recman {recman.__version__}")


if __name__ == "__main__":
    unittest.main()
