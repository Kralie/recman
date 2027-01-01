#!/usr/bin/env python3
"""
Everyday general-purpose quickstart demo for recman v1.0.0rc5.

Runs a 100% fictional multi-day personal/product project inside an isolated
temporary directory without touching any real user files:
  0. Zero-setup `recman status` BEFORE `init` (0 bytes written)
  1. Initialize an external state ledger (0 hidden files in project folder)
  2. Record daily work logs (`log --kind writing/design --attach-changed`)
  3. Promote verified final deliverables (`promote --stage official`)
  4. Edit an approved file -> observe automatic draft demotion & ref protection
  5. Undo a mistake (`undo --steps 1`), generate Markdown digest + bilingual offline HTML
  6. Verify ledger integrity and strict read-only invariance on all original files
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
        proj = tmp_base / "fictional_launch_project"
        state = tmp_base / "ledger_state"
        exports = tmp_base / "exports"
        (proj / "docs").mkdir(parents=True)
        (proj / "designs").mkdir(parents=True)
        (proj / "notes").mkdir(parents=True)

        (proj / "CLAUDE.md").write_text(
            "# Project Guide\nKey spec: `docs/launch_copy.md`\nBanner: `designs/hero_banner.svg`\n",
            encoding="utf-8",
        )
        (proj / "docs" / "launch_copy.md").write_text(
            "# Product Launch Copy v1\nKeep your local files where they are.\n",
            encoding="utf-8",
        )
        (proj / "designs" / "hero_banner.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="80"><text x="10" y="45">v1</text></svg>\n',
            encoding="utf-8",
        )
        (proj / "notes" / "pricing_ideas.md").write_text(
            "# Pricing Brainstorm\nKeep personal/noncommercial free.\n",
            encoding="utf-8",
        )

        print("[0] Zero-setup status BEFORE init (0 bytes written):")
        print(run_cli(["status"], proj, state))
        assert not state.exists(), "status before init must not create state dir"

        print("\n[1] Init external ledger (0 hidden files in project folder):")
        print(run_cli(["init", "--label", "Fictional-Launch-Demo"], proj, state))

        print("\n[2] Day 1 work log with --attach-changed (new files land safely as draft):")
        print(
            run_cli(
                [
                    "log",
                    "Drafted launch copy and hero banner v1",
                    "--kind",
                    "writing",
                    "--date",
                    "2026-12-20",
                    "--why",
                    "Keep onboarding focused on 3 core user benefits",
                    "--next",
                    "Review copy and finalize hero SVG",
                    "--tag",
                    "LaunchQ1",
                    "--ref",
                    "DELIV-COPY",
                    "--attach-changed",
                ],
                proj,
                state,
            )
        )

        print("\n[3] Promote verified launch copy to official:")
        print(
            run_cli(
                [
                    "promote",
                    "docs/launch_copy.md",
                    "--stage",
                    "official",
                    "--note",
                    "Reviewed and approved for release",
                ],
                proj,
                state,
            )
        )

        # Day 2: edit approved copy -> auto-demote to draft & suspend ref
        (proj / "docs" / "launch_copy.md").write_text(
            "# Product Launch Copy v2\nKeep your local files where they are — offline & Agent-ready.\n",
            encoding="utf-8",
        )
        print("\n[4] Day 2 edit on approved file (auto-demotes to draft until re-confirmed):")
        print(
            run_cli(
                [
                    "log",
                    "Updated tagline to emphasize offline Agent collaboration",
                    "--kind",
                    "writing",
                    "--date",
                    "2026-12-24",
                    "--why",
                    "User feedback highlighted AI assistant workflows",
                    "--attach-changed",
                ],
                proj,
                state,
            )
        )

        # Re-confirm after review
        run_cli(["promote", "docs/launch_copy.md", "--stage", "official", "--note", "v2 verified"], proj, state)

        # Accidental ref link -> atomic undo
        run_cli(["link", "notes/pricing_ideas.md", "--ref", "TYPO-99"], proj, state)
        run_cli(["undo", "--steps", "1"], proj, state)

        before = snapshot_hashes(proj)

        print("\n[5] Period-accurate Week 1 digest vs. full export & offline HTML workbench:")
        print(run_cli(["digest", "--since", "2026-12-20", "--until", "2026-12-22"], proj, state))
        print(run_cli(["export", "--out-dir", str(exports), "--formats", "all"], proj, state))
        print(run_cli(["checkup"], proj, state))
        print(run_cli(["verify"], proj, state))

        after = snapshot_hashes(proj)
        assert before == after, "Managed project files must remain strictly read-only"
        assert not (proj / ".recman").exists(), "External state dir must leave 0 hidden files in project folder"
        assert (exports / "work_log.md").is_file() and (exports / "workbench.html").is_file()
        print(f"\n[OK] Quickstart complete: {len(after)}/{len(after)} fictional files untouched, 0 hidden files.")
    finally:
        shutil.rmtree(tmp_base, ignore_errors=True)


if __name__ == "__main__":
    main()
