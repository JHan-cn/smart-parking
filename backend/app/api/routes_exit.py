"""出口终端接口：抓拍识别 → 计费报价 → 生成待支付订单。"""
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
    quote = parking.quote_exit(db, plate_no=payload.plate_no)
    order = None
    if quote["payable"]:
        order = payment.create_order(db, session_id=quote["session"]["id"], channel=channel)["order"]
    db.commit()
    return {**quote, "order": order, "recognition": {"plate_no": payload.plate_no, "engine": "MANUAL", "images": {}}}