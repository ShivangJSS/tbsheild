"""Files people upload (X-rays, reports): where they are kept, and the checks every upload goes through.
The type is recognised from the content, never from the file name, and the stored name is always made here."""
import uuid
from pathlib import Path

from ..config import settings

UPLOADS = Path(settings.uploads_dir) if settings.uploads_dir else Path(__file__).resolve().parents[2] / "uploads"
MAX_UPLOAD = 10 * 1024 * 1024
FILE_TYPES = {b"\xff\xd8\xff": ("image/jpeg", "jpg"), b"\x89PNG\r\n\x1a\n": ("image/png", "png"), b"%PDF-": ("application/pdf", "pdf")}


def looks_complete(kind: str, data: bytes) -> bool:
    """Beyond the first bytes: the file must also carry its end marker, so a few stray bytes are not accepted as a picture."""
    if len(data) < 100:
        return False
    tail = data[-65536:]
    return {"jpg": b"\xff\xd9" in tail, "png": b"IEND" in tail, "pdf": b"%%EOF" in data[-2048:]}[kind]


def file_type(data: bytes) -> tuple[str, str] | None:
    """(MIME type, extension) of a complete JPG, PNG or PDF; None for anything else."""
    found = next((v for magic, v in FILE_TYPES.items() if data.startswith(magic)), None)
    return found if found and looks_complete(found[1], data) else None


def store(folder: str, extension: str, data: bytes) -> str:
    """Writes the file under a new random name and returns its path inside the uploads folder."""
    target = UPLOADS / folder
    target.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{extension}"
    (target / name).write_bytes(data)
    return f"{folder}/{name}"


def discard(path: str) -> None:
    """Removes a file whose record could not be saved."""
    (UPLOADS / path).unlink(missing_ok=True)
