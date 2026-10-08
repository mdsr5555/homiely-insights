"""Shipment document validation, reusing existing order attachment size/image checks."""
import io
from pathlib import Path
import zipfile
from app.services.orders import OrderError, check_attachment, GENERATED_TYPES


def check_document(filename, data):
    extension = Path(filename.replace("\\", "/")).suffix.lower().lstrip(".")
    if extension in {"pdf", "jpg", "jpeg", "png"}:
        kind = check_attachment(filename, data)
        return kind, GENERATED_TYPES[kind]
    if not data or len(data) > 10 * 1024 * 1024:
        raise OrderError("Attachments must be non-empty and at most 10 MB each.")
    types = {"doc":"application/msword", "xls":"application/vnd.ms-excel",
        "docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "gif":"image/gif", "webp":"image/webp"}
    valid = False
    if extension in {"doc", "xls"}:
        valid = data.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
    elif extension in {"docx", "xlsx"}:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
                required = "word/document.xml" if extension == "docx" else "xl/workbook.xml"
                valid = required in names and "[Content_Types].xml" in names and not any(n.lower().endswith("vbaproject.bin") for n in names)
        except (zipfile.BadZipFile, ValueError):
            pass
    elif extension == "gif":
        valid = data.startswith((b"GIF87a", b"GIF89a"))
    elif extension == "webp":
        valid = data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    if not valid:
        raise OrderError("Choose a valid PDF, Word, Excel, JPG, PNG, GIF or WebP file.")
    return extension, types[extension]
