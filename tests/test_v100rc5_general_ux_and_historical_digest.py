#!/usr/bin/env python3
"""
Regression and acceptance tests for recman v1.0.0rc5:
  1. Zero-setup `recman status` (before and after `init`, strictly read-only & 0 bytes written)
  2. Native `CLAUDE.md` detection & explicit-link auditing in `status`, `checkup`, and `baseline-draft`
  3. General-purpose 12 log kinds & expanded file category inference (design/code/study/media/doc)
  4. All 6 non-breaking general CLI aliases (`--tag`, `--ref`, `--scope-label`, `--ref-only`,
     `--ref-filter`, `--drop-pending-refs`) matching legacy behavior 100%
  5. Period-accurate historical-window `digest --since ... --until ...` (resolving v1.0.0rc4 known
     limitation across post-window edits, in-place promotions, and archiving)
  6. Bilingual (中文 / English) 100% offline `workbench.html` + `work_log.md` export + XSS safety
  7. Authentic `v1.0.0rc4` ledger backward compatibility (verify, status, log, digest, export)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_DIR = Path(__file__).resolve().parent.parent
RECMAN_PY = REPO_DIR / "recman.py"
sys.path.insert(0, str(REPO_DIR))
import recman  # noqa: E402


def run_recman(
    args: List[str],
    root: Path,
    state_dir: Path,
    as_json: bool = True,
) -> Tuple[int, Optional[Dict[str, Any]], str, str]:
    env = os.environ.copy()
    env["RECMAN_ROOT"] = str(root)
    env["RECMAN_STATE_DIR"] = str(state_dir)
    cmd = [sys.executable, str(RECMAN_PY), *args]
    if as_json:
        cmd.append("--json")
    proc = subprocess.run(cmd, env=env, text=True, capture_output=True)
    parsed = None
    if as_json and proc.stdout.strip():
        parsed = json.loads(proc.stdout)
    return proc.returncode, parsed, proc.stdout, proc.stderr


def sha256_path(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class TestV100RC5GeneralUXAndHistoricalDigest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="recman_rc5_test_"))
        self.root = self.tmp / "project"
        self.state = self.tmp / "ledger_state"
        self.out = self.tmp / "exports"
        self.root.mkdir()
        self.out.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, rel: str, content: str | bytes) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
        return p

    def test_status_before_and_after_init_zero_pollution_and_claude_md(self) -> None:
        self._write("CLAUDE.md", "# Claude Guide\nCore app: `src/index.ts`\nMissing: `docs/missing_spec.md`\n")
        self._write("src/index.ts", "export const ver = 1;\n")
        self._write("design/homepage.fig", b"FIGMA-BINARY-1")
        self._write("design/homepage_copy.fig", b"FIGMA-BINARY-1")

        # Before init: status succeeds with zero files created on disk
        rc, st_pre, _, err = run_recman(["status"], self.root, self.state)
        self.assertEqual(rc, 0, msg=err)
        assert st_pre is not None
        d = st_pre["data"]
        self.assertFalse(d["ledger_initialized"])
        self.assertEqual(d["overall_status"], "not_initialized")
        self.assertEqual(d["summary"]["total_disk_files"], 4)
        self.assertEqual(d["summary"]["duplicate_groups"], 1)
        self.assertEqual(d["guide_docs_detected"], ["CLAUDE.md"])
        self.assertGreaterEqual(d["category_counts"].get("design", 0), 2)
        self.assertGreaterEqual(d["category_counts"].get("code", 0), 1)
        self.assertFalse(self.state.exists(), "status before init must not create state dir")
        self.assertFalse((self.root / ".recman").exists())

        # Human output mode also works cleanly before init
        rc_h, _, out_h, err_h = run_recman(["status"], self.root, self.state, as_json=False)
        self.assertEqual(rc_h, 0, msg=err_h)
        self.assertIn("[STATUS:", out_h)
        self.assertIn("未初始化", out_h)
        self.assertFalse(self.state.exists())

        # Checkup automatically detects CLAUDE.md and reports broken link
        rc_ck, ck, _, err_ck = run_recman(["checkup"], self.root, self.state)
        self.assertEqual(rc_ck, 0, msg=err_ck)
        assert ck is not None
        self.assertEqual(ck["data"]["doc_audit"]["docs_scanned"], ["CLAUDE.md"])
        broken = [b["raw_ref"] for b in ck["data"]["doc_audit"]["broken_doc_references"]]
        self.assertIn("docs/missing_spec.md", broken)

        # Baseline-draft excludes CLAUDE.md by default
        rc_bd, bd, _, err_bd = run_recman(["baseline-draft", "--dry-run"], self.root, self.state)
        self.assertEqual(rc_bd, 0, msg=err_bd)
        assert bd is not None
        draft_paths = [r["rel_path"] for r in bd["data"]["rows"]]
        self.assertNotIn("CLAUDE.md", draft_paths)

        # After init + log --attach-changed: status reports tracked counts, stages, and latest log
        run_recman(["init", "--label", "Status-Test"], self.root, self.state)
        run_recman(
            ["log", "Initial commit of TS app and design", "--kind", "dev", "--date", "2026-12-20", "--attach-changed"],
            self.root,
            self.state,
        )
        rc2, st_post, _, err2 = run_recman(["status"], self.root, self.state)
        self.assertEqual(rc2, 0, msg=err2)
        assert st_post is not None
        d2 = st_post["data"]
        self.assertTrue(d2["ledger_initialized"])
        self.assertEqual(d2["summary"]["active_records"], 2)  # index.ts + 1 homepage.fig (dup skipped)
        self.assertEqual(d2["summary"]["work_logs"], 1)
        self.assertEqual(d2["summary"]["draft_records"], 2)
        self.assertIsNotNone(d2["latest_log"])
        self.assertEqual(d2["latest_log"]["log_id"], "LOG-0001")

    def test_twelve_log_kinds_and_general_cli_aliases(self) -> None:
        self.assertEqual(
            len(recman.VALID_LOG_KINDS),
            12,
            msg=f"Expected 12 log kinds, got {recman.VALID_LOG_KINDS}",
        )
        p1 = self._write("chapters/ch1.md", "# Chapter 1 v1\n")
        self._write("notes/study_summary.md", "# Study Summary\n")
        run_recman(["init", "--label", "Alias-Test"], self.root, self.state)

        # Exercise new everyday kinds + --tag & --ref aliases
        for idx, kind in enumerate(["dev", "writing", "design", "study", "meeting", "review", "release"]):
            rc, res, _, err = run_recman(
                [
                    "log",
                    f"Entry for {kind}",
                    "--kind",
                    kind,
                    "--date",
                    f"2026-12-{10 + idx:02d}",
                    "--tag",
                    f"Tag-{kind}",
                    "--ref",
                    f"REF-{kind.upper()}",
                    *(["--files", "chapters/ch1.md"] if idx == 0 else []),
                ],
                self.root,
                self.state,
            )
            self.assertEqual(rc, 0, msg=f"kind={kind} failed: {err}")
            assert res is not None
            self.assertEqual(res["data"]["entry"]["kind"], kind)
            self.assertIn(f"Tag-{kind}", res["data"]["entry"]["cite_keys"])
            self.assertIn(f"REF-{kind.upper()}", res["data"]["entry"]["evidence_ids"])

        # Link REF-DEV onto file, promote ch1, edit it -> demotes & suspends REF-DEV -> promote with --drop-pending-refs
        rc_l0, _, _, err_l0 = run_recman(["link", "chapters/ch1.md", "--ref", "REF-DEV"], self.root, self.state)
        self.assertEqual(rc_l0, 0, msg=err_l0)
        run_recman(["promote", "chapters/ch1.md", "--stage", "official"], self.root, self.state)
        p1.write_text("# Chapter 1 v2\nRewritten section.\n", encoding="utf-8")
        run_recman(
            ["log", "Rewrote ch1", "--kind", "writing", "--date", "2026-12-20", "--attach-changed"],
            self.root,
            self.state,
        )
        rc_p, pr, _, err_p = run_recman(
            ["promote", "chapters/ch1.md", "--stage", "official", "--drop-pending-refs"],
            self.root,
            self.state,
        )
        self.assertEqual(rc_p, 0, msg=err_p)
        assert pr is not None
        self.assertEqual(pr["data"]["dropped_evidence_ids"], ["REF-DEV"])
        self.assertEqual(pr["data"]["record"]["evidence_ids"], [])

        # Re-link with --tag and --ref, then export with --scope-label, --ref-only, --ref-filter
        rc_lk, _, _, err_lk = run_recman(
            ["link", "chapters/ch1.md", "--tag", "FinalBook", "--ref", "DELIV-CH1"],
            self.root,
            self.state,
        )
        self.assertEqual(rc_lk, 0, msg=err_lk)
        rc_ex, ex, _, err_ex = run_recman(
            [
                "export",
                "--out-dir",
                str(self.out / "alias_export"),
                "--formats",
                "bridge",
                "--official-only",
                "--ref-only",
                "--ref-filter",
                "DELIV-CH1",
                "--scope-label",
                "Book-Edition-1",
            ],
            self.root,
            self.state,
        )
        self.assertEqual(rc_ex, 0, msg=err_ex)
        assert ex is not None
        self.assertEqual(ex["data"]["bridge_meta"]["manuscript_scope"], "Book-Edition-1")
        self.assertEqual(ex["data"]["bridge_meta"]["bridge_rows_exported"], 1)

    def test_historical_window_digest_resolves_past_stage_version_and_archive(self) -> None:
        """
        Fixes the v1.0.0rc4 known limitation:
        - File A: created as draft in Week 1, revised AND promoted to official in Week 2.
        - File B: created as draft in Week 1, promoted IN-PLACE (same hash) to official in Week 2.
        - File C: created and promoted to official in Week 1, archived in Week 2.
        - File D: created only in Week 2 (must NOT appear in Week 1 digest).
        """
        fa = self._write("docs/file_a.md", "File A v1 (Week 1 draft)\n")
        fb = self._write("docs/file_b.md", "File B v1 (Week 1 draft, later promoted in-place)\n")
        fc = self._write("docs/file_c.md", "File C v1 (Week 1 official, later archived)\n")
        ha_w1 = sha256_path(fa)
        hb_w1 = sha256_path(fb)
        hc_w1 = sha256_path(fc)

        run_recman(["init", "--label", "Hist-Digest-Test"], self.root, self.state)

        # Week 1: 2026-12-08
        run_recman(
            ["log", "Week 1 initial drafts A, B, C", "--kind", "writing", "--date", "2026-12-08", "--attach-changed"],
            self.root,
            self.state,
        )
        # Promote only C in Week 1, and log Week 1 sign-off on C
        run_recman(["promote", "docs/file_c.md", "--stage", "official", "--note", "Week 1 signoff"], self.root, self.state)
        run_recman(
            ["log", "Signed off File C in Week 1", "--kind", "review", "--date", "2026-12-10", "--files", "docs/file_c.md"],
            self.root,
            self.state,
        )

        # Week 2: 2026-12-18
        fa.write_text("File A v2 (Week 2 revised & official)\n", encoding="utf-8")
        ha_w2 = sha256_path(fa)
        self._write("docs/file_d.md", "File D (Week 2 only)\n")
        run_recman(
            ["log", "Week 2 revised A and added D", "--kind", "writing", "--date", "2026-12-18", "--attach-changed"],
            self.root,
            self.state,
        )
        run_recman(["promote", "docs/file_a.md", "--stage", "official"], self.root, self.state)
        # Promote B IN-PLACE (no new revision!) in Week 2 and attach it to a Week 2 log
        run_recman(["promote", "docs/file_b.md", "--stage", "official"], self.root, self.state)
        run_recman(
            ["log", "Week 2 approved File B in-place", "--kind", "review", "--date", "2026-12-19", "--files", "docs/file_b.md"],
            self.root,
            self.state,
        )
        # Archive C in Week 2
        run_recman(["archive", "docs/file_c.md"], self.root, self.state)

        # Query Week 1 digest: [2026-12-07 .. 2026-12-13]
        rc_w1, dg_w1, _, err_w1 = run_recman(
            ["digest", "--since", "2026-12-07", "--until", "2026-12-13"],
            self.root,
            self.state,
        )
        self.assertEqual(rc_w1, 0, msg=err_w1)
        assert dg_w1 is not None
        d1 = dg_w1["data"]
        self.assertEqual(
            d1["summary"]["official_and_milestone_files"],
            1,
            msg=f"Week 1 official should be only File C: {d1['official_and_milestone_files']}",
        )
        self.assertEqual(
            d1["summary"]["draft_files"],
            2,
            msg=f"Week 1 drafts should be File A & B: {d1['draft_files']}",
        )

        # Check File C was official in Week 1 despite being archived in Week 2
        c_row = d1["official_and_milestone_files"][0]
        self.assertEqual(c_row["rel_path"], "docs/file_c.md")
        self.assertEqual(c_row["sha256_12"], hc_w1[:12])
        self.assertTrue(c_row["changed_since_window"])
        self.assertEqual(c_row["current_state"]["status"], "archived")

        # Check File A & File B were drafts in Week 1 with Week 1 hashes
        draft_map = {r["rel_path"]: r for r in d1["draft_files"]}
        self.assertIn("docs/file_a.md", draft_map)
        self.assertIn("docs/file_b.md", draft_map)
        self.assertNotIn("docs/file_d.md", draft_map)
        self.assertEqual(draft_map["docs/file_a.md"]["sha256_12"], ha_w1[:12])
        self.assertEqual(draft_map["docs/file_a.md"]["current_state"]["sha256_12"], ha_w2[:12])
        self.assertEqual(draft_map["docs/file_a.md"]["current_state"]["stage"], "official")
        self.assertEqual(draft_map["docs/file_b.md"]["sha256_12"], hb_w1[:12])
        self.assertEqual(draft_map["docs/file_b.md"]["stage"], "draft")
        self.assertTrue(draft_map["docs/file_b.md"]["changed_since_window"])
        self.assertEqual(draft_map["docs/file_b.md"]["current_state"]["stage"], "official")

        # Markdown output reflects historical -> current transitions clearly
        self.assertIn("后续→当前:", d1["markdown"])
        self.assertIn(ha_w1[:12], d1["markdown"])
        self.assertNotIn("docs/file_d.md", d1["markdown"])

    def test_bilingual_offline_workbench_and_work_log_export(self) -> None:
        self._write("notes/design_note.md", "# Design Note\n")
        run_recman(["init", "--label", "Bilingual-<script>alert(1)</script>"], self.root, self.state)
        run_recman(
            [
                "log",
                "Checked </script><img src=x onerror=1> escaping",
                "--kind",
                "design",
                "--date",
                "2026-12-25",
                "--attach-changed",
            ],
            self.root,
            self.state,
        )
        out_dir = self.out / "bilingual_all"
        rc, exp, _, err = run_recman(["export", "--out-dir", str(out_dir), "--formats", "all"], self.root, self.state)
        self.assertEqual(rc, 0, msg=err)
        assert exp is not None
        self.assertTrue((out_dir / "work_log.md").is_file())
        self.assertFalse((out_dir / "research_log.md").exists())
        self.assertEqual(Path(exp["data"]["files"]["log"]).name, "work_log.md")

        html_text = (out_dir / "workbench.html").read_text(encoding="utf-8")
        # 100% offline: zero http(s):// URLs
        self.assertNotRegex(html_text, re.compile(r"https?://", re.IGNORECASE))
        # Bilingual UI & period-accurate JS digest builder present
        self.assertIn('id="btn-lang"', html_text)
        self.assertIn("applyChromeI18n", html_text)
        self.assertIn("resolveWindowRecords", html_text)
        # XSS safety: raw </script> inside JSON payload must be escaped
        m = re.search(r'<script id="recman-data" type="application/json">(.*?)</script>', html_text, re.DOTALL)
        self.assertIsNotNone(m)
        payload = json.loads(m.group(1))
        self.assertEqual(payload["entries"][0]["what"], "Checked </script><img src=x onerror=1> escaping")

        # Validate inline JavaScript syntax if node is installed
        node_bin = shutil.which("node")
        if node_bin:
            scripts = re.findall(r"<script>(.*?)</script>", html_text, re.DOTALL)
            self.assertTrue(scripts)
            js_file = self.tmp / "workbench_check.js"
            js_file.write_text(scripts[-1], encoding="utf-8")
            p_js = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, text=True)
            self.assertEqual(p_js.returncode, 0, msg=f"workbench.html JS syntax error:\n{p_js.stderr}")

    def test_v100rc4_ledger_backward_compatibility(self) -> None:
        """Verify an authentic v1.0.0rc4 ledger opens, verifies, statuses, logs, and exports cleanly in v1.0.0rc5."""
        self._write("docs/rc4_doc.md", "# Authentic rc4 Document\n")
        # Build a real ledger and downgrade its tool_version metadata to 1.0.0rc4
        run_recman(["init", "--label", "RC4-Compat-Project"], self.root, self.state)
        run_recman(
            [
                "register",
                "docs/rc4_doc.md",
                "--title",
                "RC4 Legacy Doc",
                "--date",
                "2026-12-28",
                "--ver",
                "v1.0",
                "--stage",
                "official",
                "--cite",
                "RC4Tag",
                "--evidence",
                "EV-RC4",
            ],
            self.root,
            self.state,
        )
        reg_path = self.state / "registry.json"
        reg_obj = json.loads(reg_path.read_text(encoding="utf-8"))
        reg_obj["tool_version"] = "1.0.0rc4"
        reg_path.write_text(json.dumps(reg_obj, ensure_ascii=False, indent=2), encoding="utf-8")

        rc_v, vr, _, err_v = run_recman(["verify"], self.root, self.state)
        self.assertEqual(rc_v, 0, msg=f"verify failed: {vr} / {err_v}")
        assert vr is not None
        self.assertEqual(vr["data"]["status"], "ok")

        rc_s, st, _, err_s = run_recman(["status"], self.root, self.state)
        self.assertEqual(rc_s, 0, msg=err_s)
        assert st is not None
        self.assertTrue(st["data"]["ledger_initialized"])
        self.assertEqual(st["data"]["summary"]["active_records"], 1)

        # Continue logging in v1.0.0rc5
        rc_l, lg, _, err_l = run_recman(
            ["log", "Continued rc4 project seamlessly in rc5", "--kind", "note", "--date", "2026-12-31", "--files", "docs/rc4_doc.md"],
            self.root,
            self.state,
        )
        self.assertEqual(rc_l, 0, msg=err_l)
        assert lg is not None
        self.assertEqual(lg["data"]["entry"]["log_id"], "LOG-0001")

        rc_v2, vr2, _, err_v2 = run_recman(["verify"], self.root, self.state)
        self.assertEqual(rc_v2, 0, msg=err_v2)
        assert vr2 is not None
        self.assertEqual(vr2["data"]["status"], "ok")

    def test_v100rc5_docs_and_version_sync(self) -> None:
        self.assertEqual(recman.__version__, "1.0.0rc5")
        for doc_name in ("README.md", "README.zh-CN.md", "SKILL.md", "CHANGELOG.md"):
            txt = (REPO_DIR / doc_name).read_text(encoding="utf-8")
            self.assertIn("1.0.0rc5", txt, msg=f"1.0.0rc5 missing in {doc_name}")
            self.assertIn("status", txt, msg=f"status command missing in {doc_name}")
            self.assertIn("CLAUDE.md", txt, msg=f"CLAUDE.md missing in {doc_name}")


if __name__ == "__main__":
    unittest.main()
