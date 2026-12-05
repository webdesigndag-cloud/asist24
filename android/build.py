#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build.py — сборка APK без Gradle: aapt2 → javac → d8 → zipalign → apksigner.

Требуется только то, что ставит tools/install_android_sdk.py.
Запуск:  python build.py
Результат: android/out/Assistant.apk (подписан отладочным ключом).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
TOOLS = ROOT / "tools"
JDK = TOOLS / "jdk17"
SDK = TOOLS / "android-sdk"
BUILD_TOOLS = SDK / "build-tools" / "34.0.0"
ANDROID_JAR = SDK / "platforms" / "android-34" / "android.jar"

OUT = BASE / "out"
CLASSES = OUT / "classes"
DEX = OUT / "dex"
KEYSTORE = BASE / "keystore" / "debug.keystore"
APK = OUT / "Assistant.apk"

MIN_SDK = "24"
TARGET_SDK = "34"

PACKAGE = "com.assistant.app"
JAVA_SRC = BASE / "src" / "com" / "assistant" / "app" / "MainActivity.java"


def env() -> dict:
    e = dict(os.environ)
    e["JAVA_HOME"] = str(JDK)
    e["PATH"] = str(JDK / "bin") + os.pathsep + e.get("PATH", "")
    return e


def run(label: str, cmd: list[str]) -> None:
    print(f"\n[{label}]")
    print("  " + " ".join(str(part) for part in cmd))
    result = subprocess.run(cmd, env=env(), capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    output = (result.stdout or "") + (result.stderr or "")
    if output.strip():
        for line in output.strip().splitlines()[-12:]:
            print("  " + line)
    if result.returncode != 0:
        raise SystemExit(f"Ошибка на шаге «{label}» (код {result.returncode})")


def check_tools() -> None:
    missing = [str(path) for path in
               (JDK / "bin" / "javac.exe",
                BUILD_TOOLS / "aapt2.exe",
                BUILD_TOOLS / "d8.bat",
                BUILD_TOOLS / "zipalign.exe",
                BUILD_TOOLS / "apksigner.bat",
                ANDROID_JAR)
               if not path.exists()]
    if missing:
        print("Не найдены компоненты SDK:")
        for path in missing:
            print("  ", path)
        print("\nСначала выполните: python tools/install_android_sdk.py")
        raise SystemExit(1)


def add_dex(apk_in: Path, dex_file: Path, apk_out: Path) -> None:
    """Добавляет classes.dex в APK (zip без пересжатия остальных записей)."""
    with zipfile.ZipFile(apk_in) as source, \
            zipfile.ZipFile(apk_out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            if item.filename == "classes.dex":
                continue
            data = source.read(item.filename)
            target.writestr(item, data, compress_type=zipfile.ZIP_DEFLATED)
        target.write(dex_file, "classes.dex", compress_type=zipfile.ZIP_DEFLATED)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    check_tools()

    if OUT.exists():
        shutil.rmtree(OUT)
    for path in (OUT, CLASSES, DEX):
        path.mkdir(parents=True, exist_ok=True)

    aapt2 = BUILD_TOOLS / "aapt2.exe"
    res_zip = OUT / "res.zip"
    unsigned = OUT / "unsigned.apk"

    run("aapt2 compile", [str(aapt2), "compile", "--dir", str(BASE / "res"),
                          "-o", str(res_zip)])
    run("aapt2 link", [str(aapt2), "link", "-o", str(unsigned),
                       "-I", str(ANDROID_JAR),
                       "--manifest", str(BASE / "AndroidManifest.xml"),
                       "--min-sdk-version", MIN_SDK,
                       "--target-sdk-version", TARGET_SDK,
                       "--auto-add-overlay", str(res_zip)])

    run("javac", [str(JDK / "bin" / "javac.exe"), "-encoding", "UTF-8",
                  "-source", "11", "-target", "11",
                  "-classpath", str(ANDROID_JAR),
                  "-d", str(CLASSES), str(JAVA_SRC)])

    class_files = [str(p) for p in CLASSES.rglob("*.class")]
    if not class_files:
        raise SystemExit("javac не создал классы")
    run("d8", ["cmd", "/c", str(BUILD_TOOLS / "d8.bat"),
               "--lib", str(ANDROID_JAR), "--min-api", MIN_SDK,
               "--output", str(DEX)] + class_files)

    with_dex = OUT / "with-dex.apk"
    add_dex(unsigned, DEX / "classes.dex", with_dex)

    run("zipalign", [str(BUILD_TOOLS / "zipalign.exe"), "-p", "-f", "4",
                     str(with_dex), str(OUT / "aligned.apk")])

    if not KEYSTORE.exists():
        KEYSTORE.parent.mkdir(parents=True, exist_ok=True)
        run("keytool", [str(JDK / "bin" / "keytool.exe"), "-genkeypair", "-v",
                        "-keystore", str(KEYSTORE), "-alias", "androiddebugkey",
                        "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
                        "-storepass", "android", "-keypass", "android",
                        "-dname", "CN=Android Debug,O=Android,C=US"])

    run("apksigner", ["cmd", "/c", str(BUILD_TOOLS / "apksigner.bat"), "sign",
                      "--ks", str(KEYSTORE),
                      "--ks-pass", "pass:android", "--key-pass", "pass:android",
                      "--v4-signing-enabled", "false",
                      "--out", str(APK), str(OUT / "aligned.apk")])

    run("verify", ["cmd", "/c", str(BUILD_TOOLS / "apksigner.bat"), "verify",
                   "--print-certs", str(APK)])
    run("badging", [str(aapt2), "dump", "badging", str(APK)])

    size = APK.stat().st_size / 1024
    for leftover in (res_zip, unsigned, with_dex, OUT / "aligned.apk"):
        if leftover.exists():
            leftover.unlink()
    for folder in (CLASSES, DEX):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
    print(f"\nГотово: {APK}")
    print(f"Размер: {size:.0f} КБ")
    print("Установка: скопируйте APK на телефон или скачайте с сервера "
          "(Настройки → «Скачать APK»).")


if __name__ == "__main__":
    main()
