"""Завантажені файли: валідація, безпечне збереження, витяг тексту для пошуку."""
from __future__ import annotations

import hashlib
import io
import os
import re
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass
from html import unescape
from pathlib import Path

MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "zip": "application/zip",
}
OFFICE = {"docx", "pptx", "xlsx"}
TEXT = {"txt", "md", "csv"}
INLINE_VIEW = {"pdf", "png", "jpg", "jpeg"}      # віддаються браузеру для перегляду
INDEXABLE = {"txt", "md", "csv", "docx", "pdf"}  # формати, з яких витягується текст
TEXT_LIMIT = 200_000


class UploadError(Exception):
    """Помилка валідації файла; message призначене для показу користувачу."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Upload:
    original_name: str
    ext: str
    mime: str
    data: bytes
    sha256: str

    @property
    def size(self) -> int:
        return len(self.data)


def clean_filename(name: str) -> str:
    name = unicodedata.normalize("NFC", name or "")
    name = name.replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")
    name = re.sub(r'[:*?"<>|]', "_", name).strip(" .")
    if len(name) > 150:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 150 - len(ext) - 1] + dot + ext) if dot else name[:150]
    return name


def _check_signature(ext: str, data: bytes) -> None:
    bad = UploadError("content_mismatch", "Вміст файла не відповідає його розширенню.")
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise bad
    elif ext == "png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise bad
    elif ext in ("jpg", "jpeg"):
        if not data.startswith(b"\xff\xd8\xff"):
            raise bad
    elif ext in OFFICE or ext == "zip":
        if not zipfile.is_zipfile(io.BytesIO(data)):
            raise bad
        if ext in OFFICE:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if "[Content_Types].xml" not in zf.namelist():
                    raise bad
    elif ext in TEXT:
        if b"\x00" in data[:8192]:
            raise bad
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise UploadError("not_utf8", "Текстовий файл має бути в кодуванні UTF-8.") from None


def read_upload(file_storage, allowed: set[str], max_bytes: int) -> Upload:
    """Перевіряє наявність, ім'я/розширення, розмір і сигнатуру. Нічого не пише на диск."""
    if file_storage is None or not getattr(file_storage, "filename", ""):
        raise UploadError("missing", "Файл не вибрано.")
    name = clean_filename(file_storage.filename)
    if not name or "." not in name:
        raise UploadError("bad_name", "Ім'я файла має містити розширення.")
    ext = name.rsplit(".", 1)[1].lower()
    if ext not in allowed:
        raise UploadError("forbidden_type", f"Тип файла «.{ext}» не дозволено. Дозволені: {', '.join(sorted(allowed))}.")
    data = file_storage.stream.read(max_bytes + 1)
    if len(data) == 0:
        raise UploadError("empty", "Файл порожній.")
    if len(data) > max_bytes:
        raise UploadError("too_large", f"Файл перевищує дозволений розмір {max_bytes // (1024 * 1024)} МБ.")
    _check_signature(ext, data)
    return Upload(name, ext, MIME[ext], data, hashlib.sha256(data).hexdigest())


def store(storage_dir: str | Path, upload: Upload) -> str:
    """Зберігає байти під випадковим іменем поза каталогом static. Повертає stored_name."""
    stored = uuid.uuid4().hex
    path = path_for(storage_dir, stored)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(upload.data)
    os.replace(tmp, path)
    return stored


def path_for(storage_dir: str | Path, stored_name: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", stored_name):
        raise ValueError("bad stored name")
    return Path(storage_dir) / stored_name[:2] / stored_name


def remove(storage_dir: str | Path, stored_name: str) -> None:
    try:
        path_for(storage_dir, stored_name).unlink()
    except (FileNotFoundError, ValueError):
        pass


def extract_text(ext: str, data: bytes) -> tuple[str, str]:
    """Повертає (text_status, text). Статуси: indexed / unsupported / empty / failed."""
    if ext not in INDEXABLE:
        return "unsupported", ""
    try:
        if ext in TEXT:
            text = data.decode("utf-8-sig", errors="replace")
        elif ext == "docx":
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                xml = zf.open("word/document.xml").read(TEXT_LIMIT * 8).decode("utf-8", errors="replace")
            text = unescape(" ".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml)))
        else:  # pdf
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            parts = []
            for page in reader.pages[:60]:
                parts.append(page.extract_text() or "")
                if sum(map(len, parts)) > TEXT_LIMIT:
                    break
            text = "\n".join(parts)
    except Exception:  # пошкоджений документ не повинен ламати завантаження
        return "failed", ""
    text = text.strip()[:TEXT_LIMIT]
    return ("indexed", text) if text else ("empty", "")
