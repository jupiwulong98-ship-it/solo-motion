"""只用临时项目和替代的媒体、网络边界验证命令行为。"""

import shutil
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "solo-motion" / "scripts"))
import media
import motion
import providers


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.file = self.home / "动作测试.mp4"
        self.file.write_bytes(b"mock video")
        self.image = self.home / "图.jpg"
        self.image.write_bytes(b"mock photo")

        def mock(module, name, **kwargs):
            change = patch.object(module, name, **kwargs)
            obj = change.start()
            self.addCleanup(change.stop)
            return obj

        def copy(source, dest, *args):
            shutil.copyfile(source, dest)
            return {}

        for fn in ("prepare_image", "prepare_motion", "preview", "cover", "render"):
            mock(media, fn, side_effect=copy)
        mock(media, "probe", side_effect=lambda f: {"kind": "image" if f.suffix == ".jpg" else "video"})
        mock(media, "check_video", return_value={"duration": 10})
        mock(providers, "doctor", return_value={"ready": True})
        self.upload = mock(providers, "prepare", return_value={})
        self.create = mock(providers, "submit", return_value="task-1")
        self.poll = mock(providers, "poll", return_value={"status": "pending"})
        self.download = mock(
            providers, "download", side_effect=lambda url, out: out.write_bytes(b"download")
        )
        self.call("init")
        self.add_account(1)
        self.call("motion", self.file, "--label", "两步", "--authorized")
        self.call("motion", self.file, "--label", "另一段", "--start", 12, "--authorized")

    def call(self, *args):
        return motion.execute(["--home", str(self.home), *map(str, args)])

    def add_account(self, i):
        ref = self.home / f"ref{i}.jpg"
        ref.write_bytes(str(i).encode())
        self.call(
            "account",
            "--name",
            f"人{i}",
            "--role",
            "店主",
            "--traits",
            "短发",
            "--image",
            ref,
            "--authorized",
        )

    def stage(self, j=1):
        return self.call("stage", j, "--image", self.image, "--scene", "门口", "--authorized")

    def quoted(self):
        self.call("plan")
        self.stage()
        return self.call("quote", 1, "--provider", "wan", "--currency", "CNY", "--cost", "6")["quote"]

    def submit(self, token, cap=6):
        return self.call("submit", token, "--currency", "CNY", "--cap", cap, "--approve")

    def test_100_accounts_and_independent_daily_slots(self):
        for i in range(2, 101):
            self.add_account(i)
        ids = [r["id"] for r in self.call("plan", "--day", "2026-01-01")]
        self.assertEqual(len(set(ids)), 100)
        self.assertEqual([r["id"] for r in self.call("plan", "--day", "2026-01-01")], ids)
        first = {r["account"]: r["motion"] for r in self.call("plan", "--day", "2026-01-01")}
        self.assertEqual(set(first.values()), {1, 2})
        self.assertTrue(
            all(first[r["account"]] != r["motion"] for r in self.call("plan", "--day", "2026-01-02"))
        )
        self.call("manage", "pause", "account", 2)
        self.assertEqual(len(self.call("plan", "--day", "2026-01-03")), 99)

    def test_reference_and_motion_reuse(self):
        reused = self.call("motion", self.file, "--label", "同内容新名字", "--authorized")
        self.assertTrue(reused["reused"])
        self.call("plan", "--count", 2)
        self.stage()
        with self.assertRaisesRegex(ValueError, "底图已经使用"):
            self.stage(2)
        self.assertNotIn("?", self.call("source", "https://example.org/12?secret=123")["url"])

    def test_select_mode_holds_for_exact_image(self):
        self.call("plan", "--mode", "select")
        j = self.stage()
        self.assertEqual(j["state"], "selecting")
        with self.assertRaises(ValueError):
            self.call("manual", 1, "--file", self.file, "--authorized")
        with self.assertRaises(ValueError):
            self.call("choose", 1, "--sha", "1" * 64)
        self.assertEqual(self.call("choose", 1, "--sha", j["image_sha"])["state"], "ready")

    def test_frozen_quote_and_budget(self):
        q = self.quoted()
        with self.assertRaisesRegex(ValueError, "预算"):
            self.submit(q, "5.99")
        self.assertFalse(self.call("status", q))
        path = self.call("show", 1)["job"]["folder"]
        (self.home / path / "image.jpg").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "底图"):
            self.submit(q)
        self.upload.assert_not_called()

    def test_revoked(self):
        q = self.quoted()
        self.call("manage", "revoke", "motion", 1)
        with self.assertRaisesRegex(ValueError, "撤回"):
            self.submit(q)
        self.upload.assert_not_called()

    def test_concurrent_claim(self):
        q = self.quoted()
        barrier = threading.Barrier(2)
        self.upload.side_effect = lambda *args: barrier.wait(timeout=10)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.submit, [q, q]))
        self.assertEqual(sum(len(r["submitted"]) for r in results), 1)
        self.create.assert_called_once()

    def test_uncertain_submission(self):
        q = self.quoted()
        self.create.side_effect = TimeoutError("do-not-log")
        with self.assertRaisesRegex(RuntimeError, "回执不明"):
            self.submit(q)
        for _ in range(3):
            self.assertFalse(self.submit(q)["submitted"])
        self.create.assert_called_once()
        self.assertEqual(self.call("cancel", q)["released"], [])
        self.call("resolve", 1, "--remote", "original", "--confirmed")
        self.assertEqual(self.call("poll", 1)["remote_status"], "pending")
        self.poll.assert_called_once_with("wan", {}, "original")

    def test_download_recovery_and_settlement(self):
        q = self.quoted()
        self.submit(q)
        self.poll.return_value = {
            "status": "succeeded",
            "url": "https://example.invalid/result?private",
        }
        self.download.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.call("poll", 1)
        self.assertEqual(self.call("show", 1)["job"]["state"], "download")
        self.download.side_effect = lambda url, out: out.write_bytes(b"file")
        self.call("poll", 1)
        self.assertNotIn("private", str(self.call("show", 1)))
        self.create.assert_called_once()
        for _ in range(2):
            self.call("settle", 1, "--cost", "5.90", "--currency", "CNY")
        self.assertEqual(self.call("status", q)[0]["actual"], 590)

    def test_batch_cancel_and_resume(self):
        self.call("plan", "--count", 2)
        self.stage()
        self.image.write_bytes(b"scene 2")
        self.stage(2)
        q = self.call("quote", 1, 2, "--provider", "kling", "--cost", "4", "7", "--currency", "CNY")
        self.assertEqual(q["total"], "11.00")
        self.submit(q["quote"], 11)
        self.assertEqual(self.call("cancel", q["quote"])["released"], [2])
        self.assertEqual(self.call("show", 2)["job"]["state"], "ready")
        self.assertFalse(self.submit(q["quote"], 11)["submitted"])
        self.create.assert_called_once()

    def test_changed_render_and_rework(self):
        self.call("plan")
        self.stage()
        self.call("manual", 1, "--file", self.file, "--authorized")

        def finish():
            return self.call("finish", 1, "--title", "标题", "--body", "内容", "--tags", "#标签")

        def approve(v):
            return self.call("review", 1, "--version", v, "--verdict", "approved", "--note", "通过")

        first = finish()
        (self.home / first["folder"] / "copy.txt").write_text("changed")
        with self.assertRaises(ValueError):
            approve(1)
        finish()
        with self.assertRaises(ValueError):
            approve(1)
        delivery = self.home / approve(2)["delivery"]
        self.assertEqual(
            sorted(f.name for f in delivery.iterdir()),
            ["copy.txt", "cover.jpg", "manifest.json", "video.mp4"],
        )
        second = self.call("redo", 1, "--change", "motion", "--reason", "改动作")
        self.assertEqual(second["motion"], 2)
        self.assertEqual(self.call("plan")[0]["id"], second["id"])
        self.assertTrue(delivery.exists())
        self.create.assert_not_called()

    def test_block_unknown_before_uploading_next(self):
        self.call("plan", "--count", 2)
        self.stage()
        self.image.write_bytes(b"another scene")
        self.stage(2)
        q = self.call("quote", 1, 2, "--provider", "v9", "--cost", 3, "--currency", "CNY")
        self.create.side_effect = TimeoutError()
        with self.assertRaises(RuntimeError):
            self.submit(q["quote"])
        with self.assertRaisesRegex(ValueError, "核对"):
            self.submit(q["quote"])
        self.upload.assert_called_once()
        self.create.assert_called_once()

    def test_revoked_shared_image_and_preflight_replacement(self):
        self.call("plan")
        self.stage()
        self.call("manage", "revoke", "motion", 1)
        self.call("redo", 1, "--change", "motion", "--reason", "改用另一段")
        self.assertEqual(self.call("show", 1)["job"]["state"], "superseded")
        self.image.write_bytes(b"new scene")
        self.stage(2)
        self.call("manual", 2, "--file", self.file, "--authorized")
        self.call("redo", 2, "--change", "generation", "--reason", "同图重做")
        self.call("manage", "revoke", "job", 2)
        with self.assertRaisesRegex(ValueError, "撤回"):
            self.call("quote", 3, "--provider", "wan", "--currency", "CNY", "--cost", 6)

    def test_cover_only_keeps_settings_and_does_not_encode(self):
        self.call("plan")
        self.stage()
        self.call("manual", 1, "--file", self.file, "--authorized")
        first = self.call(
            "finish",
            1,
            "--title",
            "舞",
            "--body",
            "早上",
            "--tags",
            "#花店",
            "--profile",
            "1080p",
            "--effects",
            "none",
            "--at",
            0.5,
        )
        second = self.call("finish", 1, "--at", 2.8)
        media.render.assert_called_once()
        stored = self.call("show", 1)["renders"][-1]["settings"]
        self.assertEqual((stored["profile"], stored["effects"], stored["at"]), ("1080p", "none", 2.8))
        for file in ["video.mp4", "copy.txt"]:
            self.assertEqual(
                (self.home / first["folder"] / file).read_bytes(),
                (self.home / second["folder"] / file).read_bytes(),
            )
