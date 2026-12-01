# Regression tests for the Android ffmpeg patch.  yt-dlp runs its
# post-processor version check before delegating an AES-128 HLS download to
# ffmpeg, so ``_version`` must be a version string ("6.1"), not a tuple.

from __future__ import annotations

import os
import shutil
import tempfile
import unittest

from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor

from StreamingCommunity.core.downloader import ytdlp as ytdlp_module


class AndroidFFmpegPatchTest(unittest.TestCase):
    def setUp(self):
        self._original = (
            FFmpegPostProcessor._determine_executables,
            FFmpegPostProcessor._get_ffmpeg_version,
        )

    def tearDown(self):
        (
            FFmpegPostProcessor._determine_executables,
            FFmpegPostProcessor._get_ffmpeg_version,
        ) = self._original

    def test_missing_binary_returns_none(self):
        with tempfile.TemporaryDirectory() as native_dir:
            self.assertIsNone(ytdlp_module._patch_android_ffmpeg(native_dir))

    def test_version_is_a_string(self):
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            self.skipTest("host ffmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory() as native_dir:
            for tool, target in (("libffmpeg.so", ffmpeg), ("libffprobe.so", ffprobe)):
                os.symlink(target, os.path.join(native_dir, tool))

            patched = ytdlp_module._patch_android_ffmpeg(native_dir)
            self.assertEqual(patched, os.path.join(native_dir, "libffmpeg.so"))

            processor = FFmpegPostProcessor(None)
            # This is the call that crashed on Android with a tuple version.
            processor.check_version()
            self.assertIsInstance(processor._version, str)
            self.assertTrue(processor.available)
            self.assertTrue(processor.probe_available)
            self.assertEqual(processor.executable, patched)

    def test_missing_ffprobe_does_not_probe_none(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("host ffmpeg not installed")

        with tempfile.TemporaryDirectory() as native_dir:
            os.symlink(ffmpeg, os.path.join(native_dir, "libffmpeg.so"))
            ytdlp_module._patch_android_ffmpeg(native_dir)

            processor = FFmpegPostProcessor(None)
            processor.check_version()
            self.assertTrue(processor.available)
            self.assertFalse(processor.probe_available)
            self.assertIsNone(processor.probe_executable)


if __name__ == "__main__":
    unittest.main()
