#!/usr/bin/env python3
"""Select a fast Python overlay only when changed Strata patch sections allow it."""

from __future__ import annotations

import re
import sys
from pathlib import Path

PATCH_HEADER = re.compile(r"^diff --git a/(.*?) b/(.*?)$")
OVERLAY_PREFIX = "terminal/serve/"


def patch_sections(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    sections: dict[str, str] = {}
    current_path: str | None = None
    current_lines: list[str] = []

    def store() -> None:
        if current_path is not None:
            sections[current_path] = "\n".join(current_lines)

    for line in text.splitlines():
        match = PATCH_HEADER.match(line)
        if match:
            store()
            left, right = match.groups()
            if left != right or left in sections:
                raise ValueError(f"unsupported or duplicate patch section: {line}")
            current_path = left
            current_lines = [line]
        elif current_path is not None:
            current_lines.append(line)
    store()
    if not sections:
        raise ValueError(f"no patch sections found in {path}")
    return sections


def choose_mode(base: Path, current: Path) -> str:
    try:
        before = patch_sections(base)
        after = patch_sections(current)
    except (OSError, UnicodeError, ValueError):
        return "full"
    changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
    if not changed:
        return "overlay"
    if changed and all(name.startswith(OVERLAY_PREFIX) and name.endswith(".py") for name in changed):
        return "overlay"
    return "full"


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: strata_build_mode.py BASE_PATCH CURRENT_PATCH")
    try:
        print(choose_mode(Path(sys.argv[1]), Path(sys.argv[2])))
    except (OSError, UnicodeError, ValueError) as error:
        print(f"full ({error})", file=sys.stderr)
        print("full")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
