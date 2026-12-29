#!/usr/bin/env python3
"""
Unit & integration tests for Kralie/recman v1.0.0rc2 additions:
  1. One-click `checkup` (zero-ledger and with-ledger, explicit doc references, 0 FP on traps,
     mtime-touch immunity, graceful degradation on corrupt registry).
  2. Previewable `baseline-draft` (deterministic duplicate tie-breaking, date provenance,
     no default `supersedes` guessing, inside-root guard, fail-closed `register-batch` handshake).
  3. PaperRigor bridge alignment (`evidence_bridge.csv` 17-column v1.1 schema, backward-compatible
     columns 0..11, `--manuscript-scope`, `--evidence-only`, `--evidence-filter`, `--from-ledger`,
     `bib:` graceful ignore, `unmatched_ledger_refs`, and independent full-SHA-256 freshness check).

Uses ONLY newly created fictional synthetic files in temporary directories.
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
RECMAN_SCRIPT = REPO_DIR / "recman.py"


def run_recman(
    args: List[str],
    root: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    as_json: bool = True,
) -> Tuple[int, Optional[Dict[str, Any]], str, str]:
    cmd = [sys.executable, "-u", str(RECMAN_SCRIPT)]
    if root is not None:
        cmd.extend(["--root", str(root)])
    if state_dir is not None:
        cmd.extend(["--state-dir", str(state_dir)])
    if as_json:
        cmd.append("--json")
    cmd.extend(args)
    proc = subprocess.run(cmd, text=True, capture_output=True)
    payload = None
    if as_json and proc.stdout.strip():
        payload = json.loads(proc.stdout)
    return proc.returncode, payload, proc.stdout, proc.stderr


def snapshot_tree(root: Path) -> Dict[str, str]:
    snap: Dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            snap[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return snap


class TestV100RC2CheckupBaselineAndBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="recman_v100rc2_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_checkup_zero_ledger_explicit_refs_and_zero_false_positives(self) -> None:
        root = self.tmp / "ai_workspace"
        (root / "paper_a" / "tables").mkdir(parents=True)
        (root / "experiments").mkdir(parents=True)
        (root / "archive").mkdir(parents=True)
        (root / "scratch").mkdir(parents=True)

        # Valid target files
        (root / "paper_a" / "tables" / "table1.csv").write_text("col,val\na,1\n", encoding="utf-8")
        (root / "paper_a" / "tables" / "notes with spaces.md").write_text("# Notes\n", encoding="utf-8")
        (root / "experiments" / "run_01.csv").write_text("x,y\n1,2\n", encoding="utf-8")
        # Moved file (same basename exists in archive/)
        (root / "archive" / "old_protocol.md").write_text("# Old protocol\n", encoding="utf-8")
        # Exact duplicate pair
        dup_bytes = b"metric,score\nacc,0.941\n"
        (root / "paper_a" / "tables" / "metrics_final.csv").write_bytes(dup_bytes)
        (root / "archive" / "metrics_final_copy.csv").write_bytes(dup_bytes)
        # Unlisted scratch file (must NOT trigger noise by default)
        (root / "scratch" / "temp_plot_notes.txt").write_text("scratch\n", encoding="utf-8")

        # Root 项目说明.md with rich realistic traps + 1 real broken link + 1 duplicate ref
        (root / "项目说明.md").write_text(
            "\n".join(
                [
                    "# 合成项目说明",
                    "",
                    "- 主结果表：[表1](paper_a/tables/table1.csv) 与 [带空格笔记](paper_a/tables/notes%20with%20spaces.md) 及 [带标题尖括号](<paper_a/tables/notes with spaces.md> \"笔记标题\")",
                    "- 实验目录：[实验目录](experiments/)",
                    "- 指标文件：`paper_a/tables/metrics_final.csv`",
                    "- 真实断链（已搬到 archive）：[旧方案](experiments/old_protocol.md)",
                    "- 外部链接：[项目仓库](https://github.com/Kralie/recman) 与 [章节跳转](#overview)",
                    "- 概念性工具文件名与状态枚举：`evidence_bridge.csv`、`manifest.csv`、`bundle.json`、`active/archived`、`yes/no`、`v1/v2`、`v1.0`",
                    "- 占位符与命令：`recman checkup --json`、`data/<run_id>/out.csv`、`results/*.csv`",
                    "",
                    "```bash",
                    "# 代码块中的虚假路径不应触发误报",
                    "python3 scripts/nonexistent_demo.py --in fake/missing.csv",
                    "# [假链接](does/not/exist.md)",
                    "```",
                    "",
                ]
            ),
            encoding="utf-8",
        )

        # Partitioned subdir AGENTS.md testing doc-relative + root-relative resolution + 1 real broken inline path
        (root / "paper_a" / "AGENTS.md").write_text(
            "\n".join(
                [
                    "# Paper A Agent Guide",
                    "- Sibling-relative valid link: [Table 1](tables/table1.csv)",
                    "- Root-relative valid inline path: `experiments/run_01.csv`",
                    "- Bare filename matching existing sibling: `table1.csv`",
                    "- Real broken explicit inline path: `tables/missing_ablation.csv`",
                ]
            ),
            encoding="utf-8",
        )

        before_snap = snapshot_tree(root)

        # Run checkup WITHOUT initializing any ledger (zero-setup mode)
        rc, res, _, stderr = run_recman(["checkup"], root=root, state_dir=self.tmp / "uninit_state")
        self.assertEqual(rc, 0, msg=stderr)
        assert res is not None and res["ok"] is True
        self.assertFalse(res["changed"])
        data = res["data"]

        self.assertFalse(data["ledger_initialized"])
        self.assertTrue(data["ledger_integrity"]["ok"])
        self.assertEqual(data["overall_status"], "attention")

        da = data["doc_audit"]
        self.assertEqual(da["docs_scanned"], ["paper_a/AGENTS.md", "项目说明.md"])
        # Exactly 2 real broken links (0 false positives from code fences, URLs, slash ratios, conceptual filenames)
        broken = da["broken_doc_references"]
        self.assertEqual(len(broken), 2, msg=f"Unexpected broken refs: {broken}")
        broken_raws = {b["raw_ref"] for b in broken}
        self.assertEqual(broken_raws, {"experiments/old_protocol.md", "tables/missing_ablation.csv"})

        # Verify move-candidate hint on the moved protocol file
        moved_br = next(b for b in broken if b["raw_ref"] == "experiments/old_protocol.md")
        self.assertEqual(moved_br["moved_candidate_paths"], ["archive/old_protocol.md"])

        # Verify duplicate doc reference caught
        dup_refs = da["duplicate_doc_references"]
        self.assertEqual(len(dup_refs), 1)
        self.assertEqual(dup_refs[0]["resolved_path"], "paper_a/tables/metrics_final.csv")
        self.assertEqual(dup_refs[0]["duplicate_paths"], ["archive/metrics_final_copy.csv"])

        # Verify conceptual mentions were gracefully ignored (not broken)
        self.assertGreaterEqual(da["summary"]["ignored_conceptual_mentions"], 3)
        # Verify unlisted_files is opt-in only (empty & None in summary by default)
        self.assertIsNone(da["summary"]["unlisted_files"])
        self.assertEqual(da["unlisted_files"], [])

        # Re-run with --include-unlisted and verify scratch file appears
        rc2, res2, _, _ = run_recman(
            ["checkup", "--include-unlisted"], root=root, state_dir=self.tmp / "uninit_state"
        )
        self.assertEqual(rc2, 0)
        assert res2 is not None
        self.assertIn("scratch/temp_plot_notes.txt", res2["data"]["doc_audit"]["unlisted_files"])

        # Verify strict read-only preservation on root (no files edited, no hidden files created)
        self.assertEqual(snapshot_tree(root), before_snap)

    def test_checkup_with_ledger_modified_superseded_and_corrupt_graceful(self) -> None:
        root = self.tmp / "ledger_proj"
        state = self.tmp / "ledger_state"
        (root / "results").mkdir(parents=True)

        t1 = root / "results" / "table1_v1.csv"
        t2 = root / "results" / "table1_v2.csv"
        t3 = root / "results" / "table2.csv"
        t1.write_text("v,1\n", encoding="utf-8")
        t2.write_text("v,2\n", encoding="utf-8")
        t3.write_text("m,10\n", encoding="utf-8")
        (root / "AGENTS.md").write_text(
            "- Old table link: [T1 old](results/table1_v1.csv)\n"
            "- Active table link: `results/table2.csv`\n",
            encoding="utf-8",
        )

        rc, _, _, _ = run_recman(["init", "--label", "Checkup-Test"], root=root, state_dir=state)
        self.assertEqual(rc, 0)
        rc, r1, _, _ = run_recman(
            ["register", "results/table1_v1.csv", "--title", "Table 1 v1", "--ver", "v1.0", "--date", "2026-12-20"],
            root=root,
            state_dir=state,
        )
        self.assertEqual(rc, 0)
        fid1 = r1["data"]["file_id"]
        rc, _, _, _ = run_recman(
            [
                "register",
                "results/table1_v2.csv",
                "--title",
                "Table 1 v2",
                "--ver",
                "v2.0",
                "--date",
                "2026-12-22",
                "--supersedes",
                fid1,
            ],
            root=root,
            state_dir=state,
        )
        self.assertEqual(rc, 0)
        rc, _, _, _ = run_recman(
            ["register", "results/table2.csv", "--title", "Table 2", "--ver", "v1.0", "--date", "2026-12-22"],
            root=root,
            state_dir=state,
        )
        self.assertEqual(rc, 0)

        # Touch mtime of table2.csv WITHOUT changing content -> must NOT trigger modified_doc_references!
        st = t3.stat()
        os.utime(t3, (st.st_atime + 3600, st.st_mtime + 3600))

        rc, chk1, _, _ = run_recman(["checkup"], root=root, state_dir=state)
        self.assertEqual(rc, 0)
        assert chk1 is not None
        da1 = chk1["data"]["doc_audit"]
        self.assertEqual(len(da1["modified_doc_references"]), 0, msg="mtime touch caused false positive!")
        self.assertEqual(len(da1["superseded_doc_references"]), 1)
        self.assertEqual(da1["superseded_doc_references"][0]["file_id"], fid1)
        self.assertEqual(da1["superseded_doc_references"][0]["replacement_paths"], ["results/table1_v2.csv"])

        # Now actually edit table2.csv content -> SHA-256 drift MUST be detected!
        t3.write_text("m,999\n", encoding="utf-8")
        rc, chk2, _, _ = run_recman(["checkup"], root=root, state_dir=state)
        self.assertEqual(rc, 0)
        assert chk2 is not None
        self.assertEqual(len(chk2["data"]["doc_audit"]["modified_doc_references"]), 1)
        self.assertEqual(chk2["data"]["doc_audit"]["modified_doc_references"][0]["resolved_path"], "results/table2.csv")

        # Corrupt registry.json -> checkup must degrade gracefully and report ledger_integrity.ok=False
        (state / "registry.json").write_text("{corrupt json", encoding="utf-8")
        rc, chk3, _, _ = run_recman(["checkup"], root=root, state_dir=state)
        self.assertEqual(rc, 0)
        assert chk3 is not None
        self.assertFalse(chk3["data"]["ledger_integrity"]["ok"])
        self.assertEqual(chk3["data"]["overall_status"], "attention")
        self.assertTrue(any(a["category"] == "ledger_integrity" for a in chk3["data"]["recommended_actions"]))

    def test_baseline_draft_tie_breaking_no_supersedes_guess_and_fail_closed_batch(self) -> None:
        root = self.tmp / "legacy_proj"
        state = self.tmp / "legacy_state"
        (root / "results").mkdir(parents=True)
        (root / "backup").mkdir(parents=True)
        (root / "experiments").mkdir(parents=True)

        # Parallel parameter sweeps (MUST NOT be guessed as supersedes!)
        (root / "experiments" / "2026-11-05_conc_0.1M.csv").write_text("c,0.1\n", encoding="utf-8")
        (root / "experiments" / "2026-11-05_conc_0.2M.csv").write_text("c,0.2\n", encoding="utf-8")
        (root / "experiments" / "sample_01.csv").write_text("s,1\n", encoding="utf-8")
        (root / "experiments" / "sample_02.csv").write_text("s,2\n", encoding="utf-8")

        # Duplicate group: backup/aaa_copy.csv is lexicographically earlier than results/z_canonical.csv,
        # but results/z_canonical.csv is referenced in AGENTS.md AND non-backup -> MUST win canonical!
        dup_data = b"id,value\n1,42.5\n"
        (root / "backup" / "aaa_copy.csv").write_bytes(dup_data)
        (root / "results" / "z_canonical.csv").write_bytes(dup_data)

        (root / "AGENTS.md").write_text("Canonical summary: [summary](results/z_canonical.csv)\n", encoding="utf-8")
        (root / "项目说明.md").write_text("# Legacy project\n", encoding="utf-8")

        before_snap = snapshot_tree(root)

        # Refuses writing draft CSV inside --root by default
        rc_in, err_in, _, _ = run_recman(
            ["baseline-draft", "--out", str(root / "draft.csv")], root=root, state_dir=state
        )
        self.assertEqual(rc_in, 1)
        assert err_in is not None and err_in["error"]["code"] == "EXPORT_INSIDE_ROOT"

        # Pure preview (--dry-run)
        rc_pre, pre, _, _ = run_recman(["baseline-draft", "--dry-run"], root=root, state_dir=state)
        self.assertEqual(rc_pre, 0)
        assert pre is not None
        pdata = pre["data"]
        self.assertFalse(pdata["supersedes_guessed"])
        self.assertEqual(pdata["summary"]["excluded_docs"], 2)
        self.assertEqual(pdata["summary"]["skip_duplicate"], 1)
        self.assertEqual(pdata["summary"]["to_register"], 5)

        rows_by_path = {r["rel_path"]: r for r in pdata["rows"]}
        # Canonical duplicate winner must be results/z_canonical.csv, NOT backup/aaa_copy.csv
        self.assertEqual(rows_by_path["results/z_canonical.csv"]["draft_action"], "register")
        self.assertEqual(rows_by_path["backup/aaa_copy.csv"]["draft_action"], "skip_duplicate")
        self.assertEqual(rows_by_path["backup/aaa_copy.csv"]["duplicate_of"], "results/z_canonical.csv")

        # Date provenance check: filename dates -> filename & needs_review=false; undated -> mtime_inferred & needs_review=true
        self.assertEqual(rows_by_path["experiments/2026-11-05_conc_0.1M.csv"]["record_date"], "2026-11-05")
        self.assertEqual(rows_by_path["experiments/2026-11-05_conc_0.1M.csv"]["date_source"], "filename")
        self.assertEqual(rows_by_path["experiments/2026-11-05_conc_0.1M.csv"]["needs_review"], "false")
        self.assertEqual(rows_by_path["experiments/sample_01.csv"]["date_source"], "mtime_inferred")
        self.assertEqual(rows_by_path["experiments/sample_01.csv"]["needs_review"], "true")

        # CRITICAL: zero guessed supersedes across ALL rows
        for r in pdata["rows"]:
            self.assertEqual(r["supersedes"], "", msg=f"Unexpected guessed supersedes on {r['rel_path']}")

        # Write draft CSV outside root
        draft_csv = self.tmp / "legacy_baseline_draft.csv"
        rc_w, _, _, _ = run_recman(
            ["baseline-draft", "--out", str(draft_csv)], root=root, state_dir=state
        )
        self.assertEqual(rc_w, 0)
        self.assertTrue(draft_csv.is_file())

        # Init ledger and verify register-batch fails closed on needs_review=true rows
        rc_init, _, _, _ = run_recman(["init", "--label", "Legacy"], root=root, state_dir=state)
        self.assertEqual(rc_init, 0)

        rc_blk, blk, _, _ = run_recman(
            ["register-batch", str(draft_csv), "--dry-run"], root=root, state_dir=state
        )
        self.assertEqual(rc_blk, 1)
        assert blk is not None and blk["error"]["code"] == "DRAFT_NEEDS_REVIEW"
        self.assertEqual(blk["error"]["details"]["unreviewed_count"], 3)

        # With --accept-reviewed, dry-run and real commit succeed while skipping skip_duplicate row
        rc_dry, dry_ok, _, _ = run_recman(
            ["register-batch", str(draft_csv), "--accept-reviewed", "--dry-run"], root=root, state_dir=state
        )
        self.assertEqual(rc_dry, 0)
        assert dry_ok is not None
        self.assertFalse(dry_ok["changed"])
        self.assertEqual(dry_ok["data"]["count"], 5)
        self.assertEqual(dry_ok["data"]["skipped_count"], 1)

        rc_ok, committed, _, _ = run_recman(
            ["register-batch", str(draft_csv), "--accept-reviewed"], root=root, state_dir=state
        )
        self.assertEqual(rc_ok, 0)
        assert committed is not None
        self.assertTrue(committed["changed"])
        self.assertEqual(committed["data"]["count"], 5)
        self.assertEqual(committed["data"]["skipped_count"], 1)

        # Strict read-only check on root
        self.assertEqual(snapshot_tree(root), before_snap)

    def test_paperrigor_bridge_alignment_scoping_and_freshness(self) -> None:
        root = self.tmp / "multi_paper_root"
        state = self.tmp / "multi_paper_state"
        (root / "paper1").mkdir(parents=True)
        (root / "paper2").mkdir(parents=True)
        (root / "readings").mkdir(parents=True)

        p1_f1 = root / "paper1" / "main_table_v2.csv"
        p1_f2 = root / "paper1" / "fig1_data.csv"
        p2_old = root / "paper2" / "ablation_v1.csv"
        p2_new = root / "paper2" / "ablation_v2.csv"
        reading = root / "readings" / "notes_smith.md"

        p1_f1.write_text("arm,acc\nctrl,0.81\ntreat,0.92\n", encoding="utf-8")
        p1_f2.write_text("epoch,loss\n1,0.5\n10,0.1\n", encoding="utf-8")
        p2_old.write_text("ablation,1\n", encoding="utf-8")
        p2_new.write_text("ablation,2\n", encoding="utf-8")
        reading.write_text("# Literature notes\n", encoding="utf-8")

        run_recman(["init", "--label", "MultiPaper"], root=root, state_dir=state)
        run_recman(
            [
                "register",
                "paper1/main_table_v2.csv",
                "--title",
                "Paper 1 Main Table",
                "--ver",
                "v2.0",
                "--date",
                "2026-12-20",
                "--evidence",
                "P1-EV-01",
            ],
            root=root,
            state_dir=state,
        )
        run_recman(
            [
                "register",
                "paper1/fig1_data.csv",
                "--title",
                "Paper 1 Fig 1",
                "--ver",
                "v1.0",
                "--date",
                "2026-12-20",
                "--evidence",
                "P1-EV-02",
            ],
            root=root,
            state_dir=state,
        )
        _, r_p2_old, _, _ = run_recman(
            [
                "register",
                "paper2/ablation_v1.csv",
                "--title",
                "Paper 2 Ablation v1",
                "--ver",
                "v1.0",
                "--date",
                "2026-12-18",
                "--evidence",
                "P2-EV-01",
            ],
            root=root,
            state_dir=state,
        )
        run_recman(
            [
                "register",
                "paper2/ablation_v2.csv",
                "--title",
                "Paper 2 Ablation v2",
                "--ver",
                "v2.0",
                "--date",
                "2026-12-21",
                "--evidence",
                "P2-EV-02",
                "--supersedes",
                r_p2_old["data"]["file_id"],
            ],
            root=root,
            state_dir=state,
        )
        run_recman(
            [
                "register",
                "readings/notes_smith.md",
                "--title",
                "Smith 2024 Notes",
                "--ver",
                "v1.0",
                "--date",
                "2026-12-15",
                "--cite",
                "smith2024",
            ],
            root=root,
            state_dir=state,
        )

        # Introduce drift in Paper 2 only (Paper 1 remains completely clean)
        p2_new.write_text("ablation,2_edited_without_revise\n", encoding="utf-8")

        # 1) Unscoped export includes Paper 2's drift + superseded active row + non-evidence reading
        out_all = self.tmp / "export_all"
        rc_a, exp_a, _, _ = run_recman(["export", "--out-dir", str(out_all), "--formats", "bridge,json"], root=root, state_dir=state)
        self.assertEqual(rc_a, 0)
        assert exp_a is not None
        meta_a = exp_a["data"]["bridge_meta"]
        self.assertEqual(meta_a["bridge_schema_version"], "1.1")
        self.assertEqual(meta_a["bridge_rows_exported"], 5)
        self.assertEqual(meta_a["drifted_active_rows"], 1)
        self.assertEqual(meta_a["superseded_active_rows"], 1)

        # Check 17 columns exact order (0..11 preserved verbatim + 12..16 aligned)
        with (out_all / "evidence_bridge.csv").open("r", encoding="utf-8", newline="") as f:
            rows_all = list(csv.DictReader(f))
            fieldnames = list(rows_all[0].keys())
        expected_cols = [
            "file_id", "evidence_id", "cite_keys", "title", "version", "record_date",
            "rel_path", "sha256_12", "supersedes", "record_status", "sync_status", "superseded_by",
            "bridge_ref", "file_ref", "manuscript_scope", "exported_at", "sha256",
        ]
        self.assertEqual(fieldnames, expected_cols)

        # 2) Scoped export using PaperRigor's 9-column evidence_ledger.csv
        pr_ledger = self.tmp / "paper1_evidence_ledger.csv"
        with pr_ledger.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow([
                "claim_id", "section", "claim_summary", "evidence_tier",
                "source_ref", "reading_depth", "condition_scope", "verification_status", "notes",
            ])
            w.writerow(["C-01", "Results", "Main gain", "T1", "recman:P1-EV-01", "full", "all", "verified", ""])
            w.writerow(["C-02", "Results", "Loss curve", "T1", "file:paper1/fig1_data.csv", "full", "all", "verified", ""])
            w.writerow(["C-03", "Intro", "Prior baseline", "T2", "bib:smith2024", "full", "all", "verified", ""])
            w.writerow(["C-04", "Discussion", "Unregistered ref", "T1", "recman:P1-EV-99", "full", "all", "pending", ""])

        out_p1 = self.tmp / "export_paper1"
        rc_p1, exp_p1, _, _ = run_recman(
            [
                "export",
                "--out-dir",
                str(out_p1),
                "--formats",
                "bridge",
                "--manuscript-scope",
                "paper-1",
                "--from-ledger",
                str(pr_ledger),
            ],
            root=root,
            state_dir=state,
        )
        self.assertEqual(rc_p1, 0)
        assert exp_p1 is not None
        meta_p1 = exp_p1["data"]["bridge_meta"]
        self.assertEqual(meta_p1["manuscript_scope"], "paper-1")
        self.assertEqual(meta_p1["bridge_rows_exported"], 2)
        self.assertEqual(meta_p1["drifted_active_rows"], 0)
        self.assertEqual(meta_p1["superseded_active_rows"], 0)
        # bib:smith2024 must be ignored gracefully, NOT flagged as unmatched!
        self.assertEqual(meta_p1["ignored_bib_refs"], ["bib:smith2024"])
        self.assertEqual(len(meta_p1["unmatched_ledger_refs"]), 1)
        self.assertEqual(meta_p1["unmatched_ledger_refs"][0]["source_ref"], "recman:P1-EV-99")

        with (out_p1 / "evidence_bridge.csv").open("r", encoding="utf-8", newline="") as f:
            rows_p1 = list(csv.DictReader(f))
        self.assertEqual(len(rows_p1), 2)
        self.assertEqual({r["bridge_ref"] for r in rows_p1}, {"recman:P1-EV-01", "recman:P1-EV-02"})
        self.assertEqual({r["file_ref"] for r in rows_p1}, {"file:paper1/main_table_v2.csv", "file:paper1/fig1_data.csv"})
        self.assertTrue(all(r["manuscript_scope"] == "paper-1" for r in rows_p1))
        self.assertTrue(all(len(r["sha256"]) == 64 for r in rows_p1))

        # 3) Verify downstream PaperRigor can check freshness read-only using full 64-char sha256 without running recman
        row_t1 = next(r for r in rows_p1 if r["bridge_ref"] == "recman:P1-EV-01")
        self.assertEqual(hashlib.sha256(p1_f1.read_bytes()).hexdigest(), row_t1["sha256"])
        # Simulate silent post-export tamper on disk
        p1_f1.write_text("arm,acc\nctrl,0.81\ntreat,0.99_tampered\n", encoding="utf-8")
        self.assertNotEqual(hashlib.sha256(p1_f1.read_bytes()).hexdigest(), row_t1["sha256"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
