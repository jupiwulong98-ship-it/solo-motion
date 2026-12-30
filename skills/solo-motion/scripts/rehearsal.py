"""用本地测试图案走通真实命令。临时项目不接触任何已有账号。"""

from pathlib import Path
from tempfile import TemporaryDirectory

import media
from store import digest, require


def demo():
    from motion import execute

    with TemporaryDirectory(prefix="solo-motion ") as tmp:
        home = Path(tmp) / "动作 演练"

        def cli(*parts):
            return execute(["--home", str(home), *map(str, parts)])

        cli("init")
        video, ref = home / "测试条.mp4", home / "人物占位.jpg"
        media._run(
            "ffmpeg",
            "-nostdin",
            "-n",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=360x640:rate=30:duration=3",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            video,
        )
        media.cover(video, ref, 0.7)
        cli(
            "account",
            "--name",
            "样例",
            "--role",
            "合成测试",
            "--traits",
            "色块",
            "--image",
            ref,
            "--authorized",
        )
        cli("motion", video, "--seconds", 3, "--label", "测试条", "--authorized")
        task = cli("plan", "--mode", "select")[0]["id"]
        require(cli("plan")[0]["id"] == task, "排产重复")
        j = cli("stage", task, "--image", ref, "--scene", "演练", "--authorized")
        cli("choose", task, "--sha", j["image_sha"])
        cli("manual", task, "--file", video, "--authorized")
        r = cli("finish", task, "--title", "演练", "--body", "测试图案", "--tags", "#测试")
        require(not (home / "deliveries").exists(), "未审核文件进入交付")
        delivery = cli(
            "review", task, "--version", r["version"], "--verdict", "approved", "--note", "离线模拟"
        )
        folder = home / delivery["delivery"]
        require(
            digest(folder / "video.mp4") == digest(home / r["folder"] / "video.mp4"), "交付文件校验失败"
        )
        return {
            "demo": "passed",
            "generated_by_model": False,
            "cloud_calls": 0,
            "media": r["media"],
            "files": sorted(x.name for x in folder.iterdir()),
        }
