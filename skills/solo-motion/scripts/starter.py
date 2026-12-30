"""离线绘制跟练草图。只写本地 MP4，不登记动作或发起模型任务。"""

import math
import os
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path

import media

_GUIDES = {"side-step": "侧并步摆臂", "march": "原地踏步举手", "cross-tap": "交叉点步"}
_SCALE = 3
_WIDTH, _HEIGHT = 360 * _SCALE, 640 * _SCALE
_FLOOR = 555
# FFmpeg pal8 每帧末尾附 256 个原生字节序的 ARGB 调色板项。
_COLORS = (0xFAF8F1, 0xDCDCCF, 0x1A2940, 0x34579A, 0x00867D, 0xFFFFFF)
_PALETTE = b"".join((0xFF000000 | c).to_bytes(4, "little") for c in _COLORS).ljust(1024, b"\0")


def _step(beat):
    """每拍只移动一只脚。两端速度为零，落地后保持位置。"""
    u = min(1.0, max(0.0, (beat - 0.08) / 0.84))
    return (1 - math.cos(math.pi * u)) / 2, math.sin(math.pi * u) ** 2


def _pose(kind, frame):
    beat = (frame % 60) / 15
    wave = math.sin(math.pi * beat / 2)
    bob = math.sin(math.pi * beat) ** 2
    if kind == "side-step":
        x = 180 - 51 * math.cos(math.pi * beat / 2)
        lean = 7 * wave
    elif kind == "march":
        x = 180 + 12 * math.sin(math.pi * beat)
        lean = (x - 180) / 3
    else:
        x = 180 + 25 * wave**3
        lean = -7 * wave
    y = 371 - 6 * bob
    waist, neck = (x, y), (x + lean, y - 133)
    legs, arms = [], []
    for side in (-1, 1):
        hip = (x + side * 18, y)
        shoulder = (neck[0] + side * 41, neck[1] + side * lean * 0.5)
        if kind == "side-step":
            out, up = _step(beat - (1 if side < 0 else 0))
            back, down = _step(beat - (2 if side < 0 else 3))
            ankle = (129 + 22 * side + 102 * (out - back), _FLOOR - 23 * (up + down))
            upper, lower = 0.34 - 0.68 * side * wave, -0.27 - 1.02 * side * wave
        elif kind == "march":
            phase = side * math.sin(math.pi * beat)
            lift, reach = max(0, -phase) ** 2, (1 + phase) / 2
            ankle = (180 + side * (31 - 14 * lift), _FLOOR - 61 * lift)
            upper, lower = 0.43 + 2.13 * reach, 0.60 + 2.96 * reach
        else:
            local = beat - (0 if side < 0 else 2)
            out, up = _step(local)
            back, down = _step(local - 1)
            ankle = (180 + side * (34 - 95 * (out - back)), _FLOOR - 27 * (up + down))
            spread = wave**2
            upper, lower = 0.68 + 0.59 * spread, -2.16 - 1.94 * spread

        # 双腿从正面看会有透视缩短。膝盖向外的偏移受两节腿长限制。
        dx, dy = ankle[0] - hip[0], ankle[1] - hip[1]
        distance = math.hypot(dx, dy)
        bend = 0.34 * side * math.sqrt(max(0, 99**2 - (distance / 2) ** 2))
        knee = (hip[0] + dx / 2 + bend * dy / distance, hip[1] + dy / 2 - bend * dx / distance)
        toe = (ankle[0] + 17 * side, ankle[1] + 6)
        legs.append((hip, knee, ankle, toe))
        elbow = (shoulder[0] + side * 61 * math.sin(upper), shoulder[1] + 61 * math.cos(upper))
        hand = (elbow[0] + side * 54 * math.sin(lower), elbow[1] + 54 * math.cos(lower))
        arms.append((shoulder, elbow, hand))
    return waist, neck, legs, arms


@lru_cache(maxsize=32)
def _disk(radius, color):
    rows = []
    for dy in range(-radius, radius + 1):
        dx = math.isqrt(radius * radius - dy * dy)
        rows.append((dy * _WIDTH - dx, bytes([color]) * (2 * dx + 1)))
    return rows


