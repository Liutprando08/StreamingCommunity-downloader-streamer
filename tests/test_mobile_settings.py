"""Tests for the Android settings file layer (no Kivy/network required)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from StreamingCommunity.mobile import settings


class TestMobileSettings(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = self._tmp.name
        self.conf = Path(self.home) / "Conf"
        self.conf.mkdir()
        self._saved_home = os.environ.get("STREAMINGCOMMUNITY_HOME")
        os.environ["STREAMINGCOMMUNITY_HOME"] = self.home
        self._write(
            "config.json",
            {
                "DOWNLOAD": {
                    "thread_count": 4,
                    "concurrent_download": False,
                    "max_speed": "",
                },
                "OUTPUT": {"movie_folder_name": "Film"},
                "UNRELATED": {"keep": True},
            },
        )
        self._write(
            "login.json",
            {"zlibrary": {"email": "a@example.test", "password": "secret"}},
        )
        self._write(
            "domains.json",
            {
                "streamingcommunity": {
                    "full_url": "https://example.test",
                    "mirrors": ["https://mirror.test"],
                }
            },
        )

    def tearDown(self):
        if self._saved_home is None:
            os.environ.pop("STREAMINGCOMMUNITY_HOME", None)
        else:
            os.environ["STREAMINGCOMMUNITY_HOME"] = self._saved_home
        self._tmp.cleanup()

    def _write(self, name: str, data: dict) -> None:
        (self.conf / name).write_text(
            json.dumps(data, indent=4), encoding="utf-8"
        )

    def _read(self, name: str) -> dict:
        return json.loads((self.conf / name).read_text(encoding="utf-8"))

    def test_conf_dir_uses_home(self):
        self.assertEqual(settings.conf_dir(), str(self.conf))

    def test_read_tab_values(self):
        values = settings.read_tab_values("download")
        self.assertEqual(
            values[("config.json", "DOWNLOAD.thread_count")], 4
        )
        self.assertFalse(
            values[("config.json", "DOWNLOAD.concurrent_download")]
        )
        # Missing keys fall back to the schema default.
        self.assertEqual(
            values[("config.json", "DOWNLOAD.retry_count")], 30
        )

    def test_zlibrary_tab_reads_both_files(self):
        values = settings.read_tab_values("zlibrary")
        self.assertEqual(
            values[("login.json", "zlibrary.email")], "a@example.test"
        )
        self.assertEqual(
            values[("config.json", "ZLIBRARY.search_count")], 20
        )

    def test_save_tab_values_preserves_unrelated_data(self):
        with mock.patch.object(settings, "_reload_runtime") as reload:
            settings.save_tab_values(
                "download",
                {
                    ("config.json", "DOWNLOAD.thread_count"): "12",
                    ("config.json", "DOWNLOAD.concurrent_download"): True,
                    ("config.json", "DOWNLOAD.max_speed"): " 5M ",
                },
            )
        reload.assert_called_once()
        data = self._read("config.json")
        self.assertEqual(data["DOWNLOAD"]["thread_count"], 12)
        self.assertIs(data["DOWNLOAD"]["concurrent_download"], True)
        self.assertEqual(data["DOWNLOAD"]["max_speed"], "5M")
        self.assertEqual(data["UNRELATED"], {"keep": True})
        # Fields not in the submitted mapping are left untouched.
        self.assertEqual(data["OUTPUT"], {"movie_folder_name": "Film"})

    def test_save_tab_values_rejects_out_of_range_number(self):
        with mock.patch.object(settings, "_reload_runtime") as reload:
            with self.assertRaises(settings.SettingsError):
                settings.save_tab_values(
                    "download",
                    {("config.json", "DOWNLOAD.thread_count"): "99"},
                )
        reload.assert_not_called()
        self.assertEqual(
            self._read("config.json")["DOWNLOAD"]["thread_count"], 4
        )

    def test_save_tab_values_rejects_non_number(self):
        with self.assertRaises(settings.SettingsError):
            settings.save_tab_values(
                "network",
                {("config.json", "REQUESTS.timeout"): "abc"},
            )

    def test_save_domains_creates_nested_section(self):
        with mock.patch.object(settings, "_reload_runtime") as reload:
            settings.save_tab_values(
                "domains",
                {
                    ("domains.json", "animeunity.full_url"): (
                        "https://anime.example"
                    ),
                    ("domains.json", "streamingcommunity.full_url"): (
                        "https://sc.example"
                    ),
                },
            )
        reload.assert_called_once()
        data = self._read("domains.json")
        self.assertEqual(
            data["animeunity"]["full_url"], "https://anime.example"
        )
        self.assertEqual(
            data["streamingcommunity"]["full_url"], "https://sc.example"
        )
        self.assertEqual(
            data["streamingcommunity"]["mirrors"], ["https://mirror.test"]
        )

    def test_domain_url_is_validated_and_normalized(self):
        with mock.patch.object(settings, "_reload_runtime") as reload:
            settings.save_tab_values(
                "domains",
                {("domains.json", "zlibrary.full_url"): " https://article.sk/ "},
            )
        reload.assert_called_once()
        self.assertEqual(
            self._read("domains.json")["zlibrary"]["full_url"],
            "https://article.sk",
        )

    def test_invalid_domain_is_rejected_without_writing(self):
        before = self._read("domains.json")
        for bad in (
            "article.sk",
            "ftp://article.sk",
            "https://artic le.sk",
            "https://article.sk?x=1",
            "https://",
            "https://article.sk:notaport",
        ):
            with self.subTest(bad=bad):
                with mock.patch.object(
                    settings, "_reload_runtime"
                ) as reload:
                    with self.assertRaises(settings.SettingsError):
                        settings.save_tab_values(
                            "domains",
                            {("domains.json", "zlibrary.full_url"): bad},
                        )
                reload.assert_not_called()
                self.assertEqual(self._read("domains.json"), before)

    def test_empty_domain_is_allowed(self):
        with mock.patch.object(settings, "_reload_runtime") as reload:
            settings.save_tab_values(
                "domains",
                {("domains.json", "zlibrary.full_url"): "  "},
            )
        reload.assert_called_once()
        self.assertEqual(
            self._read("domains.json")["zlibrary"]["full_url"], ""
        )

    def test_proxy_fields_are_validated(self):
        with mock.patch.object(settings, "_reload_runtime") as reload:
            settings.save_tab_values(
                "zlibrary",
                {
                    ("config.json", "ZLIBRARY.proxy"): (
                        " http://127.0.0.1:8080/ "
                    )
                },
            )
        reload.assert_called_once()
        self.assertEqual(
            self._read("config.json")["ZLIBRARY"]["proxy"],
            "http://127.0.0.1:8080",
        )
        self.assertEqual(
            self._read("login.json")["zlibrary"]["email"],
            "a@example.test",
        )

        for bad in (
            "127.0.0.1:8080",
            "ftp://proxy.example:21",
            "http://",
            "http://proxy.example:badport",
            "socks5://proxy.example?x=1",
        ):
            with self.subTest(bad=bad):
                with mock.patch.object(
                    settings, "_reload_runtime"
                ) as reload:
                    with self.assertRaises(settings.SettingsError):
                        settings.save_tab_values(
                            "network",
                            {
                                ("config.json", "REQUESTS.proxy.http"): bad
                            },
                        )
                reload.assert_not_called()

        with mock.patch.object(settings, "_reload_runtime"):
            settings.save_tab_values(
                "network",
                {
                    ("config.json", "REQUESTS.proxy.https"): (
                        "socks5://127.0.0.1:1080"
                    ),
                    ("config.json", "REQUESTS.proxy.http"): "",
                },
            )
        proxy = self._read("config.json")["REQUESTS"]["proxy"]
        self.assertEqual(proxy["https"], "socks5://127.0.0.1:1080")
        self.assertEqual(proxy["http"], "")

    def test_zlibrary_diagnostics_use_saved_client_config(self):
        report = {
            "configured_domain": "https://z-lib.sk",
            "working_domain": "https://article.sk",
            "proxy": "",
            "has_credentials": False,
            "storage_dir": "/tmp/zlib",
            "mirrors": [
                {
                    "domain": "https://z-lib.sk",
                    "status": "diamwall_blocked",
                    "http_status": 513,
                    "detail": "DiamWall anti-bot response",
                    "eapi": False,
                },
                {
                    "domain": "https://article.sk",
                    "status": "healthy",
                    "http_status": 200,
                    "detail": "",
                    "eapi": True,
                },
            ],
        }

        def module(name: str, **attrs):
            mod = types.ModuleType(name)
            mod.__path__ = []
            for key, value in attrs.items():
                setattr(mod, key, value)
            return mod

        fake_client = module(
            "StreamingCommunity.services.zlibrary.client",
            configured_domain=mock.Mock(return_value="https://z-lib.sk"),
            configured_proxy=mock.Mock(return_value=""),
            has_configured_credentials=mock.Mock(return_value=False),
            storage_dir=mock.Mock(return_value="/tmp/zlib"),
            mirror_report=mock.Mock(return_value=report),
        )
        fake_zlib = module(
            "StreamingCommunity.services.zlibrary", client=fake_client
        )
        fake_services = module(
            "StreamingCommunity.services", zlibrary=fake_zlib
        )
        fakes = {
            "StreamingCommunity.services": fake_services,
            "StreamingCommunity.services.zlibrary": fake_zlib,
            "StreamingCommunity.services.zlibrary.client": fake_client,
        }
        with mock.patch.dict(sys.modules, fakes):
            summary = settings.zlibrary_summary()
            checked = settings.check_zlibrary()

        self.assertEqual(
            summary,
            {
                "configured_domain": "https://z-lib.sk",
                "proxy": "",
                "has_credentials": False,
                "storage_dir": "/tmp/zlib",
                "tls": mock.ANY,
            },
        )
        self.assertTrue(summary["tls"]["readable"])
        self.assertGreater(summary["tls"]["certificates"], 0)
        self.assertEqual(checked, report)
        fake_client.mirror_report.assert_called_once_with()

    def test_password_is_not_stripped(self):
        with mock.patch.object(settings, "_reload_runtime"):
            settings.save_tab_values(
                "zlibrary",
                {("login.json", "zlibrary.password"): " secret "},
            )
        self.assertEqual(
            self._read("login.json")["zlibrary"]["password"], " secret "
        )

    def test_raw_roundtrip(self):
        raw = settings.get_raw("config.json")
        data = json.loads(raw)
        data["DOWNLOAD"]["thread_count"] = 6
        with mock.patch.object(settings, "_reload_runtime") as reload:
            settings.save_raw("config.json", json.dumps(data))
        reload.assert_called_once()
        self.assertEqual(
            self._read("config.json")["DOWNLOAD"]["thread_count"], 6
        )
        self.assertEqual(settings.get_raw("config.json").strip(),
                         json.dumps(data, indent=4).strip())

    def test_raw_missing_file_defaults_to_empty_object(self):
        self.assertEqual(
            settings.get_raw("remote_cdm.json").strip(),
            "{\n}",
        )

    def test_raw_rejects_invalid_json_without_touching_file(self):
        before = settings.get_raw("config.json")
        with mock.patch.object(settings, "_reload_runtime") as reload:
            with self.assertRaises(settings.SettingsError):
                settings.save_raw("config.json", "{not json")
        reload.assert_not_called()
        self.assertEqual(settings.get_raw("config.json"), before)

    def test_raw_rejects_non_object_json(self):
        with self.assertRaises(settings.SettingsError):
            settings.save_raw("config.json", "[1, 2, 3]")

    def test_unknown_conf_file_is_rejected(self):
        with self.assertRaises(settings.SettingsError):
            settings.load_file("../config.json")

    def test_string_booleans_are_normalised(self):
        self.assertTrue(settings.bool_value("true"))
        self.assertFalse(settings.bool_value("false"))
        self.assertTrue(settings.bool_value(True))
        self.assertFalse(settings.bool_value(0))

    def test_reload_runtime_refreshes_all_configs_and_caches(self):
        fake_manager = mock.Mock()
        fake_manager.remote_cdm_path = str(self.conf / "remote_cdm.json")
        Path(fake_manager.remote_cdm_path).write_text("{}", encoding="utf-8")
        reset_client = mock.Mock()
        clear_cache = mock.Mock()

        def module(name: str, **attrs):
            mod = types.ModuleType(name)
            mod.__path__ = []
            for key, value in attrs.items():
                setattr(mod, key, value)
            return mod

        fake_config = module(
            "StreamingCommunity.utils.config", config_manager=fake_manager
        )
        fake_utils = module("StreamingCommunity.utils", config=fake_config)
        fake_client = module(
            "StreamingCommunity.services.zlibrary.client",
            reset_client=reset_client,
        )
        fake_zlib = module(
            "StreamingCommunity.services.zlibrary", client=fake_client
        )
        fake_services = module(
            "StreamingCommunity.services", zlibrary=fake_zlib
        )
        fake_api = module(
            "StreamingCommunity.mobile.api", clear_cache=clear_cache
        )
        fake_mobile = module("StreamingCommunity.mobile", api=fake_api)
        fakes = {
            "StreamingCommunity.utils": fake_utils,
            "StreamingCommunity.utils.config": fake_config,
            "StreamingCommunity.services": fake_services,
            "StreamingCommunity.services.zlibrary": fake_zlib,
            "StreamingCommunity.services.zlibrary.client": fake_client,
            "StreamingCommunity.mobile": fake_mobile,
            "StreamingCommunity.mobile.api": fake_api,
        }
        with mock.patch.dict(sys.modules, fakes):
            settings._reload_runtime()

        fake_manager.cache.clear.assert_called_once()
        fake_manager._load_config.assert_called_once()
        fake_manager._load_login.assert_called_once()
        fake_manager._update_settings_from_config.assert_called_once()
        fake_manager._load_site_data_from_file.assert_called_once()
        fake_manager._load_remote_cdm.assert_called_once()
        reset_client.assert_called_once()
        clear_cache.assert_called_once()


if __name__ == "__main__":
    unittest.main()
