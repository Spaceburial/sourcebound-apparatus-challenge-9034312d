#!/usr/bin/env python3
"""Record actual runtime libraries, commands, and fonts without environment secrets."""
from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def probe_environment(out: str | Path) -> dict:
    libraries = {}
    for name in ("pptx", "PIL", "fontTools", "cairosvg", "fitz", "matplotlib", "lxml", "pypdf", "yaml"):
        try:
            libraries[name] = bool(importlib.util.find_spec(name))
        except (ImportError, ValueError):
            libraries[name] = False
    commands = {name: shutil.which(name) for name in ("libreoffice", "soffice", "pdftoppm", "pdftotext", "pdfinfo", "pdffonts", "pdftops", "pdfimages", "gs", "rsvg-convert", "fc-list", "fc-match", "tesseract")}
    fonts = []
    if commands.get("fc-list"):
        try:
            proc = subprocess.run([commands["fc-list"], ":lang=zh", "-f", "%{file}\t%{family}\n"], capture_output=True, text=True, timeout=20, check=False)
            for line in proc.stdout.splitlines():
                if line.strip() and line not in fonts:
                    fonts.append(line)
        except (OSError, subprocess.SubprocessError):
            pass
    result = {"python": sys.version, "platform": platform.platform(), "libraries": libraries, "commands": commands, "chinese_fonts": fonts[:100], "chinese_font_count": len(fonts)}
    output = Path(out)
    output.mkdir(parents=True, exist_ok=True)
    with (output / "probe.json").open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="/app/output")
    args = parser.parse_args()
    print(json.dumps(probe_environment(args.out), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
