#!/usr/bin/env python3
"""Offline submission-package preflight; no network or benchmark claims."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ALLOWED = {".md", ".json", ".csv", ".txt", ".py", ".sh"}


def main() -> int:
    root = Path(__file__).resolve().parent
    errors, warnings = [], []
    files = []
    for path in root.rglob("*"):
        if path.is_symlink():
            errors.append(f"symlink: {path.relative_to(root)}")
        elif path.is_file():
            files.append(path)
    if len(files) > 50:
        errors.append(f"file count {len(files)} > 50")
    total = sum(path.stat().st_size for path in files)
    if total > 2_000_000:
        errors.append(f"total bytes {total} > 2000000")
    for path in files:
        relative = path.relative_to(root)
        size = path.stat().st_size
        if size > 500_000:
            errors.append(f"file >500KB: {relative} ({size})")
        if path.suffix.lower() not in ALLOWED:
            errors.append(f"disallowed extension: {relative}")
            continue
        data = path.read_bytes()
        if data.startswith(b"\xef\xbb\xbf"):
            errors.append(f"UTF-8 BOM: {relative}")
        if b"\r\n" in data or b"\r" in data:
            errors.append(f"CR/CRLF: {relative}")
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"non-UTF-8: {relative}: {exc}")
    skill = root / "SKILL.md"
    if not skill.is_file():
        errors.append("SKILL.md missing at package root")
    else:
        text = skill.read_text(encoding="utf-8")
        lines = text.splitlines()
        if len(lines) > 60:
            errors.append(f"SKILL.md has {len(lines)} lines >60")
        if not text.startswith("---\n") or "\n---\n" not in text[4:]:
            errors.append("SKILL.md YAML frontmatter missing")
        else:
            frontmatter = text.split("---", 2)[1]
            try:
                import yaml
                parsed = yaml.safe_load(frontmatter)
            except Exception as exc:
                errors.append(f"frontmatter parse failed: {exc}")
                parsed = None
            if not isinstance(parsed, dict) or not parsed.get("name") or not parsed.get("description"):
                errors.append("frontmatter requires non-empty name and description")
    github = root / "GITHUB_URL.txt"
    if not github.is_file():
        warnings.append("GITHUB_URL.txt absent; GitHub bonus is not claimed")
    else:
        first = github.read_text(encoding="utf-8").splitlines()[0].strip() if github.stat().st_size else ""
        if not first.startswith("https://github.com/") or first.count("/") < 4:
            errors.append("GITHUB_URL.txt first line must be a public https://github.com/<owner>/<repo> URL")
    report = {
        "root": str(root), "files": len(files), "total_bytes": total,
        "largest_file": max((path.stat().st_size for path in files), default=0),
        "extensions": sorted({path.suffix.lower() for path in files}),
        "errors": errors, "warnings": warnings, "status": "pass" if not errors else "fail",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
