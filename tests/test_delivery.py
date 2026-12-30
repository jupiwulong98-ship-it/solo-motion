"""本地真媒体连通测试。远端只模拟接受、完成和文件下载。"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "solo-motion" / "scripts"))
import media
import motion
import providers
from store import digest


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "缺少 FFmpeg")
class Delivery(unittest.TestCase):
    def test_silent_delivery_and_cover_only_revision(self):
        with tempfile.TemporaryDirectory(prefix="本地 演练 ") as root:

            def call(*params):
                return motion.execute(["--home", root, *map(str, params)])

            home = Path(root)
            ref = home / "人物图.jpg"
            image = home / "外景图.jpg"
            video = home / "原始测试条.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-n",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=270x480:rate=25:duration=4",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=1200:duration=4",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    video,
                ],
                check=True,
            )
            media.cover(video, ref, 0)
            media.cover(video, image, 2)
            old = digest(video)
            call("init")
            call(
                "account",
                "--name",
                "测试账号",
                "--traits",
                "色块",
                "--role",
                "验机",
                "--image",
                ref,
                "--authorized",
            )
            call("motion", video, "--label", "测试", "--seconds", 4, "--authorized")
            call("plan")
            j = call("stage", 1, "--image", image, "--scene", "外景", "--authorized")
            self.assertFalse(media.probe(home / j["folder"] / "motion.mp4")["audio"])
            q = call("quote", 1, "--provider", "wan", "--currency", "CNY", "--cost", "2.40")
            with (
                patch.object(providers, "doctor", return_value={"ready": True}),
                patch.object(providers, "prepare", return_value={}),
                patch.object(providers, "submit", return_value="demo123") as submit,
                patch.object(providers, "poll", return_value={"status": "succeeded", "url": "mock"}),
                patch.object(
                    providers, "download", side_effect=lambda _, out: shutil.copyfile(video, out)
                ),
            ):
                call("submit", q["quote"], "--currency", "CNY", "--cap", "2.40", "--approve")
                call("poll", 1)
                call("poll", 1)
                submit.assert_called_once()
            r1 = call(
                "finish",
                1,
                "--profile",
                "1080p",
                "--effects",
                "none",
                "--title",
                "初版",
                "--body",
                "示例正文",
                "--tags",
                "#色块",
                "--at",
                0.5,
            )
            with patch.object(media, "render", side_effect=AssertionError("不应重新编码")):
                r2 = call("finish", 1, "--at", 3)
            first, second = home / r1["folder"], home / r2["folder"]
            for name in ("video.mp4", "copy.txt"):
                self.assertEqual(digest(first / name), digest(second / name))
            self.assertNotEqual(digest(first / "cover.jpg"), digest(second / "cover.jpg"))
            self.assertFalse((home / "deliveries").exists())
            package = call("review", 1, "--version", 2, "--verdict", "approved", "--note", "模拟通过")
            final = home / package["delivery"]
            props = media.check_video(final / "video.mp4")
            self.assertEqual((props["height"], props["frames"], props["audio"]), (1920, 120, False))
            self.assertEqual(old, digest(video))
            manifest = json.loads((final / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["files"]["video.mp4"], digest(second / "video.mp4"))
