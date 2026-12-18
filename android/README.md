# Android v1 (Kivy shell)

First Android milestone: a buildable Kivy APK that drives the existing Python
engine for the two services that already download through `yt-dlp`:

- **StreamingCommunity**
- **Altadefinizione**

Both are HLS services; the download path is
`services/<site>/downloader.py` → `core.downloader.download_hls` →
`YTDLP_Downloader`. No N_m3u8DL-RE, Bento4 or shaka is needed.

## Layout

```
main.py                      # Buildozer entry point (repo root)
android/
  buildozer.spec             # source.dir = .. (packages StreamingCommunity/ + Conf/)
  build_apk.sh               # reproducible build wrapper (venv + OpenSSL 3)
  kivy_app.py                # Kivy UI (no KivyMD dependency in v1)
  wakelock.py                # optional pyjnius wake lock during downloads
  vendor_ffmpeg.py           # copies an arm64 ffmpeg/ffprobe into libs/
  openssl_recipe_pinned.py   # reference OpenSSL 1.1.1w recipe (not loaded)
  README.md
StreamingCommunity/mobile/
  bootstrap.py               # sets STREAMINGCOMMUNITY_HOME before ConfigManager loads
  api.py                     # search / get_details / download / cancel / state
  export.py                  # publishes finished files to shared storage
  saf.py                     # user-selected export folder (SAF directory picker)
```

## Build

The wrapper script prepares the virtualenv, points pkg-config at OpenSSL 3
(required to build hostpython3 with `_ssl`) and runs buildozer:

```bash
# from the repository root
./android/build_apk.sh
```

The APK is written to `android/bin/`.

The script exists because stock buildozer fails in two host-side cases:

- python-for-android installs its build requirements with `pip --user`, which
  is rejected inside a virtualenv. The script sets `VIRTUAL_ENV` and installs
  everything into its own venv (`android/.buildozer-venv/`).
- hostpython3 is compiled against the host OpenSSL. OpenSSL 4 changed struct
  visibility and CPython 3.11's `_ssl.c` no longer compiles, leaving the
  build-time interpreter without HTTPS. The script finds an OpenSSL 3
  pkg-config directory (`/usr/lib/openssl-3/pkgconfig` on Arch,
  `openssl@3` on Homebrew, or the system default on Debian/Ubuntu/Fedora).
  On Arch install `openssl-3` (`pacman -S openssl-3`); elsewhere set
  `OPENSSL3_PKGCONFIG=/path/to/openssl3/lib/pkgconfig`.

If a previous build left a hostpython without `_ssl`, the script removes it,
invalidates the dist that referenced it, and rebuilds both automatically. To
force a different interpreter, set `PYTHON_VERSION` (used by `uv`) or
`BUILDOZER_VENV`.

`android/pip-constraints.txt` repeats the `yt-dlp` pin. python-for-android
resolves pure-Python modules with an unpinned pip run, so without the
constraint a new PyPI release would conflict with the version in
`buildozer.spec` and abort the build. Keep both pins in sync when upgrading.

Requirements used for v1 are listed in `buildozer.spec`. They include the
runtime dependencies of `httpx2` (`anyio`, `httpcore2`, `h11`, `truststore`)
and of `rich`/`bs4`, because those packages are imported at runtime and p4a
does not resolve transitive dependencies automatically.

Excluded on purpose:

- `curl-cffi` — native; `utils/http_client.py` falls back to `httpx2`.
- `textual` — desktop TUI.
- Bento4 / shaka / N_m3u8DL-RE — desktop DRM path.
- `pywidevine` / `pyplayready` — add in the DRM milestone.

## Runtime behaviour

- `bootstrap.prepare()` runs before any `StreamingCommunity` import. It sets
  `STREAMINGCOMMUNITY_HOME` (app private dir), `STREAMINGCOMMUNITY_OUTPUT`
  (`<home>/Video`) and `ZLIB_CONFIG_DIR` (`<home>/.config/zlib`), points
  `HOME` at the private dir on Android, seeds `Conf/` from the bundled copy
  and changes CWD so relative output folders resolve correctly.
- The **Impostazioni** screen edits the common options of every `Conf/*.json`
  file (including Z-Library credentials/proxy and domains) or the raw JSON:
  URLs and proxy fields are validated and normalised before writing, unsaved
  drafts survive tab/file switches, **Mostra** reveals secret fields and
  **Ricarica** rereads the current file from disk. The Z-Library tab shows the
  configured mirror/proxy/account/TLS status and has a **Verifica connessione
  Z-Library** button that probes the mirrors in a background thread and
  reports which host works (or why the saved one is blocked). Z-Library works
  anonymously; optional credentials in `Conf/login.json` persist to the
  private engine session directory above.
