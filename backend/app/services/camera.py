"""模拟抓拍摄像头：用 OpenCV/PIL 合成「车辆 + 车牌」场景图，供无人值守终端演示。

真实部署时把 render() 换成 RTSP/RTMP 抽帧即可，后续链路完全一致。

合成内容（从底到顶）：沥青路面（渐变 + 噪点 + 车道线）→ 车体与车窗 → 尾灯/保险杠
→ 车牌（按底色渲染）→ 全局透视扰动 → 高斯模糊 → 暗角。

这样做的目的：让演示不依赖任何真实图片素材，且车牌内容、颜色、拍摄角度都可控，
便于在无相机、无网络的环境下完整跑通「抓拍 → 识别 → 计费」链路。
"""
from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

_FONT_CANDIDATES = [
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/msyhbd.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/System/Library/Fonts/PingFang.ttc",
]

PLATE_COLORS = {
    "BLUE": (28, 74, 168),
    "GREEN": (30, 140, 86),
    "YELLOW": (238, 186, 32),
    "WHITE": (232, 236, 238),
}


def _load_font(size: int):
    """按候选路径顺序找一个可用字体并返回指定字号的字体对象。

    跨平台兼容：Windows 优先黑体/微软雅黑，Linux 用文泉驿/AR PL，macOS 用苹方；
    全部不可用（或字体文件损坏）时退化为 PIL 内置默认字体 ——
    能保证程序不崩，但中文会渲染成方块，因此只在极端环境下才走到这一步。
    """
    for path in _FONT_CANDIDATES:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _render_plate(plate_no: str, color: str = "BLUE", width: int = 440) -> np.ndarray:
    """按国内车牌样式渲染一张车牌图（BGR ndarray，默认 440×140）。

    参数：
    - plate_no：车牌字符串（不做校验，调用方保证合法性）；
    - color：底色，取 PLATE_COLORS 中的键（BLUE/GREEN/YELLOW/WHITE）；
    - width：输出宽度，高度固定 140，保持 440:140 的标准比例。

    版式还原：前两位（省份简称 + 城市字母）用大字号，中间画分隔圆点，
    后段（字母数字）字号略小 —— 这与真实车牌一致，也让模板 OCR 更容易切分字符。
    前景色按底色取反（黄/白牌用深色字，其余用白字），保证对比度足够。
    """
    height = 140
    bg = PLATE_COLORS.get(color, PLATE_COLORS["BLUE"])
    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)
    fg = (24, 24, 24) if color in ("YELLOW", "WHITE") else (255, 255, 255)
    # 边框
    draw.rectangle([2, 2, width - 3, height - 3], outline=fg, width=3)
    # 分隔点（第二个字符后）
    font = _load_font(84)
    chars = list(plate_no)
    if len(chars) >= 2:
        head = "".join(chars[:2])
        tail = "".join(chars[2:])
        head_w = draw.textlength(head, font=font)
        tail_font = _load_font(80)
        tail_w = draw.textlength(tail, font=tail_font)
        gap = 14
        total = head_w + gap + tail_w
        start_x = (width - total) / 2
        draw.text((start_x, 18), head, font=font, fill=fg)
        dot_x = start_x + head_w + gap / 2
        draw.ellipse([dot_x - 4, height / 2 - 4, dot_x + 4, height / 2 + 4], fill=fg)
        draw.text((start_x + head_w + gap, 20), tail, font=tail_font, fill=fg)
    else:
        draw.text((20, 20), plate_no, font=font, fill=fg)
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def _rounded_rect(img: np.ndarray, p1, p2, color, radius: int = 18, thickness: int = -1) -> None:
    """用矩形 + 四角圆近似圆角矩形。

    实现方式：两个交叉的实心/描边矩形铺出直边部分，四个圆补齐圆角。
    OpenCV 没有原生圆角矩形，这种拼法比逐个像素处理高效得多，
    用于把车体画得柔和一些（纯直角矩形看起来像色块，不像车）。
    thickness=-1 表示填充，否则按线宽描边。
    """
    x1, y1 = p1
    x2, y2 = p2
    cv2.rectangle(img, (x1 + radius, y1), (x2 - radius, y2), color, thickness)
    cv2.rectangle(img, (x1, y1 + radius), (x2, y2 - radius), color, thickness)
    cv2.circle(img, (x1 + radius, y1 + radius), radius, color, thickness)
    cv2.circle(img, (x2 - radius, y1 + radius), radius, color, thickness)
    cv2.circle(img, (x1 + radius, y2 - radius), radius, color, thickness)
    cv2.circle(img, (x2 - radius, y2 - radius), radius, color, thickness)


