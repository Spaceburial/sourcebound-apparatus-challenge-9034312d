#!/usr/bin/env python3
"""Mechanical submission-directory checks matching the challenge text limits."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ALLOWED = {".md", ".json", ".csv", ".txt", ".py", ".sh"}


def check_pack(root: Path) -> tuple[bool, dict]:
    errors: list[str] = []
    files = []
    symlinks = []
    for path in root.rglob("*"):
        if ".git" in path.parts:
            continue
        if path.is_symlink():
            symlinks.append(str(path.relative_to(root)))
        elif path.is_file():
            files.append(path)
    total = sum(path.stat().st_size for path in files)
    largest = max((path.stat().st_size for path in files), default=0)
    crlf = 0
    for path in files:
        relative = str(path.relative_to(root))
        if path.suffix.lower() not in ALLOWED:
            errors.append(f"disallowed extension: {relative}")
        if path.stat().st_size > 500 * 1024:
            errors.append(f"file exceeds 500 KiB: {relative}")
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            errors.append(f"UTF-8 BOM: {relative}")
        try:
            raw.decode("utf-8")
        except UnicodeDecodeError:
            errors.append(f"not UTF-8: {relative}")
        if path.suffix.lower() in {".py", ".sh", ".md", ".json"}:
            count = raw.count(b"\r\n")
            crlf += count
            if count:
                errors.append(f"CRLF: {relative}")
    if len(files) > 50:
        errors.append("more than 50 files")
    if total > 2 * 1024 * 1024:
        errors.append("total size exceeds 2 MiB")
    if symlinks:
        errors.append(f"symlinks present: {symlinks}")
    skill = root / "SKILL.md"
    if not skill.is_file():
        errors.append("root SKILL.md missing")
    else:
        text = skill.read_text(encoding="utf-8")
        if len(text.splitlines()) > 60:
            errors.append("SKILL.md exceeds 60 lines")
        match = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
        if not match:
            errors.append("invalid SKILL.md frontmatter delimiters")
        else:
            try:
                import yaml  # type: ignore
                metadata = yaml.safe_load(match.group(1))
                if not isinstance(metadata, dict) or not metadata.get("name") or not metadata.get("description"):
                    errors.append("frontmatter requires name and description")
            except Exception as exc:
                errors.append(f"frontmatter YAML error: {type(exc).__name__}: {exc}")
    github = root / "GITHUB_URL.txt"
    if not github.is_file() or not re.match(r"^https://github\.com/[^\s]+", github.read_text(encoding="utf-8").splitlines()[0] if github.is_file() and github.read_text(encoding="utf-8").splitlines() else ""):
        errors.append("GITHUB_URL.txt first line is not a GitHub HTTPS URL")
    report = {"root": str(root), "files": len(files), "total_bytes": total, "largest_file_bytes": largest, "crlf": crlf, "symlinks": symlinks, "errors": errors, "ok": not errors}
    return not errors, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    ok, report = check_pack(args.directory.resolve())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    raise SystemExit(main())
