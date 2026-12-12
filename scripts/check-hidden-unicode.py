#!/usr/bin/env python3
"""Fails when a source file contains invisible, control or direction-changing Unicode characters.

Bidirectional overrides/isolates can make source code read differently from how it compiles ("Trojan
Source", CVE-2021-42574), and zero-width or tag characters can hide text from reviewers. Tests that need
such characters write them as escapes (Python "\\u202e", TypeScript '\\u202E'), never literally.

Usage: scripts/check-hidden-unicode.py   (anywhere inside the repository; exit status 1 on findings)
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HIDDEN = (
    set(range(0x00, 0x09)) | {0x0B} | set(range(0x0E, 0x20)) | set(range(0x7F, 0xA0))  # C0/C1 controls
    | {0x00AD, 0x061C, 0xFEFF}
    | set(range(0x200B, 0x2010))  # zero-width characters, LRM, RLM
    | set(range(0x2028, 0x202F))  # line/paragraph separators, bidi embeddings and overrides
    | set(range(0x2060, 0x2070))  # word joiner, invisible operators, bidi isolates
    | set(range(0xE0000, 0xE0080))  # tag characters
)
BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff", ".woff2", ".pdf", ".zip",
    ".mp4", ".mov", ".m4a", ".mp3", ".wav", ".ttf", ".otf",
}


def main() -> int:
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True)
    root = Path(top.stdout.strip())
    # Tracked files plus new, not yet ignored ones (so the check also works before a commit).
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    files = sorted(set(listed.stdout.split("\0")))
    findings = 0
    for name in filter(None, files):
        path = root / name
        if path.suffix.lower() in BINARY_SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            codes = sorted({ord(ch) for ch in line if ord(ch) in HIDDEN})
            if codes:
                findings += 1
                print(f"{name}:{number}: " + ", ".join(f"U+{code:04X}" for code in codes))
    if findings:
        print(f"{findings} line(s) contain hidden Unicode characters; write them as escapes instead.", file=sys.stderr)
        return 1
    print("no hidden Unicode characters in source files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
