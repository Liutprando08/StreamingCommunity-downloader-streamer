# Tests for the Z-Library service: Book -> Entries mapping, credential
# resolution order and the download tracker bridge.

from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import StreamingCommunity.services.zlibrary as service
from StreamingCommunity.services.zlibrary import client as zclient
from StreamingCommunity.services.zlibrary import downloader as dl
from StreamingCommunity.services.zlibrary.mapper import (
    book_to_entry,
    books_to_entries,
    split_book_key,
)
from StreamingCommunity.source.utils.tracker import context_tracker, download_tracker
from StreamingCommunity.zlib_engine import (
    Book,
    BotProtection,
    DownloadResult,
    NoDomain,
    NotLoggedIn,
    SearchResult,
)
from StreamingCommunity.zlib_engine.domain_probe import DomainCheck, DomainStatus


def _book(**overrides) -> Book:
    data = {
        "id": "123",
        "hash": "abc",
        "name": "Dune",
        "authors": ["Frank Herbert"],
        "year": "1965",
        "language": "english",
        "extension": "EPUB",
        "size": "2 MB",
        "description": "A desert planet.",
        "url": "https://z-lib.gd/book/123/abc",
        "download_url": "https://z-lib.gd/dl/token123",
    }
    data.update(overrides)
    return Book(**data)


class TestBookMapping(unittest.TestCase):
    def test_maps_every_rendered_field(self):
        entry = book_to_entry(_book())

        self.assertIsNotNone(entry)
        self.assertEqual(entry.id, "123:abc")
        self.assertEqual(entry.name, "Dune")
        self.assertEqual(entry.type, "book")
        self.assertEqual(entry.year, "1965")
        self.assertEqual(entry.authors, "Frank Herbert")
        self.assertEqual(entry.provider_language, "english")
        self.assertEqual(entry.extension, "EPUB")
        self.assertEqual(entry.size, "2 MB")
        self.assertEqual(entry.desc, "A desert planet.")
        self.assertEqual(entry.url, "https://z-lib.gd/book/123/abc")
        self.assertEqual(entry._download_url, "https://z-lib.gd/dl/token123")

    def test_joins_multiple_authors(self):
        entry = book_to_entry(_book(authors=["Frank Herbert", "Brian Herbert"]))
        self.assertEqual(entry.authors, "Frank Herbert, Brian Herbert")

    def test_skips_books_without_id_or_hash(self):
        self.assertIsNone(book_to_entry(_book(hash="")))
        self.assertIsNone(book_to_entry(_book(id="")))

    def test_books_to_entries_filters_invalid(self):
        entries = books_to_entries([_book(), _book(id="", hash=""), _book(id="9", hash="z")])
        self.assertEqual([entry.id for entry in entries], ["123:abc", "9:z"])

    def test_split_book_key_round_trip(self):
        self.assertEqual(split_book_key("123:abc"), ("123", "abc"))
        self.assertEqual(split_book_key(""), ("", ""))


class _FakeClient:
    def __init__(self, domain="https://z-lib.gd"):
        self.domain = domain
        self._cookies: dict[str, str] = {}
        self.logged_in = False
        self.logged_out = False
        self.login_calls: list[tuple[str, str]] = []

    @property
    def is_logged_in(self) -> bool:
        return self.logged_in

    def set_cookies(self, cookies):
        self._cookies = dict(cookies)
        self.logged_in = True

    def cookies(self):
        return dict(self._cookies)

    def login(self, email, password):
        self.logged_in = True
        self.login_calls.append((email, password))


