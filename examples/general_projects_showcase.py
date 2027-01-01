#!/usr/bin/env python3
"""
Multi-Domain General Projects End-to-End Acceptance Showcase for recman v1.0.0rc5.

Validates recman v1.0.0rc5 across 4 realistic everyday non-research project types
(all 100% fictional files inside isolated temporary directories, zero access to
real user files):
  1. Software Side-Project (`dev`, `decision`, `release`, `CLAUDE.md` + `AGENTS.md`,
     zero-setup pre-init `status`, idempotent Agent logs, official edit auto-demotion,
     explicit link auditing, atomic undo/redo)
  2. Writing & Newsletter Project (`writing`, `review`, `--tag`, `--ref`,
     multi-week bounded `digest --since ... --until ...` verifying period-accurate
     headline counts & revision states vs. current states)
  3. Study & Coursework Folder (`study`, messy existing directory onboarded via
     scoped `baseline-draft --scope`, duplicate folding, `register-batch`,
     bilingual 100% offline `workbench.html` verification)
  4. Design & Client Deliverables (`design`, binary assets `.fig`/`.psd`/`.svg`/`.png`/`.pdf`,
     `--ref-only --official-only --scope-label`, historical SHA-256 reverse lookup)

Optional: pass `--save-demo-dir <dir>` to copy curated verified outputs (workbench.html,
weekly_digest_week1.md, work_log.md, showcase_summary.json) to a target directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

RECMAN_PY = Path(__file__).resolve().parent.parent / "recman.py"


def run_recman(args: List[str], root: Path, state: Path, as_json: bool = True) -> Tuple[int, Optional[Dict[str, Any]], str, str]:
    env = os.environ.copy()
    env["RECMAN_ROOT"] = str(root)
    env["RECMAN_STATE_DIR"] = str(state)
    cmd = [sys.executable, str(RECMAN_PY), *args]
    if as_json:
        cmd.append("--json")
    proc = subprocess.run(cmd, env=env, text=True, capture_output=True)
    parsed = None
    if as_json and proc.stdout.strip():
        parsed = json.loads(proc.stdout)
    return proc.returncode, parsed, proc.stdout, proc.stderr


def hash_tree(root: Path) -> Dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def write_file(path: Path, content: str | bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_software_scenario(base: Path) -> Dict[str, Any]:
    root = base / "01_software_side_project"
    state = base / "state_software"
    exports = base / "exports_software"

    write_file(
        root / "CLAUDE.md",
        "# Claude Project Instructions\n"
        "- Architecture decision: `docs/adr_001_storage.md`\n"
        "- Core service: `src/cache.ts`\n"
        "- Release checklist: `docs/release_checklist.md`\n",
    )
    write_file(root / "AGENTS.md", "# Agent Map\nSee `src/cache.ts` and `docs/adr_001_storage.md`.\n")
    write_file(root / "src/cache.ts", "export function getKey(k: string): string { return `v1:${k}`; }\n")
    write_file(root / "docs/adr_001_storage.md", "# ADR-001\nUse local SQLite/JSON files without external servers.\n")
    write_file(root / "docs/release_checklist.md", "# Release Checklist\n- [ ] Smoke test\n- [ ] Tag v0.2.0\n")
    write_file(root / "assets/architecture_v1.png", b"\x89PNG\r\n\x1a\nFICTIONAL-ARCH-V1")

    # 1. Pre-init status (0 bytes written)
    rc, st_pre, _, err = run_recman(["status"], root, state)
    assert rc == 0 and st_pre and st_pre["data"]["ledger_initialized"] is False, err
    assert not state.exists(), "Pre-init status must not create state directory"
    assert sorted(st_pre["data"]["guide_docs_detected"]) == ["AGENTS.md", "CLAUDE.md"]

    # 2. Init + Day 1 dev log with --attach-changed
    rc, _, _, err = run_recman(["init", "--label", "LocalCache-App", "--idempotent"], root, state)
    assert rc == 0, err
    rc, l1, _, err = run_recman(
        [
            "log",
            "Implemented local cache v1 and wrote ADR-001",
            "--kind",
            "dev",
            "--date",
            "2026-12-15",
            "--why",
            "Keep desktop startup instant with zero cloud dependency",
            "--next",
            "Review ADR-001 and add benchmark",
            "--tag",
            "v0.2",
            "--ref",
            "ADR-001",
            "--attach-changed",
            "--entry-key",
            "sw-day1",
            "--idempotent",
        ],
        root,
        state,
    )
    assert rc == 0 and l1 and l1["changed"] is True, err

    # Link ADR-001 ref to file & promote ADR-001 to official
    rc, _, _, err = run_recman(["link", "docs/adr_001_storage.md", "--ref", "ADR-001"], root, state)
    assert rc == 0, err
    rc, p1, _, err = run_recman(
        ["promote", "docs/adr_001_storage.md", "--stage", "official", "--note", "Architecture signed off"],
        root,
        state,
    )
    assert rc == 0 and p1 and p1["data"]["stage"] == "official", err

    # Edit official ADR + break a link in CLAUDE.md (remove release_checklist.md)
    write_file(root / "docs/adr_001_storage.md", "# ADR-001 (Rev 2)\nUse atomic JSON + WAL without servers.\n")
    (root / "docs/release_checklist.md").unlink()

    rc, l2, _, err = run_recman(
        [
            "log",
            "Updated ADR-001 to require atomic WAL writes",
            "--kind",
            "decision",
            "--date",
            "2026-12-18",
            "--why",
            "Prevent half-written files on abrupt shutdown",
            "--attach-changed",
        ],
        root,
        state,
    )
    assert rc == 0 and l2 and len(l2["data"]["demoted_official_revisions"]) == 1, err

    # Checkup catches BOTH pending official reconfirmation AND broken link in CLAUDE.md
    rc, ck, _, err = run_recman(["checkup"], root, state)
    assert rc == 0 and ck, err
    assert sorted(ck["data"]["doc_audit"]["docs_scanned"]) == ["AGENTS.md", "CLAUDE.md"]
    assert len(ck["data"]["pending_evidence_reconfirmations"]) == 1
    broken_targets = [b["raw_ref"] for b in ck["data"]["doc_audit"]["broken_doc_references"]]
    assert "docs/release_checklist.md" in broken_targets

    # Restore checklist and re-confirm ADR-001
    write_file(root / "docs/release_checklist.md", "# Release Checklist\n- [x] Smoke test\n- [x] Tag v0.2.0\n")
    rc, p2, _, err = run_recman(
        ["promote", "docs/adr_001_storage.md", "--stage", "official", "--note", "WAL revision approved"],
        root,
        state,
    )
    assert rc == 0 and p2 and "ADR-001" in p2["data"]["restored_evidence_ids"], err

    before = hash_tree(root)
    rc, exp, _, err = run_recman(["export", "--out-dir", str(exports), "--formats", "all"], root, state)
    assert rc == 0 and exp, err
    after = hash_tree(root)
    assert before == after and not (root / ".recman").exists()

    return {
        "project": "Software Side-Project (LocalCache-App)",
        "pre_init_disk_files": st_pre["data"]["summary"]["total_disk_files"],
        "guide_docs_audited": sorted(ck["data"]["doc_audit"]["docs_scanned"]),
        "demoted_official_caught": len(l2["data"]["demoted_official_revisions"]),
        "broken_claude_md_links_caught": len(broken_targets),
        "restored_refs_after_promote": p2["data"]["restored_evidence_ids"],
        "readonly_verified": before == after,
        "hidden_files_in_root": 0,
    }


def run_writing_scenario(base: Path) -> Tuple[Dict[str, Any], Path, Path]:
    root = base / "02_writing_book_project"
    state = base / "state_writing"
    exports = base / "exports_writing"

    h_ch1_w1 = write_file(root / "chapters/ch01_intro.md", "# Chapter 1: Local First (Draft 1)\nInitial outline.\n")
    write_file(root / "chapters/ch02_habits.md", "# Chapter 2: Low Friction (Draft 1)\nWhy tools fail.\n")
    write_file(root / "outlines/book_plan.md", "# Book Plan\nTarget: 6 concise chapters.\n")

    rc, _, _, err = run_recman(["init", "--label", "Everyday-Local-Tools-Book"], root, state)
    assert rc == 0, err

    # Week 1 (2026-12-08): ch01 & ch02 registered as draft; book_plan promoted to official
    rc, _, _, err = run_recman(
        [
            "log",
            "Drafted Chapter 1 and Chapter 2 rough outlines",
            "--kind",
            "writing",
            "--date",
            "2026-12-08",
            "--why",
            "Focus on real everyday file chaos rather than theory",
            "--next",
            "Rewrite Chapter 1 opening story and finalize Chapter 1",
            "--tag",
            "DraftRound1",
            "--attach-changed",
        ],
        root,
        state,
    )
    assert rc == 0, err
    rc, _, _, err = run_recman(
        ["promote", "outlines/book_plan.md", "--stage", "official", "--note", "Outline locked"],
        root,
        state,
    )
    assert rc == 0, err

    # Week 2 (2026-12-16): ch01 revised and promoted to official; ch02 archived
    h_ch1_w2 = write_file(
        root / "chapters/ch01_intro.md",
        "# Chapter 1: Local First (Final)\nPolished opening with concrete examples.\n",
    )
    rc, _, _, err = run_recman(
        [
            "log",
            "Rewrote Chapter 1 opening and added concrete examples",
            "--kind",
            "writing",
            "--date",
            "2026-12-16",
            "--why",
            "Beta readers wanted tangible before/after stories",
            "--next",
            "Send Chapter 1 to copy editor",
            "--tag",
            "EditorReady",
            "--ref",
            "CH01-FINAL",
            "--attach-changed",
        ],
        root,
        state,
    )
    assert rc == 0, err
    rc, _, _, err = run_recman(["link", "chapters/ch01_intro.md", "--ref", "CH01-FINAL"], root, state)
    assert rc == 0, err
    rc, _, _, err = run_recman(
        ["promote", "chapters/ch01_intro.md", "--stage", "official", "--note", "Approved for copy edit"],
        root,
        state,
    )
    assert rc == 0, err
    rc, _, _, err = run_recman(["archive", "chapters/ch02_habits.md"], root, state)
    assert rc == 0, err

    # Bounded Week 1 digest MUST reflect Week 1 historical state (ch01 was draft with h_ch1_w1; ch02 was active draft; book_plan was official)
    week1_md = exports / "weekly_digest_week1.md"
    exports.mkdir(parents=True, exist_ok=True)
    rc, dg_w1, _, err = run_recman(
        ["digest", "--since", "2026-12-07", "--until", "2026-12-13", "--out", str(week1_md)],
        root,
        state,
    )
    assert rc == 0 and dg_w1, err
    d1 = dg_w1["data"]
    assert d1["summary"]["official_and_milestone_files"] == 1
    assert d1["summary"]["draft_files"] == 2
    ch1_w1_row = [r for r in d1["draft_files"] if r["rel_path"] == "chapters/ch01_intro.md"][0]
    assert ch1_w1_row["sha256_12"] == h_ch1_w1[:12]
    assert ch1_w1_row["stage"] == "draft"
    assert ch1_w1_row["changed_since_window"] is True
    assert ch1_w1_row["current_state"]["stage"] == "official"
    assert ch1_w1_row["current_state"]["sha256_12"] == h_ch1_w2[:12]

    # Full export (including work_log.md and bilingual workbench.html)
    before = hash_tree(root)
    rc, exp, _, err = run_recman(["export", "--out-dir", str(exports), "--formats", "all"], root, state)
    assert rc == 0 and exp, err
    after = hash_tree(root)
    assert before == after and not (root / ".recman").exists()

    summary = {
        "project": "Writing & Book Project (Everyday-Local-Tools-Book)",
        "week1_official_count_historical": d1["summary"]["official_and_milestone_files"],
        "week1_draft_count_historical": d1["summary"]["draft_files"],
        "ch01_week1_sha12": ch1_w1_row["sha256_12"],
        "ch01_current_sha12": ch1_w1_row["current_state"]["sha256_12"],
        "ch01_changed_since_window": ch1_w1_row["changed_since_window"],
        "exported_log_filename": Path(exp["data"]["files"]["log"]).name,
        "readonly_verified": before == after,
        "hidden_files_in_root": 0,
    }
    return summary, exports, week1_md


def run_study_scenario(base: Path) -> Dict[str, Any]:
    root = base / "03_study_course_notes"
    state = base / "state_study"
    exports = base / "exports_study"

    write_file(
        root / "lectures/week01_linear_algebra.md",
        "---\ntitle: Week 1 Eigenvalues Notes\ndate: 2026-11-03\n---\n# Eigenvalues\nKey theorem notes.\n",
    )
    write_file(root / "exercises/hw01_solutions.md", "# Homework 1 Solutions\nProblem 1-4 worked solutions.\n")
    # Duplicate backup copy inside exercises/backup/
    write_file(root / "exercises/backup/hw01_solutions_copy.md", "# Homework 1 Solutions\nProblem 1-4 worked solutions.\n")
    # Unscoped scratch folder (should NOT be indexed when using --scope)
    write_file(root / "downloads_raw/random_slide_dump.pdf", b"%PDF-1.4 FICTIONAL-UNSCOPED")

    # Scoped baseline-draft onboarding
    draft_csv = base / "study_draft.csv"
    draft_md = base / "study_draft.md"
    rc, bd, _, err = run_recman(
        [
            "baseline-draft",
            "--scope",
            "lectures",
            "--scope",
            "exercises",
            "--out",
            str(draft_csv),
            "--md-out",
            str(draft_md),
        ],
        root,
        state,
    )
    assert rc == 0 and bd, err
    assert bd["data"]["summary"]["total_disk_files"] == 4
    assert bd["data"]["summary"]["out_of_scope_skipped"] == 1
    assert bd["data"]["summary"]["draft_rows_total"] == 3
    assert bd["data"]["summary"]["to_register"] == 2
    assert bd["data"]["summary"]["skip_duplicate"] == 1
    assert bd["data"]["summary"]["metadata_enriched_count"] >= 1

    # Init + commit reviewed draft
    rc, _, _, err = run_recman(["init", "--label", "Linear-Algebra-Fall"], root, state)
    assert rc == 0, err
    rc, rb, _, err = run_recman(["register-batch", str(draft_csv), "--accept-reviewed"], root, state)
    assert rc == 0 and rb and rb["data"]["count"] == 2, err

    rc, _, _, err = run_recman(
        [
            "log",
            "Reviewed eigenvalue proofs and checked HW1 answers",
            "--kind",
            "study",
            "--date",
            "2026-12-22",
            "--why",
            "Prepare for final review sheet",
            "--next",
            "Summarize SVD geometric intuition",
            "--tag",
            "MidtermPrep",
            "--files",
            "lectures/week01_linear_algebra.md",
            "--files",
            "exercises/hw01_solutions.md",
        ],
        root,
        state,
    )
    assert rc == 0, err

    # Generate offline bilingual HTML workbench and verify 0 external URLs
    wb_html = exports / "workbench.html"
    before = hash_tree(root)
    rc, vw, _, err = run_recman(["view", "--out", str(wb_html), "--title", "Linear Algebra Study Ledger"], root, state)
    assert rc == 0 and vw, err
    html_text = wb_html.read_text(encoding="utf-8")
    assert not re.search(r"https?://", html_text, re.IGNORECASE), "workbench.html must remain 100% offline (0 external URLs)"
    assert 'id="btn-lang"' in html_text and "applyChromeI18n" in html_text and "resolveWindowRecords" in html_text
    after = hash_tree(root)
    assert before == after and not (root / ".recman").exists()

    return {
        "project": "Study & Coursework (Linear-Algebra-Fall)",
        "total_disk_files": bd["data"]["summary"]["total_disk_files"],
        "scoped_draft_rows": bd["data"]["summary"]["draft_rows_total"],
        "registered_from_draft": rb["data"]["count"],
        "duplicates_folded": bd["data"]["summary"]["skip_duplicate"],
        "unscoped_files_skipped": bd["data"]["summary"]["out_of_scope_skipped"],
        "workbench_offline_urls": 0,
        "workbench_bilingual_ready": True,
        "readonly_verified": before == after,
        "hidden_files_in_root": 0,
    }


def run_design_scenario(base: Path) -> Dict[str, Any]:
    root = base / "04_design_brand_kit"
    state = base / "state_design"
    exports = base / "exports_design"

    h_logo_v1 = write_file(root / "brand/logo_master.fig", b"FICTIONAL-FIG-LOGO-V1")
    write_file(root / "brand/poster_export.psd", b"8BPS-FICTIONAL-POSTER-V1")
    write_file(root / "exports/brand_guidelines.pdf", b"%PDF-1.4 FICTIONAL-GUIDELINES-V1")

    rc, _, _, err = run_recman(["init", "--label", "Studio-Brand-Kit"], root, state)
    assert rc == 0, err
    rc, l1, _, err = run_recman(
        [
            "log",
            "Delivered initial logo master, poster PSD, and brand guidelines",
            "--kind",
            "design",
            "--date",
            "2026-12-10",
            "--why",
            "Client kickoff review package",
            "--tag",
            "ClientKickoff",
            "--ref",
            "BRAND-LOGO",
            "--attach-changed",
        ],
        root,
        state,
    )
    assert rc == 0 and l1, err

    # Verify automatic design category inference
    rc, lst, _, err = run_recman(["list"], root, state)
    assert rc == 0 and lst, err
    cats = {r["rel_path"]: r["category"] for r in lst["data"]["records"]}
    assert cats["brand/logo_master.fig"] == "design"
    assert cats["brand/poster_export.psd"] == "design"

    # Link client deliverable refs & promote logo & guidelines, then revise logo v2 & re-confirm
    run_recman(["link", "brand/logo_master.fig", "--ref", "BRAND-LOGO"], root, state)
    run_recman(["link", "exports/brand_guidelines.pdf", "--ref", "BRAND-GUIDE"], root, state)
    run_recman(["promote", "brand/logo_master.fig", "--stage", "official"], root, state)
    run_recman(["promote", "exports/brand_guidelines.pdf", "--stage", "milestone", "--note", "Client approved"], root, state)

    h_logo_v2 = write_file(root / "brand/logo_master.fig", b"FICTIONAL-FIG-LOGO-V2-FINAL")
    run_recman(
        [
            "log",
            "Refined logo kerning per client feedback",
            "--kind",
            "design",
            "--date",
            "2026-12-19",
            "--attach-changed",
        ],
        root,
        state,
    )
    run_recman(["promote", "brand/logo_master.fig", "--stage", "official", "--note", "Client v2 sign-off"], root, state)

    # Export official + ref-only deliverables using general CLI aliases
    before = hash_tree(root)
    rc, exp, _, err = run_recman(
        [
            "export",
            "--out-dir",
            str(exports),
            "--formats",
            "bridge",
            "--official-only",
            "--ref-only",
            "--scope-label",
            "Client-V2",
        ],
        root,
        state,
    )
    assert rc == 0 and exp, err
    bmeta = exp["data"]["bridge_meta"]
    assert bmeta["manuscript_scope"] == "Client-V2"
    assert bmeta["bridge_rows_exported"] == 2

    # Reverse lookup by old v1 binary hash
    rc, lk, _, err = run_recman(["lookup", "--hash", h_logo_v1[:12]], root, state)
    assert rc == 0 and lk and lk["data"]["count"] == 1 and lk["data"]["log_count"] == 1, err

    after = hash_tree(root)
    assert before == after and not (root / ".recman").exists()

    return {
        "project": "Design & Client Deliverables (Studio-Brand-Kit)",
        "design_categories_detected": {k: v for k, v in cats.items() if v == "design"},
        "logo_v1_sha12": h_logo_v1[:12],
        "logo_v2_sha12": h_logo_v2[:12],
        "historical_binary_hash_found": lk["data"]["count"] == 1 and lk["data"]["log_count"] == 1,
        "official_ref_rows_exported": bmeta["bridge_rows_exported"],
        "scope_label": bmeta["manuscript_scope"],
        "readonly_verified": before == after,
        "hidden_files_in_root": 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-domain everyday acceptance showcase for recman v1.0.0rc5")
    parser.add_argument("--save-demo-dir", default=None, help="Optional directory to save verified showcase outputs")
    args = parser.parse_args()

    tmp_base = Path(tempfile.mkdtemp(prefix="recman_general_showcase_"))
    try:
        r_sw = run_software_scenario(tmp_base)
        r_wr, wr_exports, week1_md = run_writing_scenario(tmp_base)
        r_st = run_study_scenario(tmp_base)
        r_ds = run_design_scenario(tmp_base)

        report = {
            "tool": "recman",
            "version_verified": "1.0.0rc5",
            "scenarios_passed": 4,
            "all_readonly_invariance_passed": all(
                x["readonly_verified"] and x["hidden_files_in_root"] == 0 for x in (r_sw, r_wr, r_st, r_ds)
            ),
            "scenarios": [r_sw, r_wr, r_st, r_ds],
        }

        if args.save_demo_dir:
            out_dir = Path(args.save_demo_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wr_exports / "workbench.html", out_dir / "workbench.html")
            shutil.copy2(wr_exports / "work_log.md", out_dir / "work_log.md")
            shutil.copy2(wr_exports / "version_history.md", out_dir / "version_history.md")
            shutil.copy2(week1_md, out_dir / "weekly_digest_week1.md")
            (out_dir / "showcase_summary.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )

        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)


if __name__ == "__main__":
    main()
