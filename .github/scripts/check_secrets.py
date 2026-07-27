#!/usr/bin/env python3
"""Fail CI when tracked source appears to contain an embedded credential."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path


PATTERNS = {
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "JSON Web Token": re.compile(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    ),
    "private key": re.compile(
        r"-----BEGIN (?:EC |OPENSSH |PGP |RSA )?PRIVATE KEY-----"
    ),
}


def tracked_files(root: Path) -> tuple[Path, ...]:
    """Return tracked files without following untracked workspace content."""
    output = subprocess.check_output(
        ["git", "ls-files", "-z"],
        cwd=root,
    )
    return tuple(root / item.decode() for item in output.split(b"\0") if item)


def main() -> int:
    """Scan tracked UTF-8-compatible text and report locations, never values."""
    root = Path(__file__).resolve().parents[2]
    findings: list[tuple[Path, int, str]] = []

    for path in tracked_files(root):
        try:
            payload = path.read_bytes()
        except OSError:
            continue
        if b"\0" in payload:
            continue
        text = payload.decode("utf-8", errors="replace")
        for line_number, line in enumerate(text.splitlines(), 1):
            for label, pattern in PATTERNS.items():
                if pattern.search(line):
                    findings.append((path.relative_to(root), line_number, label))

    for path, line_number, label in findings:
        print(f"{path}:{line_number}: possible {label}", file=sys.stderr)
    if findings:
        print(
            "Embedded credential patterns found; remove them before committing.",
            file=sys.stderr,
        )
        return 1
    print("No embedded credential patterns found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
