"""Emit a bounded GitHub Actions error annotation from one or more log files."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _tail(path: Path, limit: int = 4000) -> str:
    try:
        data = path.read_bytes()[-limit:]
    except OSError as exc:
        return f"cannot read {path}: {exc}"
    return " ".join(data.decode("utf-8", errors="replace").split())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", nargs="+", type=Path)
    args = parser.parse_args(argv)
    for path in args.logs:
        print(f"::error::Log tail ({path.name}): {_tail(path)}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
