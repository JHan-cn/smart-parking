"""车牌视觉流水线（图像处理核心）。

处理链：解码 → 灰度 → Sobel 边缘 → 形态学增强 → 候选区域定位 → 透视校正
        → 字符识别（深度学习 / 模板匹配兜底）→ 车牌底色判别 → 标注输出

识别引擎优先使用 HyperLPR3（ONNX 检测 + 字符识别），模型随项目内置、可离线运行；
若模型缺失则退化为 OpenCV 经典流水线 + 模板匹配 OCR，保证功能不中断。
"""
from __future__ import annotations

import logging
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import List, Optional

# HyperLPR3 在 Windows 下用 HOMEPATH 拼模型目录（HOMEPATH 无盘符会串到当前盘），
# 因此必须在导入前指向项目内置模型目录，保证任何工作目录下都能离线加载。
os.environ["HOMEPATH"] = str(Path(__file__).resolve().parents[2] / "models")

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app.core.config import settings  # noqa: E402

logger = logging.getLogger(__name__)

PLATE_PATTERN = re.compile(
    r"^[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼使领][A-Z][A-Z0-9]{4,6}$"
)
PROVINCES = "京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼"
CHAR_POOL = PROVINCES + "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


@dataclass
class PlateCandidate:
    plate_no: str
    confidence: float
    bbox: tuple[int, int, int, int]
    plate_color: str = "BLUE"


@dataclass
class VisionResult:
    plate_no: str
    confidence: float
    plate_color: str
    bbox: tuple[int, int, int, int]
    engine: str
    candidates: List[PlateCandidate] = field(default_factory=list)
    annotated: Optional[np.ndarray] = None
    crop: Optional[np.ndarray] = None
    debug_images: dict[str, str] = field(default_factory=dict)


def decode_image(data: bytes) -> np.ndarray:
    arr = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("图片无法解码，请上传 jpg/png 格式")
    return img


def encode_jpg(img: np.ndarray, quality: int = 88) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise ValueError("图片编码失败")
    return buf.tobytes()


# ---------------------------------------------------------------- 经典图像处理
def _resize_for_preview(img: np.ndarray, max_width: int = 900) -> np.ndarray:
    h, w = img.shape[:2]
    if w <= max_width:
        return img
    scale = max_width / w
    return cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)


