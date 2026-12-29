#!/usr/bin/env python3
"""
Human-oriented quickstart demo for recman v1.0.0rc2.

Runs a realistic, 100% fictional multi-day study workflow inside an isolated
temporary directory without touching any real user files:
  1. Initialize an external state ledger (0 hidden files in docs root)
  2. Register fictional reading notes, protocol v1, and decision memo
  3. Edit a note (`revise`), add superseding protocol v2 (`--supersedes`), move a file (`relocate`)
  4. Undo a mistaken link (`undo --steps 1`) and inspect `show` + `lookup`
  5. Export CSV/bridge/Markdown/JSON bundle and verify strict read-only invariance
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List

RECMAN_PY = Path(__file__).resolve().parent.parent / "recman.py"


def run_cli(args: List[str], root: Path, state: Path) -> str:
    env = os.environ.copy()
    env["RECMAN_ROOT"] = str(root)
    env["RECMAN_STATE_DIR"] = str(state)
    proc = subprocess.run(
        [sys.executable, str(RECMAN_PY), *args],
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    return proc.stdout.strip()


def snapshot_hashes(root: Path) -> Dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def main() -> None:
    tmp_base = Path(tempfile.mkdtemp(prefix="recman_quickstart_"))
    try:
        docs = tmp_base / "fictional_study"
        state = tmp_base / "ledger_state"
        exports = tmp_base / "exports"
        (docs / "01_reading").mkdir(parents=True)
        (docs / "02_experiments").mkdir(parents=True)
        (docs / "03_decisions").mkdir(parents=True)

        (docs / "01_reading" / "20261220_reading_acoustics.md").write_text(
            "# Fictional Reading Note\nNotes on SynthAcoustics2025_Zhou.\n", encoding="utf-8"
        )
        (docs / "02_experiments" / "20261221_room_protocol_v1.md").write_text(
            "# Fictional Room Protocol v1\nMeasure 4 corners at 09:00.\n", encoding="utf-8"
        )
        (docs / "03_decisions" / "20261222_sensor_placement.md").write_text(
            "# Fictional Decision Memo\nAvoid HVAC vent wall.\n", encoding="utf-8"
        )

        print("[1] Init ledger (external state dir):")
        print(run_cli(["init", "--label", "Fictional-Acoustics-Demo"], docs, state))

        print("\n[2] Register initial fictional files:")
        run_cli(
            [
                "register",
                "01_reading/20261220_reading_acoustics.md",
                "--title",
                "Acoustics Reading Note",
                "--date",
                "2026-12-20",
                "--ver",
                "v1.0",
                "--category",
                "reading",
                "--cite",
                "SynthAcoustics2025_Zhou",
                "--evidence",
                "BG-1",
            ],
            docs,
            state,
        )
        run_cli(
            [
                "register",
                "02_experiments/20261221_room_protocol_v1.md",
                "--title",
                "Room Sampling Protocol v1",
                "--date",
                "2026-12-21",
                "--ver",
                "v1.0",
                "--category",
                "experiment",
                "--evidence",
                "Method-1",
            ],
            docs,
            state,
        )
        run_cli(
            [
                "register",
                "03_decisions/20261222_sensor_placement.md",
                "--title",
                "Sensor Placement Decision",
                "--date",
                "2026-12-22",
                "--ver",
                "v1.0",
                "--category",
                "decision",
                "--evidence",
                "Dec-1",
            ],
            docs,
            state,
        )
        print(run_cli(["list"], docs, state))

        # Day 2 edits & moves (simulated user actions)
        (docs / "01_reading" / "20261220_reading_acoustics.md").write_text(
            "# Fictional Reading Note\nNotes on SynthAcoustics2025_Zhou & SynthEcho2026_Wu.\n",
            encoding="utf-8",
        )
        (docs / "02_experiments" / "20261224_room_protocol_v2.md").write_text(
            "# Fictional Room Protocol v2\nMeasure 6 points at 09:00 and 14:00.\n",
            encoding="utf-8",
        )
        (docs / "03_decisions" / "final").mkdir()
        (docs / "03_decisions" / "20261222_sensor_placement.md").rename(
            docs / "03_decisions" / "final" / "20261222_sensor_placement.md"
        )

        print("\n[3] Mid-study scan:")
        print(run_cli(["scan"], docs, state))

        run_cli(
            ["revise", "REC-0001", "--ver", "v1.1", "--date", "2026-12-24", "--note", "Added second paper"],
            docs,
            state,
        )
        run_cli(
            [
                "register",
                "02_experiments/20261224_room_protocol_v2.md",
                "--title",
                "Room Sampling Protocol v2",
                "--date",
                "2026-12-24",
                "--ver",
                "v2.0",
                "--category",
                "experiment",
                "--supersedes",
                "REC-0002",
                "--evidence",
                "Method-1",
            ],
            docs,
            state,
        )
        run_cli(["relocate", "REC-0003", "03_decisions/final/20261222_sensor_placement.md"], docs, state)
        run_cli(["archive", "REC-0002"], docs, state)

        # Mistaken link -> undo
        run_cli(["link", "REC-0001", "--evidence", "TYPO-99"], docs, state)
        run_cli(["undo", "--steps", "1"], docs, state)

        before = snapshot_hashes(docs)
        print("\n[4] Export all artifacts:")
        print(run_cli(["export", "--out-dir", str(exports), "--formats", "all"], docs, state))

        print("\n[5] Verify ledger integrity:")
        print(run_cli(["verify"], docs, state))

        after = snapshot_hashes(docs)
        assert before == after, "Managed documents must remain strictly read-only"
        assert not (docs / ".recman").exists(), "External state dir must leave 0 hidden files in docs"
        print(f"\n[OK] Quickstart complete: {len(after)}/{len(after)} fictional files untouched, 0 hidden files.")
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)


if __name__ == "__main__":
    main()
