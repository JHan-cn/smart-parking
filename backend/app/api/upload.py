"""上传处理公共逻辑：体积/类型校验，避免把任意二进制喂给解码器。"""
from __future__ import annotations

from fastapi import UploadFile

from app.core.errors import ValidationError

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
ALLOWED_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/bmp", "image/webp"}


def read_upload_sync(file: UploadFile) -> bytes:
    content_type = (file.content_type or "").lower()
    if content_type and content_type not in ALLOWED_TYPES:
        raise ValidationError(f"不支持的图片类型: {content_type}")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise ValidationError("上传内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValidationError("图片过大，最大 8MB")
    return data