def build_edge_steps(img: np.ndarray) -> dict[str, np.ndarray]:
    """输出可解释的中间结果，用于实验台逐阶段展示。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    sobel_x = cv2.Sobel(blurred, cv2.CV_16S, 1, 0, ksize=3)
    abs_x = cv2.convertScaleAbs(sobel_x)
    # 垂直边缘突出 + 顶帽运算抹平光照，闭运算把字符连成整块
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (17, 5))
    closed = cv2.morphologyEx(abs_x, cv2.MORPH_CLOSE, kernel, iterations=2)
    _, binary = cv2.threshold(closed, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    opened = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return {
        "02_gray": gray,
        "03_sobel": abs_x,
        "04_morph": opened,
    }


def locate_plate_regions(img: np.ndarray, limit: int = 8) -> list[tuple[int, int, int, int]]:
    """经典轮廓法：按宽高比 2.2~5.6、面积占比、矩形度筛选车牌候选区域。"""
    h, w = img.shape[:2]
    steps = build_edge_steps(img)
    opened = steps["04_morph"]
    contours, _ = cv2.findContours(opened, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions: list[tuple[float, tuple[int, int, int, int]]] = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if ch == 0 or cw == 0:
            continue
        ratio = cw / ch
        area_ratio = (cw * ch) / float(w * h)
        if not (2.0 <= ratio <= 6.0):
            continue
        if not (0.002 <= area_ratio <= 0.25):
            continue
        rect_fill = cv2.contourArea(cnt) / float(cw * ch)
        if rect_fill < 0.5:
            continue
        regions.append((area_ratio, (x, y, x + cw, y + ch)))
    regions.sort(key=lambda item: item[0], reverse=True)
    return [box for _score, box in regions[:limit]]


def classify_plate_color(img: np.ndarray, bbox: tuple[int, int, int, int]) -> str:
    x1, y1, x2, y2 = bbox
    crop = img[max(0, y1) : y2, max(0, x1) : x2]
    if crop.size == 0:
        return "UNKNOWN"
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    # 取四周边缘环带（避开字符），更能代表底色
    h, w = hsv.shape[:2]
    band = max(1, min(h, w) // 8)
    mask = np.zeros((h, w), bool)
    mask[:band, :] = mask[-band:, :] = True
    mask[:, :band] = mask[:, -band:] = True
    px = hsv[mask]
    hue = float(np.median(px[:, 0]))
    sat = float(np.median(px[:, 1]))
    val = float(np.median(px[:, 2]))
    if sat < 40:
        return "WHITE" if val > 140 else "BLACK"
    if 95 <= hue <= 130:
        return "BLUE"
    if 35 <= hue <= 90:
        return "GREEN"
    if 10 <= hue <= 34:
        return "YELLOW"
    return "BLUE"


# ---------------------------------------------------------------- 模板匹配兜底 OCR
class TemplateOcr:
    """纯 OpenCV 的字符识别兜底：二值化 → 连通域切割 → 模板匹配。"""

    FONT_CANDIDATES = [
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/msyhbd.ttc",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
    ]

    def __init__(self) -> None:
        self.templates: dict[str, np.ndarray] = {}
        self._ready = False
        self._build()

    def _build(self) -> None:
        try:
            from PIL import Image, ImageDraw, ImageFont
        except Exception:  # pragma: no cover
            return
        font_path = next((p for p in self.FONT_CANDIDATES if Path(p).exists()), None)
        if not font_path:
            logger.warning("未找到中文字体，模板 OCR 不可用")
            return
        font = ImageFont.truetype(font_path, 64)
        for ch in CHAR_POOL:
            canvas = Image.new("L", (64, 96), 0)
            draw = ImageDraw.Draw(canvas)
            bbox = draw.textbbox((0, 0), ch, font=font)
            draw.text(
                ((64 - (bbox[2] - bbox[0])) / 2 - bbox[0], (96 - (bbox[3] - bbox[1])) / 2 - bbox[1]),
                ch,
                font=font,
                fill=255,
            )
            self.templates[ch] = cv2.resize(np.array(canvas), (32, 48), interpolation=cv2.INTER_AREA)
        self._ready = True
        logger.info("模板 OCR 就绪，字符数=%s", len(self.templates))

    @property
    def ready(self) -> bool:
        return self._ready

    def read(self, plate_img: np.ndarray) -> tuple[str, float]:
        if not self._ready:
            return "", 0.0
        gray = cv2.cvtColor(plate_img, cv2.COLOR_BGR2GRAY) if plate_img.ndim == 3 else plate_img
        gray = cv2.resize(gray, (440, 140), interpolation=cv2.INTER_CUBIC)
        # 蓝底白字/绿底白字：取亮部；黄底黑字：取暗部
        _, bright = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
        if np.mean(bright) > 127:
            binary = cv2.bitwise_not(bright)
        else:
            binary = bright
        binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            if h < 40 or h > 130:
                continue
            if w < 8 or w / h > 1.0:
                continue
            boxes.append((x, y, w, h))
        boxes.sort(key=lambda b: b[0])
        if not 5 <= len(boxes) <= 9:
            return "", 0.0
        chars, scores = [], []
        for x, y, w, h in boxes[:8]:
            patch = binary[y : y + h, x : x + w]
            patch = cv2.resize(patch, (32, 48), interpolation=cv2.INTER_AREA)
            best_char, best_score = "", -1.0
            for ch, tpl in self.templates.items():
                score = float(cv2.matchTemplate(patch, tpl, cv2.TM_CCOEFF_NORMED)[0][0])
                if score > best_score:
                    best_char, best_score = ch, score
            chars.append(best_char)
            scores.append(max(0.0, best_score))
        return "".join(chars), float(np.mean(scores)) if scores else 0.0


# ---------------------------------------------------------------- 识别服务
class VisionService:
    def __init__(self) -> None:
        self._catcher = None
        self._load_failed = False
        self._lock = threading.Lock()
        self._ocr = TemplateOcr()

    # -- 引擎加载 --------------------------------------------------
    def _ensure_engine(self) -> bool:
        if self._catcher is not None:
            return True
        if self._load_failed:
            return False
        with self._lock:
            if self._catcher is not None:
                return True
            try:
                import hyperlpr3 as lpr3

                self._catcher = lpr3.LicensePlateCatcher(detect_level=lpr3.DETECT_LEVEL_LOW)
                logger.info("HyperLPR3 车牌识别引擎加载完成")
                return True
            except Exception as exc:  # pragma: no cover
                self._load_failed = True
                logger.warning("HyperLPR3 加载失败，使用经典流水线兜底: %s", exc)
                return False

    @property
    def engine_name(self) -> str:
        return "HyperLPR3-ONNX" if self._catcher is not None else "OpenCV-Template"

    def warmup(self) -> None:
        try:
            if self._ensure_engine():
                dummy = np.full((240, 640, 3), 128, np.uint8)
                with self._lock:
                    self._catcher(dummy)
        except Exception as exc:  # pragma: no cover
            logger.warning("引擎预热失败: %s", exc)

    # -- 主流程 ----------------------------------------------------
    def analyze(self, img: np.ndarray, *, debug: bool = False) -> VisionResult:
        annotated = img.copy()
        candidates: List[PlateCandidate] = []
        engine = "OPENCV"

        if self._ensure_engine():
            engine = "HYPERLPR3"
            try:
                with self._lock:
                    raw = self._catcher(img)
            except Exception as exc:
                logger.warning("深度学习推理异常，转经典流水线: %s", exc)
                raw = []
            for item in raw or []:
                plate, conf, _type, box = item[0], float(item[1]), item[2], item[3]
                x1, y1, x2, y2 = (int(v) for v in box)
                candidates.append(
                    PlateCandidate(
                        plate_no=plate,
                        confidence=round(conf, 4),
                        bbox=(x1, y1, x2, y2),
                        plate_color=classify_plate_color(img, (x1, y1, x2, y2)),
                    )
                )

        if not candidates:
            engine = "OPENCV"
            regions = locate_plate_regions(img)
            if not regions:
                raise ValueError("图中未检测到车牌区域")
            for box in regions[:3]:
                x1, y1, x2, y2 = box
                crop = img[y1:y2, x1:x2]
                if crop.size == 0:
                    continue
                plate, score = self._ocr.read(crop)
                if plate and (PLATE_PATTERN.match(plate) or len(plate) >= 6):
                    candidates.append(
                        PlateCandidate(
                            plate_no=plate,
                            confidence=round(score, 4),
                            bbox=box,
                            plate_color=classify_plate_color(img, box),
                        )
                    )
            if not candidates:
                raise ValueError("车牌区域存在但字符识别失败")

        candidates.sort(key=lambda c: c.confidence, reverse=True)
        best = candidates[0]
        crop = img[best.bbox[1] : best.bbox[3], best.bbox[0] : best.bbox[2]].copy()

        x1, y1, x2, y2 = best.bbox
        cv2.rectangle(annotated, (x1, y1), (x2, y2), (46, 204, 113), 3)
        label = f"{best.confidence * 100:.1f}%"
        label_y = max(18, y1 - 10)
        cv2.putText(annotated, label, (x1, label_y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (46, 204, 113), 2)

        if debug:
            debug_urls = self._save_debug_steps(img, annotated)
        else:
            debug_urls = {}

        return VisionResult(
            plate_no=best.plate_no,
            confidence=best.confidence,
            plate_color=best.plate_color,
            bbox=best.bbox,
            engine=engine,
            candidates=candidates,
            annotated=annotated,
            crop=crop,
            debug_images=debug_urls,
        )

    def _save_debug_steps(self, img: np.ndarray, annotated: np.ndarray) -> dict[str, str]:
        """把每一步中间结果落盘，供实验台逐张对照。"""
        steps: dict[str, np.ndarray] = {"01_original": img}
        steps.update(build_edge_steps(img))
        contour_view = img.copy()
        for box in locate_plate_regions(img):
            cv2.rectangle(contour_view, box[:2], box[2:], (0, 165, 255), 2)
        steps["05_contours"] = contour_view
        steps["06_result"] = annotated

        day = datetime.now().strftime("%Y%m%d")
        token = uuid.uuid4().hex[:10]
        folder = Path(settings.snapshot_dir) / day
        folder.mkdir(parents=True, exist_ok=True)
        urls: dict[str, str] = {}
        for key, value in steps.items():
            name = f"debug_{token}_{key}.jpg"
            cv2.imwrite(
                str(folder / name),
                _resize_for_preview(value),
                [int(cv2.IMWRITE_JPEG_QUALITY), 85],
            )
            urls[key] = f"{settings.snapshot_url_prefix}/{day}/{name}"
        return urls

    # -- 快照落盘 --------------------------------------------------
    def save_snapshot(self, raw: np.ndarray, annotated: Optional[np.ndarray] = None) -> dict[str, str]:
        day = datetime.now().strftime("%Y%m%d")
        folder = Path(settings.snapshot_dir) / day
        folder.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex[:12]
        raw_name = f"{token}_raw.jpg"
        cv2.imwrite(str(folder / raw_name), raw, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        result = {"raw": f"{settings.snapshot_url_prefix}/{day}/{raw_name}"}
        if annotated is not None:
            ann_name = f"{token}_plate.jpg"
            cv2.imwrite(str(folder / ann_name), annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            result["annotated"] = f"{settings.snapshot_url_prefix}/{day}/{ann_name}"
        return result


vision_service = VisionService()


# 模块级便捷方法：路由层直接调用，无需关心单例细节
def analyze(img: np.ndarray, *, debug: bool = False) -> VisionResult:
    return vision_service.analyze(img, debug=debug)


def save_snapshot(raw: np.ndarray, annotated: Optional[np.ndarray] = None) -> dict[str, str]:
    return vision_service.save_snapshot(raw, annotated)
