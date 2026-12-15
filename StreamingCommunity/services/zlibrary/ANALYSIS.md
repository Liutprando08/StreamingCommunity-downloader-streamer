# Z-Library Service Analysis

Integration of the vendored `StreamingCommunity/zlib_engine` (a stdlib-only
Z-Library client) as the `zlibrary` service: CLI site 26, `_useFor="Books"`, and
a dedicated `BookProvider` in the TUI.

---

## 1. Layout

| Path | Role |
|---|---|
| `StreamingCommunity/zlib_engine/` | Vendored engine (formerly `python/zlib_engine`), adapted for anonymous `dl` downloads and the download challenge solver (`challenge.py`) |
| `StreamingCommunity/services/zlibrary/__init__.py` | CLI contract: `indice`, `_useFor`, `title_search`, `process_search_result`, `search`, `get_full_description` |
| `StreamingCommunity/services/zlibrary/client.py` | Optional credential/session adapter + configuration readers |
| `StreamingCommunity/services/zlibrary/mapper.py` | `Book` → `Entries` (private `_download_url` carried for the downloader) |
| `StreamingCommunity/services/zlibrary/downloader.py` | `download_book()` + tracker/progress bridge + cancel |
| `StreamingCommunity/cli/tui/providers/book.py` | `BookProvider` (atomic flow, `queue_kind="book"`, `sector="books"`) |
| `tests/zlib_engine/` | Engine unit tests, imports rewritten to `StreamingCommunity.zlib_engine` |
| `tests/test_zlibrary_service.py` | Mapping, optional login resolution, downloader and tracker bridge tests |

---

## 2. Why the engine is vendored, not imported from `python/`

`python/` was a separate distribution (`zlib-engine`, `requires-python>=3.11`)
that was not covered by `pyproject.toml` (`packages.find include =
["StreamingCommunity*"]`) and therefore would be missing from wheels and from
`StreamingCommunity.spec` (PyInstaller walks only the `StreamingCommunity`
package). Vendoring keeps imports working in dev, pip installs and frozen
builds with no `sys.path` tricks.

The engine has no third-party runtime dependencies, so vendoring adds no new
dependency. It does require Python 3.11+ (`enum.StrEnum`); the host project
already imports `datetime.UTC` (3.11+), so this is not a new constraint.

---

## 3. Data mapping (`Book` → `Entries`)

| `Book` | `Entries` | Notes |
|---|---|---|
| `name` | `name` | falls back to `"Sconosciuto"` |
| `id` + `hash` | `id` | stored as `"<id>:<hash>"`; the downloader rebuilds the EAPI URL from it |
| — | `type` | `"book"` |
| `authors` | `authors` | joined with `", "` |
| `year` | `year` | |
| `language` | `provider_language` | shown as "Lingua" |
| `extension` | `extension` | shown as "Formato" |
| `size` | `size` | already human-readable |
| `description` | `desc` | full synopsis fetched lazily when empty |
| `url` | `url` | Z-Library web page |

Books without both `id` and `hash` are skipped and logged at debug level: their
file endpoint cannot be rebuilt, so they would fail at download time anyway.

Internal values (`download_url`, raw `hash`) are deliberately **not** public
attributes on `Entries`, because the TUI detail card renders every public
attribute. The anonymous `dl` URL is carried in private `_download_url` so the
downloader can reuse it without leaking into the card; when a payload crosses
the Android JSON bridge (which drops private attributes), the downloader loads
the book details once to obtain a fresh `dl` link.

---

## 4. Credentials and session

`services/zlibrary/client.py` builds a client that can work anonymously and
applies optional credentials when available:

1. `Conf/login.json` → `zlibrary.remix_userid` + `remix_userkey` → `set_cookies`.
2. Engine session file `~/.config/zlib/session.json` (0600) → `set_cookies`.
3. `Conf/login.json` → `zlibrary.email` + `password` → `login()` → persist the
   session with `save_session`.
4. No credentials, or a rejected optional login: keep an anonymous client.
   Search, book details and downloads still work; account-only calls
   (`get_profile`, history) continue to require login.

The client is cached behind a module lock; `relogin()` implements the one-shot
recovery used after `SessionExpired` (only when a password is configured).

Cookie names are `remix_userid` / `remix_userkey` (underscores), matching what
`eapi.py` reads and what `login_eapi` stores.

---

## 5. Download path and tracker bridge

- Destination: `site_constants.BOOK_FOLDER` (`OUTPUT.book_folder_name`, default
  `Books/`) joined with the sanitised first author. The engine chooses the file
  name itself from `Content-Disposition` and sanitises it (atomic temp file +
  rename), so the service does not duplicate that logic.
- URL: EAPI's anonymous `dl` link, normally `<domain>/dl/<token>` from the
  search or detail payload. The downloader rebases local paths onto the active
  mirror and fetches detail once if the private link was not carried across the
  Android payload. Legacy `<domain>/eapi/book/<id>/<hash>/file` remains only as
  a fallback when no `dl` link exists.
