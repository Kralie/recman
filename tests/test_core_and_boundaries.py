#!/usr/bin/env python3
"""
Core functional, boundary, security, undo/redo, and legacy-compatibility tests
for recman v1.0.0rc2. Uses ONLY newly created fictional synthetic files in
isolated temporary directories.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_DIR = Path(__file__).resolve().parent.parent
RECMAN_PY = REPO_DIR / "recman.py"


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


def tree_hashes(root: Path) -> Dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


class TestCoreAndBoundaries(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="recman_core_test_"))
        self.docs = self.tmp / "docs"
        self.state = self.tmp / "state"
        self.exports = self.tmp / "exports"
        (self.docs / "01_reading").mkdir(parents=True)
        (self.docs / "02_experiments").mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_core_lifecycle_and_strict_readonly(self) -> None:
        f1 = self.docs / "01_reading" / "note_alpha.md"
        f2 = self.docs / "02_experiments" / "protocol_v1.md"
        f1.write_text("# Fictional Note Alpha\nContent A\n", encoding="utf-8")
        f2.write_text("# Fictional Protocol v1\nStep 1\n", encoding="utf-8")

        rc, out, _, _ = run_recman(["init", "--label", "Core-Study"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertTrue(out["ok"] and out["changed"])

        rc, r1, _, _ = run_recman(
            [
                "register",
                "01_reading/note_alpha.md",
                "--title",
                "Alpha Reading Note",
                "--date",
                "2026-12-20",
                "--ver",
                "v1.0",
                "--category",
                "reading",
                "--cite",
                "Synth2025_A",
                "--evidence",
                "EV-1",
            ],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 0)
        fid1 = r1["data"]["file_id"]

        rc, r2, _, _ = run_recman(
            [
                "register",
                "02_experiments/protocol_v1.md",
                "--title",
                "Protocol v1",
                "--date",
                "2026-12-21",
                "--ver",
                "v1.0",
                "--category",
                "experiment",
                "--evidence",
                "EV-2",
            ],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 0)
        fid2 = r2["data"]["file_id"]

        # Edit f1 -> revise
        f1.write_text("# Fictional Note Alpha\nContent A + Revision 1\n", encoding="utf-8")
        rc, scan_res, _, _ = run_recman(["scan"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(scan_res["data"]["summary"]["modified"], 1)

        rc, rev, _, _ = run_recman(
            ["revise", fid1, "--ver", "v1.1", "--date", "2026-12-22", "--note", "Added details"],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(rev["data"]["record"]["revisions"]), 2)

        # Update metadata + link/unlink + archive/restore
        rc, upd, _, _ = run_recman(["update", fid1, "--note", "Clarified note"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(upd["data"]["record"]["revisions"][-1]["note"], "Clarified note")

        rc, lnk, _, _ = run_recman(["link", fid1, "--cite", "Synth2026_B", "--evidence", "EV-9"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertIn("EV-9", lnk["data"]["evidence_ids"])

        rc, unl, _, _ = run_recman(["unlink", fid1, "--evidence", "EV-9"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertNotIn("EV-9", unl["data"]["evidence_ids"])

        rc, arc, _, _ = run_recman(["archive", fid2], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(arc["data"]["status"], "archived")

        rc, rst, _, _ = run_recman(["restore", fid2], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(rst["data"]["status"], "active")

        before = tree_hashes(self.docs)
        rc, exp, _, _ = run_recman(
            ["export", "--out-dir", str(self.exports), "--formats", "all"], self.docs, self.state
        )
        self.assertEqual(rc, 0)
        for fmt in ("csv", "bridge", "md", "json"):
            self.assertTrue(Path(exp["data"]["files"][fmt]).is_file())

        rc, ver, _, _ = run_recman(["verify"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(ver["data"]["status"], "ok")

        after = tree_hashes(self.docs)
        self.assertEqual(before, after)
        self.assertFalse((self.docs / ".recman").exists())

    def test_security_boundaries_and_csv_formula_escaping(self) -> None:
        outside = self.tmp / "outside.md"
        outside.write_text("Outside root\n", encoding="utf-8")
        inside = self.docs / "01_reading" / "formula_note.md"
        inside.write_text("Safe content\n", encoding="utf-8")

        run_recman(["init", "--label", "Security-Test"], self.docs, self.state)

        # Path traversal outside root rejected
        rc, out, _, _ = run_recman(
            ["register", "../outside.md", "--title", "Escape", "--date", "2026-12-20"],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 1)
        self.assertEqual(out["error"]["code"], "PATH_OUT_OF_ROOT")

        # Symlink rejected (on platforms supporting symlinks)
        sym = self.docs / "01_reading" / "sym_link.md"
        try:
            sym.symlink_to(outside)
            rc, out, _, _ = run_recman(
                ["register", "01_reading/sym_link.md", "--title", "Sym", "--date", "2026-12-20"],
                self.docs,
                self.state,
            )
            self.assertEqual(rc, 1)
            self.assertEqual(out["error"]["code"], "SYMLINK_REJECTED")
        except OSError:
            pass

        # Export inside root rejected by default
        rc, out, _, _ = run_recman(
            ["export", "--out-dir", str(self.docs / "bad_export"), "--formats", "csv"],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 1)
        self.assertEqual(out["error"]["code"], "EXPORT_INSIDE_ROOT")

        # Invalid date rejected
        rc, out, _, _ = run_recman(
            ["register", "01_reading/formula_note.md", "--title", "Bad Date", "--date", "2026-02-30"],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 1)
        self.assertEqual(out["error"]["code"], "INVALID_DATE")

        # Formula injection escaped in CSV export
        rc, _, _, _ = run_recman(
            ["register", "01_reading/formula_note.md", "--title", "=CMD('calc')", "--date", "2026-12-20"],
            self.docs,
            self.state,
        )
        self.assertEqual(rc, 0)
        rc, exp, _, _ = run_recman(
            ["export", "--out-dir", str(self.exports), "--formats", "csv"], self.docs, self.state
        )
        self.assertEqual(rc, 0)
        with Path(exp["data"]["files"]["csv"]).open("r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(rows[0]["title"], "'=CMD('calc')")

    def test_supersedes_cycle_detection_and_reverse_warning(self) -> None:
        f1 = self.docs / "02_experiments" / "p1.md"
        f2 = self.docs / "02_experiments" / "p2.md"
        f1.write_text("v1\n", encoding="utf-8")
        f2.write_text("v2\n", encoding="utf-8")

        run_recman(["init", "--label", "Sup-Test"], self.docs, self.state)
        _, r1, _, _ = run_recman(
            ["register", "02_experiments/p1.md", "--title", "P1", "--date", "2026-12-20", "--evidence", "M-1"],
            self.docs,
            self.state,
        )
        fid1 = r1["data"]["file_id"]
        _, r2, _, _ = run_recman(
            [
                "register",
                "02_experiments/p2.md",
                "--title",
                "P2",
                "--date",
                "2026-12-21",
                "--ver",
                "v2.0",
                "--supersedes",
                fid1,
                "--evidence",
                "M-1",
            ],
            self.docs,
            self.state,
        )
        fid2 = r2["data"]["file_id"]

        # Cycle attempt fid1 -> fid2 rejected
        rc, err, _, _ = run_recman(["update", fid1, "--supersedes", fid2], self.docs, self.state)
        self.assertEqual(rc, 3)
        self.assertEqual(err["error"]["code"], "CYCLE_DETECTED")

        # Reverse superseded_by visible in show
        rc, sh, _, _ = run_recman(["show", fid1], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(sh["data"]["record"]["superseded_by"], [fid2])

    def test_undo_redo_and_idempotent_undo_to_tx(self) -> None:
        f1 = self.docs / "01_reading" / "u1.md"
        f1.write_text("Undo test\n", encoding="utf-8")

        run_recman(["init", "--label", "Undo-Test"], self.docs, self.state)
        _, reg, _, _ = run_recman(
            ["register", "01_reading/u1.md", "--title", "U1", "--date", "2026-12-20"],
            self.docs,
            self.state,
        )
        tx_reg = reg["data"]["tx_id"]
        fid1 = reg["data"]["file_id"]

        run_recman(["link", fid1, "--evidence", "BAD-1"], self.docs, self.state)
        run_recman(["link", fid1, "--evidence", "BAD-2"], self.docs, self.state)

        # Idempotent rollback to tx_reg
        rc1, u1, _, _ = run_recman(["undo", "--to", tx_reg, "--idempotent"], self.docs, self.state)
        rc2, u2, _, _ = run_recman(["undo", "--to", tx_reg, "--idempotent"], self.docs, self.state)
        self.assertEqual((rc1, rc2), (0, 0))
        self.assertTrue(u1["changed"])
        self.assertFalse(u2["changed"])

        # Step undo + redo
        rc, _, _, _ = run_recman(["link", fid1, "--cite", "K1"], self.docs, self.state)
        self.assertEqual(rc, 0)
        rc, _, _, _ = run_recman(["undo", "--steps", "1"], self.docs, self.state)
        self.assertEqual(rc, 0)
        rc, sh1, _, _ = run_recman(["show", fid1], self.docs, self.state)
        self.assertEqual(sh1["data"]["record"]["cite_keys"], [])

        rc, _, _, _ = run_recman(["redo", "--steps", "1"], self.docs, self.state)
        self.assertEqual(rc, 0)
        rc, sh2, _, _ = run_recman(["show", fid1], self.docs, self.state)
        self.assertEqual(sh2["data"]["record"]["cite_keys"], ["K1"])

    def test_register_batch_atomic_and_encoding_error(self) -> None:
        (self.docs / "01_reading" / "b1.md").write_text("Batch 1\n", encoding="utf-8")
        (self.docs / "01_reading" / "b2.md").write_text("Batch 2\n", encoding="utf-8")
        run_recman(["init", "--label", "Batch-Test"], self.docs, self.state)

        # Non-UTF-8 (GBK) CSV should return structured ENCODING_ERROR (not uncaught traceback)
        bad_enc = self.tmp / "gbk_intake.csv"
        bad_enc.write_bytes(
            "rel_path,title,record_date,version\n01_reading/b1.md,中文标题,2026-12-20,v1.0\n".encode("gbk")
        )
        rc, err, _, _ = run_recman(["register-batch", str(bad_enc)], self.docs, self.state)
        self.assertEqual(rc, 1)
        self.assertEqual(err["error"]["code"], "ENCODING_ERROR")

        # One bad row causes atomic rejection (0 records added)
        bad_csv = self.tmp / "bad_batch.csv"
        bad_csv.write_text(
            "rel_path,title,record_date,version\n"
            "01_reading/b1.md,Good Row,2026-12-20,v1.0\n"
            "01_reading/missing.md,Bad Row,2026-12-20,v1.0\n",
            encoding="utf-8",
        )
        rc, err, _, _ = run_recman(["register-batch", str(bad_csv)], self.docs, self.state)
        self.assertEqual(rc, 1)
        self.assertEqual(err["error"]["code"], "BATCH_VALIDATION_FAILED")
        _, lst, _, _ = run_recman(["list"], self.docs, self.state)
        self.assertEqual(lst["data"]["count"], 0)

        # Dry-run + real commit
        good_csv = self.tmp / "good_batch.csv"
        good_csv.write_text(
            "rel_path,title,record_date,version,category\n"
            "01_reading/b1.md,Row 1,2026-12-20,v1.0,reading\n"
            "01_reading/b2.md,Row 2,2026-12-21,v1.0,reading\n",
            encoding="utf-8-sig",
        )
        rc, dry, _, _ = run_recman(["register-batch", str(good_csv), "--dry-run"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertFalse(dry["changed"])
        self.assertEqual(dry["data"]["count"], 2)
        _, lst_dry, _, _ = run_recman(["list"], self.docs, self.state)
        self.assertEqual(lst_dry["data"]["count"], 0)

        rc, real, _, _ = run_recman(["register-batch", str(good_csv)], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertTrue(real["changed"])
        self.assertEqual(real["data"]["count"], 2)

    def test_backward_compat_legacy_ledger_without_last_tx_id(self) -> None:
        f1 = self.docs / "01_reading" / "legacy.md"
        f1.write_text("Legacy ledger content\n", encoding="utf-8")
        run_recman(["init", "--label", "Legacy"], self.docs, self.state)
        _, r1, _, _ = run_recman(
            ["register", "01_reading/legacy.md", "--title", "Legacy Doc", "--date", "2026-12-20"],
            self.docs,
            self.state,
        )
        fid1 = r1["data"]["file_id"]

        # Simulate v0.4.0/v0.5.0 registry.json without last_tx_id
        reg_path = self.state / "registry.json"
        reg_data = json.loads(reg_path.read_text(encoding="utf-8"))
        reg_data.pop("last_tx_id", None)
        reg_data["tool_version"] = "0.5.0"
        reg_path.write_text(json.dumps(reg_data, ensure_ascii=False, indent=2), encoding="utf-8")

        rc, ver, _, _ = run_recman(["verify"], self.docs, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(ver["data"]["status"], "ok")

        # Mutating upgrades cleanly
        rc, upd, _, _ = run_recman(["update", fid1, "--note", "Upgraded"], self.docs, self.state)
        self.assertEqual(rc, 0)
        upgraded_reg = json.loads(reg_path.read_text(encoding="utf-8"))
        self.assertIn("last_tx_id", upgraded_reg)


if __name__ == "__main__":
    unittest.main()
