#!/usr/bin/env python3
"""Comprehensive tests for recman v1.0.0rc3 graduate-student workflows, work logs,
stage lifecycle, native format metadata extraction, weekly digest, and offline HTML view.

All test fixtures are newly generated synthetic fictional files in isolated temporary directories.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_DIR = Path(__file__).resolve().parents[1]
RECMAN_PY = REPO_DIR / "recman.py"


def run_recman(
    args: List[str],
    root: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    as_json: bool = True,
    stdin_text: Optional[str] = None,
) -> Tuple[int, Optional[Dict[str, Any]], str, str]:
    cmd = [sys.executable, str(RECMAN_PY)]
    if root is not None:
        cmd.extend(["--root", str(root)])
    if state_dir is not None:
        cmd.extend(["--state-dir", str(state_dir)])
    if as_json:
        cmd.append("--json")
    cmd.extend(args)
    env = dict(os.environ)
    env.pop("RECMAN_ROOT", None)
    env.pop("RECMAN_STATE_DIR", None)
    proc = subprocess.run(cmd, input=stdin_text, text=True, capture_output=True, env=env)
    parsed = None
    if as_json and proc.stdout.strip():
        parsed = json.loads(proc.stdout)
    return proc.returncode, parsed, proc.stdout, proc.stderr


def tree_hashes(root: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def make_synthetic_openxml(path: Path, title: str, created_iso: str, modified_iso: str, body_xml: str = "<doc/>") -> None:
    """Create a minimal valid OpenXML (.docx/.xlsx/.pptx) zip package with docProps/core.xml."""
    path.parent.mkdir(parents=True, exist_ok=True)
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{title}</dc:title>"
        "<dc:creator>Synthetic Researcher</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{created_iso}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{modified_iso}</dcterms:modified>'
        "</cp:coreProperties>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("word/document.xml", body_xml)


class TestV100RC3GradWorkflowAndUI(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="recman_rc3_test_")
        self.tmp = Path(self._td.name)
        self.root = self.tmp / "project_root"
        self.state = self.tmp / "ledger_state"
        self.out = self.tmp / "exports"
        self.root.mkdir(parents=True)
        self.out.mkdir(parents=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_scoped_baseline_draft_native_metadata_and_stage_separation(self) -> None:
        # 1. Authorized scope: experiments/ & reading/
        (self.root / "experiments").mkdir(parents=True)
        (self.root / "experiments" / "drafts").mkdir(parents=True)
        (self.root / "reading").mkdir(parents=True)
        (self.root / "private_scratch").mkdir(parents=True)

        # Markdown with YAML frontmatter
        (self.root / "experiments" / "protocol_alpha.md").write_text(
            "---\n"
            "title: Synthetic Filtration Protocol Alpha\n"
            "date: 2026-11-12\n"
            "version: v1.2\n"
            "category: protocol\n"
            "cite_keys: [Chen2024Membrane, Patel2025Flux]\n"
            "---\n"
            "# Ignored Heading\n"
            "Synthetic protocol notes.\n",
            encoding="utf-8",
        )
        # Valid synthetic .docx and .xlsx with OpenXML metadata
        make_synthetic_openxml(
            self.root / "experiments" / "summary_report.docx",
            title="Weekly Thermal Stability Report",
            created_iso="2026-11-10T09:00:00Z",
            modified_iso="2026-11-14T15:30:00Z",
        )
        make_synthetic_openxml(
            self.root / "experiments" / "drafts" / "raw_scratch.xlsx",
            title="Unverified Scratch Workbook",
            created_iso="2026-11-15T10:00:00Z",
            modified_iso="2026-11-15T11:00:00Z",
        )
        # Corrupt zip pretending to be .pptx (must gracefully fall back without crashing)
        (self.root / "experiments" / "corrupt_slides.pptx").write_bytes(b"NOT_A_VALID_ZIP_BYTES_12345")
        # BibTeX library
        (self.root / "reading" / "refs.bib").write_text(
            "@article{Chen2024Membrane,\n  title={Synthetic Membrane},\n  year={2024}\n}\n"
            "@inproceedings{Patel2025Flux,\n  title={Flux Bounds},\n  year={2025}\n}\n",
            encoding="utf-8",
        )
        # Jupyter notebook
        nb_obj = {
            "cells": [
                {"cell_type": "markdown", "source": ["# Synthetic Curve Fitting Notebook\n", "Details here."]},
                {"cell_type": "code", "source": ["x = 1 + 1"]},
            ],
            "metadata": {},
            "nbformat": 4,
            "nbformat_minor": 5,
        }
        (self.root / "experiments" / "analysis_fit.ipynb").write_text(
            json.dumps(nb_obj, ensure_ascii=False), encoding="utf-8"
        )
        # Out-of-scope file that MUST NOT be indexed when --scope is passed
        (self.root / "private_scratch" / "personal_todo.txt").write_text("do not index me\n", encoding="utf-8")

        before = tree_hashes(self.root)
        draft_csv = self.out / "scoped_draft.csv"
        draft_md = self.out / "scoped_draft.md"

        rc, res, _, err = run_recman(
            [
                "baseline-draft",
                "--scope",
                "experiments",
                "--scope",
                "reading",
                "--out",
                str(draft_csv),
                "--md-out",
                str(draft_md),
            ],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc, 0, msg=err)
        data = res["data"]
        self.assertEqual(data["summary"]["out_of_scope_skipped"], 1)
        self.assertFalse(data["supersedes_guessed"])
        self.assertTrue(draft_csv.is_file())
        self.assertTrue(draft_md.is_file())

        rows_by_path = {r["rel_path"]: r for r in data["rows"]}
        self.assertNotIn("private_scratch/personal_todo.txt", rows_by_path)

        # Markdown frontmatter extracted
        md_row = rows_by_path["experiments/protocol_alpha.md"]
        self.assertEqual(md_row["title"], "Synthetic Filtration Protocol Alpha")
        self.assertEqual(md_row["record_date"], "2026-11-12")
        self.assertEqual(md_row["date_source"], "doc_metadata")
        self.assertEqual(md_row["needs_review"], "false")
        self.assertEqual(md_row["version"], "v1.2")
        self.assertEqual(md_row["stage"], "official")
        self.assertIn("Chen2024Membrane", md_row["cite_keys"])

        # OpenXML .docx extracted
        docx_row = rows_by_path["experiments/summary_report.docx"]
        self.assertEqual(docx_row["title"], "Weekly Thermal Stability Report")
        self.assertEqual(docx_row["record_date"], "2026-11-14")
        self.assertEqual(docx_row["date_source"], "doc_metadata")
        self.assertEqual(docx_row["stage"], "official")

        # Draft path detected -> stage=draft
        xlsx_row = rows_by_path["experiments/drafts/raw_scratch.xlsx"]
        self.assertEqual(xlsx_row["stage"], "draft")
        self.assertEqual(xlsx_row["title"], "Unverified Scratch Workbook")

        # Corrupt .pptx fell back cleanly to mtime_inferred + needs_review=true
        pptx_row = rows_by_path["experiments/corrupt_slides.pptx"]
        self.assertEqual(pptx_row["date_source"], "mtime_inferred")
        self.assertEqual(pptx_row["needs_review"], "true")

        # BibTeX keys extracted
        bib_row = rows_by_path["reading/refs.bib"]
        self.assertIn("Chen2024Membrane", bib_row["cite_keys"])
        self.assertIn("Patel2025Flux", bib_row["cite_keys"])

        # Jupyter heading extracted
        nb_row = rows_by_path["experiments/analysis_fit.ipynb"]
        self.assertEqual(nb_row["title"], "Synthetic Curve Fitting Notebook")

        # Never guesses supersedes
        for r in data["rows"]:
            self.assertEqual(r["supersedes"], "")

        # Import via register-batch and verify stage persisted
        rc_i, _, _, _ = run_recman(["init", "--label", "Scoped-Study"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_i, 0)
        rc_b, batch_res, _, err_b = run_recman(
            ["register-batch", str(draft_csv), "--accept-reviewed"], root=self.root, state_dir=self.state
        )
        self.assertEqual(rc_b, 0, msg=err_b)
        self.assertEqual(batch_res["data"]["count"], 6)

        rc_lst, lst_draft, _, _ = run_recman(["list", "--stage", "draft"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_lst, 0)
        self.assertEqual(lst_draft["data"]["count"], 1)
        self.assertEqual(lst_draft["data"]["records"][0]["rel_path"], "experiments/drafts/raw_scratch.xlsx")

        # Strictly read-only on root
        self.assertEqual(before, tree_hashes(self.root))

    def test_work_log_attach_changed_atomic_wal_undo_redo_and_idempotency(self) -> None:
        (self.root / "data").mkdir(parents=True)
        (self.root / "notes").mkdir(parents=True)
        f1 = self.root / "data" / "curve_a.csv"
        f1.write_text("t,y\n0,1.0\n1,2.0\n", encoding="utf-8")

        run_recman(["init", "--label", "Grad-Log-Test"], root=self.root, state_dir=self.state)
        rc_r, reg1, _, _ = run_recman(
            ["register", "data/curve_a.csv", "--title", "Curve A Baseline", "--date", "2026-11-01", "--ver", "v1.0"],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_r, 0)
        tx_before_log = reg1["data"]["tx_id"]

        # Simulate day's work: modify tracked f1 AND create new file f2 + duplicate of f2
        f1.write_text("t,y\n0,1.0\n1,2.4\n2,3.1\n", encoding="utf-8")
        f2 = self.root / "notes" / "outlier_check.md"
        f2.write_text("# Outlier Check\nDropped B2 due to bubble artifact.\n", encoding="utf-8")
        f2_dup = self.root / "notes" / "outlier_check_copy.md"
        f2_dup.write_bytes(f2.read_bytes())

        before = tree_hashes(self.root)

        # Dry-run preview first
        rc_dr, dr_res, _, err_dr = run_recman(
            [
                "log",
                "--what",
                "Re-fitted Curve A and documented B2 bubble exclusion",
                "--why",
                "Control well B2 showed pressure spike >3 sigma",
                "--next",
                "Confirm B2 exclusion with advisor on Friday",
                "--date",
                "2026-11-05",
                "--kind",
                "experiment",
                "--attach-changed",
                "--entry-key",
                "2026-11-05-curve-a-refit",
                "--dry-run",
            ],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_dr, 0, msg=err_dr)
        self.assertFalse(dr_res["changed"])
        self.assertTrue(dr_res["data"]["dry_run"])
        self.assertEqual(len(dr_res["data"]["revised_modified"]), 1)
        self.assertEqual(len(dr_res["data"]["attached_new"]), 1)
        self.assertEqual(len(dr_res["data"]["skipped_duplicates"]), 1)
        self.assertEqual(dr_res["data"]["attached_new"][0]["stage"], "draft")

        # Real commit
        log_args = [
            "log",
            "--what",
            "Re-fitted Curve A and documented B2 bubble exclusion",
            "--why",
            "Control well B2 showed pressure spike >3 sigma",
            "--next",
            "Confirm B2 exclusion with advisor on Friday",
            "--date",
            "2026-11-05",
            "--kind",
            "experiment",
            "--attach-changed",
            "--entry-key",
            "2026-11-05-curve-a-refit",
            "--idempotent",
        ]
        rc_l1, l1, _, err_l1 = run_recman(log_args, root=self.root, state_dir=self.state)
        self.assertEqual(rc_l1, 0, msg=err_l1)
        self.assertTrue(l1["changed"])
        self.assertEqual(l1["data"]["entry"]["log_id"], "LOG-0001")
        self.assertEqual(l1["data"]["revised_modified"][0]["new_version"], "v1.1")
        self.assertEqual(l1["data"]["attached_new"][0]["stage"], "draft")

        # Safe idempotent retry -> changed=False, same LOG-0001
        rc_l2, l2, _, _ = run_recman(log_args, root=self.root, state_dir=self.state)
        self.assertEqual(rc_l2, 0)
        self.assertFalse(l2["changed"])
        self.assertEqual(l2["data"]["entry"]["log_id"], "LOG-0001")

        # Conflicting retry on same entry_key -> IDEMPOTENCY_CONFLICT (exit 3)
        rc_lc, lc, _, _ = run_recman(
            [
                "log",
                "--what",
                "Different text",
                "--date",
                "2026-11-05",
                "--entry-key",
                "2026-11-05-curve-a-refit",
                "--idempotent",
            ],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_lc, 3)
        self.assertEqual(lc["error"]["code"], "IDEMPOTENCY_CONFLICT")

        # Verify integrity passes with entries + records
        rc_v, v_res, _, _ = run_recman(["verify"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_v, 0)
        self.assertEqual(v_res["data"]["registry_entries"], 1)
        self.assertEqual(v_res["data"]["replayed_entries"], 1)

        # Joint lookup finds rationale in work log
        rc_lk, lk, _, _ = run_recman(["lookup", "bubble"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_lk, 0)
        self.assertEqual(lk["data"]["log_count"], 1)
        self.assertEqual(lk["data"]["log_matches"][0]["log_id"], "LOG-0001")

        # Single atomic `undo --steps 1` reverts BOTH LOG-0001 AND the auto-attached/auto-revised files!
        rc_u, u_res, _, err_u = run_recman(["undo", "--steps", "1"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_u, 0, msg=err_u)
        self.assertEqual(u_res["data"]["affected_log_ids"], ["LOG-0001"])
        self.assertEqual(len(u_res["data"]["affected_file_ids"]), 2)

        rc_logs0, logs0, _, _ = run_recman(["logs"], root=self.root, state_dir=self.state)
        self.assertEqual(logs0["data"]["count"], 0)
        rc_list0, list0, _, _ = run_recman(["list"], root=self.root, state_dir=self.state)
        self.assertEqual(list0["data"]["count"], 1)
        self.assertEqual(list0["data"]["records"][0]["version"], "v1.0")

        # Redo restores BOTH LOG-0001 and both file changes
        rc_rd, rd_res, _, err_rd = run_recman(["redo", "--steps", "1"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_rd, 0, msg=err_rd)
        self.assertEqual(rd_res["data"]["affected_log_ids"], ["LOG-0001"])
        rc_logs1, logs1, _, _ = run_recman(["logs"], root=self.root, state_dir=self.state)
        self.assertEqual(logs1["data"]["count"], 1)

        # Idempotent undo --to TX before log
        rc_ut1, ut1, _, _ = run_recman(["undo", "--to", tx_before_log, "--idempotent"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_ut1, 0)
        self.assertTrue(ut1["changed"])
        rc_ut2, ut2, _, _ = run_recman(["undo", "--to", tx_before_log, "--idempotent"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_ut2, 0)
        self.assertFalse(ut2["changed"])

        # Interactive 4-prompt mode (-i) for novice human terminal users
        rc_int, _, out_int, err_int = run_recman(
            ["log", "-i"],
            root=self.root,
            state_dir=self.state,
            as_json=False,
            stdin_text="Guided human note\nBecause advisor asked\nRe-run tomorrow\ny\n",
        )
        self.assertEqual(rc_int, 0, msg=err_int)
        self.assertIn("LOG-0001", out_int)
        self.assertEqual(before, tree_hashes(self.root))

    def test_promote_official_only_bridge_digest_offline_html_and_salvage(self) -> None:
        (self.root / "results").mkdir(parents=True)
        (self.root / "drafts").mkdir(parents=True)
        good_tbl = self.root / "results" / "table1_main.csv"
        good_tbl.write_text("metric,value\nflux,42.5\n", encoding="utf-8")
        rough_tbl = self.root / "drafts" / "table_rough.csv"
        rough_tbl.write_text("metric,value\nflux,99.9\n", encoding="utf-8")

        run_recman(["init", "--label", "XSS <script>alert(1)</script> Study"], root=self.root, state_dir=self.state)

        # Attach both via log --attach-changed -> both start as stage=draft
        rc_l, l_res, _, err_l = run_recman(
            [
                "log",
                "Generated initial tables <script>alert('xss')</script>",
                "--why",
                "Exploratory pass before QC",
                "--next",
                "Verify Table 1 before promoting",
                "--date",
                "2026-12-20",
                "--kind",
                "analysis",
                "--attach-changed",
            ],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_l, 0, msg=err_l)
        self.assertEqual(len(l_res["data"]["attached_new"]), 2)

        # Link evidence IDs to both, promote only results/table1_main.csv
        run_recman(["link", "results/table1_main.csv", "--evidence", "P1-EV-01"], root=self.root, state_dir=self.state)
        run_recman(["link", "drafts/table_rough.csv", "--evidence", "P1-EV-DRAFT"], root=self.root, state_dir=self.state)
        rc_p, p_res, _, err_p = run_recman(
            ["promote", "results/table1_main.csv", "--stage", "milestone", "--ver", "v1.0", "--note", "Advisor verified"],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_p, 0, msg=err_p)
        self.assertEqual(p_res["data"]["stage"], "milestone")
        self.assertEqual(p_res["data"]["version"], "v1.0")

        # 1) Export WITHOUT --official-only -> emits unpromoted_draft_evidence_warnings
        out_warn = self.out / "with_drafts"
        rc_ew, ew, _, _ = run_recman(
            ["export", "--out-dir", str(out_warn), "--formats", "bridge", "--evidence-only"],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_ew, 0)
        bm_warn = ew["data"]["bridge_meta"]
        self.assertEqual(bm_warn["bridge_rows_exported"], 2)
        self.assertEqual(bm_warn["draft_rows_included"], 1)
        self.assertEqual(len(bm_warn["unpromoted_draft_evidence_warnings"]), 1)

        # 2) Export WITH --official-only + all 6 formats -> zero rough drafts leak!
        out_off = self.out / "official_handoff"
        rc_eo, eo, _, err_eo = run_recman(
            [
                "export",
                "--out-dir",
                str(out_off),
                "--formats",
                "all",
                "--manuscript-scope",
                "paper-1",
                "--evidence-only",
                "--official-only",
            ],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_eo, 0, msg=err_eo)
        for fmt in ("csv", "bridge", "md", "json", "log", "html"):
            self.assertTrue(Path(eo["data"]["files"][fmt]).is_file(), msg=f"Missing format {fmt}")

        bm_off = eo["data"]["bridge_meta"]
        self.assertEqual(bm_off["bridge_rows_exported"], 1)
        self.assertEqual(bm_off["draft_rows_skipped"], 1)
        self.assertEqual(bm_off["draft_rows_included"], 0)

        with Path(eo["data"]["files"]["bridge"]).open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(len(rows[0]), 17)  # exact v1.1 17-column contract preserved
        self.assertEqual(len(rows), 2)  # header + 1 official row
        self.assertEqual(rows[1][1], "P1-EV-01")

        # Readable research_log.md exported
        log_md = Path(eo["data"]["files"]["log"]).read_text(encoding="utf-8")
        self.assertIn("LOG-0001", log_md)
        self.assertIn("Exploratory pass before QC", log_md)

        # 3) Weekly lab-meeting digest
        digest_md_path = self.out / "weekly_digest.md"
        rc_dg, dg, _, err_dg = run_recman(
            ["digest", "--days", "7", "--out", str(digest_md_path)],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_dg, 0, msg=err_dg)
        self.assertTrue(digest_md_path.is_file())
        self.assertEqual(dg["data"]["summary"]["work_logs"], 1)
        self.assertEqual(dg["data"]["summary"]["official_and_milestone_files"], 1)
        self.assertEqual(dg["data"]["summary"]["draft_files"], 1)
        self.assertIn("results/table1_main.csv", dg["data"]["markdown"])
        self.assertIn("drafts/table_rough.csv", dg["data"]["markdown"])

        # 4) Offline single-file HTML Workbench security & offline verification
        html_path = self.out / "standalone_workbench.html"
        rc_vw, vw, _, err_vw = run_recman(["view", "--out", str(html_path)], root=self.root, state_dir=self.state)
        self.assertEqual(rc_vw, 0, msg=err_vw)
        self.assertTrue(vw["data"]["offline"])
        self.assertEqual(vw["data"]["external_dependencies"], 0)
        html_text = html_path.read_text(encoding="utf-8")
        # Must NOT contain external CDN/HTTP script or stylesheet tags
        self.assertIsNone(re.search(r'<script[^>]+src=', html_text, flags=re.IGNORECASE))
        self.assertIsNone(re.search(r'<link[^>]+href=["\']https?://', html_text, flags=re.IGNORECASE))
        # XSS payload must be escaped inside <title> and inside embedded JSON payload (`</script>` escaped as `\u003c/script\u003e`)
        self.assertNotIn("<script>alert(1)</script>", html_text)
        self.assertNotIn("<script>alert('xss')</script>", html_text)
        self.assertIn("\\u003c/script\\u003e", html_text)

        # 5) WAL corruption salvage + backup restore preserve BOTH records AND entries!
        hist_path = self.state / "history.jsonl"
        with hist_path.open("ab") as f:
            f.write(b"\xff\xfe{CORRUPT_TAIL_LINE\n")
        rc_vbad, vbad, _, _ = run_recman(["verify"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_vbad, 5)
        self.assertEqual(vbad["error"]["code"], "HISTORY_CORRUPT")

        rc_sb, sb, _, err_sb = run_recman(["rebuild", "--salvage"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_sb, 0, msg=err_sb)
        self.assertEqual(sb["data"]["entries_count"], 1)
        self.assertEqual(sb["data"]["records_count"], 2)

        rc_vok, _, _, _ = run_recman(["verify"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_vok, 0)

        # Restore exported bundle.json into a brand-new state dir
        state2 = self.tmp / "restored_state"
        rc_rst, rst, _, err_rst = run_recman(
            ["restore-backup", eo["data"]["files"]["json"]], root=self.root, state_dir=state2
        )
        self.assertEqual(rc_rst, 0, msg=err_rst)
        self.assertEqual(rst["data"]["entries_restored"], 1)
        self.assertEqual(rst["data"]["records_restored"], 2)
        rc_v2, _, _, _ = run_recman(["verify"], root=self.root, state_dir=state2)
        self.assertEqual(rc_v2, 0)

    def test_legacy_v100rc2_ledger_upgrade_seamless(self) -> None:
        """A pure v1.0.0rc2 ledger (no entries, no next_log_seq, no stage field) verifies and upgrades cleanly."""
        f1 = self.root / "legacy_note.md"
        f1.write_text("# Legacy Note\n", encoding="utf-8")
        digest = hashlib.sha256(f1.read_bytes()).hexdigest()
        self.state.mkdir(parents=True)
        legacy_rec = {
            "file_id": "REC-0001",
            "rel_path": "legacy_note.md",
            "title": "Legacy Note",
            "record_date": "2026-10-01",
            "version": "v1.0",
            "category": "reading",
            "status": "active",
            "sha256": digest,
            "size_bytes": f1.stat().st_size,
            "mtime_utc": "2026-10-01T00:00:00Z",
            "note": "",
            "cite_keys": [],
            "evidence_ids": [],
            "supersedes": None,
            "registered_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-01T00:00:00Z",
            "revisions": [
                {
                    "rev_no": 1,
                    "version": "v1.0",
                    "record_date": "2026-10-01",
                    "rel_path": "legacy_note.md",
                    "sha256": digest,
                    "size_bytes": f1.stat().st_size,
                    "note": "",
                    "timestamp": "2026-10-01T00:00:00Z",
                }
            ],
        }
        legacy_reg = {
            "schema_version": "1.0",
            "tool_version": "1.0.0rc2",
            "root_label": "Legacy-RC2",
            "created_at": "2026-10-01T00:00:00Z",
            "last_tx_id": "TX-0001",
            "next_seq": 2,
            "records": {"REC-0001": legacy_rec},
        }
        legacy_hist = [
            {
                "tx_id": "TX-0000",
                "timestamp": "2026-10-01T00:00:00Z",
                "action": "init",
                "summary": "初始化",
                "targets": [],
                "before_next_seq": 1,
                "after_next_seq": 1,
                "changes": {},
                "meta": {"root_label": "Legacy-RC2", "created_at": "2026-10-01T00:00:00Z"},
            },
            {
                "tx_id": "TX-0001",
                "timestamp": "2026-10-01T00:00:00Z",
                "action": "register",
                "summary": "登记 REC-0001",
                "targets": ["REC-0001"],
                "before_next_seq": 1,
                "after_next_seq": 2,
                "changes": {"REC-0001": {"before": None, "after": legacy_rec}},
            },
        ]
        (self.state / "registry.json").write_text(json.dumps(legacy_reg, indent=2), encoding="utf-8")
        (self.state / "history.jsonl").write_text(
            "".join(json.dumps(ev) + "\n" for ev in legacy_hist), encoding="utf-8"
        )

        rc_v, v_res, _, err_v = run_recman(["verify"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_v, 0, msg=err_v)
        self.assertEqual(v_res["data"]["status"], "ok")

        rc_ls, ls_res, _, _ = run_recman(["list"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_ls, 0)
        self.assertEqual(ls_res["data"]["records"][0]["stage"], "official")

        # Add a new work log on top of the legacy rc2 ledger and re-verify
        rc_l, l_res, _, err_l = run_recman(
            ["log", "Continued legacy project with rc3", "--why", "Seamless upgrade test", "--date", "2026-12-28"],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_l, 0, msg=err_l)
        self.assertEqual(l_res["data"]["entry"]["log_id"], "LOG-0001")
        rc_v2, _, _, err_v2 = run_recman(["verify"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_v2, 0, msg=err_v2)

    def test_all_subcommand_help_and_digest_md_out_alias(self) -> None:
        """Every CLI --help (root + all 31 subcommands) exits 0 and digest accepts --md-out."""
        proc_root = subprocess.run([sys.executable, str(RECMAN_PY), "--help"], capture_output=True, text=True)
        self.assertEqual(proc_root.returncode, 0, msg=proc_root.stderr)

        rc_s, s_res, _, err_s = run_recman(["schema"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_s, 0, msg=err_s)
        cmds = sorted(s_res["data"]["commands"].keys())
        self.assertEqual(len(cmds), 31)
        for cmd in cmds:
            proc_c = subprocess.run([sys.executable, str(RECMAN_PY), cmd, "--help"], capture_output=True, text=True)
            self.assertEqual(proc_c.returncode, 0, msg=f"{cmd} --help failed: {proc_c.stderr}")

        # Verify digest --md-out alias works identically to --out
        rc_i, _, _, err_i = run_recman(["init", "--label", "DigestAliasTest"], root=self.root, state_dir=self.state)
        self.assertEqual(rc_i, 0, msg=err_i)
        rc_l, _, _, err_l = run_recman(
            ["log", "Checked digest alias", "--date", "2026-12-20", "--cite", "Demo2026"],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_l, 0, msg=err_l)
        md_alias = self.out / "weekly_via_md_out.md"
        rc_d, d_res, _, err_d = run_recman(
            ["digest", "--since", "2026-12-15", "--md-out", str(md_alias)],
            root=self.root,
            state_dir=self.state,
        )
        self.assertEqual(rc_d, 0, msg=err_d)
        self.assertTrue(md_alias.is_file())
        md_text = md_alias.read_text(encoding="utf-8")
        self.assertIn("引文: Demo2026", md_text)
        self.assertNotIn("evidence=[]", md_text)


if __name__ == "__main__":
    unittest.main()