- Anonymous download challenge: `<domain>/dl/<token>` may answer HTTP 503 with
  an inline JavaScript proof-of-work page. `zlib_engine/challenge.py` parses
  the token/target bytes, finds the matching `i` with SHA-1 and sets the
  `c_token`/`c_time` cookies (plus the server's cookies in the jar), then retries
  without credentials. No JavaScript engine or third-party package is needed.
- Progress: the engine's `progress(received, total)` callback feeds
  `download_tracker.update_progress(id, "book", percent, speed, size)`; the
  reporter stays inert when no GUI context is active (CLI).
- Cancel: `download_tracker.stop_events[download_id]` is passed as the engine's
  `cancel_event`, so the queue/activity "cancel" action stops the transfer.
- Failure: every engine error (`ZlibError`, including `Cancelled`) is caught and
  logged; `download_book` returns `None`, which `QueueScreen` already treats as
  a failed job.

---

## 6. TUI integration

- `BookProvider`: `flow="atomic"`, `supports_streaming=False`,
  `supports_seasons=False`, `category="Books"`, `sector="books"`,
  `queue_kind="book"`, `film_icon="📖"`, `film_label="Libro"`.
- `DetailScreen` queues atomic items with `kind = getattr(provider,
  "queue_kind", "film")`, so books become `kind="book"` without special-casing.
- `QueueScreen.MEDIA_TYPES["book"] = "Book"` and a `download_book` branch.
- `global_search.SECTORS` gained `("books", "Libri")`; `sector_of()` maps
  `category == "Books"` to `books` even without the explicit attribute.
- The streaming button is hidden automatically because `supports_streaming` is
  false.

---

## 7. Configuration

| File | Key | Default |
|---|---|---|
| `Conf/config.json` | `OUTPUT.book_folder_name` | `"Books"` |
| `Conf/config.json` | `ZLIBRARY.download_retries` | `3` |
| `Conf/config.json` | `ZLIBRARY.search_count` | `20` (clamped 1–50) |
| `Conf/config.json` | `ZLIBRARY.default_language` | `""` (no filter) |
| `Conf/config.json` | `ZLIBRARY.default_extension` | `""` (no filter) |
| `Conf/config.json` | `ZLIBRARY.fetch_cover` | `false` |
| `Conf/config.json` | `ZLIBRARY.proxy` | `""` (falls back to `REQUESTS`) |
| `Conf/login.json` | `zlibrary.*` | empty |
| `Conf/domains.json` | `zlibrary.full_url` | `https://z-lib.gd` |
| `site_health.FALLBACK_URLS` | `zlibrary` | `https://z-lib.gd` |

All values are read with defaults, so a remotely refreshed `config.json` that
lacks the new keys still works.

---

## 8. Mirror fallback

Z-Library hands different mirrors to different users and several of them sit
behind a DiamWall interstitial that answers **HTTP 513** to EAPI. The configured
`Conf/domains.json` → `zlibrary.full_url` can therefore be a dead end even
though the account is fine. `services/zlibrary/client.py` recovers from it:

- `find_working_domain()` probes the configured mirror first, then the engine's
  `known_domains()`, using the read-only `probe_domains(...,
  path="/eapi/info/domains")` check (no credentials sent). The first
  `HEALTHY` mirror that returns real EAPI JSON wins, and is cached for the rest
  of the process.
- `run_with_mirror_retry(call)` runs the call, and on `BotProtection`,
  `NoDomain`, `TransportError` or `RedirectLoop` switches to another healthy
  mirror and retries once. Auth, quota and parse errors are propagated
  untouched. DiamWall self-redirect loops (HTTP 307) are treated as mirror-local
  blocks.
- `get_client()` applies the same rotation when an optional *login* itself is
  blocked, since cookies and credentials are mirror-independent.
- Both `title_search` and `download_book` go through it, so a blocked mirror
  heals itself instead of failing the search.

Observed locally: `z-lib.sk`, `1lib.sk`, `z-library.im` and `z-library.sk` are
DiamWall-blocked; `article.sk`, `articles.sk`, `z-lib.by`, `z-lib.gd`,
`z-lib.gl`, `z-library.ec`, `z-library.qa`, `z-library.website` and `zlib.bz`
answer EAPI. A blocked search now completes in ~6 s after the switch.

## 9. Known limitations / follow-ups

1. **Anonymous limits.** Search, details and downloads need no login; account
   features (quota/history) still require optional credentials.
2. **Mirror churn.** The fallback probes at runtime; the resolved mirror is only
   cached in memory, so each new process pays the probe once when the
   configured mirror is blocked. Persisting it would be a small follow-up.
3. **Daily quota.** `Client.get_limits()` / `get_profile()` exist but are not
   surfaced yet; a rejected download shows the engine's error message.
4. **No cover rendering.** `fetch_cover` is wired as a config flag but the TUI
   does not download posters for books yet.
5. **Kindle / WeRead.** `zlib_engine.kindle` and `zlib_engine.weread` are
   vendored and importable but not exposed in the UI.
6. **Search filters.** Language/extension come from config only; per-search
   filtering and pagination are future work.

---

## 10. Verification

- `python -m unittest discover -s tests/zlib_engine -t . -q`
- `python -m unittest tests.test_zlibrary_service -q`
- `python -m unittest tests.test_tui.TestProviderRegistry tests.test_tui.TestBookProvider tests.test_tui.TestGlobalSearchEngine -q`
- `python -m StreamingCommunity --help` lists `zlibrary` as site 26.
- Live anonymous run: configured `https://z-lib.sk` rotated to
  `https://article.sk`, search returned 20 rows, and a book downloaded without
  `login.json` after solving the `/dl` challenge (1.8 MB EPUB).
