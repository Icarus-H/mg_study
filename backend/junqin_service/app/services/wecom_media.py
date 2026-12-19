"""企微与 H5 共用的私有材料目录。磁盘路径只使用服务生成的 ID。"""

import hmac
import json
import os
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException

from app.clients import dify
from app.core.config import BASE, settings
from app.repositories.clean import clean

_types = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain",
    ".amr": "audio/amr",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
}
_lock = Lock()
_local_key = secrets.token_bytes(32)


def _root():
    return (
        Path(settings.wecom_media_dir)
        if settings.wecom_media_dir
        else BASE / "tmp/wecom_media"
    )


def _index():
    path = _root() / "index.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _update(item):
    with _lock:
        index = _index()
        index[item["file_id"]] = item
        with NamedTemporaryFile("w", encoding="utf-8", dir=_root(), delete=False) as f:
            json.dump(index, f, ensure_ascii=False)
        os.replace(f.name, _root() / "index.json")


def save_bytes(
    filename,
    content_bytes,
    content_type,
    owner_user_id,
    source,
    purpose="",
    dify_key="",
):
    filename = re.sub(
        r'[\x00-\x1f\x7f<>:"|?*]', "_", PureWindowsPath(filename).name
    ).strip()
    ext = Path(filename).suffix.lower()
    if ext not in _types or len(filename) > 255 or not content_bytes:
        raise HTTPException(422, "请检查文件名、文件格式或文件是否为空")
    if len(content_bytes) > settings.wecom_max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"文件不能超过 {settings.wecom_max_upload_mb} MB")
    # 文件名会出现在材料列表和 Dify 上传中，单独保留后缀。
    filename = clean(Path(filename).stem) + Path(filename).suffix
    # 不信任外部 MIME 类型，尤其是用户提交的 HTML 和通用二进制类型。
    content_type = _types[ext]
    file_id = uuid4().hex
    item = {
        "file_id": file_id,
        "filename": filename,
        "ext": ext,
        "size": len(content_bytes),
        "content_type": content_type,
        "owner_user_id": owner_user_id,
        "source": source,
        "purpose": clean(purpose),
        "dify_file_id": None,
        "created_at": datetime.now(UTC).isoformat(),
    }
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    (root / (file_id + ext)).write_bytes(content_bytes)
    _update(item)
    if dify_key:
        uploaded = dify.upload_file(
            dify_key, owner_user_id, filename, content_bytes, content_type
        )
        if uploaded:
            item["dify_file_id"] = uploaded
            _update(item)
    return item


def list_for_user(user_id, limit=20):
    with _lock:
        entries = reversed(_index().values())
        return [item for item in entries if item["owner_user_id"] == user_id][:limit]


def get_file(file_id):
    with _lock:
        item = _index().get(file_id)
    if not item:
        raise HTTPException(404, "未找到材料")
    path = _root() / (file_id + item["ext"])
    if not path.is_file():
        raise HTTPException(404, "未找到材料")
    return item, path


def sign_file(file_id):
    # 无企微密钥的本地模式仅在本次运行期间接受签名，重启后可重新获取本人列表。
    key = settings.wecom_secret.encode() or _local_key
    return hmac.digest(key, f"wecom-media:{file_id}".encode(), "sha256").hex()


def verify_sig(file_id, sig):
    return bool(sig) and hmac.compare_digest(sign_file(file_id).encode(), sig.encode())


def download_url(file_id):
    base = settings.wecom_public_url.rstrip("/")
    return f"{base}/api/junqin/wecom/media/{file_id}?sig={sign_file(file_id)}"
