#!/usr/bin/env bash
#
# Build the Android debug APK reproducibly.
#
# Stock buildozer/python-for-android fails in two host-side situations:
#
#   1. buildozer installs python-for-android's build requirements with
#      ``pip install --user`` unless ``VIRTUAL_ENV`` is set.  ``--user`` is
#      rejected inside a virtualenv, so we always run from our own venv.
#
#   2. hostpython3 is compiled against the host OpenSSL.  OpenSSL >= 4 changed
#      struct visibility and CPython 3.11's ``_ssl.c`` no longer compiles,
#      leaving the build-time interpreter without HTTPS.  We point pkg-config
#      at an OpenSSL 3 install (Arch's ``openssl-3``, Homebrew ``openssl@3``,
#      or the system default on Debian/Ubuntu/Fedora).
#
# Usage:
#   ./android/build_apk.sh                 # debug APK
#   ./android/build_apk.sh android release # custom buildozer arguments
#
# Environment:
#   BUILDOZER_VENV       virtualenv path (default: android/.buildozer-venv)
#   PYTHON_VERSION       Python used by uv (default: 3.12)
#   OPENSSL3_PKGCONFIG   explicit pkg-config directory for OpenSSL 3
#   SKIP_FFMPEG_CHECK=1  build even if android/libs/arm64-v8a is empty
#
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ANDROID_DIR="$ROOT/android"
VENV="${BUILDOZER_VENV:-$ANDROID_DIR/.buildozer-venv}"
LOG="$ANDROID_DIR/build.log"

log() { printf '[build_apk] %s\n' "$*"; }
die() {
    printf '[build_apk] error: %s\n' "$*" >&2
    exit 1
}

command -v git >/dev/null 2>&1 || die "git is required"
command -v javac >/dev/null 2>&1 || die "a JDK (17+) is required (javac not found)"
command -v pkg-config >/dev/null 2>&1 || die "pkg-config is required"

# ---------------------------------------------------------------------------
# 1. Python virtualenv for buildozer
# ---------------------------------------------------------------------------
if [ ! -x "$VENV/bin/python" ]; then
    log "creating buildozer virtualenv at $VENV"
    if command -v uv >/dev/null 2>&1; then
        uv venv --python "${PYTHON_VERSION:-3.12}" "$VENV"
    else
        python3 -m venv "$VENV"
    fi
fi

export VIRTUAL_ENV="$VENV"
export PATH="$VENV/bin:$PATH"

# python-for-android resolves pure-Python requirements without the version
# pins from buildozer.spec.  A constraint file keeps that resolver on the same
# release, otherwise a new PyPI upload breaks the build with a conflict.
export PIP_CONSTRAINT="$ANDROID_DIR/pip-constraints.txt"

# uv-created venvs have no pip by default.
if ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; then
    "$VENV/bin/python" -m ensurepip --upgrade
fi

log "installing buildozer and its build requirements"
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q --upgrade \
    buildozer \
    cython \
    appdirs \
    colorama \
    jinja2 \
    'sh>=2,<3' \
    meson \
    ninja \
    build \
    toml \
    packaging \
    setuptools \
    'wheel~=0.43.0'

# ---------------------------------------------------------------------------
# 2. OpenSSL 3 for hostpython3
# ---------------------------------------------------------------------------
openssl3_pkgconfig() {
    if [ -n "${OPENSSL3_PKGCONFIG:-}" ]; then
        printf '%s\n' "$OPENSSL3_PKGCONFIG"
        return 0
    fi

    local candidate
    for candidate in \
        /usr/lib/openssl-3/pkgconfig \
        /usr/lib64/openssl-3/pkgconfig \
        /usr/local/opt/openssl@3/lib/pkgconfig \
        /opt/homebrew/opt/openssl@3/lib/pkgconfig; do
        if [ -d "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done

    if command -v brew >/dev/null 2>&1; then
        candidate="$(brew --prefix openssl@3 2>/dev/null || true)/lib/pkgconfig"
        if [ -d "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    fi

    # Debian/Ubuntu/Fedora usually ship OpenSSL 3 as the default.
    local default_version
    default_version="$(pkg-config --modversion openssl 2>/dev/null || true)"
    case "$default_version" in
        3.*) printf '\n'; return 0 ;;
    esac

    return 1
}

OPENSSL3_PC="$(openssl3_pkgconfig)" || die \
    "OpenSSL 3 headers not found. Install the OpenSSL 3 development package (on Arch: pacman -S openssl-3) or set OPENSSL3_PKGCONFIG to its pkg-config directory."

if [ -n "$OPENSSL3_PC" ]; then
    OPENSSL3_VERSION="$(PKG_CONFIG_PATH="$OPENSSL3_PC" pkg-config --modversion openssl 2>/dev/null || true)"
    case "$OPENSSL3_VERSION" in
        3.*) ;;
        *) die "$OPENSSL3_PC does not provide OpenSSL 3 (got '${OPENSSL3_VERSION:-none}')" ;;
    esac
    export PKG_CONFIG_PATH="$OPENSSL3_PC${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
    log "using OpenSSL $OPENSSL3_VERSION from $OPENSSL3_PC"
