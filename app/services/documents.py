"""Document downloads without filesystem writes; safe diagnostic logging."""
import logging
import traceback
from urllib.parse import quote

from fastapi.responses import Response

log = logging.getLogger(__name__)


def failure(exc: Exception, kind: str, identifier: str) -> str:
    # Do not log exception messages, locals, document contents or API credentials.
    frames = [(f.name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)]
    log.error("Document generation failed: format=%s record=%s exception=%s frames=%s",
              kind, identifier, type(exc).__name__, frames)
    if isinstance(exc, PermissionError):
        return "A document resource could not be accessed. Ask an administrator to check the logo and uploads volume permissions."
    if kind == "pdf" and isinstance(exc, (ImportError, OSError)):
        return "PDF generation is unavailable. Ask an administrator to check the document dependencies; Word can be downloaded separately."
    return "The document could not be generated. Please try again or ask an administrator to check the document generation logs."


def download(content: bytes, filename: str, kind: str) -> Response:
    media = "application/pdf" if kind == "pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return Response(content, media_type=media, headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename),
        "Cache-Control": "no-store",
    })
