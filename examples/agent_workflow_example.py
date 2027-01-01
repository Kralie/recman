#!/usr/bin/env python3
"""
Runnable Agent-style invocation example for recman v1.0.0rc5.

Demonstrates a realistic everyday AI coding/project Agent workflow using ONLY
fictional synthetic files inside an isolated temporary directory:
  1. Zero-setup `status --json` before `init` + `schema --json` discovery
  2. Idempotent `init` and `log --entry-key --idempotent` (safe timeout retry)
  3. Tracking software code, specs, and design assets with `--tag` / `--ref`
  4. Automatic draft demotion & ref suspension when an official spec changes
  5. Read-only `checkup --json` auditing explicit links in `CLAUDE.md` & `AGENTS.md`
  6. Historical hash lookup (`lookup --hash`) + atomic `undo --to`
  7. Autonomous recovery from binary-corrupt WAL (`rebuild --salvage`)
  8. Strict read-only invariance verification on all user project files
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
        proj = tmp_base / "fictional_app_workspace"
        state = tmp_base / "ledger_state"
        exports = tmp_base / "exports"
        restored_state = tmp_base / "restored_state"
        (proj / "src").mkdir(parents=True)
        (proj / "docs").mkdir(parents=True)
        (proj / "designs").mkdir(parents=True)

        (proj / "CLAUDE.md").write_text(
            "# Claude Agent Guide\n- Entrypoint: `src/app.py`\n- API spec: `docs/api_spec.md`\n",
            encoding="utf-8",
        )
        (proj / "src" / "app.py").write_text("def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8")
        spec_p = proj / "docs" / "api_spec.md"
        spec_p.write_text("# API Spec v1\nGET /health -> 200 OK\n", encoding="utf-8")
        spec_v1_hash = hashlib.sha256(spec_p.read_bytes()).hexdigest()
        (proj / "designs" / "wireframe.fig").write_bytes(b"FICTIONAL-FIGMA-V1")

        client = RecmanAgentClient(proj, state)

        # 1. Pre-init status + schema discovery
        _, pre_st = client.call(["status"])
        assert pre_st["data"]["ledger_initialized"] is False
        assert "CLAUDE.md" in pre_st["data"]["guide_docs_detected"]
        _, sch = client.call(["schema"])
        print(
            f"[1] Pre-init status & schema: tool=v{sch['tool_version']}, "
            f"commands={len(sch['data']['commands'])}, disk_files={pre_st['data']['summary']['total_disk_files']}"
        )

        # 2. Idempotent init (retry-safe)
        _, i1 = client.call(["init", "--label", "Fictional-App-Agent", "--idempotent"])
        _, i2 = client.call(["init", "--label", "Fictional-App-Agent", "--idempotent"])
        assert i1["changed"] is True and i2["changed"] is False
        print(f"[2] Init idempotent check: first={i1['changed']}, retry={i2['changed']}")

        # 3. Retry-safe atomic work log with --attach-changed & general aliases
        log_args = [
            "log",
            "Scaffolded app entrypoint, API spec v1, and wireframe",
            "--kind",
            "dev",
            "--date",
            "2026-12-20",
            "--why",
            "Establish baseline architecture before adding auth",
            "--next",
            "Approve API spec and implement /status",
            "--tag",
            "Milestone-1",
            "--ref",
            "SPEC-API-1",
            "--attach-changed",
            "--entry-key",
            "2026-12-20-scaffold",
            "--idempotent",
        ]
        _, l1 = client.call(log_args)
        _, l2 = client.call(log_args)
        assert l1["changed"] is True and l2["changed"] is False
        print(f"[3] Atomic log retry-safe: log_id={l1['data']['entry']['log_id']}, attached={len(l1['data']['attached_new'])}")

        # 4. Link deliverable ref & promote API spec to official, then edit it -> verify auto-demotion & pending ref protection
        client.call(["link", "docs/api_spec.md", "--ref", "SPEC-API-1", "--idempotent"])
        client.call(["promote", "docs/api_spec.md", "--stage", "official", "--note", "API v1 frozen", "--idempotent"])
        spec_p.write_text("# API Spec v2\nGET /health -> 200 OK\nGET /status -> 200 OK\n", encoding="utf-8")
        _, l3 = client.call(
            [
                "log",
                "Added /status endpoint to API spec",
                "--kind",
                "dev",
                "--date",
                "2026-12-24",
                "--attach-changed",
                "--entry-key",
                "2026-12-24-api-v2",
                "--idempotent",
            ]
        )
        assert len(l3["data"]["demoted_official_revisions"]) == 1
        print(f"[4] Official edit auto-demoted: {l3['data']['demoted_official_revisions'][0]['rel_path']}")

        # 5. Checkup audits CLAUDE.md + pending reconfirmations
        _, ck = client.call(["checkup"])
        assert ck["data"]["doc_audit"]["docs_scanned"] == ["CLAUDE.md"]
        assert len(ck["data"]["pending_evidence_reconfirmations"]) == 1
        print(f"[5] Checkup status={ck['data']['overall_status']}, docs_scanned={ck['data']['doc_audit']['docs_scanned']}")

        # Re-confirm spec v2 & test historical hash lookup
        client.call(["promote", "docs/api_spec.md", "--stage", "official", "--note", "API v2 reviewed"])
        _, lk = client.call(["lookup", "--hash", spec_v1_hash[:12]])
        assert lk["data"]["count"] == 1 and lk["data"]["log_count"] == 1
        print(f"[6] Historical hash lookup ({spec_v1_hash[:12]}): files={lk['data']['count']}, logs={lk['data']['log_count']}")

        # 6. Export all (including bundle.json backup) + simulate binary WAL corruption -> verify & salvage
        before = snapshot_tree_hashes(proj)
        _, exp = client.call(["export", "--out-dir", str(exports), "--formats", "all", "--official-only", "--scope-label", "Release-1"])
        assert Path(exp["data"]["files"]["log"]).name == "work_log.md"
        backup_file = Path(exp["data"]["files"]["json"])

        with (state / "history.jsonl").open("ab") as fh:
            fh.write(b"\xff\xfeTRUNCATED_WAL_FRAME\n")
        rc_v, v_err = client.call(["verify"], allow_error=True)
        assert rc_v == 5 and v_err["error"]["code"] == "HISTORY_CORRUPT"
        _, salv = client.call(["rebuild", "--salvage"])
        assert salv["data"]["corrupt_lines_skipped"] == 1
        print(f"[7] WAL salvage recovered cleanly: corrupt_lines_skipped={salv['data']['corrupt_lines_skipped']}")

        # Restore into fresh state dir and verify strict read-only invariance
        client_restored = RecmanAgentClient(proj, restored_state)
        client_restored.call(["restore-backup", str(backup_file)])
        _, vr = client_restored.call(["verify"])
        assert vr["data"]["status"] == "ok"

        after = snapshot_tree_hashes(proj)
        assert before == after, "Managed project files must stay strictly read-only"
        assert not (proj / ".recman").exists()
        print(f"[8] Verified strict read-only invariance: {len(after)}/{len(after)} files untouched, 0 hidden files.")
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)


if __name__ == "__main__":
    main()