def _frame(kind, frame):
    pixels = bytearray(_WIDTH * _HEIGHT)

    def dot(point, radius, color):
        pos = round(point[1] * _SCALE) * _WIDTH + round(point[0] * _SCALE)
        for offset, row in _disk(round(radius * _SCALE), color):
            start = pos + offset
            pixels[start : start + len(row)] = row

    def line(a, b, radius, color):
        # 沿线段的长轴逐行或逐列填充，圆形端点使关节平滑衔接。
        dx, dy = b[0] - a[0], b[1] - a[1]
        vertical = abs(dy) > abs(dx)
        if dx or dy:
            slope = dx / dy if vertical else dy / dx
            width = round(radius * _SCALE * math.hypot(1, slope))
            row = bytes([color]) * (2 * width + 1)
            origin, end = (a[1], b[1]) if vertical else (a[0], b[0])
            base = a[0] if vertical else a[1]
            for i in range(round(min(origin, end) * _SCALE), round(max(origin, end) * _SCALE)):
                j = round(base * _SCALE + (i - origin * _SCALE) * slope)
                if vertical:
                    start = i * _WIDTH + j - width
                    pixels[start : start + len(row)] = row
                else:
                    start = (j - width) * _WIDTH + i
                    pixels[start : start + len(row) * _WIDTH : _WIDTH] = row
        dot(a, radius, color)
        dot(b, radius, color)

    waist, neck, legs, arms = _pose(kind, frame)
    line((38, 571), (322, 571), 1, 1)
    # 交叉时总让迈出的那条腿在前。
    order = (1, 0) if kind == "cross-tap" and frame % 60 < 30 else (0, 1)
    for i in order:
        hip, knee, ankle, toe = legs[i]
        line(hip, knee, 8, i + 3)
        line(knee, ankle, 7, i + 3)
        line(ankle, toe, 8, i + 3)
        dot(knee, 3, 5)
    line(legs[0][0], legs[1][0], 9, 2)
    line(waist, (neck[0], neck[1] - 25), 9, 2)
    line(arms[0][0], arms[1][0], 8, 2)
    dot((neck[0], neck[1] - 45), 29, 2)
    for i, (shoulder, elbow, hand) in enumerate(arms):
        line(shoulder, elbow, 7, i + 3)
        line(elbow, hand, 6, i + 3)
        dot(hand, 9, i + 3)
        dot(elbow, 3, 5)
    return pixels


def _encode(kind, tmp):
    # 只绘制一个完整的两秒周期。FFmpeg 缩放一次后在内存中循环五次。
    raw = tmp.with_suffix(".raw")
    with raw.open("xb") as stream:
        for frame in range(60):
            stream.write(_frame(kind, frame))
            stream.write(_PALETTE)
    media._run(
        "ffmpeg",
        "-nostdin",
        "-n",
        "-xerror",
        "-f",
        "rawvideo",
        "-pixel_format",
        "pal8",
        "-video_size",
        f"{_WIDTH}x{_HEIGHT}",
        "-framerate",
        "30",
        "-i",
        raw,
        "-an",
        "-vf",
        "scale=720:1280:flags=lanczos,format=yuv420p,loop=loop=4:size=60:start=0,settb=1/30,setpts=N",
        "-r",
        "30",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "17",
        "-movflags",
        "+faststart",
        tmp,
    )
    raw.unlink()
    info = media.check_video(tmp)
    if (
        info["audio"]
        or info["frames"] != 300
        or info["fps"] != 30
        or info["duration"] != 10
        or (info["width"], info["height"]) != (720, 1280)
    ):
        raise media.MediaError("动作草图的视频规格校验失败。")


def make(folder: Path) -> list[dict]:
    """全部生成并验证后再交付。同名目标已存在时不覆盖。"""
    folder = media._local(folder)
    files = {name: folder / f"{name}.mp4" for name in _GUIDES}
    if any(os.path.lexists(path) for path in files.values()):
        raise media.MediaError("目标已存在，请选择其他目录。")
    with ExitStack() as stack:
        for name, path in files.items():
            tmp = stack.enter_context(media._output(path, ".mp4"))
            _encode(name, tmp)
    return [{"label": _GUIDES[name], "file": str(path)} for name, path in files.items()]
