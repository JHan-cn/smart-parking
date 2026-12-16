"""车牌视觉流水线（图像处理核心）。

处理链：解码 → 灰度 → Sobel 边缘 → 形态学增强 → 候选区域定位 → 透视校正
        → 字符识别（深度学习 / 模板匹配兜底）→ 车牌底色判别 → 标注输出

识别引擎优先使用 HyperLPR3（ONNX 检测 + 字符识别），模型随项目内置、可离线运行；
若模型缺失则退化为 OpenCV 经典流水线 + 模板匹配 OCR，保证功能不中断。

双引擎降级策略（analyze 内的实际行为）：
1) 优先 HyperLPR3：一次推理直接给出「车牌号 + 置信度 + 检测框」；
2) 若引擎加载失败或推理返回空结果 → 走 OpenCV 流水线：
   轮廓定位候选区域 → 逐个裁剪 → 模板匹配识别字符；
3) 两条路都拿不到结果时才抛 ValueError（被路由层转成 422 提示重新拍摄）。

置信度取舍：经典流水线给出的分数来自模板匹配的相关系数，量纲与深度学习不同，
因此结果里用 engine 字段（HYPERLPR3 / OPENCV）标明来源，前端可据此展示「兜底识别」提示。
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
    """一个候选识别结果（一张图可能检出多个车牌，按置信度排序后择优）。

    字段：
    - plate_no：识别出的车牌字符串；
    - confidence：置信度（0~1）；
    - bbox：检测框 (x1, y1, x2, y2)，用于画框与裁剪；
    - plate_color：车牌底色（BLUE/GREEN/YELLOW/WHITE/BLACK），由 HSV 统计判别。
    """
    plate_no: str
    confidence: float
    bbox: tuple[int, int, int, int]
    plate_color: str = "BLUE"


@dataclass
class VisionResult:
    """一次识别的最终产物，包含择优结果与可选的图像副本。

    字段：
    - plate_no / confidence / plate_color / bbox：最优候选的关键信息；
    - engine：识别来源（HYPERLPR3 表示深度学习命中，OPENCV 表示经典流水线兜底）；
    - candidates：全部候选（已按置信度倒序），供实验台展示 Top-N；
    - annotated：画好检测框与置信度标签的原图（BGR ndarray，不落盘）；
    - crop：车牌区域的裁剪图，用于小图展示或二次校验；
    - debug_images：仅在 debug=True 时填充，key 为阶段名、value 为可访问的图片 URL。
    """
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
    """把上传的字节流解码成 OpenCV BGR 图像。

    用 np.frombuffer + cv2.imdecode 而非 cv2.imread：前者直接吃内存数据，
    不需要先落临时文件，适合 HTTP 上传场景。
    解码失败（非图片、损坏、不支持的格式）统一抛 ValueError，
    由路由层转成 422 提示用户换 jpg/png 重传。
    """
    arr = np.frombuffer(data, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("图片无法解码，请上传 jpg/png 格式")
    return img


def encode_jpg(img: np.ndarray, quality: int = 88) -> bytes:
    """把图像编码成 JPEG 字节流，供 HTTP 直接返回。

    quality 默认 88：在清晰度与体积间取平衡（抓拍图通常 100~300KB），
    比默认 95 明显更小，肉眼几乎无差别。
    编码失败（如空数组）抛 ValueError。
    """
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise ValueError("图片编码失败")
    return buf.tobytes()


# ---------------------------------------------------------------- 经典图像处理
def _resize_for_preview(img: np.ndarray, max_width: int = 900) -> np.ndarray:
    """按最大宽度等比缩放，供实验台预览使用（减少落盘体积与加载耗时）。

    宽度未超限时直接返回原图（不产生无谓拷贝）；
    缩放使用 INTER_AREA，缩小时画质优于默认的 INTER_LINEAR，避免摩尔纹。
    """
    h, w = img.shape[:2]
    if w <= max_width:
        return img
    scale = max_width / w
    return cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)


def build_edge_steps(img: np.ndarray) -> dict[str, np.ndarray]:
    """输出可解释的中间结果，用于实验台逐阶段展示。

    返回三张中间图（key 带序号，前端按字典序即处理顺序排列）：
    - 02_gray：灰度图，去掉颜色干扰；
    - 03_sobel：水平方向 Sobel 绝对值，车牌字符形成密集竖直边缘；
    - 04_morph：闭运算连块 + OTSU 二值化 + 开运算去噪，得到干净的候选区域掩膜。

    这些图只在实验台调试时使用，主识别链路不需要它们，故与 analyze 解耦。
    """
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
    """经典轮廓法：按宽高比 2.2~5.6、面积占比、矩形度筛选车牌候选区域。

    筛选条件（三者同时满足才算候选）：
    1) 宽高比 2.0~6.0：覆盖蓝牌(约3.14)、新能源绿牌(约2.0~2.2)与双层黄牌；
    2) 面积占比 0.002~0.25：太小是噪点，太大是车身/背景；
    3) 矩形度（轮廓面积 / 外接矩形面积）≥ 0.5：排除不规则形状。

    返回按面积从大到小排序、最多 limit 个的 (x1, y1, x2, y2) 框
    （大区域通常更接近镜头，识别成功率高，因此优先尝试）。
    """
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
    """根据车牌区域的 HSV 统计判别底色，返回 BLUE/GREEN/YELLOW/WHITE/BLACK/UNKNOWN。

    做法：只取外框「回字形边带」（宽度为短边的 1/8），刻意避开中间字符区域，
    因为字符是白/黑色，会把底色统计带偏；再用中位数（而非均值）抗噪。

    判别规则：
    - 饱和度 < 40 → 低饱和，按亮度分 WHITE（亮）或 BLACK（暗）；
    - 色相 95~130 → BLUE（蓝牌）；35~90 → GREEN（新能源）；10~34 → YELLOW（黄牌）；
    - 其余归为 BLUE 兜底（国内绝大多数为蓝牌，误判成本最低）。
    """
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
        """初始化模板 OCR：准备模板字典并立即尝试构建（构建失败则 ready=False）。

        构建过程依赖系统字体与 PIL，属一次性开销（约几十毫秒），
        因此放在构造时完成，避免每次识别都重复生成模板。
        """
        self.templates: dict[str, np.ndarray] = {}
        self._ready = False
        self._build()

    def _build(self) -> None:
        """用系统字体渲染全部候选字符，生成 32×48 的灰度模板。

        流程：找一个可用中文字体 → 64px 字号渲染每个字符 → 居中裁剪画布 → 缩放成模板。
        「居中」很关键：模板与待识别图块必须字符居中对齐，TM_CCOEFF_NORMED 才稳定。

        任一环节失败（PIL 缺失、无可用字体）都只是打印告警并保持 ready=False，
        此时 read() 会返回空结果，上层自动降级为「无法识别」而不是抛出异常。
        """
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
        """模板是否构建成功（False 表示本机缺字体，兜底 OCR 不可用）。"""
        return self._ready

    def read(self, plate_img: np.ndarray) -> tuple[str, float]:
        """对裁剪出的车牌图做字符识别，返回 (车牌字符串, 平均置信度)。

        流程：
        1) 未就绪直接返回 ("", 0.0)；
        2) 转灰度并统一缩放到 440×140（模板按同一尺度制作，尺度一致才能匹配）；
        3) OTSU 二值化后按亮部占比判断极性 —— 蓝/绿牌是亮底亮字需反相，黄牌是暗字；
        4) 闭运算补断笔 → 找外轮廓 → 按高度(40~130)与宽高比(≤1)筛出字符块；
        5) 按 x 坐标排序，字符块数量必须在 5~9 之间，否则判定切分失败直接返回空；
        6) 每个字符块缩放到 32×48，与全部模板做 TM_CCOEFF_NORMED 匹配取最高分。

        返回的平均分是各字符最高分的均值，可作为「整牌可信度」的粗略度量。
        局限：模板匹配对倾斜、遮挡、污损敏感，因此本方法只作为深度学习引擎的兜底。
        """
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
    """车牌识别服务单例：管理引擎加载、线程安全推理与结果落盘。

    线程安全：HyperLPR3 的 ONNX 会话不保证可并发调用，因此所有推理都在 _lock 下串行；
    模板 OCR 为纯计算、无共享可变状态，不需要加锁。
    """

    def __init__(self) -> None:
        """初始化服务：延迟加载深度学习引擎，立即构建模板 OCR 兜底。

        _catcher 为 None 表示尚未加载（首次 analyze 时才尝试），
        _load_failed 是「一次性失败」标记：一旦加载失败就不再重试，
        避免每次请求都重复付出导入与异常开销。
        """
        self._catcher = None
        self._load_failed = False
        self._lock = threading.Lock()
        self._ocr = TemplateOcr()

    # -- 引擎加载 --------------------------------------------------
    def _ensure_engine(self) -> bool:
        """确保深度学习引擎可用，返回是否可用（幂等、线程安全、失败后不再重试）。

        三级短路判断：
        1) 已加载成功 → 直接 True；
        2) 曾加载失败 → 直接 False（不再重试，避免每次请求都重复异常开销）；
        3) 未加载 → 加锁后二次检查（双检锁，防并发重复初始化）再尝试 import hyperlpr3。

        detect_level 用 DETECT_LEVEL_LOW：牺牲少量精度换取明显更快的推理，
        契合「闸口实时出结果」的场景（高精度模式在演示环境下收益不明显）。
        任何异常都被吞掉并记 _load_failed，让上层自动走 OpenCV 兜底，保证功能不中断。
        """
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
        """当前实际使用的引擎名称，供实验台/健康检查展示（注意：未加载时返回 OpenCV 而非 None）。"""
        return "HyperLPR3-ONNX" if self._catcher is not None else "OpenCV-Template"

    def warmup(self) -> None:
        """预热引擎：用一张纯灰图跑一次推理，把首次调用的初始化开销提前消化。

        背景：ONNX 首次推理会做图优化与内存分配，耗时可能是后续调用的数十倍；
        若等到第一个真实请求才触发，会让首单识别明显变慢（演示时尤其明显）。
        因此应用启动时调用一次，异常只记日志不阻断启动。
        """
        try:
            if self._ensure_engine():
                dummy = np.full((240, 640, 3), 128, np.uint8)
                with self._lock:
                    self._catcher(dummy)
        except Exception as exc:  # pragma: no cover
            logger.warning("引擎预热失败: %s", exc)

    # -- 主流程 ----------------------------------------------------
    def analyze(self, img: np.ndarray, *, debug: bool = False) -> VisionResult:
        """主识别入口：优先深度学习，失败则走经典流水线，返回择优结果。

        参数：
        - img：BGR 图像（由 decode_image 解码得到）；
        - debug：为 True 时把各阶段中间图落盘，并返回可访问 URL（实验台用）。

        流程：
        1) 先尝试 HyperLPR3：成功则把所有检出项转成候选（含底色判别）；
        2) 若引擎不可用或没检出任何候选 → 经典流水线：
           定位候选区域（最多试前 3 个）→ 模板 OCR 识别 → 用车牌正则或长度≥6 过滤；
        3) 候选按置信度倒序，取第一个为最终结果，并在原图副本上画框与置信度标签；
        4) 裁剪车牌区域作为 crop 返回。

        异常：两条路都没找到车牌时抛 ValueError（「未检测到车牌区域」/「字符识别失败」），
        由路由层转 422；调用方无需自行判空。

        注意 annotated 是 img 的副本，调用方可以放心把原图继续用于落盘。
        """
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
        """把每一步中间结果落盘，供实验台逐张对照。

        输出 6 张图（key 前缀即展示顺序）：
        01_original 原图 → 02_gray/03_sobel/04_morph 边缘处理链
        → 05_contours 候选框 → 06_result 最终标注结果。

        存储策略与快照一致：按日期分目录（snapshot_dir/YYYYMMDD），文件名带随机 token 防冲突，
        返回的 URL 前缀取自 snapshot_url_prefix，前端可直接 <img src> 引用。
        单张图先缩放到 900px 宽再落盘，控制体积（调试图不需要原始分辨率）。
        """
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
        """把抓拍原图与标注图落盘，返回 {raw: url, annotated?: url}。

        参数：
        - raw：原始抓拍帧（必存，作为通行留证）；
        - annotated：画好车牌框的结果图，可选；不传则只存原图。

        命名规则：同一次抓拍的两张图共用一个 12 位随机 token（xxx_raw.jpg / xxx_plate.jpg），
        便于通过文件名把「原图—标注图」配对，也方便按 token 清理。
        按日期分目录，避免单目录文件过多导致列目录变慢。
        """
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
    """模块级识别入口：转发到全局单例 vision_service。

    路由层统一用本函数，无需关心单例的创建与引擎状态；
    也让后续替换实现（如多进程池推理）只需改这一处。
    """
    return vision_service.analyze(img, debug=debug)


def save_snapshot(raw: np.ndarray, annotated: Optional[np.ndarray] = None) -> dict[str, str]:
    """模块级快照落盘入口：转发到全局单例 vision_service。"""
    return vision_service.save_snapshot(raw, annotated)