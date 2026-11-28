"""Emit public GitHub Actions error annotations from a pytest JUnit XML report."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def _clean(value: str | None, limit: int = 500) -> str:
    return " ".join((value or "").split())[:limit]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("junit_xml", type=Path)
    args = parser.parse_args(argv)
    try:
        root = ET.parse(args.junit_xml).getroot()
    except (OSError, ET.ParseError) as exc:
        print(f"::error::Cannot read JUnit report {args.junit_xml}: {exc}")
        return 1
    count = 0
    for case in root.iter("testcase"):
        problem = case.find("failure")
        if problem is None:
            problem = case.find("error")
        if problem is None:
            continue
        count += 1
        if count > 10:
            break
        name = _clean(case.get("classname")) + "::" + _clean(case.get("name"))
        detail = _clean(problem.get("message") or problem.text)
        print(f"::error::{name}: {detail}")
    if count == 0:
        print("::error::JUnit report contains no failure details")
    elif count > 10:
        print(f"::error::{count - 10} additional JUnit failures omitted")
    return 1


if __name__ == "__main__":
    sys.exit(main())
