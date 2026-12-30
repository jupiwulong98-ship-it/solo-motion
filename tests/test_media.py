"""使用合成图案测试媒体处理，无网络、无账号依赖。"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "solo-motion" / "scripts"))
import media


def ffmpeg(*args):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-n", *args])


def pixel(path, x, y):
    return ffmpeg(
        "-i", path, "-vf", f"format=rgb24,crop=1:1:{x}:{y}", "-frames:v", "1", "-f", "rawvideo", "-"
    )


class MediaGuardTests(unittest.TestCase):
    def test_doctor_reports_missing_commands(self):
        with patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(media.doctor()["missing"], ["ffmpeg", "ffprobe"])

    def test_reject_remote_playlist_and_invalid_input_without_leaking_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            playlist = Path(tmp) / "private.mp4"
            playlist.write_bytes(b"#EXTM3U\nhttps://example.invalid/missing.ts\n")
            for bad in (playlist, "https://example.invalid/test.mp4?token=private", "concat:private"):
                with self.subTest(bad=bad), self.assertRaises(media.MediaError) as cm:
                    media.probe(bad)
                self.assertNotIn("private", str(cm.exception))

    def test_reject_invalid_times_before_processing(self):
        for start, seconds in ((-1, 2), (float("nan"), 10), (0, 1), (0, 31), (0, float("nan"))):
            with (
                self.subTest(start=start, seconds=seconds),
                self.assertRaisesRegex(media.MediaError, "30"),
            ):
                media.prepare_motion(Path("missing.mp4"), Path("unused.mp4"), start, seconds)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 FFmpeg 和 FFprobe")
class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="动作 测试 ")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.source = cls.root / "动作 001.mp4"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=180x320:rate=25:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=900:duration=3",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            cls.source,
        )

    def test_prepare_render_preview(self):
        self.assertTrue(media.doctor()["ok"])
        self.assertTrue(media.probe(self.source)["audio"])
        clip, out = self.root / "动作.mp4", self.root / "输出.mp4"
        media.prepare_motion(self.source, clip, start=0.5, seconds=2.4)
        c = media.check_video(clip)
        self.assertEqual((c["width"], c["height"], c["frames"]), (720, 1280, 72))
        self.assertFalse(c["audio"])
        # 直接测试有音轨的模型输出，确保渲染时重新去音并按原片时长导出。
        result = media.render(self.source, out, "2k", "natural")
        self.assertEqual((result["width"], result["height"]), (1440, 2560))
        self.assertEqual((result["duration"], result["frames"], result["fps"]), (3, 90, 30))
        self.assertEqual(
            (result["audio"], result["codec"], result["pix_fmt"]), (False, "h264", "yuv420p")
        )
        poster = self.root / "封面.jpg"
        media.cover(clip, poster)
        self.assertEqual(media.probe(poster)["width"], 1080)
        sheet = self.root / "预览.jpg"
        media.preview(self.source, sheet)
        self.assertEqual((media.probe(sheet)["width"], media.probe(sheet)["height"]), (1080, 960))

    def test_rotation_and_padding(self):
        # 同一张纯白横图，加 EXIF 时应转为竖图，无 EXIF 时不允许靠拉伸填满画面。
        source = self.root / "原图.jpg"
        ffmpeg("-f", "lavfi", "-i", "color=white:s=320x180", "-frames:v", "1", source)
        padded = self.root / "留边.jpg"
        media.prepare_image(source, padded)
        self.assertLess(max(pixel(padded, 540, 64)), 10)
        self.assertGreater(min(pixel(padded, 540, 960)), 245)
        exif = b"Exif\0\0II*\0\x08\0\0\0\x01\0\x12\x01\x03\0\x01\0\0\0\x06\0\0\0\0\0\0\0"
        rotated = self.root / "旋转.bin"
        data = source.read_bytes()
        rotated.write_bytes(
            data[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + data[2:]
        )
        self.assertEqual(media.probe(rotated)["height"], 320)
        prepared = self.root / "底图.jpg"
        media.prepare_image(rotated, prepared)
        self.assertEqual(media.probe(prepared)["height"], 1920)
        self.assertLessEqual(prepared.stat().st_size, 5_000_000)
        self.assertGreater(min(pixel(prepared, 540, 64)), 245)

    def test_reject_truncated_and_invalid_ranges(self):
        partial = self.root / "中断.mp4"
        original = self.source.read_bytes()
        partial.write_bytes(original[: len(original) // 2])
        with self.assertRaises(media.MediaError):
            media.check_video(partial)
        out = self.root / "失败.mp4"
        with self.assertRaises(media.MediaError):
            media.render(partial, out, "1080p", "none")
        with self.assertRaises(media.MediaError):
            media.prepare_motion(self.source, out, 1.2, 2)
        with self.assertRaises(media.MediaError):
            media.cover(self.source, out, 3)
        self.assertFalse(out.exists())
        self.assertFalse(list(self.root.glob(".motion-*")))

    def test_output_never_overwrites(self):
        dest = self.root / "已存在.jpg"
        dest.write_bytes(b"unchanged")
        with self.assertRaisesRegex(media.MediaError, "目标已存在"):
            media.cover(self.source, dest, 1)
        self.assertEqual(dest.read_bytes(), b"unchanged")


if __name__ == "__main__":
    unittest.main()
