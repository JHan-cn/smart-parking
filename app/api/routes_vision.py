"""图像处理实验台：上传图片 → 输出各阶段中间图与候选车牌，教学/调参用。"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_operator
from app.api.upload import read_upload_sync
from app.core.errors import RecognitionError
from app.db.models import Operator
from app.db.session import get_db
from app.services import vision

router = APIRouter(prefix="/vision", tags=["vision"])
logger = logging.getLogger(__name__)

STEP_LABELS = [
    ("01_original", "原始抓拍", "摄像头原始彩色帧"),
    ("02_gray", "灰度化", "转单通道灰度，去除颜色干扰"),
    ("03_sobel", "Sobel 垂直边缘", "车牌字符垂直边缘密集，水平梯度响应强"),
    ("04_morph", "形态学闭运算+二值化", "横向结构元连接字符，Otsu 自适应阈值"),
    ("05_contours", "轮廓几何筛选", "宽高比 2~6、面积占比 0.2%~25% 的连通域"),
    ("06_result", "识别标注", "输出车牌号、置信度与包围框"),
]


@router.get("/steps")
def step_meta() -> dict:
    return {"steps": [{"key": k, "title": t, "desc": d} for k, t, d in STEP_LABELS]}


@router.post("/analyze")
def analyze(
    image: UploadFile = File(...),
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    data = read_upload_sync(image)
    img = vision.decode_image(data)
    try:
        result = vision.analyze(img, debug=True)
    except ValueError as exc:
        raise RecognitionError(str(exc)) from exc
    images = vision.save_snapshot(img, result.annotated)
    steps = [
        {"key": key, "title": title, "desc": desc, "url": result.debug_images.get(key)}
        for key, title, desc in STEP_LABELS
    ]
    return {
        "plate_no": result.plate_no,
        "confidence": result.confidence,
        "plate_color": result.plate_color,
        "bbox": list(result.bbox),
        "engine": result.engine,
        "candidates": [
            {"plate_no": c.plate_no, "confidence": c.confidence, "bbox": list(c.bbox), "plate_color": c.plate_color}
            for c in result.candidates
        ],
        "images": images,
        "steps": steps,
    }