class TestCredentialResolution(unittest.TestCase):
    def setUp(self):
        zclient.reset_client()
        self.addCleanup(zclient.reset_client)

    def _run(self, *, email="", password="", user_id="", user_key="", session=None):
        values = {
            "email": email,
            "password": password,
            "remix_userid": user_id,
            "remix_userkey": user_key,
        }
        fake = _FakeClient()
        patchers = [
            mock.patch.object(zclient, "Client", return_value=fake),
            mock.patch.object(zclient, "configured_domain", return_value=""),
            mock.patch.object(zclient, "configured_proxy", return_value=""),
            mock.patch.object(zclient, "configured_retries", return_value=3),
            mock.patch.object(
                zclient,
                "_login_value",
                side_effect=lambda key: values.get(key, ""),
            ),
            mock.patch.object(
                zclient,
                "load_session",
                return_value=session,
            )
            if session is not None
            else mock.patch.object(
                zclient, "load_session", side_effect=FileNotFoundError
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        save_patcher = mock.patch.object(zclient, "save_session")
        self.save_mock = save_patcher.start()
        self.addCleanup(save_patcher.stop)
        return fake, zclient.get_client()

    def test_remix_cookies_win_over_everything(self):
        fake, client = self._run(
            email="a@b.c", password="pw", user_id="uid", user_key="ukey"
        )
        self.assertIs(client, fake)
        self.assertEqual(
            fake.cookies(),
            {"remix_userid": "uid", "remix_userkey": "ukey"},
        )
        self.assertEqual(fake.login_calls, [])

    def test_engine_session_is_reused(self):
        session = SimpleNamespace(
            cookies={"remix_userid": "sid", "remix_userkey": "skey"},
            domain="https://z-lib.gd",
        )
        fake, client = self._run(email="a@b.c", password="pw", session=session)
        self.assertIs(client, fake)
        self.assertEqual(
            fake.cookies(),
            {"remix_userid": "sid", "remix_userkey": "skey"},
        )
        self.assertEqual(fake.login_calls, [])

    def test_password_login_persists_the_session(self):
        fake, client = self._run(email="a@b.c", password="pw")
        self.assertIs(client, fake)
        self.assertEqual(fake.login_calls, [("a@b.c", "pw")])
        self.save_mock.assert_called_once()
        saved = self.save_mock.call_args.args[0]
        self.assertEqual(saved.domain, "https://z-lib.gd")

    def test_missing_credentials_returns_anonymous_client(self):
        fake, client = self._run()
        self.assertIs(client, fake)
        self.assertFalse(client.is_logged_in)
        self.assertEqual(fake.login_calls, [])
        self.assertIn("non richiede un account", zclient.missing_credentials_message())

    def test_failed_optional_login_falls_back_to_anonymous(self):
        from StreamingCommunity.zlib_engine import LoginFailed

        fake = _FakeClient()

        def reject(email, password):
            fake.login_calls.append((email, password))
            raise LoginFailed("wrong password")

        fake.login = reject
        with mock.patch.object(zclient, "Client", return_value=fake), mock.patch.object(
            zclient, "configured_domain", return_value=""
        ), mock.patch.object(
            zclient, "configured_proxy", return_value=""
        ), mock.patch.object(
            zclient, "configured_retries", return_value=3
        ), mock.patch.object(
            zclient,
            "_login_value",
            side_effect=lambda key: {
                "email": "a@b.c",
                "password": "pw",
            }.get(key, ""),
        ), mock.patch.object(
            zclient, "load_session", side_effect=FileNotFoundError
        ), mock.patch.object(zclient, "save_session") as save:
            client = zclient.get_client()

        self.assertIs(client, fake)
        self.assertFalse(client.is_logged_in)
        self.assertEqual(fake.login_calls, [("a@b.c", "pw")])
        save.assert_not_called()

    def test_client_is_cached(self):
        fake, first = self._run(email="a@b.c", password="pw")
        with mock.patch.object(zclient, "_login_value", return_value=""):
            second = zclient.get_client()
        self.assertIs(first, second)


class TestTitleSearch(unittest.TestCase):
    def setUp(self):
        service.entries_manager.clear()
        service.table_show_manager.clear()
        self.addCleanup(service.entries_manager.clear)

    def test_maps_search_results(self):
        result = SearchResult(
            books=[_book(), _book(id="", hash="broken")],
            page=1,
            total_pages=1,
        )
        fake = mock.Mock()
        fake.search.return_value = result

        with mock.patch.object(zclient, "get_client", return_value=fake), mock.patch.object(
            zclient, "configured_search_count", return_value=10
        ), mock.patch.object(zclient, "search_options", return_value=None):
            total = service.title_search("dune")

        self.assertEqual(total, 1)
        self.assertEqual(fake.search.call_args.kwargs["count"], 10)
        self.assertEqual(
            [entry.id for entry in service.entries_manager.media_list], ["123:abc"]
        )

    def test_empty_query_skips_the_network(self):
        with mock.patch.object(zclient, "get_client") as get_client:
            self.assertEqual(service.title_search("   "), 0)
        get_client.assert_not_called()

    def test_missing_login_reports_and_returns_zero(self):
        with mock.patch.object(
            zclient, "get_client", side_effect=NotLoggedIn("no login")
        ), mock.patch.object(service, "console") as console:
            self.assertEqual(service.title_search("dune"), 0)
        console.print.assert_called()


class TestDownloader(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, context_tracker, "download_id", None)
        context_tracker.download_id = None

    def _patches(self, fake_client):
        return [
            mock.patch.object(dl.zclient, "get_client", return_value=fake_client),
            mock.patch.object(
                dl, "site_constants", SimpleNamespace(BOOK_FOLDER="/tmp/books")
            ),
            mock.patch.object(dl.os_manager, "create_path", return_value=True),
            mock.patch.object(dl, "console"),
            mock.patch.object(dl.download_tracker, "complete_download"),
        ]

    def test_uses_anonymous_download_url_and_returns_path(self):
        entry = book_to_entry(_book())

        class _Client:
            domain = "https://z-lib.gd"

            def __init__(self):
                self.calls = []

            def download(self, url, folder, progress=None, cancel_event=None):
                self.calls.append((url, folder))
                return DownloadResult(file_path="/tmp/books/Dune.epub", size=42)

        fake = _Client()
        patchers = self._patches(fake)
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        path = dl.download_book(entry)

        self.assertEqual(path, "/tmp/books/Dune.epub")
        self.assertEqual(
            fake.calls,
            [
                (
                    "https://z-lib.gd/dl/token123",
                    "/tmp/books/Frank Herbert",
                )
            ],
        )

    def test_download_url_rebases_to_active_mirror(self):
        entry = book_to_entry(_book())

        class _Client:
            domain = "https://z-lib.gl"

            def __init__(self):
                self.calls = []

            def download(self, url, folder, progress=None, cancel_event=None):
                self.calls.append((url, folder))
                return DownloadResult(file_path="/tmp/books/Dune.epub", size=42)

        fake = _Client()
        patchers = self._patches(fake)
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        dl.download_book(entry)
        self.assertEqual(fake.calls[0][0], "https://z-lib.gl/dl/token123")

    def test_missing_private_url_fetches_book_details(self):
        entry = book_to_entry(_book(download_url=""))
        self.assertFalse(getattr(entry, "_download_url"))

        class _Client:
            domain = "https://z-lib.gd"

            def __init__(self):
                self.api_calls = []
                self.fetched = []
                self.calls = []

            def fetch_book(self, ref):
                self.fetched.append(ref)
                from StreamingCommunity.zlib_engine import Book

                return Book(download_url="https://z-lib.gd/dl/fresh")

            def download(self, url, folder, progress=None, cancel_event=None):
                self.calls.append((url, folder))
                return DownloadResult(file_path="/tmp/books/Dune.epub", size=42)

        fake = _Client()
        patchers = self._patches(fake)
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        dl.download_book(entry)
        self.assertEqual(fake.fetched, ["123:abc"])
        self.assertEqual(fake.calls[0][0], "https://z-lib.gd/dl/fresh")

    def test_cancel_event_comes_from_the_tracker(self):
        entry = book_to_entry(_book())
        event = threading.Event()
        download_tracker.stop_events["dl-42"] = event
        self.addCleanup(download_tracker.stop_events.pop, "dl-42", None)
        context_tracker.download_id = "dl-42"

        captured = {}

        class _Client:
            domain = "https://z-lib.gd"

            def download(self, url, folder, progress=None, cancel_event=None):
                captured["cancel_event"] = cancel_event
                return DownloadResult(file_path="/tmp/x.epub", size=1)

        patchers = self._patches(_Client())
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        dl.download_book(entry)
        self.assertIs(captured["cancel_event"], event)

    def test_progress_is_bridged_to_the_tracker(self):
        entry = book_to_entry(_book())
        context_tracker.download_id = "dl-77"

        reporter = dl.BookDownloadReporter(entry)
        with mock.patch.object(dl.download_tracker, "update_progress") as update:
            reporter.progress(50, 100)
        update.assert_called_once()
        args = update.call_args.args
        self.assertEqual(args[0], "dl-77")
        self.assertEqual(args[1], dl.TASK_KEY)
        self.assertAlmostEqual(args[2], 50.0)

    def test_engine_error_returns_none_without_raising(self):
        from StreamingCommunity.zlib_engine import DownloadFailed

        entry = book_to_entry(_book())

        class _Client:
            domain = "https://z-lib.gd"

            def download(self, *args, **kwargs):
                raise DownloadFailed("quota exceeded")

        patchers = self._patches(_Client())
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.assertIsNone(dl.download_book(entry))

    def test_output_dir_uses_first_author(self):
        entry = book_to_entry(_book(authors=["Frank Herbert", "Brian Herbert"]))
        with mock.patch.object(
            dl, "site_constants", SimpleNamespace(BOOK_FOLDER="/tmp/books")
        ), mock.patch.object(dl.os_manager, "create_path", return_value=True):
            folder = dl.book_output_dir(entry)
        self.assertEqual(folder, "/tmp/books/Frank Herbert")

    def test_unknown_author_folder(self):
        entry = book_to_entry(_book(authors=[]))
        with mock.patch.object(
            dl, "site_constants", SimpleNamespace(BOOK_FOLDER="/tmp/books")
        ), mock.patch.object(dl.os_manager, "create_path", return_value=True):
            folder = dl.book_output_dir(entry)
        self.assertEqual(folder, "/tmp/books/Unknown")


class TestMirrorFallback(unittest.TestCase):
    """Anti-bot blocks are mirror-local, so a rejected host must rotate."""

    def setUp(self):
        zclient.reset_client()
        self._previous_resolved = zclient._resolved_domain
        zclient._resolved_domain = ""
        self.addCleanup(zclient.reset_client)
        self.addCleanup(setattr, zclient, "_resolved_domain", self._previous_resolved)

    @staticmethod
    def _check(domain, status=DomainStatus.HEALTHY, eapi=True):
        return DomainCheck(
            domain=domain, status=status, zlib_eapi=eapi, http_status=200
        )

    def test_picks_first_healthy_eapi_mirror(self):
        checks = [
            self._check("https://blocked.sk", DomainStatus.DIAMWALL_BLOCKED, False),
            self._check("https://good.gl"),
        ]
        with mock.patch.object(
            zclient, "configured_domain", return_value="https://blocked.sk"
        ), mock.patch.object(
            zclient,
            "known_domains",
            return_value=["https://blocked.sk", "https://good.gl"],
        ), mock.patch.object(
            zclient, "configured_proxy", return_value=""
        ), mock.patch.object(
            zclient, "probe_domains", return_value=checks
        ):
            self.assertEqual(zclient.find_working_domain(), "https://good.gl")

    def test_raises_when_every_mirror_is_blocked(self):
        checks = [
            self._check("https://a.sk", DomainStatus.DIAMWALL_BLOCKED, False),
            self._check("https://b.sk", DomainStatus.NETWORK_ERROR, False),
        ]
        with mock.patch.object(
            zclient, "configured_domain", return_value=""
        ), mock.patch.object(
            zclient, "known_domains", return_value=["https://a.sk", "https://b.sk"]
        ), mock.patch.object(
            zclient, "configured_proxy", return_value=""
        ), mock.patch.object(
            zclient, "probe_domains", return_value=checks
        ):
            with self.assertRaises(NoDomain):
                zclient.find_working_domain()

    def test_retry_switches_mirror_on_bot_protection(self):
        class _Client:
            domain = "https://blocked.sk"

            def __init__(self):
                self.domains = []

            def set_domain(self, domain):
                self.domains.append(domain)
                self.domain = domain

        fake = _Client()
        seen = []

        def call(client):
            seen.append(client.domain)
            if client.domain == "https://blocked.sk":
                raise BotProtection("HTTP 513")
            return "ok"

        with mock.patch.object(
            zclient, "get_client", return_value=fake
        ), mock.patch.object(
            zclient, "find_working_domain", return_value="https://good.gl"
        ):
            self.assertEqual(zclient.run_with_mirror_retry(call), "ok")

        self.assertEqual(seen, ["https://blocked.sk", "https://good.gl"])
        self.assertEqual(fake.domains, ["https://good.gl"])

    def test_retry_switches_mirror_on_redirect_loop(self):
        from StreamingCommunity.zlib_engine import RedirectLoop

        class _Client:
            domain = "https://blocked.sk"

            def __init__(self):
                self.domains = []

            def set_domain(self, domain):
                self.domains.append(domain)
                self.domain = domain

        fake = _Client()
        seen = []

        def call(client):
            seen.append(client.domain)
            if client.domain == "https://blocked.sk":
                raise RedirectLoop("307 loop")
            return "ok"

        with mock.patch.object(
            zclient, "get_client", return_value=fake
        ), mock.patch.object(
            zclient, "find_working_domain", return_value="https://good.gl"
        ):
            self.assertEqual(zclient.run_with_mirror_retry(call), "ok")

        self.assertEqual(seen, ["https://blocked.sk", "https://good.gl"])
        self.assertEqual(fake.domains, ["https://good.gl"])

    def test_mirror_report_probes_without_switching_the_client(self):
        checks = [
            self._check(
                "https://blocked.sk",
                DomainStatus.DIAMWALL_BLOCKED,
                False,
            ),
            self._check("https://good.gl"),
        ]
        checks[0].http_status = 513
        checks[0].detail = "DiamWall anti-bot response"
        checks[1].http_status = 200
        captured = {}

        def probe(domains, options):
            captured["domains"] = list(domains)
            captured["options"] = options
            return list(checks)

        with mock.patch.object(
            zclient, "configured_domain", return_value="https://blocked.sk"
        ), mock.patch.object(
            zclient,
            "known_domains",
            return_value=["https://blocked.sk", "https://good.gl"],
        ), mock.patch.object(
            zclient, "configured_proxy", return_value="http://proxy:8080"
        ), mock.patch.object(
            zclient, "has_configured_credentials", return_value=False
        ), mock.patch.object(
            zclient, "storage_dir", return_value="/tmp/zlib"
        ), mock.patch.object(
            zclient, "probe_domains", side_effect=probe
        ):
            report = zclient.mirror_report()

        self.assertEqual(
            captured["domains"],
            ["https://blocked.sk", "https://good.gl"],
        )
        self.assertEqual(captured["options"].proxy_url, "http://proxy:8080")
        self.assertEqual(
            captured["options"].path, zclient.EAPI_DOMAINS_INFO_PATH
        )
        self.assertEqual(report["configured_domain"], "https://blocked.sk")
        self.assertEqual(report["working_domain"], "https://good.gl")
        self.assertEqual(report["storage_dir"], "/tmp/zlib")
        self.assertFalse(report["has_credentials"])
        self.assertEqual(
            [item["domain"] for item in report["mirrors"]],
            ["https://blocked.sk", "https://good.gl"],
        )
        self.assertEqual(report["mirrors"][0]["status"], "diamwall_blocked")
        self.assertEqual(report["mirrors"][0]["http_status"], 513)
        self.assertTrue(report["mirrors"][1]["eapi"])


class TestServiceContract(unittest.TestCase):
    def test_site_metadata(self):
        self.assertEqual(service.indice, 26)
        self.assertEqual(service._useFor, "Books")
        self.assertTrue(callable(service.search))
        self.assertTrue(callable(service.title_search))
        self.assertTrue(callable(service.process_search_result))

    def test_process_result_returns_false_without_a_selection(self):
        with mock.patch.object(service, "console"):
            self.assertFalse(service.process_search_result(None))

    def test_process_result_downloads_and_clears(self):
        entry = book_to_entry(_book())
        with mock.patch.object(
            service, "download_book", return_value="/tmp/book.epub"
        ):
            self.assertTrue(service.process_search_result(entry))


if __name__ == "__main__":
    unittest.main()
