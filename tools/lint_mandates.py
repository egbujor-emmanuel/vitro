"""Scan mandates and PROTOCOL.md against every track vocabulary we have.

Uses the same identifier shapes as the organizers' `harness/vocabulary.py`, so a clean
result here means `harness check` gate 4 is clean for each track listed. Running it
against several tracks shows the mandates name no problem at all, not just this one.

Usage: python tools/lint_mandates.py <factory-dir> <vocabulary.json> [<vocabulary.json> ...]
Exit code 1 if any file names a track term.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

# Copied from harness/vocabulary.py (starfield-buildathon-2026) so results match it.
SHAPES = (
    ("endpoint", re.compile(r"(?<![a-z0-9_])/[a-z][a-z0-9_]*(?:[/-][a-z0-9_{}]+)*")),
    ("identifier", re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")),
    ("test id", re.compile(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b")),
)


def terms_in(text: str):
    lowered = text.lower()
    for kind, pattern in SHAPES:
        for term in pattern.findall(lowered):
            yield kind, term


def scanned_files(factory: pathlib.Path) -> list[pathlib.Path]:
    files = sorted((factory / "mandates").glob("*.md"))
    for name in ("PROTOCOL.md", "DISPATCH.md"):
        path = factory / name
        if path.is_file():
            files.append(path)
    return files


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    factory = pathlib.Path(argv[1])
    files = scanned_files(factory)
    if not files:
        print(f"no mandates found under {factory}")
        return 2
    problems = 0
    for vocab_path in map(pathlib.Path, argv[2:]):
        terms = set(json.loads(vocab_path.read_text(encoding="utf-8")))
        track = vocab_path.parent.name
        hits = []
        for path in files:
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for kind, term in terms_in(line):
                    if term in terms:
                        hits.append(f"  {path.name}:{number} {kind} `{term}`")
        problems += len(hits)
        status = "clean" if not hits else f"{len(hits)} hit(s)"
        print(f"{track} ({len(terms)} terms): {status}")
        print("\n".join(hits)) if hits else None
    print(f"scanned {len(files)} files")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
