# Changelog

All notable changes to this repository will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Android downloads are now published to shared storage:
  `Movies/StreamingCommunity/Movie/<Title>/` for films and
  `Movies/StreamingCommunity/Serie/<Title>/Sxx/` for episodes. The export uses
  `MediaStore` on Android 10+ (no permission, visible in the gallery) and a
  direct copy with `WRITE_EXTERNAL_STORAGE` on older releases. Subtitle
  sidecars are exported too; `OUTPUT.export_to_shared` and
  `OUTPUT.export_move` control the behaviour.
- Android can now export to a folder chosen by the user: **Scegli cartella**
  opens the system directory picker (`ACTION_OPEN_DOCUMENT_TREE`), the
  persistable tree URI is stored in `OUTPUT.export_tree_uri`, and the relative
  layout is mirrored below it through the Storage Access Framework (SD cards
  included). **Predefinita** clears the choice; the automatic
  `Movies/StreamingCommunity` path is used when no folder is selected or the
  permission was revoked.
- Android v1 Kivy shell (`android/`) for the clear-HLS services that already use
  `yt-dlp`: StreamingCommunity and Altadefinizione, with search, seasons/episodes,
  progress and cancel.
- `StreamingCommunity.mobile` headless API (`bootstrap`, `search`, `get_details`,
  `download`, `download_state`, `cancel`).
- `tests/test_mobile_api.py` for the mobile bootstrap and API helpers.
- Altadefinizione service, available from both the CLI and the TUI, with vixsrc playback.
- Z-Library book service (CLI site 26, TUI `Libri` sector) backed by the vendored
  `StreamingCommunity.zlib_engine`, with an atomic book queue kind, progress and
  cancel bridging, and credentials from `Conf/login.json`.
- Android **Impostazioni** screen improvements: validated/normalised domain and
  proxy URLs before saving, preserved unsaved drafts across tab/file switches,
  a **Ricarica** button, secret-field visibility toggles, and a Z-Library
  diagnostics card that shows the active mirror/proxy/account and probes all
  known mirrors asynchronously.
- `StreamingCommunity.mobile.bootstrap.prepare()` now pins `ZLIB_CONFIG_DIR`
  (and `HOME` on Android) inside the writable app home, so optional Z-Library
  sessions persist on Android; the mobile API payload also preserves the
  anonymous `_download_url` across the search→download round-trip.
- 1Waves service (CLI site 27, TUI `Film/Serie` sector): TMDB-backed search and
  seasons from `1waves.gd`, playback resolved through Vidrock.

### Changed
- Site health is now opened from the home screen with `F3` instead of being listed in the sidebar.

### Fixed
- The Android cancel button now stops the external `ffmpeg` process
  immediately. yt-dlp does not call its progress hooks during external
  downloads, so the stop flag was never read until ffmpeg finished; the child
  process is now registered with the download tracker and a terminated
  download is reported as cancelled instead of being retried.
- Android builds no longer fail on hosts that ship OpenSSL 4: the new
  `android/build_apk.sh` prepares the buildozer venv, points pkg-config at
  OpenSSL 3 for hostpython3 and rebuilds a hostpython that was left without
  `_ssl`.
- Android downloads use the bundled `libffmpeg.so`/`libffprobe.so` through a
  yt-dlp 2026-compatible post-processor patch (version detection is left to
  yt-dlp, so `check_version` receives a version string), and the DNS cache has
  a short TTL instead of caching addresses for the whole process. yt-dlp is
  pinned to `2026.11.23` in `android/buildozer.spec`.
- Android AES-128 HLS is delegated to the bundled `ffmpeg`, now linked against
  OpenSSL with the `https`/`tls` protocols enabled, so it can download and
  decrypt the playlist itself. `pycryptodome` is no longer bundled: its ctypes
  backend resolves `PyObject_GetBuffer` through `ctypes.pythonapi` at import
  time, which raises `AttributeError: undefined symbol` on
  python-for-android and aborted the whole `yt_dlp` import.