def render(plate_no: str, *, plate_color: str = "BLUE", angle: str = "rear", seed: Optional[int] = None) -> np.ndarray:
    """合成一张 1280x720 的抓拍图，模拟枪机视角的车尾/车头车牌。

    参数：
    - plate_no：要绘制的车牌内容；
    - plate_color：车牌底色（决定前景字色）；
    - angle：rear（车尾）/ 其他（车头），影响透视扰动的强度（车头视角畸变更大）；
    - seed：随机种子。传固定值可复现同一张图，便于调试与回归测试；
      不传则每次车身颜色、位置、透视都略有不同，模拟真实抓拍差异。

    合成步骤：
    1) 路面：深灰底 + 纵向亮度渐变 + 高斯噪点 + 一条车道线；
    2) 车体：圆角矩形车身 + 深色车窗 + 两个尾灯 + 保险杠；
    3) 车牌：调用 _render_plate 渲染后缩放贴到车尾，并加一圈深色边框；
    4) 透视：对整图做小幅四点透视变换，模拟相机安装角度带来的轻微倾斜；
    5) 后处理：3×3 高斯模糊（模拟对焦/压缩损失）+ 椭圆暗角（模拟镜头渐晕）。

    返回 BGR 图像（OpenCV 原生顺序），可直接交给 vision.analyze 识别。
    """
    rng = random.Random(seed)
    w, h = 1280, 720
    # 沥青路面：渐变 + 噪点 + 车道线
    base = np.zeros((h, w, 3), np.uint8)
    base[:, :] = (72, 74, 78)
    grad = np.linspace(0, 28, h).reshape(-1, 1, 1)
    base = np.clip(base.astype(np.int16) + grad, 0, 255).astype(np.uint8)
    noise = np.random.default_rng(rng.randint(0, 10_000)).normal(0, 6, (h, w, 1))
    base = np.clip(base + noise, 0, 255).astype(np.uint8)
    cv2.line(base, (0, 640), (w, 560), (238, 238, 238), 8, cv2.LINE_AA)

    car_w, car_h = 760, 300
    cx = w // 2 + rng.randint(-60, 60)
    top = 300 + rng.randint(-30, 30)
    left = cx - car_w // 2
    body_color = (52, 55, 60) if rng.random() > 0.5 else (120, 122, 126)

    # 车体与车窗
    _rounded_rect(base, (left, top), (left + car_w, top + car_h), body_color, radius=42)
    cv2.rectangle(base, (left + 60, top - 90), (left + car_w - 60, top + 20), (40, 44, 50), -1)
    cv2.rectangle(base, (left + 76, top - 76), (left + car_w - 76, top + 6), (28, 34, 44), -1)
    # 尾灯
    for lx in (left + 30, left + car_w - 130):
        cv2.rectangle(base, (lx, top + 60), (lx + 100, top + 110), (26, 28, 158), -1)
        cv2.rectangle(base, (lx + 10, top + 70), (lx + 90, top + 100), (60, 70, 210), -1)
    # 保险杠
    cv2.rectangle(base, (left + 20, top + car_h - 70), (left + car_w - 20, top + car_h - 20), (36, 38, 42), -1)

    # 车牌
    plate = _render_plate(plate_no, plate_color)
    target_w = 260
    target_h = int(target_w * 140 / 440)
    plate_small = cv2.resize(plate, (target_w, target_h), interpolation=cv2.INTER_AREA)
    px = cx - target_w // 2 + rng.randint(-8, 8)
    py = top + car_h - 132
    region = base[py : py + target_h, px : px + target_w]
    if region.shape[:2] == plate_small.shape[:2]:
        base[py : py + target_h, px : px + target_w] = plate_small
    cv2.rectangle(base, (px - 6, py - 6), (px + target_w + 6, py + target_h + 6), (20, 20, 22), 3)

    # 透视扰动，模拟安装角度
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    jitter = 18 if angle == "rear" else 26
    dst = np.float32(
        [
            [rng.randint(0, jitter), rng.randint(0, jitter // 2)],
            [w - rng.randint(0, jitter), rng.randint(0, jitter // 2)],
            [w - rng.randint(0, jitter // 2), h - rng.randint(0, jitter)],
            [rng.randint(0, jitter // 2), h - rng.randint(0, jitter)],
        ]
    )
    matrix = cv2.getPerspectiveTransform(src, dst)
    frame = cv2.warpPerspective(base, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)
    frame = cv2.GaussianBlur(frame, (3, 3), 0)

    # 暗角 + 时间戳水印（不使用中文字形，避免 putText 乱码）
    mask = np.zeros((h, w), np.uint8)
    cv2.ellipse(mask, (w // 2, h // 2), (int(w * 0.72), int(h * 0.72)), 0, 0, 360, 255, -1)
    mask = cv2.GaussianBlur(mask, (151, 151), 0)
    vignette = (0.55 + 0.45 * (mask.astype(np.float32) / 255.0))[..., None]
    frame = np.clip(frame.astype(np.float32) * vignette, 0, 255).astype(np.uint8)
    return frame


def render_bytes(plate_no: str, *, plate_color: str = "BLUE", angle: str = "rear", seed: Optional[int] = None) -> bytes:
    """render 的字节版：直接返回 JPEG 数据，省去调用方自行编码。

    用途：仿真接口需要把合成图当作「上传的抓拍文件」走完整识别链路，
    因此必须拿到与真实上传一致的字节流（而不是 ndarray）。
    质量固定 90：演示用图需要足够清晰以便识别，同时体积可控。
    编码失败抛 RuntimeError（正常不会发生，属防御性处理）。
    """
    frame = render(plate_no, plate_color=plate_color, angle=angle, seed=seed)
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    if not ok:
        raise RuntimeError("合成抓拍图失败")
    return buf.tobytes()