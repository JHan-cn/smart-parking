"""入口终端接口：抓拍识别 → 建档 → 入口抬杆。

路由总览（前缀 /api/entry）：
- POST /recognize 上传入口相机图片，识别车牌后自动建档并返回入口闸机状态
- POST /manual    人工录入车牌入场（识别失败或临时车辆兜底）

两个接口都需要运营人员登录态（get_current_operator），
且返回体结构一致（recognition + session/vehicle 等 + gate），方便前端复用同一套渲染。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_current_operator
from app.api.upload import read_upload_sync
from app.core.errors import RecognitionError
from app.db.models import Operator
from app.db.session import get_db
from app.schemas.requests import ManualPlateRequest
from app.services import gate as gate_service
from app.services import parking, vision

router = APIRouter(prefix="/entry", tags=["entry"])
logger = logging.getLogger(__name__)


def _recognize(data: bytes) -> tuple[object, dict]:
    """把上传的图片字节解码 → 识别车牌 → 保存抓拍图，返回 (识别结果, 图片地址字典)。

    识别层的 ValueError（如未检测到车牌）统一转成 RecognitionError，
    让上层只需处理业务异常体系，不必关心视觉服务内部细节。
    """
    img = vision.decode_image(data)
    try:
        result = vision.analyze(img)
    except ValueError as exc:
        raise RecognitionError(str(exc)) from exc
    # save_snapshot 会落盘原图与标注图，返回相对路径供前端通过 /media 访问
    images = vision.save_snapshot(img, result.annotated)
    return result, images


@router.post("/recognize")
def recognize_entry(
    image: UploadFile = File(...),
    source: str = Form(default="CAMERA"),
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """POST /api/entry/recognize —— 图片识别入场（需登录）。

    multipart 入参：
    - image：入口相机抓拍图（必填）；
    - source：入场来源标记，默认 CAMERA，可传 MANUAL/其他，仅用于统计溯源。

    流程：读图 → 解码识别 → parking.entry 建档（写 vehicles 与 parking_sessions）
    → 提交事务 → 返回识别详情 + 会话信息 + 入口闸机状态。

    返回 recognition 含车牌号、置信度、车牌颜色、包围框、识别引擎与图片地址；
    gate 为 GATE-IN 当前状态（是否已抬杆、剩余开闸秒数等）。
    异常：RecognitionError（图片无法解码或未识别到车牌）。
    """
    data = read_upload_sync(image)
    result, images = _recognize(data)
    payload = parking.entry(
        db,
        plate_no=result.plate_no,
        plate_color=result.plate_color,
        snapshot=images.get("annotated"),
        confidence=result.confidence,
        source=source,
    )
    db.commit()
    return {
        "recognition": {
            "plate_no": result.plate_no,
            "confidence": result.confidence,
            "plate_color": result.plate_color,
            "bbox": list(result.bbox),
            "engine": result.engine,
            "images": images,
        },
        **payload,
        "gate": gate_service.serialize_gate(gate_service.get_gate(db, "GATE-IN")),
    }


@router.post("/manual")
def manual_entry(
    payload: ManualPlateRequest,
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """POST /api/entry/manual —— 人工录入车牌入场（需登录）。

    入参（JSON）：plate_no 必填，plate_color 默认 BLUE，
    entry_time 可选（补录历史入场时间，缺省用当前时间）。

    与识别接口的区别：source 固定为 MANUAL，返回的 confidence 为 None、
    engine 为 MANUAL，前端据此隐藏置信度展示。同样返回入口闸机状态。
    """
    data = parking.entry(
        db,
        plate_no=payload.plate_no,
        plate_color=payload.plate_color,
        source="MANUAL",
        entry_time=payload.entry_time,
    )
    db.commit()
    return {
        "recognition": {"plate_no": data["session"]["plate_no"], "confidence": None, "engine": "MANUAL", "images": {}},
        **data,
        "gate": gate_service.serialize_gate(gate_service.get_gate(db, "GATE-IN")),
    }