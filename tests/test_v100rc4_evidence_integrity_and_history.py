#!/usr/bin/env python3
"""
Regression tests for recman v1.0.0rc4 release blockers:
1. Editing an already-approved official/milestone file (especially one bound to
   evidence_ids) must NEVER silently inherit `official`/`milestone` or old approved
   `evidence_ids` onto the unverified new hash via `log --attach-changed`, `revise`
   (without explicit `--stage official|milestone`), or `relocate --accept-hash-change`.
   Neither `export --official-only` nor `--evidence-only` nor `--from-ledger` may export
   the unverified new hash as approved evidence, while daily logging stays low-friction
   and 1-step `promote` restores verified status and suspended evidence.
2. Every work-log entry (`LOG-XXXX`) records immutable `file_snapshots` at creation time,
   and `logs`, `lookup`, `digest`, `export --formats log` (`research_log.md`), and `view`
   (`workbench.html`) clearly distinguish historical at-log-time state (`当时`) from
   current state (`当前`), while labeling legacy pre-rc4 logs honestly (`snapshot_available=false`).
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
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


REPO_DIR = Path(__file__).resolve().parent.parent
RECMAN_SCRIPT = REPO_DIR / "recman.py"


def sha256_path(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_recman(
    args: List[str],
    root: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    as_json: bool = True,
    env_extra: Optional[Dict[str, str]] = None,
) -> Tuple[int, Optional[Dict[str, Any]], str, str]:
    cmd = [sys.executable, str(RECMAN_SCRIPT)]
    if root is not None:
        cmd.extend(["--root", str(root)])
    if state_dir is not None:
        cmd.extend(["--state-dir", str(state_dir)])
    if as_json:
        cmd.append("--json")
    cmd.extend(args)

    env = os.environ.copy()
    env.pop("RECMAN_ROOT", None)
    env.pop("RECMAN_STATE_DIR", None)
    if env_extra:
        env.update(env_extra)

    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
    parsed = json.loads(proc.stdout) if (as_json and proc.stdout.strip()) else None
    return proc.returncode, parsed, proc.stdout, proc.stderr


class TestV100RC4EvidenceIntegrityAndHistory(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.root = self.tmp / "synth_project"
        self.state = self.tmp / "synth_state"
        self.out = self.tmp / "synth_exports"
        self.root.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _write(self, rel: str, content: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_blocker1_official_evidence_edit_demotes_suspends_and_blocks_bridge_leakage(self) -> None:
        fig1 = self._write("figures/fig1_dose_response.svg", "<svg>v1-approved-points</svg>\n")
        tab1 = self._write("results/table1_metrics.csv", "arm,auc\nctrl,0.72\ntreat,0.91\n")
        h1 = sha256_path(fig1)
        t1 = sha256_path(tab1)

        rc, d, _, _ = run_recman(["init", "--label", "Synthetic-RC4-Audit"], self.root, self.state)
        self.assertEqual(rc, 0)
        self.assertTrue(d["ok"])

        # Register Fig 1 as draft -> promote official -> link P1-EV-01
        rc, d, _, _ = run_recman(
            ["log", "生成图1初版与表1", "--date", "2026-12-10", "--kind", "experiment", "--attach-changed"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        rc, d, _, _ = run_recman(
            ["promote", "figures/fig1_dose_response.svg", "--stage", "official", "--ver", "v1.0"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        fig_id = d["data"]["file_id"]
        rc, d, _, _ = run_recman(
            ["link", fig_id, "--evidence", "P1-EV-01", "--cite", "Chen2025"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)

        rc, d, _, _ = run_recman(
            ["promote", "results/table1_metrics.csv", "--stage", "milestone", "--ver", "v1.0"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        tab_id = d["data"]["file_id"]
        rc, d, _, _ = run_recman(
            ["link", tab_id, "--evidence", "P1-EV-02"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)

        # User edits the approved official figure on disk and runs daily `log --attach-changed`
        self._write("figures/fig1_dose_response.svg", "<svg>v2-unverified-axis-edit</svg>\n")
        h2 = sha256_path(fig1)
        self.assertNotEqual(h1, h2)

        rc, d, _, _ = run_recman(
            ["log", "微调图1坐标轴字体", "--why", "准备组会投影", "--date", "2026-12-14", "--attach-changed"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0, msg="Daily log --attach-changed must remain low-friction and succeed")
        demoted = d["data"]["demoted_official_revisions"]
        self.assertEqual(len(demoted), 1)
        self.assertEqual(demoted[0]["file_id"], fig_id)
        self.assertEqual(demoted[0]["old_stage"], "official")
        self.assertEqual(demoted[0]["new_stage"], "draft")
        self.assertEqual(demoted[0]["suspended_evidence_ids"], ["P1-EV-01"])
        self.assertEqual(demoted[0]["previous_approved_sha256_12"], h1[:12])
        self.assertIn(f"promote {fig_id} --stage official", demoted[0]["reconfirm_command"])

        # Edit a second time while already draft: approved_snapshot MUST remain pinned to h1!
        self._write("figures/fig1_dose_response.svg", "<svg>v3-second-unverified-edit</svg>\n")
        h3 = sha256_path(fig1)
        rc, d, _, _ = run_recman(
            ["log", "再次微调图1图例位置", "--date", "2026-12-15", "--attach-changed"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(d["data"]["demoted_official_revisions"], [])

        rc, show_res, _, _ = run_recman(["show", fig_id], self.root, self.state)
        self.assertEqual(rc, 0)
        rec = show_res["data"]["record"]
        self.assertEqual(rec["stage"], "draft")
        self.assertEqual(rec["evidence_ids"], [])
        self.assertEqual(rec["pending_evidence_ids"], ["P1-EV-01"])
        self.assertEqual(rec["sha256"], h3)
        self.assertEqual(rec["approved_snapshot"]["sha256"], h1)
        self.assertEqual(rec["approved_snapshot"]["evidence_ids"], ["P1-EV-01"])

        # Checkup must surface pending_evidence_reconfirmations
        rc, chk, _, _ = run_recman(["checkup"], self.root, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(chk["data"]["overall_status"], "attention")
        self.assertEqual(len(chk["data"]["pending_evidence_reconfirmations"]), 1)
        self.assertEqual(chk["data"]["pending_evidence_reconfirmations"][0]["pending_evidence_ids"], ["P1-EV-01"])

        # Export 1: --official-only MUST NOT export fig1 / h3 / P1-EV-01
        out_off = self.out / "official_only"
        rc, exp_off, _, _ = run_recman(
            ["export", "--out-dir", str(out_off), "--formats", "bridge,md", "--official-only"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(exp_off["data"]["bridge_meta"]["pending_evidence_rows_held"], 1)
        with (out_off / "evidence_bridge.csv").open("r", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["evidence_id"], "P1-EV-02")
        self.assertEqual(rows[0]["sha256"], t1)
        self.assertTrue(all(r["sha256"] != h3 and r["evidence_id"] != "P1-EV-01" for r in rows))

        # Export 2: --evidence-only (WITHOUT --official-only) MUST ALSO NOT export h3 / P1-EV-01
        out_ev = self.out / "evidence_only"
        rc, exp_ev, _, _ = run_recman(
            ["export", "--out-dir", str(out_ev), "--formats", "bridge", "--evidence-only"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(exp_ev["data"]["bridge_meta"]["pending_evidence_rows_held"], 1)
        with (out_ev / "evidence_bridge.csv").open("r", encoding="utf-8") as f:
            rows_ev = list(csv.DictReader(f))
        self.assertEqual([r["evidence_id"] for r in rows_ev], ["P1-EV-02"])
        self.assertTrue(all(r["sha256"] != h3 for r in rows_ev))

        # Export 3: --from-ledger referencing P1-EV-01 and P1-EV-02 must hold P1-EV-01 explicitly
        ledger_csv = self.tmp / "paper_evidence_ledger.csv"
        ledger_csv.write_text(
            "claim_id,source_ref\nC1,recman:P1-EV-01\nC2,recman:P1-EV-02\n",
            encoding="utf-8",
        )
        out_ld = self.out / "from_ledger"
        rc, exp_ld, _, _ = run_recman(
            [
                "export",
                "--out-dir",
                str(out_ld),
                "--formats",
                "bridge",
                "--from-ledger",
                str(ledger_csv),
                "--official-only",
            ],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        with (out_ld / "evidence_bridge.csv").open("r", encoding="utf-8") as f:
            rows_ld = list(csv.DictReader(f))
        self.assertEqual([r["evidence_id"] for r in rows_ld], ["P1-EV-02"])
        unmatched = exp_ld["data"]["bridge_meta"]["unmatched_ledger_refs"]
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(unmatched[0]["source_ref"], "recman:P1-EV-01")
        self.assertEqual(unmatched[0]["reason"], "pending_evidence_reconfirmation")

        # 1-step re-confirmation via promote restores official + P1-EV-01 onto h3
        rc, prom, _, _ = run_recman(
            ["promote", fig_id, "--stage", "official", "--ver", "v2.0", "--note", "人工核验通过"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(prom["data"]["stage"], "official")
        self.assertEqual(prom["data"]["restored_evidence_ids"], ["P1-EV-01"])
        self.assertEqual(prom["data"]["record"]["evidence_ids"], ["P1-EV-01"])
        self.assertEqual(prom["data"]["record"]["pending_evidence_ids"], [])
        self.assertEqual(prom["data"]["record"]["approved_snapshot"]["sha256"], h3)

        # Now export --official-only --evidence-only includes BOTH P1-EV-01 (h3) and P1-EV-02 (t1)
        out_final = self.out / "final_verified"
        rc, exp_final, _, _ = run_recman(
            ["export", "--out-dir", str(out_final), "--formats", "bridge", "--official-only", "--evidence-only"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(exp_final["data"]["bridge_meta"]["pending_evidence_rows_held"], 0)
        with (out_final / "evidence_bridge.csv").open("r", encoding="utf-8") as f:
            rows_final = list(csv.DictReader(f))
        by_ev = {r["evidence_id"]: r["sha256"] for r in rows_final}
        self.assertEqual(by_ev, {"P1-EV-01": h3, "P1-EV-02": t1})

        # Originals untouched by recman
        self.assertEqual(sha256_path(fig1), h3)
        self.assertEqual(sha256_path(tab1), t1)

    def test_blocker1_revise_relocate_drop_pending_and_wal_undo_redo(self) -> None:
        f = self._write("results/main_curve.csv", "x,y\n1,10\n2,20\n")
        h1 = sha256_path(f)

        run_recman(["init", "--label", "Revise-Relocate-Test"], self.root, self.state)
        rc, reg_res, _, _ = run_recman(
            [
                "register",
                "results/main_curve.csv",
                "--title",
                "主曲线",
                "--ver",
                "v1.0",
                "--stage",
                "official",
                "--evidence",
                "EV-A",
            ],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        fid = reg_res["data"]["file_id"]

        # 1. `revise` without --stage auto-demotes official -> draft and suspends EV-A
        self._write("results/main_curve.csv", "x,y\n1,11\n2,22\n")
        h2 = sha256_path(f)
        rc, rev_res, _, _ = run_recman(["revise", fid, "--ver", "v1.1", "--note", "重跑"], self.root, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(rev_res["data"]["stage"], "draft")
        self.assertEqual(rev_res["data"]["demoted_from_stage"], "official")
        self.assertEqual(rev_res["data"]["suspended_evidence_ids"], ["EV-A"])
        self.assertEqual(rev_res["data"]["record"]["evidence_ids"], [])
        self.assertEqual(rev_res["data"]["record"]["pending_evidence_ids"], ["EV-A"])
        self.assertEqual(rev_res["data"]["record"]["approved_snapshot"]["sha256"], h1)

        # 2. WAL undo restores exact pre-revise official + EV-A + h1; redo re-applies demotion
        rc, _, _, _ = run_recman(["undo", "--steps", "1"], self.root, self.state)
        self.assertEqual(rc, 0)
        rc, show_u, _, _ = run_recman(["show", fid], self.root, self.state)
        self.assertEqual(show_u["data"]["record"]["stage"], "official")
        self.assertEqual(show_u["data"]["record"]["evidence_ids"], ["EV-A"])
        self.assertEqual(show_u["data"]["record"]["pending_evidence_ids"], [])
        self.assertEqual(show_u["data"]["record"]["sha256"], h1)

        rc, _, _, _ = run_recman(["redo", "--steps", "1"], self.root, self.state)
        self.assertEqual(rc, 0)
        rc, show_r, _, _ = run_recman(["show", fid], self.root, self.state)
        self.assertEqual(show_r["data"]["record"]["stage"], "draft")
        self.assertEqual(show_r["data"]["record"]["pending_evidence_ids"], ["EV-A"])

        # 3. `promote --drop-pending-evidence` discards suspended EV-A instead of restoring it
        rc, pr_drop, _, _ = run_recman(
            ["promote", fid, "--stage", "official", "--drop-pending-evidence"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(pr_drop["data"]["dropped_evidence_ids"], ["EV-A"])
        self.assertEqual(pr_drop["data"]["record"]["evidence_ids"], [])
        self.assertEqual(pr_drop["data"]["record"]["pending_evidence_ids"], [])

        # Re-link EV-B, test explicit `revise --stage official` keeps official + EV-B
        run_recman(["link", fid, "--evidence", "EV-B"], self.root, self.state)
        self._write("results/main_curve.csv", "x,y\n1,12\n2,24\n")
        h3 = sha256_path(f)
        rc, rev_exp, _, _ = run_recman(
            ["revise", fid, "--ver", "v2.0", "--stage", "official", "--note", "已核验正式修订"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(rev_exp["data"]["stage"], "official")
        self.assertIsNone(rev_exp["data"]["demoted_from_stage"])
        self.assertEqual(rev_exp["data"]["record"]["evidence_ids"], ["EV-B"])
        self.assertEqual(rev_exp["data"]["record"]["approved_snapshot"]["sha256"], h3)

        # 4. `relocate` without content change preserves official + EV-B; with --accept-hash-change demotes + suspends
        self._write("results/archived_copy/main_curve.csv", "x,y\n1,12\n2,24\n")
        rc, rel_same, _, _ = run_recman(
            ["relocate", fid, "results/archived_copy/main_curve.csv"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(rel_same["data"]["stage"], "official")
        self.assertEqual(rel_same["data"]["record"]["evidence_ids"], ["EV-B"])
        self.assertEqual(rel_same["data"]["record"]["approved_snapshot"]["rel_path"], "results/archived_copy/main_curve.csv")

        self._write("results/moved_edited/main_curve.csv", "x,y\n1,99\n2,199\n")
        rc, rel_chg, _, _ = run_recman(
            ["relocate", fid, "results/moved_edited/main_curve.csv", "--accept-hash-change"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(rel_chg["data"]["stage"], "draft")
        self.assertEqual(rel_chg["data"]["demoted_from_stage"], "official")
        self.assertEqual(rel_chg["data"]["suspended_evidence_ids"], ["EV-B"])
        self.assertEqual(rel_chg["data"]["record"]["evidence_ids"], [])
        self.assertEqual(rel_chg["data"]["record"]["pending_evidence_ids"], ["EV-B"])

        # 5. Verify + rebuild + restore-backup preserve pending_evidence_ids & approved_snapshot
        rc, ver_res, _, _ = run_recman(["verify"], self.root, self.state)
        self.assertEqual(rc, 0)
        self.assertTrue(ver_res["ok"])
        self.assertEqual(ver_res["data"]["status"], "ok")
        (self.state / "registry.json").write_text("{corrupt", encoding="utf-8")
        rc, reb_res, _, _ = run_recman(["rebuild"], self.root, self.state)
        self.assertEqual(rc, 0)
        rc, after_reb, _, _ = run_recman(["show", fid], self.root, self.state)
        self.assertEqual(after_reb["data"]["record"]["pending_evidence_ids"], ["EV-B"])
        self.assertEqual(after_reb["data"]["record"]["approved_snapshot"]["sha256"], h3)

        # Unlink a pending evidence ID works cleanly
        rc, unl_res, _, _ = run_recman(["unlink", fid, "--evidence", "EV-B"], self.root, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(unl_res["data"]["pending_evidence_ids"], [])

    def test_blocker2_work_log_historical_vs_current_snapshots_across_all_surfaces(self) -> None:
        p = self._write("figures/fig2_calibration.svg", "<svg>day1-draft</svg>\n")
        d1 = sha256_path(p)

        run_recman(["init", "--label", "History-Snapshot-Test"], self.root, self.state)

        # Day 1: auto-registered draft v1.0 (hash d1)
        rc, l1, _, _ = run_recman(
            ["log", "第1天生成校准曲线草稿", "--why", "初始拟合", "--date", "2026-12-10", "--kind", "experiment", "--attach-changed"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        fid = l1["data"]["attached_new"][0]["file_id"]

        # Day 4: revised draft v1.1 (hash d2)
        self._write("figures/fig2_calibration.svg", "<svg>day4-recalibrated</svg>\n")
        d2 = sha256_path(p)
        rc, _, _, _ = run_recman(
            ["log", "第4天重跑校准曲线", "--why", "修正温度漂移", "--date", "2026-12-13", "--kind", "analysis", "--attach-changed"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)

        # Day 6: promote to official v1.2 & link P1-EV-10, log milestone
        run_recman(["promote", fid, "--stage", "official", "--ver", "v1.2"], self.root, self.state)
        run_recman(["link", fid, "--evidence", "P1-EV-10"], self.root, self.state)
        rc, _, _, _ = run_recman(
            ["log", "第6天导师确认图2定稿", "--date", "2026-12-15", "--kind", "decision", "--files", fid],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)

        # Day 9: edit file (hash d3) -> auto-demoted to draft v1.3 + pending P1-EV-10
        self._write("figures/fig2_calibration.svg", "<svg>day9-edited</svg>\n")
        d3 = sha256_path(p)
        rc, _, _, _ = run_recman(
            ["log", "第9天微调图2刻度", "--date", "2026-12-18", "--kind", "writing", "--attach-changed"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)

        # Day 11: relocate to final/ and promote to milestone v2.0
        self._write("figures/final/fig2_calibration.svg", "<svg>day9-edited</svg>\n")
        p.unlink()
        run_recman(["relocate", fid, "figures/final/fig2_calibration.svg"], self.root, self.state)
        run_recman(["promote", fid, "--stage", "milestone", "--ver", "v2.0"], self.root, self.state)

        # Inspect Day 1 log in JSON: MUST preserve Day 1 snapshot (d1, draft, v1.0, old path) vs current (d3, milestone, v2.0, new path)
        rc, logs_day1, _, _ = run_recman(
            ["logs", "--since", "2026-12-10", "--until", "2026-12-10"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(logs_day1["data"]["count"], 1)
        lf = logs_day1["data"]["entries"][0]["linked_files"][0]
        self.assertTrue(lf["snapshot_available"])
        self.assertEqual(lf["at_log_time"]["sha256"], d1)
        self.assertEqual(lf["at_log_time"]["stage"], "draft")
        self.assertEqual(lf["at_log_time"]["version"], "v1.0")
        self.assertEqual(lf["at_log_time"]["rel_path"], "figures/fig2_calibration.svg")
        self.assertEqual(lf["current"]["sha256"], d3)
        self.assertEqual(lf["current"]["stage"], "milestone")
        self.assertEqual(lf["current"]["version"], "v2.0")
        self.assertEqual(lf["current"]["rel_path"], "figures/final/fig2_calibration.svg")
        self.assertTrue(lf["changed_since_log"])
        self.assertTrue({"sha256", "stage", "version", "rel_path"}.issubset(set(lf["changes_since_log"])))

        # Human `logs` output for Day 1 clearly distinguishes 当时 vs 当前
        rc, _, out_human, _ = run_recman(
            ["logs", "--since", "2026-12-10", "--until", "2026-12-10"],
            self.root,
            self.state,
            as_json=False,
        )
        self.assertEqual(rc, 0)
        self.assertIn(f"当时: v1.0, draft, {d1[:12]}", out_human)
        self.assertIn(f"当前: v2.0, milestone, {d3[:12]}", out_human)

        # `lookup --hash <d1[:12]>` finds BOTH the file (historical revision) AND Day 1 log!
        rc, lk, _, _ = run_recman(["lookup", "--hash", d1[:12]], self.root, self.state)
        self.assertEqual(rc, 0)
        self.assertEqual(lk["data"]["count"], 1)
        self.assertEqual(lk["data"]["records"][0]["file_id"], fid)
        self.assertEqual(lk["data"]["records"][0]["matched_revisions"][0]["sha256_12"], d1[:12])
        self.assertEqual(lk["data"]["log_count"], 1)
        self.assertEqual(lk["data"]["log_matches"][0]["log_id"], "LOG-0001")

        # `digest --all` & `export --formats all` (`research_log.md`, `workbench.html`) show 当时 -> 当前
        rc, dg, _, _ = run_recman(["digest", "--all"], self.root, self.state)
        self.assertEqual(rc, 0)
        self.assertIn(f"当时: v1.0, draft, `{d1[:12]}`", dg["data"]["markdown"])
        self.assertIn(f"-> 当前: v2.0, milestone, `{d3[:12]}`", dg["data"]["markdown"])

        out_all = self.out / "full_history_export"
        rc, _, _, _ = run_recman(["export", "--out-dir", str(out_all), "--formats", "all"], self.root, self.state)
        self.assertEqual(rc, 0)
        rlog_md = (out_all / "research_log.md").read_text(encoding="utf-8")
        self.assertIn(f"当时: v1.0, draft, `{d1[:12]}`", rlog_md)
        self.assertIn(f"-> 当前: v2.0, milestone, `{d3[:12]}`", rlog_md)

        html_text = (out_all / "workbench.html").read_text(encoding="utf-8")
        self.assertNotRegex(html_text, re.compile(r"https?://", re.IGNORECASE))
        m = re.search(r'<script id="recman-data" type="application/json">(.*?)</script>', html_text, re.DOTALL)
        self.assertIsNotNone(m)
        wb_data = json.loads(m.group(1))
        day1_wb = [e for e in wb_data["entries"] if e["log_id"] == "LOG-0001"][0]
        self.assertEqual(day1_wb["linked_files"][0]["at_log_time"]["sha256_12"], d1[:12])
        self.assertEqual(day1_wb["linked_files"][0]["current"]["sha256_12"], d3[:12])
        self.assertTrue(day1_wb["linked_files"][0]["changed_since_log"])

    def test_legacy_rc3_logs_without_file_snapshots_marked_honestly(self) -> None:
        p = self._write("notes/legacy_note.md", "# Legacy RC3 Note\n")
        h = sha256_path(p)
        run_recman(["init", "--label", "Legacy-RC3"], self.root, self.state)
        rc, _, _, _ = run_recman(
            ["log", "RC3 legacy entry without file_snapshots", "--date", "2026-12-20", "--attach-changed"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)

        # Downgrade both registry.json and history.jsonl to authentic v1.0.0rc3 shape (no file_snapshots/pending_evidence_ids/approved_snapshot)
        def _strip_rc4_fields(obj: Any) -> None:
            if isinstance(obj, dict):
                obj.pop("file_snapshots", None)
                obj.pop("pending_evidence_ids", None)
                obj.pop("approved_snapshot", None)
                for v in obj.values():
                    _strip_rc4_fields(v)
            elif isinstance(obj, list):
                for item in obj:
                    _strip_rc4_fields(item)

        reg_path = self.state / "registry.json"
        reg_obj = json.loads(reg_path.read_text(encoding="utf-8"))
        reg_obj["tool_version"] = "1.0.0rc3"
        _strip_rc4_fields(reg_obj)
        reg_path.write_text(json.dumps(reg_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        hist_path = self.state / "history.jsonl"
        hist_lines = []
        for line in hist_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                ev = json.loads(line)
                _strip_rc4_fields(ev)
                hist_lines.append(json.dumps(ev, ensure_ascii=False))
        hist_path.write_text("\n".join(hist_lines) + "\n", encoding="utf-8")

        rc, ver, _, _ = run_recman(["verify"], self.root, self.state)
        self.assertEqual(rc, 0)
        self.assertTrue(ver["ok"])
        self.assertEqual(ver["data"]["status"], "ok")

        rc, logs_res, _, _ = run_recman(["logs"], self.root, self.state)
        self.assertEqual(rc, 0)
        lf = logs_res["data"]["entries"][0]["linked_files"][0]
        self.assertFalse(lf["snapshot_available"])
        self.assertIsNone(lf["at_log_time"])
        self.assertIsNone(lf["changed_since_log"])
        self.assertEqual(lf["current"]["sha256"], h)

        rc, _, human_out, _ = run_recman(["logs"], self.root, self.state, as_json=False)
        self.assertEqual(rc, 0)
        self.assertIn("无历史快照·当前:", human_out)

    def test_powershell_docs_and_backslash_path_interoperability(self) -> None:
        self._write("results/sub/summary.csv", "k,v\na,1\n")
        run_recman(["init", "--label", "PS-Interop"], self.root, self.state)
        rc, r1, _, _ = run_recman(
            ["register", r"results\sub\summary.csv", "--title", "PS 路径测试", "--ver", "v1.0", "--stage", "draft"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(r1["data"]["rel_path"], "results/sub/summary.csv")

        rc, p1, _, _ = run_recman(
            ["promote", r"results\sub\summary.csv", "--stage", "official"],
            self.root,
            self.state,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(p1["data"]["stage"], "official")

        for doc_name in ("README.zh-CN.md", "README.md", "SKILL.md"):
            txt = (REPO_DIR / doc_name).read_text(encoding="utf-8")
            self.assertIn("$env:RECMAN_ROOT", txt, msg=f"PowerShell example missing in {doc_name}")
            self.assertIn("ConvertFrom-Json", txt, msg=f"PowerShell JSON example missing in {doc_name}")
            self.assertIn("1.0.0rc4", txt, msg=f"Version 1.0.0rc4 missing in {doc_name}")


if __name__ == "__main__":
    unittest.main()
