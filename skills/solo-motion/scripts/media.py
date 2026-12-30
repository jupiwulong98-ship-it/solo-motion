"""本地媒体处理。只接受单个普通文件，所有导出均保留原件。"""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path


class MediaError(RuntimeError):
    pass


def _run(tool, *args, timeout=900):
    exe = shutil.which(tool)
    if not exe:
        raise MediaError(f"找不到 {tool}，请检查安装和 PATH。")
    # 不回显命令、原始错误或媒体标签，避免把本地路径、标题等带进日志。
    env = os.environ.copy()
    for name in ("FFREPORT", "RUNNINGHUB_API_KEY", "DASHSCOPE_API_KEY"):
        env.pop(name, None)
    try:
        result = subprocess.run(
            [exe, "-hide_banner", "-v", "error", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            env=env,
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise MediaError(f"{tool} 已超时，未完成处理。") from None
    except (OSError, subprocess.CalledProcessError):
        raise MediaError(f"{tool} 执行失败，请检查文件、媒体格式、编码器或磁盘空间。") from None
    return result.stdout.decode("utf-8", errors="replace")


def doctor() -> dict:
    result = {}
    missing = []
    for tool in ("ffmpeg", "ffprobe"):
        try:
            result[tool] = _run(tool, "-version", timeout=10).splitlines()[0]
        except (MediaError, IndexError):
            missing.append(tool)
    if "ffmpeg" not in missing:
        for flag, needed in [
            ("-encoders", "libx264 mjpeg"),
            ("-filters", "scale pad setsar fps tile unsharp eq vignette"),
        ]:
            try:
                names = {
                    line.split()[1]
                    for line in _run("ffmpeg", flag, timeout=10).splitlines()
                    if len(line.split()) > 1
                }
                missing.extend(item for item in needed.split() if item not in names)
            except MediaError:
                missing.append(flag)
    return {**result, "missing": missing, "ok": not missing}


def _local(path):
    text = os.fspath(path)
    if text.startswith(("//", "\\\\")) or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]+:", text):
        raise MediaError("只接受本地文件路径，不接受网址或共享路径。")
    return Path(path).expanduser().absolute()


def _input(path):
    src = _local(path)
    if not src.is_file():
        raise MediaError("找不到本地媒体文件。")
    try:
        with src.open("rb") as stream:
            head = stream.read(12)
    except OSError:
        raise MediaError("无法读取本地媒体文件。") from None

    # 按文件内容选解复用器，避免把伪装的播放列表或文件名中的 % 当作额外输入。
    if head.startswith(b"\xff\xd8\xff"):
        fmt = "jpeg_pipe"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        fmt = "png_pipe"
    elif head.startswith(b"BM"):
        fmt = "bmp_pipe"
    elif head[:4] == b"RIFF" and head[8:] == b"WEBP":
        fmt = "webp_pipe"
    elif head[:4] == b"RIFF" and head[8:] == b"AVI ":
        fmt = "avi"
    elif head.startswith(b"\x1aE\xdf\xa3"):
        fmt = "matroska"
    elif head[4:8] in (b"ftyp", b"free", b"wide", b"mdat", b"moov", b"skip"):
        fmt = "mov"
    else:
        raise MediaError("不支持此文件，请使用 JPG/PNG/BMP/WebP 或 MP4/MOV/AVI/MKV/WebM。")
    return ["-protocol_whitelist", "file", "-f", fmt, "-i", src], fmt.endswith("_pipe")


def probe(path: Path) -> dict:
    args, image = _input(path)
    fields = (
        "stream=codec_name,codec_type,width,height,duration,avg_frame_rate,r_frame_rate,"
        "pix_fmt,sample_aspect_ratio:stream_disposition=attached_pic:stream_side_data=rotation:"
        "stream_tags=rotate:format=duration"
    )
    if image:
        fields += ":frame=width,height:frame_side_data=rotation:frame_tags=Orientation"
        args = ["-read_intervals", "%+#1", "-show_frames", *args]
    raw = _run("ffprobe", "-of", "json", "-show_entries", fields, *args, timeout=45)
    try:
        info = json.loads(raw)
        streams = info["streams"]
        v = next(
            s
            for s in streams
            if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
        )
        frame = info["frames"][0] if image else v
        rotation = next(
            (item["rotation"] for item in frame.get("side_data_list", []) if "rotation" in item),
            v.get("tags", {}).get("rotate", 0),
        )
        width, height = int(v["width"]), int(v["height"])
        if int(rotation) % 180 == 90:
            width, height = height, width
        fps, duration = 0.0, 0.0
        if not image:
            rate = v.get("avg_frame_rate", "0/0")
            fps = float(Fraction(v["r_frame_rate"] if rate in ("0/0", "0/1") else rate))
            duration = float(v.get("duration") or info["format"]["duration"])
            if not math.isfinite(duration) or duration <= 0 or not math.isfinite(fps) or fps <= 0:
                raise ValueError
        if min(width, height) <= 0:
            raise ValueError
        return {
            "kind": "image" if image else "video",
            "width": width,
            "height": height,
            "duration": duration,
            "fps": fps,
            "audio": any(s["codec_type"] == "audio" for s in streams),
            "codec": v["codec_name"],
            "pix_fmt": v.get("pix_fmt"),
            "rotation": int(rotation),
            "sar": v.get("sample_aspect_ratio"),
        }
    except (KeyError, IndexError, StopIteration, ValueError, TypeError, ZeroDivisionError):
        raise MediaError("没有可用的图像或视频轨道，或媒体时间信息无效。") from None


def _video(path):
    meta = probe(path)
    if meta["kind"] != "video":
        raise MediaError("需要一段可解码的视频。")
    return meta


def _ffmpeg(src, *args):
    inputs, _ = _input(src)
    return _run(
        "ffmpeg",
        "-nostdin",
        "-n",
        "-xerror",
        *inputs,
        "-map",
        "0:V:0",
        "-an",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        *args,
    )


def check_video(path: Path) -> dict:
    meta = _video(path)
    progress = _ffmpeg(path, "-progress", "pipe:1", "-fps_mode", "passthrough", "-f", "null", "-")
    frames = re.findall(r"(?m)^frame=\s*(\d+)", progress)
    times = re.findall(r"(?m)^out_time_us=(\d+)", progress)
    if not frames or not int(frames[-1]) or not times:
        raise MediaError("没有完整的视频帧。")
    # 有些截断的 MP4 仍可读取文件头，须同时检查解码末尾时间。
    if int(times[-1]) / 1e6 + max(0.1, 2 / meta["fps"]) < meta["duration"]:
        raise MediaError("解码时长明显短于文件声明，请先恢复原片。")
    return {**meta, "frames": int(frames[-1])}


@contextmanager
def _output(dest, suffix):
    dest = _local(dest)
    if os.path.lexists(dest):
        raise MediaError("目标已存在，请选择新版本。")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".motion-", dir=dest.parent) as directory:
            tmp = Path(directory) / ("output" + suffix)
            yield tmp
            # 只发布已校验的临时文件。Windows rename 与 POSIX link 都不会替换已有目标。
            if os.name == "nt":
                tmp.rename(dest)
            else:
                os.link(tmp, dest)
    except FileExistsError:
        raise MediaError("目标已存在，请选择新版本。") from None
    except OSError:
        raise MediaError("无法保存成品，请检查本地磁盘、目录权限与文件系统。") from None


