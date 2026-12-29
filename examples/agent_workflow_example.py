#!/usr/bin/env python3
"""
Runnable Agent-style invocation example for recman v1.0.0rc2.

Demonstrates a realistic daily research Agent workflow using ONLY fictional
synthetic documents inside a temporary directory:
  1. Calling recman via a tiny reusable JSON CLI wrapper (no MCP required)
  2. Idempotent initialization & registration + safe timeout retry simulation
  3. Search/retrieval by evidence ID + superseded-version awareness
  4. Tracking edits (revise), file moves (relocate), and retry-safe rollback (undo --to)
  5. Exporting manifest + evidence_bridge.csv + bundle.json
  6. Autonomous recovery from binary-corrupt WAL (rebuild --salvage) and force-restore snapshot
  7. Verifying strict read-only invariance on managed research documents
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

RECMAN_PY = Path(__file__).resolve().parent.parent / "recman.py"


class RecmanAgentClient:
    """Thin, zero-dependency Python helper showing how any Agent calls recman."""

    def __init__(self, root: Path, state_dir: Path, recman_path: Path = RECMAN_PY) -> None:
        self.root = root
        self.state_dir = state_dir
        self.recman_path = recman_path

    def call(self, args: List[str], allow_error: bool = False) -> Tuple[int, Dict[str, Any]]:
        env = os.environ.copy()
        env["RECMAN_ROOT"] = str(self.root)
        env["RECMAN_STATE_DIR"] = str(self.state_dir)
        cmd = [sys.executable, str(self.recman_path), *args, "--json"]
        proc = subprocess.run(cmd, env=env, text=True, capture_output=True)
        # Contract: stdout is ALWAYS valid JSON when --json is passed
        payload = json.loads(proc.stdout)
        if not allow_error and not payload.get("ok"):
            err = payload.get("error", {})
            raise RuntimeError(
                f"recman failed (exit={proc.returncode}, code={err.get('code')}): {err.get('message')}"
            )
        return proc.returncode, payload


def snapshot_tree_hashes(root: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def main() -> None:
    tmp_base = Path(tempfile.mkdtemp(prefix="recman_agent_example_"))
    try:
        docs = tmp_base / "fictional_study_docs"
        state = tmp_base / "ledger_state"
        exports = tmp_base / "exports"
        restored_state = tmp_base / "restored_state"
        (docs / "01_reading").mkdir(parents=True)
        (docs / "02_experiments").mkdir(parents=True)
        (docs / "03_decisions").mkdir(parents=True)

        # Create purely fictional synthetic documents
        (docs / "01_reading" / "20261220_reading_daylight.md").write_text(
            "# Fictional Reading Note\nSummary of SynthDaylight2025_Han.\n", encoding="utf-8"
        )
        (docs / "02_experiments" / "20261221_lux_protocol_v1.md").write_text(
            "# Fictional Lux Sampling Protocol v1\nSample 6 desks at 10:00.\n", encoding="utf-8"
        )
        (docs / "03_decisions" / "20261222_desk_selection.md").write_text(
            "# Fictional Decision Memo\nExclude window glare seats.\n", encoding="utf-8"
        )

        client = RecmanAgentClient(docs, state)

        # 1. Self-describe schema (optional Agent discovery step)
        _, schema_res = client.call(["schema"])
        print(f"[1] Schema discovered: tool=v{schema_res['tool_version']}, commands={len(schema_res['data']['commands'])}")

        # 2. Idempotent init (call twice to simulate retry after timeout)
        _, r1 = client.call(["init", "--label", "Daylight-Agent-Demo", "--idempotent"])
        _, r2 = client.call(["init", "--label", "Daylight-Agent-Demo", "--idempotent"])
        assert r1["changed"] is True and r2["changed"] is False
        print(f"[2] Init idempotent check: first_changed={r1['changed']}, retry_changed={r2['changed']}")

        # 3. Scan & register all untracked files with idempotent retries
        _, scan1 = client.call(["scan"])
        print(f"[3] Initial scan: untracked={scan1['data']['summary']['untracked']}")

        _, reg1 = client.call([
            "register", "01_reading/20261220_reading_daylight.md",
            "--title", "自然光阅读笔记", "--date", "2026-12-20", "--ver", "v1.0",
            "--category", "reading", "--cite", "SynthDaylight2025_Han", "--evidence", "BG-1",
            "--idempotent",
        ])
        _, reg1_retry = client.call([
            "register", "01_reading/20261220_reading_daylight.md",
            "--title", "自然光阅读笔记", "--date", "2026-12-20", "--ver", "v1.0",
            "--category", "reading", "--cite", "SynthDaylight2025_Han", "--evidence", "BG-1",
            "--idempotent",
        ])
        assert reg1["changed"] is True and reg1_retry["changed"] is False
        fid1 = reg1["data"]["file_id"]

        _, reg2 = client.call([
            "register", "02_experiments/20261221_lux_protocol_v1.md",
            "--title", "照度观测方案初版", "--date", "2026-12-21", "--ver", "v1.0",
            "--category", "experiment", "--evidence", "Method-1", "--idempotent",
        ])
        fid2 = reg2["data"]["file_id"]

        _, reg3 = client.call([
            "register", "03_decisions/20261222_desk_selection.md",
            "--title", "座位筛选决策", "--date", "2026-12-22", "--ver", "v1.0",
            "--category", "decision", "--evidence", "Dec-1", "--idempotent",
        ])
        fid3 = reg3["data"]["file_id"]
        print(f"[3] Registered: {fid1}, {fid2}, {fid3} (retry changed={reg1_retry['changed']})")

        # 4. Version tracking: edit reading note -> revise; create protocol v2 superseding v1; move decision -> relocate
        (docs / "01_reading" / "20261220_reading_daylight.md").write_text(
            "# Fictional Reading Note\nSummary of SynthDaylight2025_Han & SynthGlare2026_Lin.\n",
            encoding="utf-8",
        )
        (docs / "02_experiments" / "20261225_lux_protocol_v2.md").write_text(
            "# Fictional Lux Sampling Protocol v2\nSample 8 desks at 10:00 and 15:00.\n",
            encoding="utf-8",
        )
        (docs / "03_decisions" / "final").mkdir()
        (docs / "03_decisions" / "20261222_desk_selection.md").rename(
            docs / "03_decisions" / "final" / "20261222_desk_selection.md"
        )

        _, scan2 = client.call(["scan"])
        assert scan2["data"]["summary"]["modified"] == 1
        assert scan2["data"]["summary"]["moved"] == 1
        assert scan2["data"]["summary"]["untracked"] == 1
        print("[4] Mid-study scan: modified=1, moved=1, untracked=1 (moved path cleanly excluded)")

        _, rev1 = client.call(["revise", fid1, "--ver", "v1.1", "--date", "2026-12-25", "--note", "补充第二篇文献", "--idempotent"])
        _, reg4 = client.call([
            "register", "02_experiments/20261225_lux_protocol_v2.md",
            "--title", "照度观测方案修订版", "--date", "2026-12-25", "--ver", "v2.0",
            "--category", "experiment", "--supersedes", fid2, "--evidence", "Method-1", "--idempotent",
        ])
        client.call(["relocate", fid3, "03_decisions/final/20261222_desk_selection.md", "--idempotent"])

        _, lk = client.call(["lookup", "--evidence", "Method-1"])
        old_rec = [r for r in lk["data"]["records"] if r["file_id"] == fid2][0]
        assert old_rec["superseded_by"] == [reg4["data"]["file_id"]]
        client.call(["archive", fid2, "--idempotent"])
        print(f"[4] Tracked revise({rev1['data']['version']}), supersedes({fid2}->{reg4['data']['file_id']}), relocate({fid3})")

        # 5. Mis-edit & retry-safe rollback via undo --to <tx_id> --idempotent
        _, hist_before = client.call(["history", "--limit", "1"])
        safe_tx = hist_before["data"]["events"][-1]["tx_id"]
        client.call(["link", fid1, "--evidence", "WRONG-99"])
        _, undo1 = client.call(["undo", "--to", safe_tx, "--idempotent"])
        _, undo1_retry = client.call(["undo", "--to", safe_tx, "--idempotent"])
        assert undo1["changed"] is True and undo1_retry["changed"] is False
        print(f"[5] Rolled back mistaken link to {safe_tx} (retry changed={undo1_retry['changed']})")

        before_hashes = snapshot_tree_hashes(docs)

        # 6. Export & autonomous recovery from binary WAL corruption + force-restore snapshot
        _, exp = client.call(["export", "--out-dir", str(exports), "--formats", "all"])
        bundle_path = Path(exp["data"]["files"]["json"])

        # Simulate power-loss binary garbage appended to history.jsonl
        with (state / "history.jsonl").open("ab") as fh:
            fh.write(b"\xff\xfe\x00{\"truncated_binary_tail\": true\n")
        rc_ver, ver_err = client.call(["verify"], allow_error=True)
        assert rc_ver == 5 and ver_err["error"]["code"] == "HISTORY_CORRUPT"
        assert ver_err["error"]["recommended_action"] == "rebuild --salvage"
        _, reb = client.call(["rebuild", "--salvage"])
        _, ver_ok = client.call(["verify"])
        assert ver_ok["data"]["status"] == "ok" and reb["data"]["corrupt_lines_skipped"] == 1
        print(f"[6a] Binary-corrupt WAL recovery: exit={rc_ver} -> rebuild --salvage ({reb['data']['records_count']} records) -> verify ok")

        # Restore into clean state dir, then verify --force pre-overwrite backup
        restored_client = RecmanAgentClient(docs, restored_state)
        _, rest = restored_client.call(["restore-backup", str(bundle_path), "--idempotent"])
        _, rest_retry = restored_client.call(["restore-backup", str(bundle_path), "--idempotent"])
        assert rest["changed"] is True and rest_retry["changed"] is False
        _, rest_force = restored_client.call(["restore-backup", str(bundle_path), "--force"])
        assert Path(rest_force["data"]["previous_state_backup"]).is_dir()
        print(f"[6b] Backup recovery + force pre-overwrite snapshot verified ({rest['data']['records_restored']} records)")

        # 7. Strict read-only audit on managed root
        after_hashes = snapshot_tree_hashes(docs)
        assert before_hashes == after_hashes
        assert not (docs / ".recman").exists()
        print(f"[7] READ-ONLY AUDIT PASS: {len(after_hashes)}/{len(after_hashes)} fictional files untouched, 0 hidden files in docs root.")
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)


if __name__ == "__main__":
    main()
