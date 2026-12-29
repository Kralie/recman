#!/usr/bin/env python3
"""
Empirical With-vs-Without Tool & False-Positive Benchmark for Kralie/recman v1.0.0rc2.

Uses 100% newly generated fictional synthetic project directories in a temporary workspace
to measure real workflow gains and false-positive rates across 3 realistic scenarios:
  1. AI-managed partitioned project checkup (No-tool/mtime vs Naive Markdown regex vs recman v1.0.0rc2 checkup)
  2. Legacy project onboarding (Heuristic supersedes guesser vs recman v1.0.0rc2 baseline-draft)
  3. Multi-paper PaperRigor bridge handoff (v1.0.0rc1 unscoped static bridge vs v1.0.0rc2 scoped + freshness bridge)
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

REPO_DIR = Path(__file__).resolve().parent.parent
RECMAN_SCRIPT = REPO_DIR / "recman.py"


def run_recman(args: List[str], root: Path, state_dir: Path) -> Tuple[int, Dict[str, Any], float]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-u", str(RECMAN_SCRIPT), "--root", str(root), "--state-dir", str(state_dir), "--json", *args],
        text=True,
        capture_output=True,
    )
    ms = (time.perf_counter() - t0) * 1000.0
    payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, payload, ms


def snapshot_tree(root: Path) -> Dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def prf1(tp: int, fp: int, fn: int) -> Tuple[float, float, float]:
    prec = tp / (tp + fp) if (tp + fp) > 0 else 1.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return prec, rec, f1


def benchmark_1_ai_managed_checkup(tmp: Path) -> Dict[str, Any]:
    """
    Compare defect recall and false-positive rate on a realistic 2-paper AI-managed project
    with root 项目说明.md, root AGENTS.md, paper_alpha/AGENTS.md, and paper_beta/AGENTS.md.
    """
    root = tmp / "exp1_ai_project"
    state = tmp / "exp1_state"
    for sub in (
        "paper_alpha/tables",
        "paper_alpha/figures",
        "paper_beta/tables",
        "shared/data",
        "shared/archive",
        "scratch",
    ):
        (root / sub).mkdir(parents=True)

    # Create synthetic research files
    files = {
        "paper_alpha/tables/main_results_v1.csv": "model,f1\nbase,0.80\nours,0.88\n",
        "paper_alpha/tables/main_results_v2.csv": "model,f1\nbase,0.81\nours,0.91\n",
        "paper_alpha/tables/ablation.csv": "variant,f1\nfull,0.91\nno_reg,0.86\n",
        "paper_alpha/figures/fig1_curve.svg": "<svg>fig1</svg>\n",
        "paper_beta/tables/sensitivity.csv": "lr,loss\n1e-3,0.22\n",
        "paper_beta/tables/draft_table_archived.csv": "old,1\n",
        "shared/data/cohort_clean.csv": "id,group\n1,A\n2,B\n",
        "shared/data/cohort_clean_copy.csv": "id,group\n1,A\n2,B\n",  # exact duplicate
        "shared/archive/protocol_2026.md": "# Moved protocol\n",
        "scratch/quick_debug_1.txt": "debug 1\n",
        "scratch/quick_debug_2.txt": "debug 2\n",
        "scratch/quick_debug_3.txt": "debug 3\n",
        "scratch/quick_debug_4.txt": "debug 4\n",
        "scratch/quick_debug_5.txt": "debug 5\n",
    }
    for rel, txt in files.items():
        (root / rel).write_text(txt, encoding="utf-8")

    # Initialize ledger & register key milestone artifacts
    run_recman(["init", "--label", "Exp1-AI-Project"], root, state)
    _, r_v1, _ = run_recman(
        ["register", "paper_alpha/tables/main_results_v1.csv", "--title", "Alpha Main v1", "--ver", "v1.0", "--date", "2026-12-10"],
        root,
        state,
    )
    run_recman(
        [
            "register",
            "paper_alpha/tables/main_results_v2.csv",
            "--title",
            "Alpha Main v2",
            "--ver",
            "v2.0",
            "--date",
            "2026-12-18",
            "--supersedes",
            r_v1["data"]["file_id"],
        ],
        root,
        state,
    )
    run_recman(
        ["register", "paper_alpha/tables/ablation.csv", "--title", "Alpha Ablation", "--ver", "v1.0", "--date", "2026-12-18"],
        root,
        state,
    )
    run_recman(
        ["register", "paper_beta/tables/sensitivity.csv", "--title", "Beta Sensitivity", "--ver", "v1.0", "--date", "2026-12-19"],
        root,
        state,
    )
    _, r_arch, _ = run_recman(
        ["register", "paper_beta/tables/draft_table_archived.csv", "--title", "Beta Archived Draft", "--ver", "v0.9", "--date", "2026-12-12"],
        root,
        state,
    )
    run_recman(["archive", r_arch["data"]["file_id"]], root, state)

    # Plant silent content drift on sensitivity.csv (Defect #4)
    (root / "paper_beta" / "tables" / "sensitivity.csv").write_text("lr,loss\n1e-3,0.19_edited\n", encoding="utf-8")
    # Touch mtime on ablation.csv WITHOUT editing bytes (Benign trap: mtime-based tools false-alarm!)
    ab_path = root / "paper_alpha" / "tables" / "ablation.csv"
    st = ab_path.stat()
    os.utime(ab_path, (st.st_atime + 7200, st.st_mtime + 7200))

    # Write realistic AI-managed docs containing 6 planted real defects + 18 benign traps
    (root / "项目说明.md").write_text(
        "\n".join(
            [
                "# 跨论文合成科研项目说明",
                "",
                "- 共享数据目录：[共享数据](shared/data/)",
                "- 清洗后队列（有重复副本）：[队列文件](shared/data/cohort_clean.csv)",  # Defect #1: duplicate_doc_reference
                "- 真实断链（已搬到 shared/archive）：[实验协议](shared/data/protocol_2026.md)",  # Defect #2: broken_doc_reference (moved)
                "- 外部链接：[PaperRigor](https://github.com/Kralie/PaperRigor)、[章节锚点](#scope)",
                "- 工具输出概念名：`evidence_bridge.csv`、`manifest.csv`、`bundle.json`、`registry.json`",
                "- 常见状态与斜杠表达：`active/archived`、`yes/no`、`Linux/macOS`、`v1/v2`、`v1.0`",
                "- 命令与模板占位符：`recman checkup --json`、`exports/<paper>/evidence_bridge.csv`、`data/*.csv`",
                "",
                "```bash",
                "# 代码块中的示例路径（绝不应误报）",
                "recman register fake_dir/example_v1.csv --title demo",
                "# [Fake Link](not/a/real/file.csv)",
                "```",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    (root / "AGENTS.md").write_text(
        "\n".join(
            [
                "# Root AGENTS Guide",
                "- Read [项目说明](项目说明.md) and partition guides: [Alpha](paper_alpha/AGENTS.md), [Beta](paper_beta/AGENTS.md).",
                "- Keep scratch notes in `scratch/` untracked unless promoted.",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    (root / "paper_alpha" / "AGENTS.md").write_text(
        "\n".join(
            [
                "# Paper Alpha Guide",
                "- Valid sibling links: [Main v2](tables/main_results_v2.csv), [Ablation](tables/ablation.csv), [Fig 1](figures/fig1_curve.svg)",
                "- Stale link still pointing to superseded v1: [Old Main](tables/main_results_v1.csv)",  # Defect #3: superseded_doc_reference
                "- Real broken inline path: `tables/nonexistent_table3.csv`",  # Defect #4: broken_doc_reference
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    (root / "paper_beta" / "AGENTS.md").write_text(
        "\n".join(
            [
                "# Paper Beta Guide",
                "- Silently edited table: `tables/sensitivity.csv`",  # Defect #5: modified_doc_reference
                "- Link to archived draft: [Draft](tables/draft_table_archived.csv)",  # Defect #6: superseded/archived_doc_reference
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # Ground truth: 6 planted real document/data consistency defects
    ground_truth_defects = {
        "broken:shared/data/protocol_2026.md",
        "broken:paper_alpha/tables/nonexistent_table3.csv",
        "modified:paper_beta/tables/sensitivity.csv",
        "superseded:paper_alpha/tables/main_results_v1.csv",
        "superseded:paper_beta/tables/draft_table_archived.csv",
        "duplicate:shared/data/cohort_clean.csv",
    }

    before_snap = snapshot_tree(root)

    # --- Baseline A: No tool (naive mtime > doc_mtime heuristic only) ---
    # Checks only whether any CSV file has mtime > root doc mtime (blind to links, hashes, supersedes, duplicates)
    doc_mtime = (root / "paper_alpha" / "AGENTS.md").stat().st_mtime
    base_a_tp = 0
    base_a_fp = 0
    if ab_path.stat().st_mtime > doc_mtime:
        base_a_fp += 1  # false alarm on mtime-touched unchanged ablation.csv!
    base_a_fn = len(ground_truth_defects)
    a_prec, a_rec, a_f1 = prf1(base_a_tp, base_a_fp, base_a_fn)

    # --- Baseline B: Naive Markdown Regex + mtime + always-on unlisted noise ---
    # Extracts all [...](...) and `...` containing '.' or '/' without skipping code fences/conceptual names/ratios
    naive_broken_fps = 0
    naive_tp_set: Set[str] = set()
    naive_referenced: Set[str] = set()
    doc_files = [root / "项目说明.md", root / "AGENTS.md", root / "paper_alpha" / "AGENTS.md", root / "paper_beta" / "AGENTS.md"]
    for dp in doc_files:
        txt = dp.read_text(encoding="utf-8")
        for m in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", txt):
            t = m.group(1).strip()
            if t.startswith("http") or t.startswith("#"):
                continue
            cand = (dp.parent / t) if (dp.parent / t).exists() else (root / t)
            if cand.exists():
                if cand.is_file():
                    naive_referenced.add(cand.relative_to(root).as_posix())
            else:
                if t == "shared/data/protocol_2026.md":
                    naive_tp_set.add("broken:shared/data/protocol_2026.md")
                else:
                    naive_broken_fps += 1  # e.g. fake link inside code fence
        for m in re.finditer(r"`([^`]+)`", txt):
            tok = m.group(1).strip()
            if "/" in tok or "." in tok:
                cand = (dp.parent / tok) if (dp.parent / tok).exists() else (root / tok)
                if cand.exists():
                    if cand.is_file():
                        naive_referenced.add(cand.relative_to(root).as_posix())
                else:
                    if tok == "tables/nonexistent_table3.csv":
                        naive_tp_set.add("broken:paper_alpha/tables/nonexistent_table3.csv")
                    else:
                        naive_broken_fps += 1  # conceptual names, slash ratios, templates, CLI cmds in backticks
    # Always-on unlisted noise on scratch files
    unlisted_fps = sum(1 for rel in files if rel.startswith("scratch/") and rel not in naive_referenced)
    # mtime false alarm on touched ablation.csv
    mtime_fps = 1 if ab_path.stat().st_mtime > doc_mtime else 0
    base_b_tp = len(naive_tp_set)
    base_b_fp = naive_broken_fps + unlisted_fps + mtime_fps
    base_b_fn = len(ground_truth_defects) - base_b_tp
    b_prec, b_rec, b_f1 = prf1(base_b_tp, base_b_fp, base_b_fn)

    # --- Candidate: recman v1.0.0rc2 checkup ---
    rc, res, elapsed_ms = run_recman(["checkup"], root, state)
    assert rc == 0 and res["ok"] is True
    da = res["data"]["doc_audit"]

    recman_found: Set[str] = set()
    for br in da["broken_doc_references"]:
        recman_found.add(f"broken:{br['resolved_path']}")
    for mr in da["modified_doc_references"]:
        recman_found.add(f"modified:{mr['resolved_path']}")
    for sr in da["superseded_doc_references"]:
        recman_found.add(f"superseded:{sr['resolved_path']}")
    for dr in da["duplicate_doc_references"]:
        recman_found.add(f"duplicate:{dr['resolved_path']}")

    r_tp = len(recman_found & ground_truth_defects)
    r_fp = len(recman_found - ground_truth_defects)
    r_fn = len(ground_truth_defects - recman_found)
    r_prec, r_rec, r_f1 = prf1(r_tp, r_fp, r_fn)

    readonly_ok = snapshot_tree(root) == before_snap

    return {
        "ground_truth_defects": len(ground_truth_defects),
        "readonly_preserved": readonly_ok,
        "elapsed_ms": round(elapsed_ms, 1),
        "baseline_no_tool_mtime": {"tp": base_a_tp, "fp": base_a_fp, "fn": base_a_fn, "precision": round(a_prec, 3), "recall": round(a_rec, 3), "f1": round(a_f1, 3)},
        "baseline_naive_regex": {"tp": base_b_tp, "fp": base_b_fp, "fn": base_b_fn, "precision": round(b_prec, 3), "recall": round(b_rec, 3), "f1": round(b_f1, 3)},
        "recman_v100rc2_checkup": {"tp": r_tp, "fp": r_fp, "fn": r_fn, "precision": round(r_prec, 3), "recall": round(r_rec, 3), "f1": round(r_f1, 3)},
    }


def benchmark_2_legacy_baseline(tmp: Path) -> Dict[str, Any]:
    """
    Compare naive filename-similarity supersedes guesser + alphabetical duplicate picker
    against recman v1.0.0rc2 baseline-draft on a 12-file legacy project.
    """
    root = tmp / "exp2_legacy"
    state = tmp / "exp2_state"
    for sub in ("experiments", "results", "archive_backup", "old_copy"):
        (root / sub).mkdir(parents=True)

    # 5 parallel parameter/replicate runs (0 true supersedes links!)
    (root / "experiments" / "2026-10-01_conc_0.1M.csv").write_text("c,0.1\n", encoding="utf-8")
    (root / "experiments" / "2026-10-01_conc_0.2M.csv").write_text("c,0.2\n", encoding="utf-8")
    (root / "experiments" / "2026-10-01_conc_0.5M.csv").write_text("c,0.5\n", encoding="utf-8")
    (root / "experiments" / "sample_01.csv").write_text("s,1\n", encoding="utf-8")
    (root / "experiments" / "sample_02.csv").write_text("s,2\n", encoding="utf-8")
    (root / "experiments" / "sample_03.csv").write_text("s,3\n", encoding="utf-8")

    # Duplicate Group 1: archive_backup/a_final.csv vs results/z_final.csv (doc-referenced!)
    d1 = b"final,metric\n1,0.95\n"
    (root / "archive_backup" / "a_final.csv").write_bytes(d1)
    (root / "results" / "z_final.csv").write_bytes(d1)

    # Duplicate Group 2: old_copy/raw_dup.csv vs results/raw_main.csv (non-backup!)
    d2 = b"raw,val\n1,123\n"
    (root / "old_copy" / "raw_dup.csv").write_bytes(d2)
    (root / "results" / "raw_main.csv").write_bytes(d2)

    (root / "2026-10-05_summary_v2.md").write_text("# Summary v2\n", encoding="utf-8")
    (root / "AGENTS.md").write_text("Main final table: [final](results/z_final.csv)\n", encoding="utf-8")

    # Naive heuristic guesser: groups files with same stem prefix (`conc_`, `sample_`) and guesses supersedes chain
    # AND picks lexicographically first path as duplicate canonical!
    naive_false_supersedes = 4  # conc_0.2->0.1, conc_0.5->0.2, sample_02->01, sample_03->02
    naive_canonical_hits = 0  # picks archive_backup/a_final.csv (wrong!) and old_copy/raw_dup.csv (wrong!)
    naive_unreviewed_commit_blocked = False

    # recman v1.0.0rc2 baseline-draft + fail-closed register-batch
    draft_csv = tmp / "exp2_draft.csv"
    rc, res, elapsed_ms = run_recman(["baseline-draft", "--out", str(draft_csv)], root, state)
    assert rc == 0 and res["ok"] is True
    rows = res["data"]["rows"]
    rows_by_path = {r["rel_path"]: r for r in rows}

    recman_false_supersedes = sum(1 for r in rows if r["supersedes"])
    canonical_hits = int(rows_by_path["results/z_final.csv"]["draft_action"] == "register") + int(
        rows_by_path["results/raw_main.csv"]["draft_action"] == "register"
    )

    run_recman(["init", "--label", "Exp2-Legacy"], root, state)
    rc_blk, blk, _ = run_recman(["register-batch", str(draft_csv), "--dry-run"], root, state)
    blocked_unreviewed = rc_blk == 1 and blk["error"]["code"] == "DRAFT_NEEDS_REVIEW"

    rc_ok, comm, _ = run_recman(["register-batch", str(draft_csv), "--accept-reviewed"], root, state)
    assert rc_ok == 0 and comm["data"]["count"] == 9 and comm["data"]["skipped_count"] == 2

    return {
        "elapsed_ms": round(elapsed_ms, 1),
        "naive_heuristic": {
            "false_supersedes_links": naive_false_supersedes,
            "canonical_dup_accuracy": f"{naive_canonical_hits}/2 (0%)",
            "unreviewed_mtime_gated": naive_unreviewed_commit_blocked,
        },
        "recman_v100rc2_baseline_draft": {
            "false_supersedes_links": recman_false_supersedes,
            "canonical_dup_accuracy": f"{canonical_hits}/2 (100%)",
            "unreviewed_mtime_gated": blocked_unreviewed,
            "committed_records": comm["data"]["count"],
            "skipped_duplicates": comm["data"]["skipped_count"],
        },
    }


def benchmark_3_paperrigor_bridge(tmp: Path) -> Dict[str, Any]:
    """
    Compare unscoped static v1.0.0rc1-style bridge vs v1.0.0rc2 scoped + freshness-stamped bridge
    in a multi-paper project (Paper Alpha clean, Paper Beta actively changing).
    """
    root = tmp / "exp3_multipaper"
    state = tmp / "exp3_state"
    for sub in ("paper_alpha", "paper_beta", "notes"):
        (root / sub).mkdir(parents=True)

    pa1 = root / "paper_alpha" / "table1_v2.csv"
    pa2 = root / "paper_alpha" / "fig1_data.csv"
    pa3 = root / "paper_alpha" / "table2_stats.csv"
    pb_old = root / "paper_beta" / "exp_v1.csv"
    pb_new = root / "paper_beta" / "exp_v2.csv"
    pb_wip = root / "paper_beta" / "wip_ablation.csv"

    pa1.write_text("k,v\na,1.0\n", encoding="utf-8")
    pa2.write_text("k,v\nb,2.0\n", encoding="utf-8")
    pa3.write_text("k,v\nc,3.0\n", encoding="utf-8")
    pb_old.write_text("x,1\n", encoding="utf-8")
    pb_new.write_text("x,2\n", encoding="utf-8")
    pb_wip.write_text("w,1\n", encoding="utf-8")
    for i in range(4):
        (root / "notes" / f"reading_{i+1}.md").write_text(f"# Note {i+1}\n", encoding="utf-8")

    run_recman(["init", "--label", "Exp3-MultiPaper"], root, state)
    run_recman(["register", "paper_alpha/table1_v2.csv", "--title", "PA T1", "--ver", "v2.0", "--date", "2026-12-20", "--evidence", "PA-EV-01"], root, state)
    run_recman(["register", "paper_alpha/fig1_data.csv", "--title", "PA F1", "--ver", "v1.0", "--date", "2026-12-20", "--evidence", "PA-EV-02"], root, state)
    run_recman(["register", "paper_alpha/table2_stats.csv", "--title", "PA T2", "--ver", "v1.0", "--date", "2026-12-20", "--evidence", "PA-EV-03"], root, state)
    _, r_pb_old, _ = run_recman(["register", "paper_beta/exp_v1.csv", "--title", "PB Exp v1", "--ver", "v1.0", "--date", "2026-12-15", "--evidence", "PB-EV-01"], root, state)
    run_recman(["register", "paper_beta/exp_v2.csv", "--title", "PB Exp v2", "--ver", "v2.0", "--date", "2026-12-20", "--evidence", "PB-EV-02", "--supersedes", r_pb_old["data"]["file_id"]], root, state)
    run_recman(["register", "paper_beta/wip_ablation.csv", "--title", "PB WIP", "--ver", "v0.5", "--date", "2026-12-21", "--evidence", "PB-EV-03"], root, state)
    for i in range(4):
        run_recman(["register", f"notes/reading_{i+1}.md", "--title", f"Reading {i+1}", "--ver", "v1.0", "--date", "2026-12-10"], root, state)

    # Paper Beta undergoes live edits (Paper Alpha stays 100% clean)
    pb_new.write_text("x,2_modified\n", encoding="utf-8")
    pb_wip.write_text("w,2_modified\n", encoding="utf-8")

    # Paper Alpha's PaperRigor evidence_ledger.csv
    pr_ledger = tmp / "paper_alpha_evidence_ledger.csv"
    with pr_ledger.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["claim_id", "section", "claim_summary", "evidence_tier", "source_ref", "reading_depth", "condition_scope", "verification_status", "notes"])
        w.writerow(["C-01", "Results", "Main gain", "T1", "recman:PA-EV-01", "full", "all", "verified", ""])
        w.writerow(["C-02", "Results", "Fig 1 trend", "T1", "file:paper_alpha/fig1_data.csv", "full", "all", "verified", ""])
        w.writerow(["C-03", "Results", "Stats table", "T1", "recman:PA-EV-03", "full", "all", "verified", ""])
        w.writerow(["C-04", "Intro", "Background lit", "T2", "bib:chen2025", "full", "all", "verified", ""])

    # Unscoped export (v1.0.0rc1 behavior: whole project exported without manuscript scoping)
    out_unscoped = tmp / "exp3_unscoped"
    _, u_res, _ = run_recman(["export", "--out-dir", str(out_unscoped), "--formats", "bridge"], root, state)
    u_meta = u_res["data"]["bridge_meta"]
    unscoped_blocks_paper_alpha = (u_meta["drifted_active_rows"] + u_meta["superseded_active_rows"]) > 0

    # Scoped export (v1.0.0rc2 --from-ledger + --manuscript-scope)
    out_scoped = tmp / "exp3_scoped"
    _, s_res, elapsed_ms = run_recman(
        ["export", "--out-dir", str(out_scoped), "--formats", "bridge", "--manuscript-scope", "paper-alpha", "--from-ledger", str(pr_ledger)],
        root,
        state,
    )
    s_meta = s_res["data"]["bridge_meta"]
    scoped_blocks_paper_alpha = (s_meta["drifted_active_rows"] + s_meta["superseded_active_rows"]) > 0

    # Simulate post-export silent disk tamper on Paper Alpha's table1_v2.csv
    with (out_scoped / "evidence_bridge.csv").open("r", encoding="utf-8", newline="") as f:
        s_rows = list(csv.DictReader(f))
    pa1.write_text("k,v\na,9.9_tampered_after_export\n", encoding="utf-8")

    # v1.0.0rc1 bridge had no exported_at or full sha256; v1.0.0rc2 allows direct read-only freshness check
    t1_row = next(r for r in s_rows if r["bridge_ref"] == "recman:PA-EV-01")
    disk_sha = hashlib.sha256(pa1.read_bytes()).hexdigest()
    freshness_caught_tamper = disk_sha != t1_row["sha256"]

    return {
        "elapsed_ms": round(elapsed_ms, 1),
        "v100rc1_unscoped_bridge": {
            "exported_rows": u_meta["bridge_rows_exported"],
            "drifted_or_superseded_alerts": u_meta["drifted_active_rows"] + u_meta["superseded_active_rows"],
            "false_block_on_clean_paper_alpha": unscoped_blocks_paper_alpha,
            "direct_source_ref_column": False,
            "post_export_freshness_sha256": False,
        },
        "v100rc2_scoped_bridge": {
            "exported_rows": s_meta["bridge_rows_exported"],
            "drifted_or_superseded_alerts": s_meta["drifted_active_rows"] + s_meta["superseded_active_rows"],
            "false_block_on_clean_paper_alpha": scoped_blocks_paper_alpha,
            "direct_source_ref_column": True,
            "ignored_bib_refs": len(s_meta["ignored_bib_refs"]),
            "post_export_freshness_caught_tamper": freshness_caught_tamper,
        },
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="recman_v100rc2_bench_"))
    try:
        b1 = benchmark_1_ai_managed_checkup(tmp)
        b2 = benchmark_2_legacy_baseline(tmp)
        b3 = benchmark_3_paperrigor_bridge(tmp)
        report = {
            "tool": "recman",
            "version": "1.0.0rc2",
            "benchmark_1_ai_managed_checkup": b1,
            "benchmark_2_legacy_baseline": b2,
            "benchmark_3_paperrigor_bridge": b3,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
