#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Guard: в JSON/YAML-конфигах DSH и проекта не должно быть UTF-8 BOM (EF BB BF).

BOM ломает DSH: он читает package.json профиля через JSON.parse без снятия BOM
(«Unexpected token 'п»ї'»). Инцидент 20.12.2026.

Запуск:  python tests/check_no_bom.py   (exit 0 — чисто, 1 — найден BOM)
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".dsh" / "profiles"
SKIP_DIRS = {"node_modules", ".git", "bin", "obj", "android", "jdk17", "android-sdk", "downloads", "dist"}
EXTS = (".json", ".yml", ".yaml")


def scan():
    total = 0
    bad = []
    for root in (PROFILES, ROOT):
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                if not fn.lower().endswith(EXTS):
                    continue
                p = Path(dirpath) / fn
                try:
                    with open(p, "rb") as fh:
                        head = fh.read(3)
                except OSError:
                    continue
                total += 1
                if head == b"\xef\xbb\xbf":
                    bad.append(str(p))
    return total, bad


def main():
    total, bad = scan()
    print(f"checked {total} JSON/YAML files; BOM: {len(bad)}")
    for p in bad:
        print("  BOM:", p)
    if bad:
        print("Перепишите файл в UTF-8 без BOM: Python write_text(encoding='utf-8') или "
              "[IO.File]::WriteAllText(..., New-Object System.Text.UTF8Encoding($false)).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