- TLS trust is resolved deterministically from the bundled `certifi` bundle
  (copied into app-private storage if needed): `bootstrap` force-sets
  `SSL_CERT_FILE`/`REQUESTS_CA_BUNDLE`/`CURL_CA_BUNDLE`, while `urllib`
  openers, `httpx2` clients and SMTP pass an explicit `SSLContext` because
  Android's OpenSSL ignores those env vars when loading default paths.
- Tool resolution is lazy: importing `StreamingCommunity.setup` no longer
  downloads binaries or hits the network.
- `api.configure()` enables the existing GUI mode of the download tracker, so
  the Kivy UI polls `download_state()` while `yt-dlp` runs in a worker thread.
- External ffmpeg downloads do not fire yt-dlp progress hooks, so
  `ytdlp.py` tails the captured ffmpeg stderr (`frame=... time=...`) and feeds
  `time / duration` to the tracker. The bar therefore moves during the whole
  download instead of staying at 0% until ffmpeg exits.
- Cancellation uses `DownloadTracker.request_stop()`. The external ffmpeg
  child (and the later merge process) is registered with the tracker, so the
  cancel button terminates it immediately; a process killed this way is
  reported as cancelled and never triggers the playlist-refresh retry.

## Known limitations (next milestones)

1. **No foreground service yet.** Downloads run in a Python thread; Android may
   kill the process when the app is backgrounded for long. Add
   `FOREGROUND_SERVICE`/`FOREGROUND_SERVICE_DATA_SYNC` + a pyjnius service.
2. **Shared storage is handled by an export step.** Downloads still run in the
   app private directory (ffmpeg needs a normal filesystem), then the finished
   file is moved to `Movies/StreamingCommunity/Movie/...` or
   `Movies/StreamingCommunity/Serie/...` through `MediaStore` on Android 10+,
   or a direct copy with `WRITE_EXTERNAL_STORAGE` on older releases. The
   **Scegli cartella** button opens the system directory picker
   (`ACTION_OPEN_DOCUMENT_TREE`): the chosen folder is remembered in
   `OUTPUT.export_tree_uri` and the relative layout is mirrored below it
   through the Storage Access Framework, so SD cards and USB drives work.
   **Predefinita** clears the choice and returns to `Movies/StreamingCommunity`;
   the automatic path is also used when the selected permission was revoked.
   Disable the export with `OUTPUT.export_to_shared = false`; keep the private
   copy with `OUTPUT.export_move = false`.
3. **No DRM services.** `crunchyroll`, `mediasetinfinity`, `discovery*`,
   `raiplay` remain desktop-only until the ffmpeg CENC path is validated on
   arm64.
4. **Bundled ffmpeg is required for the v1 services.** vixsrc exposes separate
   video and audio renditions, so yt-dlp needs ffmpeg to merge them. Ship an
   arm64 ffmpeg as `libffmpeg.so` in `jniLibs`; the spec already sets
   `android.add_libs_arm64_v8a`, and `setup.system.get_ffmpeg_path()` looks
   in the native library directory. Use `python android/vendor_ffmpeg.py
   --ffmpeg <arm64-ffmpeg> --ffprobe <arm64-ffprobe>` to populate
   `android/libs/arm64-v8a/`. Without it, downloads fail with a merge error.
   The binaries are git-ignored; `build_apk.sh` stops early with instructions
   if they are missing. Pass `SKIP_FFMPEG_CHECK=1` to build a UI-only APK.
   The vendored build must be linked against OpenSSL and expose the `https`
   and `tls` protocols (`--enable-openssl`, `--enable-protocol=...https,tls`):
   yt-dlp delegates AES-128 HLS to ffmpeg, which downloads and decrypts the
   playlist itself. `pycryptodome` is deliberately not bundled — its ctypes
   backend touches `ctypes.pythonapi` at import time and crashes on
   python-for-android — so an ffmpeg without TLS makes those downloads fail.
   Build it statically (`-L` pointing at a directory that only holds
   `libssl.a`/`libcrypto.a`): ffmpeg is exec'd as a separate process, so a
   `NEEDED libssl.so` may not resolve at runtime.
   ffmpeg 7.1 enables `extension_picky` by default, which rejects vixsrc's
   MPEG-TS segments because their URLs end in `.html`. `ytdlp.py` therefore
   passes `-extension_picky 0` for HLS inputs on Android; keep that flag in
   sync with the vendored ffmpeg (it exists since 7.1).
5. **Certificates come from certifi.** `bootstrap.py` sets `SSL_CERT_FILE` and
   `REQUESTS_CA_BUNDLE` to the bundled `certifi` CA file before importing
   httpx2, so the embedded runtime does not depend on Android's system CA
   store (which `truststore` cannot read here).
6. **16 KB page size (Android 15).** Verify the NDK/p4a toolchain alignment
   before shipping to Play.

## Desktop smoke test of the API

```bash
python -c "from StreamingCommunity.mobile import bootstrap; bootstrap.prepare('/tmp/sc-home'); \
from StreamingCommunity.mobile import api; api.configure(); \
print(api.list_services())"
```
