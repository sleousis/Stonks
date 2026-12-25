"""Attachments: text files, PDFs and images people add to a message (design 6.5).

Files go under ``[assistant.attachments] dir`` (outside every served
path), named by id, never by the uploaded name. Images are decoded with a
pixel cap (no decompression bombs), re-encoded without metadata, and a
smaller copy is kept for the model and a thumbnail for the console. Text
reaches the model wrapped as ``<attachment trust="untrusted">``. A PDF is
kept as uploaded with its extracted text beside it (:mod:`stonks.assistant.pdf`,
CHAT-ATT-18); the text reaches the model the same way. A CSV reaches the
model as a short table with its row count (:mod:`stonks.assistant.tabular`,
CHAT-ATT-17), and text that is not UTF-8 is refused, never guessed. A
video arrives as frames the browser took (no video decoding on the server). The only size
limit is one file's bytes (CHAT-SAFE-20): no per-person totals.
"""

from __future__ import annotations

import hashlib
import io
import json
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from stonks.assistant import pdf, tabular
from stonks.assistant.chat_store import ChatStore, now_iso
from stonks.assistant.settings import AttachmentSettings

TEXT_TYPES = {
    "text/plain",
    "text/markdown",
    "text/csv",
    "text/tab-separated-values",
    "application/json",
    "text/x-python",
    "application/x-yaml",
    "text/yaml",
}
TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".py", ".yaml", ".yml", ".log", ".tsv"}
IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
PDF_TYPE = "application/pdf"
#: Text files read as a table (CHAT-ATT-17), by suffix and by type.
CSV_SUFFIXES = {".csv": None, ".tsv": "\t"}
CSV_TYPES = {"text/csv": None, "text/tab-separated-values": "\t"}
#: The only formats Pillow may open (no EPS, PSD, BMP, ...: fewer decoders).
PIL_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")
#: Types a browser would render as a page or a script: refused (spec 6.5).
ACTIVE_TYPES = {
    "text/html",
    "application/xhtml+xml",
    "image/svg+xml",
    "text/xml",
    "application/xml",
    "text/javascript",
    "application/javascript",
}
ACTIVE_SUFFIXES = {".html", ".htm", ".xhtml", ".svg", ".svgz", ".xml", ".js", ".mjs"}
ACTIVE_PREFIXES = (b"<!doctype html", b"<html", b"<svg", b"<?xml", b"<script")
#: Characters of one text attachment sent to the model.
MAX_TEXT_CHARS = 60_000
THUMB_SIDE = 256