def _fit(w, h):
    # FFmpeg 默认先按方向元数据旋转。依据显示比例而非像素尺寸缩放，留黑边保留手脚。
    return (
        f"scale=w='max(2,round(min({w},{h}*dar)/2)*2)':"
        f"h='max(2,round(min({h},{w}/dar)/2)*2)':flags=lanczos,setsar=1,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black"
    )


def _jpeg(source, dest, vf, at=None):
    with _output(dest, ".jpg") as tmp:
        seek = [] if at is None else ["-ss", f"{at:.6f}"]
        _ffmpeg(
            source,
            *seek,
            "-vf",
            vf,
            "-frames:v",
            "1",
            "-q:v",
            "2",
            "-c:v",
            "mjpeg",
            "-update",
            "1",
            tmp,
        )
        if not tmp.is_file() or probe(tmp)["codec"] != "mjpeg":
            raise MediaError("未提取到有效的 JPEG 图像。")
        if tmp.stat().st_size > 5_000_000:
            raise MediaError("图片超过 5 MB，请减少画面噪点。")


def prepare_image(source: Path, dest: Path) -> None:
    if probe(source)["kind"] != "image":
        raise MediaError("底图必须为静态图片。")
    _jpeg(source, dest, _fit(1080, 1920))


def _encode(source, dest, size, seconds, effects, seek=()):
    w, h = size
    vf = "fps=30," + _fit(w, h)
    if effects == "natural":
        vf += ",eq=contrast=1.025:saturation=1.025,unsharp=5:5:0.25:3:3:0,vignette=PI/12"
    elif effects != "none":
        raise MediaError("请选择 natural 或 none。")
    with _output(dest, ".mp4") as tmp:
        _ffmpeg(
            source,
            *seek,
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            tmp,
        )
        result = check_video(tmp)
        if (
            result["audio"]
            or (result["width"], result["height"]) != size
            or result["fps"] != 30
            or abs(result["duration"] - seconds) > 0.05
            or abs(result["frames"] - seconds * 30) > 1.5
        ):
            raise MediaError("导出时长、分辨率、帧率或静音检查失败。")
    return result


def prepare_motion(source: Path, dest: Path, start: float, seconds: float) -> None:
    if not math.isfinite(start) or start < 0 or not 2 <= seconds <= 30:
        raise MediaError("开始时间不得小于 0，动作选段应为 2～30 秒。")
    if start + seconds > _video(source)["duration"] + 0.001:
        raise MediaError("动作选段超出视频时长，请调整起点或时长。")
    _encode(source, dest, (720, 1280), seconds, "none", ("-ss", f"{start:.6f}", "-t", f"{seconds:.6f}"))


def render(source: Path, dest: Path, profile: str = "2k", effects: str = "natural") -> dict:
    sizes = {"2k": (1440, 2560), "1080p": (1080, 1920)}
    if profile not in sizes:
        raise MediaError("请选择 2k 或 1080p。")
    return _encode(source, dest, sizes[profile], _video(source)["duration"], effects)


def cover(source: Path, dest: Path, at: float | None = None) -> None:
    meta = _video(source)
    if at is None:
        at = meta["duration"] / 2
    if not 0 <= at < meta["duration"]:
        raise MediaError("封面时间超出视频范围。")
    _jpeg(source, dest, _fit(1080, 1920), min(at, max(0, meta["duration"] - 1 / meta["fps"])))


def preview(source: Path, dest: Path) -> None:
    duration = _video(source)["duration"]
    _jpeg(source, dest, f"fps=8/{duration}," + _fit(270, 480) + ",tile=4x2:nb_frames=8")
