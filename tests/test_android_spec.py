# Guards for the Android build spec.
#
# pycryptodome cannot be bundled: its ctypes backend resolves
# ``ctypes.pythonapi.PyObject_GetBuffer`` while importing ``Crypto``, and on
# python-for-android libpython is not in the global symbol scope, so the
# whole ``yt_dlp`` import aborts with ``AttributeError: undefined symbol``.
# AES-128 HLS is delegated to the bundled ffmpeg instead (linked with
# OpenSSL, https/tls enabled).

from __future__ import annotations

import os
import re
import unittest

SPEC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "android", "buildozer.spec")


def read_requirements() -> list[str]:
    with open(SPEC, encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("requirements"):
                _, value = line.split("=", 1)
                return [item.strip() for item in value.split(",") if item.strip()]
    raise AssertionError("no requirements line in buildozer.spec")


class AndroidSpecTest(unittest.TestCase):
    def test_no_pycryptodome_recipe(self):
        names = {re.split(r"[<>=!~\[]", item, maxsplit=1)[0].lower() for item in read_requirements()}
        self.assertNotIn("pycryptodome", names)
        self.assertNotIn("pycryptodomex", names)

    def test_core_runtime_dependencies_are_listed(self):
        names = {re.split(r"[<>=!~\[]", item, maxsplit=1)[0].lower() for item in read_requirements()}
        for expected in ("requests", "certifi", "urllib3", "yt-dlp", "pyjnius"):
            self.assertIn(expected, names)


if __name__ == "__main__":
    unittest.main()