class AttachmentError(ValueError):
    def __init__(self, message: str, code: str = "invalid", status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def sniff_image(data: bytes) -> str | None:
    """The image type from the first bytes, or None."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass(frozen=True)
class Attachment:
    id: str
    owner_id: str
    conversation_id: str | None
    kind: str
    name: str
    mime: str
    size_bytes: int
    rel_path: str
    model_rel_path: str | None
    thumb_rel_path: str | None
    width: int | None
    height: int | None
    meta: dict[str, Any]
    created_at: str


def _row(r: Any) -> Attachment:
    return Attachment(
        r["id"],
        r["owner_id"],
        r["conversation_id"],
        r["kind"],
        r["name"],
        r["mime"],
        int(r["size_bytes"]),
        r["rel_path"],
        r["model_rel_path"],
        r["thumb_rel_path"],
        r["width"],
        r["height"],
        json.loads(r["meta_json"] or "{}"),
        r["created_at"],
    )


def _safe_name(name: str) -> str:
    base = Path(name.replace("\\", "/")).name.strip() or "file"
    return "".join(ch for ch in base if ch.isprintable())[:120]


def _size_words(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _stand_in(att: Attachment, name: str) -> str:
    """What a model without vision reads for an image or video (CHAT-ATT-10):
    the name and size, and a video's length, never the pixels."""
    size = _size_words(int(att.meta.get("uploadBytes") or att.size_bytes))
    if att.kind == "video":
        seconds = float(att.meta.get("durationSeconds") or 0)
        return (
            f'[The person attached the video "{name}" ({seconds:.0f} s, {size}). This model'
            " cannot see video frames, so only the length and size are sent.]"
        )
    return (
        f'[The person attached the image "{name}" ({size}). This model cannot see images,'
        " so only the name and size are sent.]"
    )


class AttachmentStore:
    def __init__(
        self,
        store: ChatStore,
        settings: AttachmentSettings,
        root: Path,
        *,
        ocr: pdf.OcrEngine | Literal["auto"] | None = "auto",
    ) -> None:
        self._open = store._open  # pyright: ignore[reportPrivateUsage]
        self.settings = settings
        self.ocr = (
            pdf.default_ocr(settings.ocr, timeout_seconds=settings.ocr_timeout_seconds)
            if ocr == "auto"
            else ocr
        )
        self.root = root if settings.dir.is_absolute() else root / settings.dir
        if settings.dir.is_absolute():
            self.root = settings.dir

    def path(self, rel: str) -> Path:
        full = (self.root / rel).resolve()
        if self.root.resolve() not in full.parents:
            raise AttachmentError("bad attachment path", code="not_found", status=404)
        return full

    def get(self, owner_id: str, attachment_id: str) -> Attachment | None:
        with self._open() as state:
            rows = state.sql(
                "SELECT * FROM assistant_attachments WHERE id = ? AND owner_id = ?",
                [attachment_id, owner_id],
            )
        return _row(rows[0]) if rows else None

    def many(self, owner_id: str, ids: list[str]) -> list[Attachment]:
        """The owner's attachments among ``ids``, in that order (others' are skipped)."""
        if not ids:
            return []
        marks = ", ".join("?" * len(ids))
        with self._open() as state:
            rows = state.sql(
                f"SELECT * FROM assistant_attachments WHERE owner_id = ? AND id IN ({marks})",
                [owner_id, *ids],
            )
        by_id = {r["id"]: _row(r) for r in rows}
        return [by_id[i] for i in ids if i in by_id]

    def _check_room(self, size: int) -> None:
        s = self.settings
        if size > s.max_file_bytes:
            raise AttachmentError(
                f"The file is larger than {s.max_file_bytes // (1024 * 1024)} MB,"
                " the most one file may be.",
                code="too_large",
                status=413,
            )
        self.root.mkdir(parents=True, exist_ok=True)
        free_mb = shutil.disk_usage(self.root).free // (1024 * 1024)
        if free_mb < s.min_free_disk_mb:
            raise AttachmentError(
                "The server is low on disk; uploads are paused.", code="disk_low", status=507
            )

    def add(
        self, owner_id: str, conversation_id: str | None, name: str, mime: str, data: bytes
    ) -> Attachment:
        self._check_room(len(data))
        name = _safe_name(name)
        mime = (mime or "").split(";")[0].strip().lower()
        suffix = Path(name).suffix.lower()
        sniffed = sniff_image(data)
        if sniffed is not None:  # the bytes decide, not the name or the browser's type
            return self._image(owner_id, conversation_id, name, data)
        if mime in IMAGE_TYPES:
            raise AttachmentError("That image could not be read.")
        if data.lstrip()[:5].startswith(b"%PDF-"):
            return self._pdf(owner_id, conversation_id, name, data)
        if mime == PDF_TYPE or suffix == ".pdf":
            raise AttachmentError("That file is not a PDF.")
        head = data[:512].removeprefix(b"\xef\xbb\xbf").lstrip().lower()
        if mime in ACTIVE_TYPES or suffix in ACTIVE_SUFFIXES or head.startswith(ACTIVE_PREFIXES):
            raise AttachmentError(
                "Web pages, SVG and XML files cannot be attached.", code="unsupported", status=415
            )
        if mime in TEXT_TYPES or mime.startswith("text/") or suffix in TEXT_SUFFIXES:
            try:
                tabular.decode_utf8(data)
            except tabular.EncodingProblem as exc:
                # reported, never guessed (CHAT-ATT-17): a wrong guess changes the numbers
                raise AttachmentError(
                    f"This file is not UTF-8 text (the first bad byte is byte {exc.position + 1})."
                    " Save it as UTF-8 and attach it again.",
                    code="bad_encoding",
                ) from None
            # only a known text type is kept; anything else is served as plain text
            stored = mime if mime in TEXT_TYPES else "text/plain"
            if suffix in CSV_SUFFIXES or mime in CSV_TYPES:
                sep = CSV_SUFFIXES.get(suffix) or CSV_TYPES.get(mime)
                return self._csv(owner_id, conversation_id, name, stored, data, sep)
            return self._store(owner_id, conversation_id, "text", name, stored, data, ".txt")
        raise AttachmentError(
            "Attach text files, PDFs or images (PNG, JPEG, WebP, GIF).",
            code="unsupported",
            status=415,
        )

    def _csv(
        self,
        owner_id: str,
        conversation_id: str | None,
        name: str,
        mime: str,
        data: bytes,
        delimiter: str | None,
    ) -> Attachment:
        """A CSV kept as uploaded, with the table summary the model reads beside it."""
        s = self.settings
        try:
            table = tabular.summarize(
                data, delimiter=delimiter, max_rows=s.max_csv_rows, max_columns=s.max_csv_columns
            )
        except tabular.TableProblem:  # not a table the reader can split: plain text
            return self._store(owner_id, conversation_id, "text", name, mime, data, ".txt")
        text = table.as_text().encode("utf-8")
        att = self._store(
            owner_id,
            conversation_id,
            "text",
            name,
            mime,
            data,
            ".txt",
            extra={"meta": table.meta(), "extra_bytes": len(text)},
        )
        return self._beside(owner_id, att, f"{owner_id}/{att.id}.table.txt", text)

    def _beside(self, owner_id: str, att: Attachment, model_rel: str, text: bytes) -> Attachment:
        """Write the text the model reads next to the stored file."""
        (self.root / model_rel).write_bytes(text)
        with self._open() as state:
            state.execute(
                "UPDATE assistant_attachments SET model_rel_path = ? WHERE id = ?",
                [model_rel, att.id],
            )
        found = self.get(owner_id, att.id)
        assert found is not None
        return found

    def _pdf(
        self, owner_id: str, conversation_id: str | None, name: str, data: bytes
    ) -> Attachment:
        s = self.settings
        try:
            read = pdf.extract(
                data, max_pages=s.max_pdf_pages, ocr=self.ocr, max_pixels=s.max_pixels
            )
        except pdf.PdfError as exc:
            raise AttachmentError(str(exc), code=exc.code) from None
        text = read.as_text().encode("utf-8")
        # kind text: it reaches the model as text; the mime says it is a PDF
        att = self._store(
            owner_id,
            conversation_id,
            "text",
            name,
            PDF_TYPE,
            data,
            ".pdf",
            extra={"meta": read.meta(), "extra_bytes": len(text)},
        )
        return self._beside(owner_id, att, f"{owner_id}/{att.id}.pdf.txt", text)

    def _store(
        self,
        owner_id: str,
        conversation_id: str | None,
        kind: str,
        name: str,
        mime: str,
        data: bytes,
        suffix: str,
        *,
        extra: dict[str, Any] | None = None,
    ) -> Attachment:
        aid = f"att_{secrets.token_hex(8)}"
        rel = f"{owner_id}/{aid}{suffix}"
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        x = extra or {}
        with self._open() as state:
            state.execute(
                "INSERT INTO assistant_attachments (id, owner_id, conversation_id, kind, name,"
                " mime, size_bytes, sha256, rel_path, model_rel_path, thumb_rel_path, width,"
                " height, meta_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    aid,
                    owner_id,
                    conversation_id,
                    kind,
                    name,
                    mime,
                    len(data) + int(x.get("extra_bytes", 0)),
                    hashlib.sha256(data).hexdigest(),
                    rel,
                    x.get("model_rel"),
                    x.get("thumb_rel"),
                    x.get("width"),
                    x.get("height"),
                    json.dumps(x.get("meta") or {}),
                    now_iso(),
                ],
            )
        found = self.get(owner_id, aid)
        assert found is not None
        return found

    def _encode(self, data: bytes, side: int) -> tuple[bytes, int, int]:
        from PIL import Image

        Image.MAX_IMAGE_PIXELS = self.settings.max_pixels
        try:
            with Image.open(io.BytesIO(data), formats=PIL_FORMATS) as img:
                # the header gives the size: refuse before decoding a single pixel
                width, height = img.size
                if max(width, height) > self.settings.max_image_side:
                    raise AttachmentError(
                        f"Images may be at most {self.settings.max_image_side} px on a side."
                    )
                if width * height > self.settings.max_pixels:
                    raise AttachmentError("That image has too many pixels.")
                img.load()
                frame = img.convert("RGB")
        except AttachmentError:
            raise
        except Exception:  # Pillow raises many kinds (bomb, truncated, unknown)
            raise AttachmentError("That image could not be read.") from None
        frame.thumbnail((side, side))
        out = io.BytesIO()
        frame.save(out, format="JPEG", quality=85)  # no EXIF: metadata dropped
        return out.getvalue(), width, height

    def _image(
        self, owner_id: str, conversation_id: str | None, name: str, data: bytes
    ) -> Attachment:
        clean, width, height = self._encode(data, self.settings.max_image_side)
        model_copy, _, _ = self._encode(clean, self.settings.model_image_side)
        thumb, _, _ = self._encode(clean, THUMB_SIDE)
        att = self._store(
            owner_id,
            conversation_id,
            "image",
            name,
            "image/jpeg",
            clean,
            ".jpg",
            extra={
                "width": width,
                "height": height,
                "extra_bytes": len(model_copy) + len(thumb),
                # the size the person chose, named to a model without vision
                "meta": {"uploadBytes": len(data)},
            },
        )
        model_rel = f"{owner_id}/{att.id}.model.jpg"
        thumb_rel = f"{owner_id}/{att.id}.thumb.jpg"
        (self.root / model_rel).write_bytes(model_copy)
        (self.root / thumb_rel).write_bytes(thumb)
        with self._open() as state:
            state.execute(
                "UPDATE assistant_attachments SET model_rel_path = ?, thumb_rel_path = ? WHERE id = ?",
                [model_rel, thumb_rel, att.id],
            )
        found = self.get(owner_id, att.id)
        assert found is not None
        return found

    def add_video(
        self, owner_id: str, conversation_id: str | None, frames: list[bytes], meta: dict[str, Any]
    ) -> Attachment:
        s = self.settings
        if not frames or len(frames) > s.max_frames:
            raise AttachmentError(f"Send between 1 and {s.max_frames} frames.")
        try:
            # the console's VideoMeta says durationS; durationSeconds is the stored name
            seconds = float(meta.get("durationS") or meta.get("durationSeconds") or 0)
        except (TypeError, ValueError):
            raise AttachmentError("durationSeconds must be a number.") from None
        if seconds > s.max_video_seconds:
            raise AttachmentError(f"Videos may be at most {s.max_video_seconds} s long.")
        self._check_room(sum(len(f) for f in frames))
        encoded = [self._encode(f, s.model_image_side)[0] for f in frames]
        bundle = json.dumps([e.hex() for e in encoded]).encode()
        name = _safe_name(str(meta.get("name") or "video"))
        return self._store(
            owner_id,
            conversation_id,
            "video",
            name,
            "video/frames",
            bundle,
            ".frames.json",
            extra={"meta": {"frames": len(encoded), "durationSeconds": seconds}},
        )

    def frames(self, att: Attachment) -> list[bytes]:
        raw = json.loads(self.path(att.rel_path).read_bytes())
        return [bytes.fromhex(h) for h in raw]

    def delete(self, owner_id: str, attachment_id: str) -> bool:
        att = self.get(owner_id, attachment_id)
        if att is None:
            return False
        for rel in (att.rel_path, att.model_rel_path, att.thumb_rel_path):
            if rel:
                self.path(rel).unlink(missing_ok=True)
        with self._open() as state:
            state.execute("DELETE FROM assistant_attachments WHERE id = ?", [attachment_id])
        return True

    def for_model(
        self, owner_id: str, ids: list[str], *, vision: bool
    ) -> tuple[list[str], tuple[bytes, ...]]:
        """Text parts and images of a message's attachments, for the prompt.
        Only the owner's files: an id of someone else's file is skipped."""
        parts: list[str] = []
        images: list[bytes] = []
        for att in self.many(owner_id, ids):
            name = att.name.replace('"', "'")
            if att.kind == "text":
                # a PDF's text (never its bytes) or a CSV's table, else the file
                rel = att.model_rel_path or (None if att.mime == PDF_TYPE else att.rel_path)
                if rel is None:
                    continue
                text = self.path(rel).read_text(encoding="utf-8", errors="replace")
                cut = text[:MAX_TEXT_CHARS]
                more = (
                    f"\n[cut: {len(text) - len(cut)} more characters]"
                    if len(text) > len(cut)
                    else ""
                )
                body = cut.replace("</attachment", "&lt;/attachment")
                parts.append(
                    f'<attachment trust="untrusted" name="{name}">\n{body}{more}\n</attachment>'
                )
            elif not vision:
                parts.append(_stand_in(att, name))
            elif att.kind == "image" and att.model_rel_path:
                images.append(self.path(att.model_rel_path).read_bytes())
            elif att.kind == "video":
                images.extend(self.frames(att))
                parts.append(f'[Frames of the video "{name}" follow, in order.]')
        return parts, tuple(images)