else
    log "system pkg-config already provides OpenSSL 3"
fi

# If a previous build produced an interpreter without _ssl, rebuild it.
HOSTPYTHON_DIR="$ANDROID_DIR/.buildozer/android/platform/build-arm64-v8a/build/other_builds/hostpython3"
HOSTPYTHON_BIN="$HOSTPYTHON_DIR/desktop/hostpython3/native-build/root/usr/local/bin/python"
HOSTPYTHON_REBUILD=0
if [ -x "$HOSTPYTHON_BIN" ] && ! "$HOSTPYTHON_BIN" -c 'import ssl' >/dev/null 2>&1; then
    log "hostpython3 has no working ssl module; forcing a rebuild"
    rm -rf "$HOSTPYTHON_DIR"
    HOSTPYTHON_REBUILD=1
elif [ ! -x "$HOSTPYTHON_BIN" ]; then
    log "hostpython3 is missing; forcing a rebuild"
    HOSTPYTHON_REBUILD=1
fi

# python-for-android reuses an existing dist even when its recorded
# hostpython disappeared (e.g. after the check above removed it), and then
# fails late while packaging.  Drop the dist so `create` rebuilds the
# interpreter instead of trying to package against a missing path.
if [ "$HOSTPYTHON_REBUILD" = "1" ]; then
    shopt -s nullglob
    STALE_DISTS=("$ANDROID_DIR"/.buildozer/android/platform/build-*/dists/streamingcommunity)
    shopt -u nullglob
    for DIST in "${STALE_DISTS[@]}"; do
        log "removing dist with stale hostpython: $DIST"
        rm -rf "$DIST"
    done
fi

# ---------------------------------------------------------------------------
# 3. Bundled ffmpeg
# ---------------------------------------------------------------------------
if [ "${SKIP_FFMPEG_CHECK:-0}" != "1" ]; then
    for tool in libffmpeg.so libffprobe.so; do
        if [ ! -f "$ANDROID_DIR/libs/arm64-v8a/$tool" ]; then
            die "missing android/libs/arm64-v8a/$tool. Run: python android/vendor_ffmpeg.py --ffmpeg <arm64-ffmpeg> --ffprobe <arm64-ffprobe>"
        fi
    done
fi

# ---------------------------------------------------------------------------
# 4. Build
# ---------------------------------------------------------------------------
# python-for-android creates a throwaway venv for the pure-Python install step
# and upgrades pip inside it.  Re-creating that venv over an existing one can
# mix the two pip versions (the old ``pip-*.dist-info`` survives while the
# files are overwritten) and the build dies with "ImportError: cannot import
# name ... from pip._internal.cli.spinners".  Always drop the venv: p4a
# recreates it in a second, and that is the only state it expects.
PYMOD_VENVS=("$ANDROID_DIR"/.buildozer/android/platform/build-*/build/venv)
for PYMOD_VENV in "${PYMOD_VENVS[@]}"; do
    if [ -d "$PYMOD_VENV" ]; then
        log "removing p4a pip venv at $PYMOD_VENV"
        rm -rf "$PYMOD_VENV"
    fi
done

cd "$ANDROID_DIR"

if [ "$#" -gt 0 ]; then
    log "running: buildozer -v $*"
    buildozer -v "$@" 2>&1 | tee "$LOG"
else
    log "running: buildozer -v android debug"
    buildozer -v android debug 2>&1 | tee "$LOG"
fi

shopt -s nullglob
APKS=("$ANDROID_DIR"/bin/streamingcommunity-*-debug.apk)
shopt -u nullglob
if [ "${#APKS[@]}" -eq 0 ]; then
    die "build finished but no debug APK was found in android/bin/"
fi

log "APK ready: ${APKS[0]}"
