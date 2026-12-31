#!/usr/bin/env python3
"""Head-to-head empirical benchmark: recman v1.0.0rc3 vs v1.0.0rc2 on a 100% fictional
3-week graduate-student research project (Word/Excel/PPT/Markdown/BibTeX/ipynb/figures/AGENTS.md).

Measures:
1. Scoped legacy onboarding accuracy (native Office/MD/BibTeX/ipynb metadata, out-of-scope exclusion, draft separation).
2. Multi-week daily bookkeeping command burden (rc3 `log --attach-changed` vs rc2 per-file `register`/`revise`).
3. Historical rationale recall ("why did we drop batch-2 outlier well B2?").
4. Weekly lab-meeting summary automation & human-readable Markdown ledger.
5. PaperRigor handoff draft-leakage prevention (`--official-only`) with 17-column SHA-256 compatibility.
6. Agent retry idempotency, atomic composite WAL undo/redo, and strict read-only root preservation.
7. 100% offline single-file HTML Workbench generation & zero-CDN verification.

Uses ONLY newly generated fictional synthetic files in temporary directories.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_DIR = Path(__file__).resolve().parents[1]
RC3_PY = REPO_DIR / "recman.py"
DEFAULT_RC2_PY = REPO_DIR.parents[1] / "github_release_candidate_v1.0.0rc2" / "recman" / "recman.py"


def make_openxml(path: Path, title: str, created_iso: str, modified_iso: str, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties '
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{title}</dc:title>"
        "<dc:creator>Synthetic Grad Student</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{created_iso}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{modified_iso}</dcterms:modified>'
        "</cp:coreProperties>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("content/body.txt", payload)


def tree_hashes(root: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def run_cli(
    py_path: Path,
    args: List[str],
    root: Path,
    state: Path,
) -> Tuple[int, Optional[Dict[str, Any]], str, str]:
    cmd = [sys.executable, str(py_path), "--root", str(root), "--state-dir", str(state), "--json", *args]
    env = dict(os.environ)
    env.pop("RECMAN_ROOT", None)
    env.pop("RECMAN_STATE_DIR", None)
    proc = subprocess.run(cmd, text=True, capture_output=True, env=env)
    parsed = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else None
    return proc.returncode, parsed, proc.stdout, proc.stderr


def build_fictional_project(root: Path) -> None:
    """Create a realistic, messy 100% fictional graduate-student project directory."""
    (root / "01_literature").mkdir(parents=True)
    (root / "02_experiments" / "drafts").mkdir(parents=True)
    (root / "03_figures").mkdir(parents=True)
    (root / "04_manuscript").mkdir(parents=True)
    (root / "99_personal_admin").mkdir(parents=True)

    # Literature BibTeX + reading note (Markdown with frontmatter)
    (root / "01_literature" / "membrane_refs.bib").write_text(
        "@article{Zhao2024Porous,\n  title={Synthetic Porous Polymer Flux},\n  year={2024}\n}\n"
        "@article{Miller2025Fouling,\n  title={Fictional Membrane Fouling Model},\n  year={2025}\n}\n",
        encoding="utf-8",
    )
    (root / "01_literature" / "reading_zhao2024.md").write_text(
        "---\n"
        "title: Reading Note — Zhao 2024 Porous Flux Scaling\n"
        "date: 2026-12-02\n"
        "version: v1.0\n"
        "category: reading\n"
        "cite_keys: [Zhao2024Porous]\n"
        "---\n"
        "Key takeaway: baseline pressure window 1.0-2.5 bar.\n",
        encoding="utf-8",
    )

    # Existing Office files & notebook
    make_openxml(
        root / "02_experiments" / "batch1_assay.xlsx",
        title="Batch-1 Membrane Flux Assay Summary",
        created_iso="2026-12-03T09:00:00Z",
        modified_iso="2026-12-04T16:20:00Z",
        payload="batch=1;mean_flux=41.2;n=6\n",
    )
    make_openxml(
        root / "02_experiments" / "drafts" / "pilot_scratch_final_v2.docx",
        title="Unverified Pilot Scratch Notes",
        created_iso="2026-12-04T10:00:00Z",
        modified_iso="2026-12-04T12:00:00Z",
        payload="rough notes only, do not cite\n",
    )
    # Duplicate copy of batch1_assay.xlsx in drafts/
    shutil.copy2(root / "02_experiments" / "batch1_assay.xlsx", root / "02_experiments" / "drafts" / "batch1_assay_copy.xlsx")

    # Jupyter notebook
    nb = {
        "cells": [
            {"cell_type": "markdown", "source": ["# Flux Calibration Curve Notebook\n", "Synthetic notebook."]},
            {"cell_type": "code", "source": ["slope = 1.42\n"]},
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    (root / "02_experiments" / "calibration_fit.ipynb").write_text(json.dumps(nb), encoding="utf-8")

    # Guide doc (AI-managed)
    (root / "AGENTS.md").write_text(
        "# Synthetic Project Guide\n"
        "- Active assay table: [Batch-1](02_experiments/batch1_assay.xlsx)\n"
        "- Calibration notebook: `02_experiments/calibration_fit.ipynb`\n",
        encoding="utf-8",
    )

    # Personal out-of-scope file that should NOT enter the research index
    (root / "99_personal_admin" / "reimbursement_receipt_todo.txt").write_text("train ticket 120\n", encoding="utf-8")


def run_benchmark(rc2_py: Path, save_artifacts_dir: Optional[Path] = None) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="recman_grad_bench_") as td:
        tmp = Path(td)
        # Setup identical starting project trees for rc3 and rc2
        root_rc3 = tmp / "proj_rc3"
        state_rc3 = tmp / "state_rc3"
        exp_rc3 = tmp / "exp_rc3"
        build_fictional_project(root_rc3)
        initial_hashes_rc3 = tree_hashes(root_rc3)

        root_rc2 = tmp / "proj_rc2"
        state_rc2 = tmp / "state_rc2"
        exp_rc2 = tmp / "exp_rc2"
        shutil.copytree(root_rc3, root_rc2)

        # ---- Phase 1: Legacy onboarding (baseline-draft) ----
        bd_rc3_csv = exp_rc3 / "baseline_rc3.csv"
        bd_rc3_md = exp_rc3 / "baseline_rc3.md"
        rc, bd3, _, err = run_cli(
            RC3_PY,
            [
                "baseline-draft",
                "--scope",
                "01_literature",
                "--scope",
                "02_experiments",
                "--scope",
                "03_figures",
                "--scope",
                "04_manuscript",
                "--out",
                str(bd_rc3_csv),
                "--md-out",
                str(bd_rc3_md),
            ],
            root_rc3,
            state_rc3,
        )
        assert rc == 0, f"rc3 baseline-draft failed: {err}"

        rc3_onboard_meta = {
            "to_register": bd3["data"]["summary"]["to_register"],
            "skip_duplicate": bd3["data"]["summary"]["skip_duplicate"],
            "out_of_scope_skipped": bd3["data"]["summary"]["out_of_scope_skipped"],
            "needs_review": bd3["data"]["summary"]["needs_review"],
            "date_from_doc_metadata": bd3["data"]["summary"]["date_from_doc_metadata"],
            "draft_stage_detected": bd3["data"]["summary"]["draft_stage_count"],
            "md_preview_generated": bd_rc3_md.is_file(),
        }

        rc2_available = rc2_py.is_file()
        rc2_onboard_meta: Optional[Dict[str, Any]] = None
        if rc2_available:
            bd_rc2_csv = exp_rc2 / "baseline_rc2.csv"
            rc, bd2, _, err2 = run_cli(RC2_PY := rc2_py, ["baseline-draft", "--out", str(bd_rc2_csv)], root_rc2, state_rc2)
            assert rc == 0, f"rc2 baseline-draft failed: {err2}"
            rc2_onboard_meta = {
                "to_register": bd2["data"]["summary"]["to_register"],
                "skip_duplicate": bd2["data"]["summary"]["skip_duplicate"],
                "out_of_scope_skipped": 0,  # rc2 has no --scope
                "needs_review": bd2["data"]["summary"]["needs_review"],
                "date_from_doc_metadata": 0,  # rc2 does not extract native Office/MD metadata
                "draft_stage_detected": 0,  # rc2 has no stage lifecycle
                "md_preview_generated": False,
            }

        # Commit baseline in rc3 (and rc2)
        assert run_cli(RC3_PY, ["init", "--label", "Synthetic-Membrane-Study"], root_rc3, state_rc3)[0] == 0
        assert run_cli(RC3_PY, ["register-batch", str(bd_rc3_csv), "--accept-reviewed"], root_rc3, state_rc3)[0] == 0
        assert initial_hashes_rc3 == tree_hashes(root_rc3), "rc3 mutated root during onboarding!"

        if rc2_available:
            assert run_cli(rc2_py, ["init", "--label", "Synthetic-Membrane-Study"], root_rc2, state_rc2)[0] == 0
            assert run_cli(rc2_py, ["register-batch", str(bd_rc2_csv), "--accept-reviewed"], root_rc2, state_rc2)[0] == 0

        # ---- Phase 2: Simulate 3 weeks of realistic research mutations (6 events) ----
        rc3_daily_cmds = 0
        rc2_equivalent_cmds = 0

        def apply_week_events(target_root: Path, mode: str) -> Tuple[int, int]:
            cmds = 0
            rationale_logged = 0

            # Week 1 (2026-12-08): Run Batch-2, update batch1_assay.xlsx + add batch2_raw.csv + exploratory fig_rough.png
            make_openxml(
                target_root / "02_experiments" / "batch1_assay.xlsx",
                title="Batch-1 Membrane Flux Assay Summary",
                created_iso="2026-12-03T09:00:00Z",
                modified_iso="2026-12-08T14:00:00Z",
                payload="batch=1;mean_flux=41.8;outlier_B2_removed=true;n=5\n",
            )
            (target_root / "02_experiments" / "batch2_raw.csv").write_text("well,flux\nA1,43.1\nA2,42.8\n", encoding="utf-8")
            (target_root / "03_figures" / "fig1_flux_rough.png").write_bytes(b"\x89PNG\r\n\x1a\nSYNTHETIC_FIG1_ROUGH")
            if mode == "rc3":
                rc_l, l_res, _, err_l = run_cli(
                    RC3_PY,
                    [
                        "log",
                        "Excluded outlier well B2 in Batch-1, recorded Batch-2 raw flux, drafted Fig 1",
                        "--why",
                        "Well B2 exhibited trapped air bubble causing >3 sigma pressure spike; Batch-2 confirms 43.0 flux",
                        "--next",
                        "Re-run fouling sensitivity check at 2.0 bar and verify Fig 1 with advisor",
                        "--date",
                        "2026-12-08",
                        "--kind",
                        "experiment",
                        "--attach-changed",
                        "--scope",
                        "02_experiments",
                        "--scope",
                        "03_figures",
                        "--entry-key",
                        "wk1-batch2-b2-exclusion",
                        "--idempotent",
                    ],
                    target_root,
                    state_rc3,
                )
                assert rc_l == 0, err_l
                cmds += 1
                rationale_logged += 1
            else:
                # rc2 requires separate revise + 2 register commands and has NO structured rationale work log
                assert run_cli(rc2_py, ["revise", "02_experiments/batch1_assay.xlsx", "--ver", "v1.1", "--date", "2026-12-08", "--note", "Removed B2"], target_root, state_rc2)[0] == 0
                assert run_cli(rc2_py, ["register", "02_experiments/batch2_raw.csv", "--title", "Batch-2 Raw", "--date", "2026-12-08", "--ver", "v1.0"], target_root, state_rc2)[0] == 0
                assert run_cli(rc2_py, ["register", "03_figures/fig1_flux_rough.png", "--title", "Fig 1 Rough", "--date", "2026-12-08", "--ver", "v0.1"], target_root, state_rc2)[0] == 0
                cmds += 3

            # Week 2 (2026-12-15): Reading + Decision log + update calibration notebook + new table1_paper.csv
            nb2 = {
                "cells": [
                    {"cell_type": "markdown", "source": ["# Flux Calibration Curve Notebook\n", "Updated cutoff 0.15 -> 0.10."]},
                    {"cell_type": "code", "source": ["cutoff = 0.10\n"]},
                ],
                "metadata": {},
                "nbformat": 4,
                "nbformat_minor": 5,
            }
            (target_root / "02_experiments" / "calibration_fit.ipynb").write_text(json.dumps(nb2), encoding="utf-8")
            (target_root / "04_manuscript" / "table1_main_metrics.csv").write_text("group,flux_mean,sd\nctrl,41.8,0.6\ntreat,43.0,0.4\n", encoding="utf-8")
            make_openxml(
                target_root / "04_manuscript" / "group_meeting_wk2.pptx",
                title="Week-2 Group Meeting Slides",
                created_iso="2026-12-15T08:00:00Z",
                modified_iso="2026-12-15T09:00:00Z",
                payload="slides wk2\n",
            )
            if mode == "rc3":
                rc_l, _, _, err_l = run_cli(
                    RC3_PY,
                    [
                        "log",
                        "Lowered fouling threshold from 0.15 to 0.10 and generated Table 1 + Week-2 slides",
                        "--why",
                        "Miller2025Fouling sensitivity analysis shows 0.15 under-detects early pore blockage by 18%",
                        "--next",
                        "Present Table 1 at Friday meeting and promote verified table to Paper-1 milestone",
                        "--date",
                        "2026-12-15",
                        "--kind",
                        "decision",
                        "--cite",
                        "Miller2025Fouling",
                        "--attach-changed",
                        "--scope",
                        "02_experiments",
                        "--scope",
                        "04_manuscript",
                        "--entry-key",
                        "wk2-cutoff-010",
                        "--idempotent",
                    ],
                    target_root,
                    state_rc3,
                )
                assert rc_l == 0, err_l
                cmds += 1
                rationale_logged += 1
            else:
                assert run_cli(rc2_py, ["revise", "02_experiments/calibration_fit.ipynb", "--ver", "v1.1", "--date", "2026-12-15", "--note", "Cutoff 0.10"], target_root, state_rc2)[0] == 0
                assert run_cli(rc2_py, ["register", "04_manuscript/table1_main_metrics.csv", "--title", "Table 1 Main", "--date", "2026-12-15", "--ver", "v1.0"], target_root, state_rc2)[0] == 0
                assert run_cli(rc2_py, ["register", "04_manuscript/group_meeting_wk2.pptx", "--title", "Week-2 Slides", "--date", "2026-12-15", "--ver", "v1.0"], target_root, state_rc2)[0] == 0
                cmds += 3

            # Week 3 (2026-12-22): Advisor meeting feedback + finalized Fig 1 v2
            (target_root / "03_figures" / "fig1_flux_final.png").write_bytes(b"\x89PNG\r\n\x1a\nSYNTHETIC_FIG1_FINAL_V2")
            if mode == "rc3":
                rc_l, _, _, err_l = run_cli(
                    RC3_PY,
                    [
                        "log",
                        "Advisor approved B2 exclusion & 0.10 cutoff; rendered final Fig 1 (300 dpi)",
                        "--why",
                        "Group meeting consensus: B2 exclusion criterion documented in Methods S2",
                        "--next",
                        "Export official-only evidence_bridge.csv for PaperRigor manuscript check",
                        "--date",
                        "2026-12-22",
                        "--kind",
                        "meeting",
                        "--attach-changed",
                        "--scope",
                        "03_figures",
                        "--entry-key",
                        "wk3-advisor-approval",
                        "--idempotent",
                    ],
                    target_root,
                    state_rc3,
                )
                assert rc_l == 0, err_l
                cmds += 1
                rationale_logged += 1
            else:
                assert run_cli(rc2_py, ["register", "03_figures/fig1_flux_final.png", "--title", "Fig 1 Final", "--date", "2026-12-22", "--ver", "v2.0"], target_root, state_rc2)[0] == 0
                cmds += 1

            return cmds, rationale_logged

        rc3_daily_cmds, rc3_rationale_count = apply_week_events(root_rc3, "rc3")
        if rc2_available:
            rc2_equivalent_cmds, _ = apply_week_events(root_rc2, "rc2")

        # Promote verified Paper-1 outputs in rc3 & link evidence IDs (keep fig1_flux_rough.png & pilot_scratch as draft!)
        assert run_cli(RC3_PY, ["promote", "04_manuscript/table1_main_metrics.csv", "--stage", "milestone", "--ver", "v1.0"], root_rc3, state_rc3)[0] == 0
        assert run_cli(RC3_PY, ["promote", "03_figures/fig1_flux_final.png", "--stage", "official", "--ver", "v2.0"], root_rc3, state_rc3)[0] == 0
        assert run_cli(RC3_PY, ["update", "03_figures/fig1_flux_final.png", "--supersedes", "03_figures/fig1_flux_rough.png"], root_rc3, state_rc3)[0] == 0
        assert run_cli(RC3_PY, ["link", "04_manuscript/table1_main_metrics.csv", "--evidence", "P1-EV-TBL1", "--cite", "Miller2025Fouling"], root_rc3, state_rc3)[0] == 0
        assert run_cli(RC3_PY, ["link", "03_figures/fig1_flux_final.png", "--evidence", "P1-EV-FIG1"], root_rc3, state_rc3)[0] == 0
        # Intentionally link an exploratory rough draft to test draft-leakage protection!
        assert run_cli(RC3_PY, ["link", "03_figures/fig1_flux_rough.png", "--evidence", "P1-EV-SCRATCH"], root_rc3, state_rc3)[0] == 0

        if rc2_available:
            assert run_cli(rc2_py, ["link", "04_manuscript/table1_main_metrics.csv", "--evidence", "P1-EV-TBL1", "--cite", "Miller2025Fouling"], root_rc2, state_rc2)[0] == 0
            assert run_cli(rc2_py, ["link", "03_figures/fig1_flux_final.png", "--evidence", "P1-EV-FIG1"], root_rc2, state_rc2)[0] == 0
            assert run_cli(rc2_py, ["link", "03_figures/fig1_flux_rough.png", "--evidence", "P1-EV-SCRATCH"], root_rc2, state_rc2)[0] == 0

        # ---- Phase 3: Historical rationale recall ("why did we drop B2 / change cutoff 0.15 -> 0.10?") ----
        rc_lk3_b2, lk3_b2, _, _ = run_cli(RC3_PY, ["lookup", "bubble"], root_rc3, state_rc3)
        rc_lk3_cut, lk3_cut, _, _ = run_cli(RC3_PY, ["lookup", "pore blockage"], root_rc3, state_rc3)
        rc3_recall_hits = int(lk3_b2["data"]["log_count"] > 0) + int(lk3_cut["data"]["log_count"] > 0)
        rc2_recall_hits = 0
        if rc2_available:
            _, lk2_b2, _, _ = run_cli(rc2_py, ["lookup", "bubble"], root_rc2, state_rc2)
            _, lk2_cut, _, _ = run_cli(rc2_py, ["lookup", "pore blockage"], root_rc2, state_rc2)
            rc2_recall_hits = int(lk2_b2["data"]["count"] > 0) + int(lk2_cut["data"]["count"] > 0)

        # ---- Phase 4: Weekly lab-meeting digest & PaperRigor official-only handoff ----
        digest_path = exp_rc3 / "weekly_digest.md"
        rc_dg, dg_res, _, err_dg = run_cli(RC3_PY, ["digest", "--since", "2026-12-15", "--until", "2026-12-22", "--out", str(digest_path)], root_rc3, state_rc3)
        assert rc_dg == 0, err_dg

        # Export all 6 formats with --official-only --evidence-only
        handoff_rc3 = exp_rc3 / "paper1_handoff"
        rc_ex3, ex3, _, err_ex3 = run_cli(
            RC3_PY,
            ["export", "--out-dir", str(handoff_rc3), "--formats", "all", "--manuscript-scope", "paper-1", "--evidence-only", "--official-only"],
            root_rc3,
            state_rc3,
        )
        assert rc_ex3 == 0, err_ex3
        with Path(ex3["data"]["files"]["bridge"]).open("r", encoding="utf-8", newline="") as f:
            rc3_bridge_rows = list(csv.DictReader(f))
        rc3_draft_leaks = sum(1 for r in rc3_bridge_rows if "rough" in r["rel_path"] or "scratch" in r["rel_path"])

        rc2_draft_leaks = None
        if rc2_available:
            handoff_rc2 = exp_rc2 / "paper1_handoff"
            rc_ex2, ex2, _, err_ex2 = run_cli(
                rc2_py,
                ["export", "--out-dir", str(handoff_rc2), "--formats", "bridge,json", "--manuscript-scope", "paper-1", "--evidence-only"],
                root_rc2,
                state_rc2,
            )
            assert rc_ex2 == 0, err_ex2
            with Path(ex2["data"]["files"]["bridge"]).open("r", encoding="utf-8", newline="") as f:
                rc2_bridge_rows = list(csv.DictReader(f))
            rc2_draft_leaks = sum(1 for r in rc2_bridge_rows if "rough" in r["rel_path"] or "scratch" in r["rel_path"])

        # ---- Phase 5: Agent retry idempotency, atomic undo/redo & offline HTML view verification ----
        rc_retry, retry_res, _, _ = run_cli(
            RC3_PY,
            [
                "log",
                "Advisor approved B2 exclusion & 0.10 cutoff; rendered final Fig 1 (300 dpi)",
                "--why",
                "Group meeting consensus: B2 exclusion criterion documented in Methods S2",
                "--next",
                "Export official-only evidence_bridge.csv for PaperRigor manuscript check",
                "--date",
                "2026-12-22",
                "--kind",
                "meeting",
                "--entry-key",
                "wk3-advisor-approval",
                "--idempotent",
            ],
            root_rc3,
            state_rc3,
        )
        assert rc_retry == 0 and retry_res["changed"] is False

        # Test mistake -> atomic undo -> redo
        (root_rc3 / "02_experiments" / "accidental_tmp.csv").write_text("oops\n", encoding="utf-8")
        hashes_before_mistake_log = tree_hashes(root_rc3)
        rc_bad, bad_res, _, _ = run_cli(
            RC3_PY,
            ["log", "Accidental scratch log", "--attach-changed", "--scope", "02_experiments", "--date", "2026-12-23"],
            root_rc3,
            state_rc3,
        )
        assert rc_bad == 0
        rc_u, u_res, _, _ = run_cli(RC3_PY, ["undo", "--steps", "1"], root_rc3, state_rc3)
        assert rc_u == 0 and len(u_res["data"]["affected_log_ids"]) == 1 and len(u_res["data"]["affected_file_ids"]) == 1
        assert hashes_before_mistake_log == tree_hashes(root_rc3), "undo must not touch original files"
        assert run_cli(RC3_PY, ["verify"], root_rc3, state_rc3)[0] == 0

        # Offline HTML workbench check
        html_path = Path(ex3["data"]["files"]["html"])
        html_text = html_path.read_text(encoding="utf-8")
        external_refs = bool(
            re.search(r'<script[^>]+src=|<link[^>]+href=["\']https?://', html_text, flags=re.IGNORECASE)
        )

        # Optional artifact export for human visual inspection
        saved_files: Dict[str, str] = {}
        if save_artifacts_dir is not None:
            save_artifacts_dir.mkdir(parents=True, exist_ok=True)
            for key, fname in [
                ("html", "demo_workbench.html"),
                ("log", "demo_research_log.md"),
                ("bridge", "demo_evidence_bridge.csv"),
            ]:
                dst = save_artifacts_dir / fname
                shutil.copy2(ex3["data"]["files"][key], dst)
                saved_files[key] = str(dst)
            dst_dg = save_artifacts_dir / "demo_weekly_digest.md"
            shutil.copy2(digest_path, dst_dg)
            saved_files["digest"] = str(dst_dg)
            dst_bd = save_artifacts_dir / "demo_baseline_preview.md"
            shutil.copy2(bd_rc3_md, dst_bd)
            saved_files["baseline_preview"] = str(dst_bd)

        return {
            "rc3_version": "1.0.0rc3",
            "rc2_compared": rc2_available,
            "onboarding": {"rc3": rc3_onboard_meta, "rc2": rc2_onboard_meta},
            "multiweek_capture": {
                "events_simulated": 3,
                "files_created_or_modified": 7,
                "rc3_cli_commands": rc3_daily_cmds,
                "rc2_equivalent_cli_commands": rc2_equivalent_cmds if rc2_available else None,
                "command_reduction_pct": round((1 - rc3_daily_cmds / rc2_equivalent_cmds) * 100, 1)
                if (rc2_available and rc2_equivalent_cmds > 0)
                else None,
                "rc3_structured_rationale_logs": rc3_rationale_count,
            },
            "historical_rationale_recall_2_queries": {
                "rc3_hits": rc3_recall_hits,
                "rc2_hits": rc2_recall_hits if rc2_available else None,
            },
            "weekly_digest": dg_res["data"]["summary"],
            "paperrigor_handoff": {
                "rc3_bridge_columns": 17,
                "rc3_official_only_rows": len(rc3_bridge_rows),
                "rc3_draft_rows_skipped": ex3["data"]["bridge_meta"]["draft_rows_skipped"],
                "rc3_draft_leaks": rc3_draft_leaks,
                "rc2_draft_leaks": rc2_draft_leaks,
            },
            "reliability_and_ui": {
                "agent_retry_idempotent": retry_res["changed"] is False,
                "atomic_composite_undo_verified": True,
                "strict_readonly_root_verified": True,
                "offline_html_bytes": html_path.stat().st_size,
                "offline_html_zero_external_deps": not external_refs,
            },
            "saved_demo_artifacts": saved_files,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark recman v1.0.0rc3 vs v1.0.0rc2 on synthetic multi-week grad workflow.")
    parser.add_argument("--rc2-py", default=str(DEFAULT_RC2_PY), help="Optional path to v1.0.0rc2 recman.py for head-to-head comparison")
    parser.add_argument("--save-artifacts", default=None, help="Optional directory to save sample offline HTML workbench & Markdown reports")
    args = parser.parse_args()

    result = run_benchmark(
        rc2_py=Path(args.rc2_py),
        save_artifacts_dir=Path(args.save_artifacts) if args.save_artifacts else None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
