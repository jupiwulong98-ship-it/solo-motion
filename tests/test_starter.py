"""离线跟练草图的动作、输出和失败保护。"""

import json
import math
import shutil
import sys
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "solo-motion" / "scripts"))
import media
import starter


class StarterTests(unittest.TestCase):
    def test_poses(self):
        for kind in starter._GUIDES:
            with self.subTest(kind=kind):
                poses = [starter._pose(kind, i) for i in range(61)]
                self.assertEqual(poses[0], poses[-1])
                for old, new in pairwise(poses):
                    # 总有一只脚在同一位置支撑，包含循环接缝。
                    self.assertTrue(
                        any(a[2] == b[2] and a[2][1] == starter._FLOOR for a, b in zip(old[2], new[2]))
                    )
                    for hip, knee, ankle, toe in new[2]:
                        self.assertLessEqual(math.dist(hip, knee), 99)
                        self.assertLessEqual(math.dist(knee, ankle), 99)
                        self.assertLessEqual(ankle[1], starter._FLOOR)
                    for prev, (shoulder, elbow, hand) in zip(old[3], new[3]):
                        self.assertAlmostEqual(math.dist(shoulder, elbow), 61)
                        self.assertAlmostEqual(math.dist(elbow, hand), 54)
                        self.assertLess(math.dist(prev[-1], hand), 32)
                        self.assertTrue(12 < hand[0] < 348)
                        self.assertTrue(12 < hand[1] < 628)

    def test_never_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(starter, "_encode") as encode:
            path = Path(tmp) / "cross-tap.mp4"
            path.write_bytes(b"saved")
            with self.assertRaisesRegex(media.MediaError, "已存在"):
                starter.make(Path(tmp))
            encode.assert_not_called()
            self.assertEqual(path.read_bytes(), b"saved")

    def test_encoding_failure_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(starter, "_encode", side_effect=[None, media.MediaError("失败")]),
                self.assertRaisesRegex(media.MediaError, "失败"),
            ):
                starter.make(Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 FFmpeg 和 FFprobe")
    def test_make(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "跟练 草图"
            items = json.loads(json.dumps(starter.make(folder)))
            self.assertEqual([i["label"] for i in items], ["侧并步摆臂", "原地踏步举手", "交叉点步"])
            paths = {Path(i["file"]) for i in items}
            self.assertEqual(len(paths), 3)
            self.assertEqual(paths, set(folder.iterdir()))
            for path in paths:
                meta = media.check_video(path)
                self.assertEqual((meta["width"], meta["height"]), (720, 1280))
                self.assertEqual((meta["duration"], meta["frames"], meta["fps"]), (10, 300, 30))
                self.assertEqual(
                    (meta["audio"], meta["codec"], meta["pix_fmt"]), (False, "h264", "yuv420p")
                )


if __name__ == "__main__":
    unittest.main()
