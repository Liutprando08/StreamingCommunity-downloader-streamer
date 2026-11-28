#!/usr/bin/env python3
"""Vendor an arm64 ffmpeg/ffprobe pair for the Android build.

Android 10+ forbids executing binaries from the app data directory, so the
executables are packaged as ``lib*.so`` in the APK's native library directory
and executed from there. ``StreamingCommunity.setup.get_ffmpeg_path()`` already
looks for ``libffmpeg.so`` in ``nativeLibraryDir``.

Usage:
    python android/vendor_ffmpeg.py --ffmpeg /path/to/arm64/ffmpeg \
        --ffprobe /path/to/arm64/ffprobe

The files are written to ``android/libs/arm64-v8a/`` (git-ignored). Then
uncomment ``android.add_libs_arm64_v8a`` in ``android/buildozer.spec``.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys

DEST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "libs", "arm64-v8a")


def _copy(source: str, name: str) -> str:
    if not os.path.isfile(source):
        raise SystemExit(f"Not a file: {source}")

    os.makedirs(DEST, exist_ok=True)
    target = os.path.join(DEST, name)
    shutil.copy2(source, target)
    os.chmod(target, 0o755)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", help="Path to an arm64 ffmpeg executable")
    parser.add_argument("--ffprobe", help="Path to an arm64 ffprobe executable")
    args = parser.parse_args(argv)

    if not args.ffmpeg and not args.ffprobe:
        parser.error("provide --ffmpeg and/or --ffprobe")

    written = []
    if args.ffmpeg:
        written.append(_copy(args.ffmpeg, "libffmpeg.so"))
    if args.ffprobe:
        written.append(_copy(args.ffprobe, "libffprobe.so"))

    for path in written:
        print(f"vendored: {path}")
    print(
        "\nNext: uncomment `android.add_libs_arm64_v8a = libs/arm64-v8a/libffmpeg.so`"
        "\n(and the ffprobe line) in android/buildozer.spec."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