- Android HLS downloads no longer fail with `ffmpeg exited with code 183`.
  ffmpeg 7.1 leaves `extension_picky` enabled by default and rejects vixsrc's
  MPEG-TS segments because their URLs end in `.html`; yt-dlp now passes
  `-extension_picky 0` for HLS inputs. ffmpeg is also no longer started with
  `-loglevel quiet` on Android, and its stderr is mirrored to a file so the
  next failure reports the actual reason instead of only an exit code.
- Android TLS explicitly loads the bundled `certifi` CA file into every
  `urllib`/`httpx2`/SMTP SSL context and force-exports `SSL_CERT_FILE`,
  `REQUESTS_CA_BUNDLE` and `CURL_CA_BUNDLE`. Android's OpenSSL ignores those
  environment variables when loading its default store (`AT_SECURE`), which
  previously left `urllib` and Z-Library mirror probes with an empty trust
  store and `CERTIFICATE_VERIFY_FAILED`. yt-dlp no longer forces
  `nocheckcertificate`; set `REQUESTS.verify` to `false` in
  `Conf/config.json` to opt out.
- Z-Library searches no longer fail when the configured mirror is behind an
  anti-bot interstitial (HTTP 513): the client probes the known mirrors, keeps
  the session and retries on a healthy one. The TUI now shows the underlying
  error instead of a silent empty result table.
- vixsrc embeds now send the required `Referer`, restoring streaming and downloads for StreamingCommunity and Altadefinizione.

## [1.3.4] - 2026-10-26

### Changed
- StreamingCommunity now resolves playlists through the vixsrc API first and uses the vidxgo host only as a fallback.

## [1.3.3] - 2026-10-25

### Added
- Docs structure under `docs/` for clearer navigation
- `NOTICE` and `CHANGELOG.md`
- `Conf/README.md` explaining configuration files
- `docs/SITES.md` generated from the actual site registry
- `docs/ARCHITECTURE.md` explaining entry points and flows

### Changed
- README rewritten for clarity (identity, usage, reality of features, correct behavior)
- `pyproject.toml` metadata updated (maintainer, URLs, license clarified as GPL-3.0-or-later)

### Fixed
- HLS downloads no longer hang forever when a signed playlist/segment URL expires: the watchdog detects the URL's `e=` expiry, and also aborts on stalls and `401`/`403` responses.
- HLS downloads resume from the last completed segment instead of restarting from zero (single unencrypted TS streams). Existing prefixes are reused when a new run starts, so closing the app no longer loses progress. New `hls_resume`, `hls_stall_timeout`, `hls_auth_error_limit` and `hls_max_stalls` options.
- A/V muxing no longer applies a redundant `-itsoffset`, which delayed audio by the container start offset (for example ~83 ms) after FFmpeg had already aligned it.
- Failed or interrupted FFmpeg muxes are detected and never replace the output. Partial files are written as `*.part.*` and discarded, and downloads fail instead of silently returning video-only files.
- Audio-only downloads are properly remuxed instead of being byte-copied to the output container.
- Stale mux/conversion intermediates (`*.temp.*`, `*.part.*`, `*_joined.*`, `*_with_audio.*`, `*_final.*`) are ignored and cleaned up before a new download.
- `-shortest` is no longer used, so a shorter audio track cannot truncate the video.
- Subtitle tracks now carry `language` metadata and are shifted by the video's container start so they stay in sync.
- The torrent Italian-dub output is validated with ffprobe before the original torrent video is deleted.

### Removed/Moved
- `default.py` moved to `legacy/` (Kodi addon, not used by CLI/TUI)
- Removed the unused `sync_itsoffset_threshold_ms` and `audio_resync` options.

## Notes
- This is a maintained fork/continuation by [Liutprando08](https://github.com/Liutprando08). Original work credits are preserved per GPL requirements.
