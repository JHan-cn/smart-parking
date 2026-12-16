"""上传处理公共逻辑：体积/类型校验，避免把任意二进制喂给解码器。"""
from __future__ import annotations

from fastapi import UploadFile

from app.core.errors import ValidationError

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
ALLOWED_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/bmp", "image/webp"}


def read_upload_sync(file: UploadFile) -> bytes:
    """读取并校验上传图片，返回原始字节。

    校验顺序（任一不满足抛 ValidationError，返回 400）：
    1) Content-Type 必须在白名单内（空 Content-Type 放行，交给解码器判断）；
    2) 内容不能为空；
    3) 体积不超过 8MB（多读 1 字节即可判断是否超限，避免把大文件全读进内存）。

    被 /entry/recognize、/exit/recognize、/vision/analyze 三个上传接口共用，
    保证三处的类型与体积限制完全一致。
    """
    content_type = (file.content_type or "").lower()
    if content_type and content_type not in ALLOWED_TYPES:
        raise ValidationError(f"不支持的图片类型: {content_type}")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise ValidationError("上传内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValidationError("图片过大，最大 8MB")
    return data