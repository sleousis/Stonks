"""PDF attachments as text (CHAT-ATT-18).

A PDF is read page by page with ``pypdf`` (behind this module, so no
vendor type leaves it). A page with no text layer is a scan: its images go
through an :class:`OcrEngine` when one is installed, and otherwise the page
counts as unread. A PDF with no readable page at all is refused with a
plain reason, so the chat says the scan could not be read. Pages past
``max_pages`` are left out with a note. Nothing here runs code from the
file: no JavaScript, no forms, no links are followed.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Protocol

from stonks.logging import get_logger

_log = get_logger("stonks.assistant.pdf")


class PdfError(ValueError):
    """The PDF could not be read; ``code`` is the API error code."""

    def __init__(self, message: str, code: str = "invalid") -> None:
        super().__init__(message)
        self.code = code


class OcrEngine(Protocol):
    """Reads the text in one page image (PNG bytes)."""

    name: str

    def read(self, image_png: bytes) -> str: ...


class TesseractOcr:
    """Tesseract as a hidden child process (``tesseract stdin stdout``)."""

    name = "tesseract"

    def __init__(self, command: str, *, timeout_seconds: float = 30.0) -> None:
        self._command = command
        self._timeout = timeout_seconds

    def read(self, image_png: bytes) -> str:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        done = subprocess.run(  # a fixed program, the image on stdin
            [self._command, "stdin", "stdout"],
            input=image_png,
            capture_output=True,
            timeout=self._timeout,
            check=False,
            creationflags=flags,
        )
        if done.returncode != 0:
            raise PdfError("OCR failed on a page.", code="ocr_failed")
        return done.stdout.decode("utf-8", errors="replace")


def default_ocr(mode: str, *, timeout_seconds: float = 30.0) -> OcrEngine | None:
    """Tesseract when ``mode`` is auto and it is on the PATH, else None."""
    if mode != "auto":
        return None
    found = shutil.which("tesseract")
    return TesseractOcr(found, timeout_seconds=timeout_seconds) if found else None


@dataclass(frozen=True)
class PdfText:
    """The text of a PDF, page by page, and what could not be read."""

    pages: list[str]
    total_pages: int
    ocr_pages: list[int] = field(default_factory=list[int])
    unread_pages: list[int] = field(default_factory=list[int])

    @property
    def read_pages(self) -> int:
        return len(self.pages)

    def as_text(self) -> str:
        """Pages marked ``[page n]``, unread scans and left-out pages noted."""
        out: list[str] = []
        for number, text in enumerate(self.pages, start=1):
            if number in self.unread_pages:
                out.append(f"[page {number}: a scan that could not be read]")
                continue
            how = " (OCR)" if number in self.ocr_pages else ""
            out.append(f"[page {number}{how}]\n{text.strip()}")
        if self.total_pages > len(self.pages):
            out.append(
                f"[left out: pages {len(self.pages) + 1} to {self.total_pages}, past the page cap]"
            )
        return "\n\n".join(out)

    def meta(self) -> dict[str, object]:
        return {
            "pages": self.total_pages,
            "readPages": self.read_pages,
            "ocrPages": list(self.ocr_pages),
            "unreadPages": list(self.unread_pages),
        }


def _page_images(page: object, max_pixels: int) -> list[bytes]:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = max_pixels
    out: list[bytes] = []
    for img in getattr(page, "images", []):
        try:
            pil = img.image
            if pil is None:
                continue
            buf = io.BytesIO()
            pil.convert("RGB").save(buf, format="PNG")
            out.append(buf.getvalue())
        except Exception as exc:  # one bad image leaves the page unread, not the file
            _log.info("pdf.image_unreadable", error=str(exc))
    return out


def extract(
    data: bytes,
    *,
    max_pages: int,
    ocr: OcrEngine | None,
    max_pixels: int = 50_000_000,
) -> PdfText:
    """The text of ``data`` (a PDF). :class:`PdfError` when it is not a
    PDF, is locked, or has no page that could be read."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not data.lstrip()[:5].startswith(b"%PDF-"):
        raise PdfError("That file is not a PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise PdfError("Password-protected PDFs cannot be read.", code="pdf_locked")
        total = len(reader.pages)
    except PdfError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError):
        raise PdfError("That PDF could not be read.") from None
    if total == 0:
        raise PdfError("That PDF has no pages.")
    pages: list[str] = []
    ocr_pages: list[int] = []
    unread: list[int] = []
    for number in range(1, min(total, max_pages) + 1):
        try:
            page = reader.pages[number - 1]
            text = page.extract_text() or ""
        except Exception as exc:  # a broken page is noted, the rest still read
            _log.info("pdf.page_unreadable", page=number, error=str(exc))
            page, text = None, ""
        if text.strip():
            pages.append(text)
            continue
        read = ""
        if ocr is not None and page is not None:
            try:
                read = "\n".join(ocr.read(png) for png in _page_images(page, max_pixels))
            except (PdfError, subprocess.TimeoutExpired, OSError) as exc:
                _log.info("pdf.ocr_failed", page=number, error=str(exc))
                read = ""
        if read.strip():
            pages.append(read)
            ocr_pages.append(number)
        else:
            pages.append("")
            unread.append(number)
    if len(unread) == len(pages):
        if ocr is None:
            raise PdfError(
                "This PDF is a scan, and no OCR engine is installed to read it. "
                "Paste the text or attach a PDF with text in it.",
                code="scan_unreadable",
            )
        raise PdfError("No text could be read from this PDF.", code="scan_unreadable")
    return PdfText(pages=pages, total_pages=total, ocr_pages=ocr_pages, unread_pages=unread)
