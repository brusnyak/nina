#!/usr/bin/env python3
"""Count physical and nonblank lines in Nina's tracked source files."""

import argparse
import os
import subprocess
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".sh", ".ps1", ".css", ".html"}


def section(path: Path) -> str:
    parts = path.parts
    if "tests" in parts or "evals" in parts or path.name.startswith("test_"):
        return "Tests and evals"
    if parts[0] == "bench":
        return "Benchmarks"
    if parts[:2] == ("nina_pkg", "nina"):
        return "Python package"
    if parts[0] == "src" or path.name in {"server.ts", "index.html"}:
        return "Web app"
    return "Other source"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", action="store_true", help="show individual file counts")
    parser.add_argument("--python", action="store_true", help="count Python files only")
    args = parser.parse_args()
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    stats: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for raw in dict.fromkeys(tracked.split(b"\0")):
        if not raw:
            continue
        path = Path(os.fsdecode(raw))
        full = ROOT / path
        if path.suffix not in ({".py"} if args.python else SOURCES) or full.is_symlink() or not full.is_file():
            continue
        lines = full.read_text(encoding="utf-8").splitlines()
        nonblank = sum(bool(line.strip()) for line in lines)
        row = stats[section(path)]
        row[0] += 1
        row[1] += len(lines)
        row[2] += nonblank
        if args.files:
            print(f"{len(lines):>7} {nonblank:>9}  {path}")
    print(f"{'Area':<20} {'Files':>6} {'Lines':>8} {'Nonblank':>9}")
    for name, (files, lines, nonblank) in sorted(stats.items()):
        print(f"{name:<20} {files:>6} {lines:>8} {nonblank:>9}")
    totals = [sum(row[column] for row in stats.values()) for column in range(3)]
    print(f"{'Total':<20} {totals[0]:>6} {totals[1]:>8} {totals[2]:>9}")


if __name__ == "__main__":
    main()
