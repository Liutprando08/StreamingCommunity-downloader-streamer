"""Tests for explicit TLS trust configuration (no network required)."""

from __future__ import annotations

import os
import ssl
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from StreamingCommunity import tls


class TestTlsBundleResolution(unittest.TestCase):
    def test_prefers_readable_certifi_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = os.path.join(directory, "cacert.pem")
            Path(bundle).write_text("-----BEGIN CERTIFICATE-----\n", encoding="ascii")
            with mock.patch.dict(os.environ, {key: "" for key in tls.CA_ENV_VARS}), \
                mock.patch.object(tls, "_certifi_candidates", return_value=([bundle], None)):
                self.assertEqual(tls.ca_bundle_path(), os.path.abspath(bundle))

    def test_falls_back_to_readable_env_path(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = os.path.join(directory, "custom.pem")
            Path(bundle).write_text("-----BEGIN CERTIFICATE-----\n", encoding="ascii")
            with mock.patch.dict(os.environ, {key: "" for key in tls.CA_ENV_VARS}), \
                mock.patch.object(tls, "_certifi_candidates", return_value=([], None)):
                os.environ["SSL_CERT_FILE"] = bundle
                self.assertEqual(tls.ca_bundle_path(), os.path.abspath(bundle))

    def test_copies_bundle_into_private_dir_when_path_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            fake_certifi = mock.Mock()
            fake_certifi.contents.return_value = (
                "-----BEGIN CERTIFICATE-----\nA\n-----END CERTIFICATE-----\n"
            )
            preferred = os.path.join(directory, "certs")
            with mock.patch.dict(os.environ, {key: "" for key in tls.CA_ENV_VARS}), \
                mock.patch.object(tls, "_certifi_candidates", return_value=([], fake_certifi)):
                path = tls.ca_bundle_path(preferred_dir=preferred)
                self.assertEqual(path, os.path.join(preferred, "cacert.pem"))
                self.assertTrue(os.path.isfile(path))
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
                self.assertEqual(
                    Path(path).read_text(encoding="ascii").count("BEGIN CERTIFICATE"), 1
                )
                self.assertEqual(tls.ca_bundle_path(preferred_dir=preferred), path)
            fake_certifi.contents.assert_called_once_with()

    def test_configure_environment_force_overrides_stale_values(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = os.path.join(directory, "cacert.pem")
            Path(bundle).write_text(
                "-----BEGIN CERTIFICATE-----\nA\n-----END CERTIFICATE-----\n"
                "-----BEGIN CERTIFICATE-----\nB\n-----END CERTIFICATE-----\n",
                encoding="ascii",
            )
            stale = {key: "/stale/missing.pem" for key in tls.CA_ENV_VARS}
            with mock.patch.dict(os.environ, stale), \
                mock.patch.object(tls, "ca_bundle_path", return_value=bundle):
                diagnostics = tls.configure_ssl_environment(preferred_dir=directory)

                self.assertTrue(diagnostics["readable"])
                self.assertEqual(diagnostics["certificates"], 2)
                self.assertEqual(diagnostics["ca_bundle"], bundle)
                for key in tls.CA_ENV_VARS:
                    self.assertEqual(os.environ[key], bundle)
                self.assertEqual(
                    {key: os.environ[key] for key in tls.CA_ENV_VARS},
                    diagnostics["env"],
                )

    def test_diagnostics_reports_missing_bundle(self):
        with mock.patch.dict(os.environ, {key: "" for key in tls.CA_ENV_VARS}):
            diagnostics = tls.tls_diagnostics("/does/not/exist.pem")
        self.assertFalse(diagnostics["exists"])
        self.assertFalse(diagnostics["readable"])
        self.assertEqual(diagnostics["certificates"], 0)


class TestTlsContexts(unittest.TestCase):
    def test_ssl_context_contains_bundled_roots(self):
        context = tls.create_ssl_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreater(context.cert_store_stats().get("x509_ca", 0), 0)

    def test_ssl_context_passes_explicit_cafile(self):
        sentinel = object()
        with mock.patch.object(
            tls, "ca_bundle_path", return_value="/tmp/cacert.pem"
        ), mock.patch.object(
            tls.ssl, "create_default_context", return_value=sentinel
        ) as create_context:
            self.assertIs(tls.create_ssl_context(), sentinel)
        create_context.assert_called_once_with(cafile="/tmp/cacert.pem")

    def test_ssl_context_falls_back_when_bundle_fails(self):
        sentinel = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with mock.patch.object(
            tls, "ca_bundle_path", return_value="/tmp/broken.pem"
        ), mock.patch.object(
            tls.ssl,
            "create_default_context",
            side_effect=[ssl.SSLError("bad bundle"), sentinel],
        ) as create_context:
            self.assertIs(tls.create_ssl_context(), sentinel)
        self.assertEqual(
            create_context.call_args_list,
            [mock.call(cafile="/tmp/broken.pem"), mock.call()],
        )

    def test_urllib_handler_uses_explicit_context(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with mock.patch.object(tls, "create_ssl_context", return_value=context):
            handler = tls.urllib_https_handler()
        self.assertIsInstance(handler, urllib.request.HTTPSHandler)
        self.assertIs(handler._context, context)

    def test_httpx_verify_returns_false_context_or_true_fallback(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.assertIs(tls.httpx_verify(False), False)
        with mock.patch.object(tls, "ca_bundle_path", return_value="/tmp/ca.pem"), \
            mock.patch.object(tls, "create_ssl_context", return_value=context):
            self.assertIs(tls.httpx_verify(True), context)
        with mock.patch.object(tls, "ca_bundle_path", return_value=""):
            self.assertIs(tls.httpx_verify(True), True)


class TestExplicitUrllibOpeners(unittest.TestCase):
    def assert_verifying_https_handler(self, opener) -> None:
        handlers = [
            handler
            for handler in opener.handlers
            if isinstance(handler, urllib.request.HTTPSHandler)
        ]
        self.assertEqual(len(handlers), 1)
        context = handlers[0]._context
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreater(context.cert_store_stats().get("x509_ca", 0), 0)

    def test_zlibrary_engine_openers_install_explicit_ssl_context(self):
        from StreamingCommunity.zlib_engine import Client
        from StreamingCommunity.zlib_engine.cover import _cover_opener
        from StreamingCommunity.zlib_engine.domain_probe import _opener
        from StreamingCommunity.zlib_engine.weread.client import (
            Client as WeReadClient,
        )

        client = Client(domain="https://example.test")
        self.assert_verifying_https_handler(client._opener)
        self.assert_verifying_https_handler(_opener(""))
        self.assert_verifying_https_handler(_cover_opener(client))
        self.assert_verifying_https_handler(WeReadClient()._opener)


class TestHttpClientVerify(unittest.TestCase):
    def test_httpx_client_factories_pass_explicit_context(self):
        from StreamingCommunity.utils import http_client

        sentinel = object()
        with mock.patch.object(http_client, "httpx_verify", return_value=sentinel) as verify, \
            mock.patch.object(http_client.httpx2, "Client") as client_cls, \
            mock.patch.object(http_client.httpx2, "AsyncClient") as async_cls:
            http_client.create_client(verify=True)
            http_client.create_async_client(verify=True)
        self.assertEqual(verify.call_args_list, [mock.call(True), mock.call(True)])
        self.assertIs(client_cls.call_args.kwargs["verify"], sentinel)
        self.assertIs(async_cls.call_args.kwargs["verify"], sentinel)

    def test_android_curl_fallback_passes_explicit_context(self):
        from StreamingCommunity.utils import http_client

        sentinel = object()
        with mock.patch.object(http_client, "HAS_CURL_CFFI", False), \
            mock.patch.object(http_client, "httpx_verify", return_value=sentinel), \
            mock.patch.object(http_client.httpx2, "Client") as client_cls:
            http_client.create_client_curl(verify=True)
        self.assertIs(client_cls.call_args.kwargs["verify"], sentinel)

    def test_verify_false_disables_verification(self):
        from StreamingCommunity.utils import http_client

        self.assertIs(http_client.httpx_verify(False), False)


if __name__ == "__main__":
    unittest.main()
