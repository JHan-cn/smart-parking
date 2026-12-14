"""入口终端接口：抓拍识别 → 建档 → 入口抬杆。"""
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
    img = vision.decode_image(data)
    try:
        result = vision.analyze(img)
    except ValueError as exc:
        raise RecognitionError(str(exc)) from exc
    images = vision.save_snapshot(img, result.annotated)
    return result, images


@router.post("/recognize")
def recognize_entry(
    image: UploadFile = File(...),
    source: str = Form(default="CAMERA"),
    db: Session = Depends(get_db),
    operator: Operator = Depends(get_current_operator),
) -> dict:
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
