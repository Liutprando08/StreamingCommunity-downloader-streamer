[app]

# ── Identity ──────────────────────────────────────────────────────────────
title = StreamingCommunity
package.name = streamingcommunity
package.domain = org.streamingcommunity

# The buildozer project lives in ``android/`` but the Python package and the
# bundled ``Conf/`` directory are at the repository root, so the source dir is
# the parent. ``main.py`` at the root is the entry point.
source.dir = ..
source.include_exts = py,json,txt,yaml,yml,md,png,jpg,jpeg,atlas,kv
source.exclude_dirs = .git,.venv,__pycache__,tests,Test,dist,Video,.cache,.ruff_cache,.pytest_cache,GUI,legacy,docs,.github,.buildozer,android/bin,StreamingCommunity_download_stream.egg-info
source.exclude_patterns = *.pyc,*.pyo,*.spec,uv.lock

version = 0.1.0
# ── Python dependencies ───────────────────────────────────────────────────
# v1 targets the clear HLS services (StreamingCommunity / Altadefinizione).
# curl-cffi, textual and the legacy DRM binaries are deliberately excluded:
# they are native/desktop-only.
# yt-dlp is pinned: the Android ffmpeg patch relies on its FFmpegPostProcessor
# API (``_determine_executables`` and version probing).

# Keep the yt-dlp pin in sync with android/pip-constraints.txt (pip resolver).
requirements = python3==3.11.9,hostpython3==3.11.9,kivy==2.3.0,httpx2,httpcore2,anyio,h11,truststore,typing-extensions,bs4,beautifulsoup4,soupsieve,rich,markdown-it-py,mdurl,pygments,unidecode,pathvalidate,ua-generator,jsbeautifier,editorconfig,ttconv,yt-dlp==2026.11.23,requests,certifi,urllib3,idna,charset-normalizer,pyjnius
# No pycryptodome: its ctypes backend calls ctypes.pythonapi at import time,
# which fails on python-for-android (libpython is not in the global symbol
# scope) and crashes the yt_dlp import.  Unencrypted HLS is fetched by
# yt-dlp's native downloader (concurrent fragments); AES-128 HLS falls back to
# the bundled ffmpeg, which is linked against OpenSSL (https/tls protocols
# enabled), and the result is muxed locally.
# ── Android ───────────────────────────────────────────────────────────────

# arm64 ffmpeg/ffprobe are packaged as lib*.so and extracted from the APK.
# The binaries are not committed: populate android/libs/arm64-v8a/ with
# ``python android/vendor_ffmpeg.py --ffmpeg ... --ffprobe ...`` first.
android.add_libs_arm64_v8a = libs/arm64-v8a/*.so
android.manifest.extract_native_libs = true
orientation = portrait
fullscreen = 0
android.add_src = java
p4a.hook = p4a_hook.py
android.permissions = INTERNET,ACCESS_NETWORK_STATE,WAKE_LOCK,WRITE_EXTERNAL_STORAGE, FOREGROUND_SERVICE, FOREGROUND_SERVICE_DATA_SYNC, POST_NOTIFICATIONS
android.api = 34
android.minapi = 24
android.ndk = 25b
android.archs = arm64-v8a
android.accept_sdk_license = True
android.allow_backup = True

# ── p4a / buildozer ───────────────────────────────────────────────────────
p4a.branch = master
p4a.bootstrap = sdl2

[buildozer]
log_level = 2
warn_on_root = 1
