"""出口终端接口：抓拍识别 → 计费报价 → 生成待支付订单。

路由总览（前缀 /api/exit）：
- POST /recognize 上传出口相机图片，识别车牌后试算费用，可顺带生成支付订单
- POST /quote     直接按车牌号试算费用并出单（识别失败时的人工兜底）

两者都只做「报价 + 出单」，不改变停车状态；真正的离场归档
发生在支付成功后的闸机「车辆通过」回调里（见 /api/gates/{code}/vehicle-passed）。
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
from app.services import parking, payment, vision

router = APIRouter(prefix="/exit", tags=["exit"])
logger = logging.getLogger(__name__)


@router.post("/recognize")
def recognize_exit(
    image: UploadFile = File(...),
    channel: str = Form(default="WECHAT"),
    auto_order: bool = Form(default=True),
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """POST /api/exit/recognize —— 出口图片识别 + 计费报价（需登录）。

    multipart 入参：
    - image：出口相机抓拍图（必填）；
    - channel：支付渠道，默认 WECHAT，可选 ALIPAY；
    - auto_order：默认 True，报价可支付时是否立即创建支付订单。

    流程：读图 → 识别车牌 → parking.quote_exit 按入场时间算停车费
    （内部会把会话状态推进到 EXITING 并写入出口抓拍/置信度）
    → 需要时 payment.create_order 出单 → 提交事务。

    返回：recognition（识别详情）、images、quote 展开的会话与费用字段、order（可能为 None）。
    payable 为 False 表示免费或已支付，此时 order 为 None。
    异常：RecognitionError（图片无法解码或未识别到车牌）。
    """
    data = read_upload_sync(image)
    img = vision.decode_image(data)
    try:
        result = vision.analyze(img)
    except ValueError as exc:
        raise RecognitionError(str(exc)) from exc
    images = vision.save_snapshot(img, result.annotated)

    quote = parking.quote_exit(
        db, plate_no=result.plate_no, snapshot=images.get("annotated"), confidence=result.confidence
    )
    order = None
    if quote["payable"] and auto_order:
        order = payment.create_order(db, session_id=quote["session"]["id"], channel=channel)["order"]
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
        "images": images,
        **quote,
        "order": order,
    }


@router.post("/quote")
def quote_by_plate(
    payload: ManualPlateRequest,
    channel: str = "WECHAT",
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
    """POST /api/exit/quote —— 按车牌号试算费用并出单（需登录）。

    入参：JSON 车牌信息（plate_no 必填），query/body 中 channel 默认 WECHAT。
    适用场景：出口识别失败时，收费员手工输入车牌完成报价；
    报价可支付时直接生成支付订单，返回结构与 /recognize 基本一致，
    但 recognition 中 engine 为 MANUAL、无置信度与图片。
    """
    quote = parking.quote_exit(db, plate_no=payload.plate_no)
    order = None
    if quote["payable"]:
        order = payment.create_order(db, session_id=quote["session"]["id"], channel=channel)["order"]
    db.commit()
    return {**quote, "order": order, "recognition": {"plate_no": payload.plate_no, "engine": "MANUAL", "images": {}}}