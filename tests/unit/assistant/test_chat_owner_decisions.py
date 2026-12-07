"""The owner's chat decisions of 2026-12-06: PDFs as text with OCR for
scans (CHAT-ATT-18), no chat caps but 50 MB per file (CHAT-SAFE-20), and
live drafts off until the first soak period ends (CHAT-SAFE-32)."""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.assistant import pdf
from stonks.assistant.attachments import PDF_TYPE, AttachmentError, AttachmentStore
from stonks.assistant.chat_store import ChatStore
from stonks.assistant.settings import AssistantConfig, AttachmentSettings
from stonks.config import DEFAULT_CONFIG_PATH, load_settings
from stonks.config_overrides.apply import apply_override
from stonks.config_overrides.catalog import find_setting
from tests.unit.assistant.chat_support import OWNER, make_state
from tests.unit.assistant.pdf_support import FakeOcr, scan_pdf, text_pdf

MB = 1024 * 1024


def _store(tmp_path: Path, *, ocr: object = None, **settings: object) -> AttachmentStore:
    s = AttachmentSettings(dir=tmp_path / "att", min_free_disk_mb=0, **settings)  # type: ignore[arg-type]
    return AttachmentStore(ChatStore(make_state(tmp_path)), s, tmp_path, ocr=ocr)  # type: ignore[arg-type]


# ---- CHAT-SAFE-20: no caps but one file's size ------------------------------------------


def test_the_only_chat_cap_is_50_mb_per_file():
    cfg = AssistantConfig()
    assert cfg.attachments.max_file_bytes == 50 * MB
    for gone in ("turns_per_minute", "max_tokens_per_day", "max_attachment_bytes_per_day"):
        assert gone not in AssistantConfig.model_fields
    assert "quota_bytes" not in AttachmentSettings.model_fields


def test_a_larger_file_gets_a_message_naming_the_cap(tmp_path):
    store = _store(tmp_path, max_file_bytes=2 * MB)
    with pytest.raises(AttachmentError) as err:
        store.add(OWNER, None, "big.txt", "text/plain", b"x" * (2 * MB + 1))
    assert err.value.code == "too_large" and err.value.status == 413
    assert "2 MB" in str(err.value)


def test_no_per_person_total(tmp_path):
    store = _store(tmp_path, max_file_bytes=1 * MB)
    for i in range(12):  # 12 MB stored, past any old per-person quota of this scale
        store.add(OWNER, None, f"n{i}.txt", "text/plain", b"y" * (MB - 10))


# ---- CHAT-ATT-18: PDFs as untrusted text, OCR for scans --------------------------------


def test_a_text_pdf_reaches_the_model_as_untrusted_text(tmp_path):
    store = _store(tmp_path)
    att = store.add(OWNER, None, "report.pdf", "application/pdf", text_pdf("Revenue grew", "Net"))
    assert att.kind == "text" and att.mime == PDF_TYPE
    assert att.meta["pages"] == 2 and att.meta["unreadPages"] == []
    parts, images = store.for_model(OWNER, [att.id], vision=False)
    (part,) = parts
    assert part.startswith('<attachment trust="untrusted" name="report.pdf">')
    assert "[page 1]\nRevenue grew" in part and "[page 2]\nNet" in part
    assert images == ()
    assert store.delete(OWNER, att.id)
    assert not any((tmp_path / "att").rglob("*.pdf.txt"))


def test_pages_past_the_cap_are_left_out_with_a_note(tmp_path):
    store = _store(tmp_path, max_pdf_pages=2)
    att = store.add(OWNER, None, "long.pdf", "", text_pdf("one", "two", "three"))
    (part,) = store.for_model(OWNER, [att.id], vision=True)[0]
    assert "three" not in part and "pages 3 to 3, past the page cap" in part


def test_a_scan_goes_through_ocr_when_an_engine_is_installed(tmp_path):
    ocr = FakeOcr("Dividend 0.42")
    store = _store(tmp_path, ocr=ocr)
    att = store.add(OWNER, None, "scan.pdf", "application/pdf", scan_pdf(2))
    assert ocr.calls == 2 and att.meta["ocrPages"] == [1, 2]
    (part,) = store.for_model(OWNER, [att.id], vision=False)[0]
    assert "[page 1 (OCR)]\nDividend 0.42" in part


def test_a_scan_without_ocr_says_it_could_not_be_read(tmp_path):
    store = _store(tmp_path, ocr=None)
    with pytest.raises(AttachmentError) as err:
        store.add(OWNER, None, "scan.pdf", "application/pdf", scan_pdf())
    assert err.value.code == "scan_unreadable"
    assert "scan" in str(err.value) and "OCR" in str(err.value)


def test_a_fake_pdf_and_a_broken_pdf_are_refused(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(AttachmentError, match="not a PDF"):
        store.add(OWNER, None, "x.pdf", "application/pdf", b"MZ\x00 not a pdf")
    with pytest.raises(AttachmentError, match="could not be read"):
        store.add(OWNER, None, "x.pdf", "application/pdf", b"%PDF-1.4\n garbage")


def test_ocr_is_found_only_in_auto_mode(monkeypatch):
    monkeypatch.setattr(pdf.shutil, "which", lambda name: "/usr/bin/tesseract")
    assert isinstance(pdf.default_ocr("auto"), pdf.TesseractOcr)
    assert pdf.default_ocr("off") is None
    monkeypatch.setattr(pdf.shutil, "which", lambda name: None)
    assert pdf.default_ocr("auto") is None


# ---- CHAT-SAFE-32: live drafts off until the soak period ends ----------------------------


def test_live_drafts_are_off_until_an_admin_ends_the_soak_period():
    settings = load_settings(DEFAULT_CONFIG_PATH)
    assert settings.assistant.attachments.max_file_bytes == 50 * MB
    assert settings.assistant.envelope.live_suggestions is False
    key = "assistant.envelope.live_suggestions"
    assert find_setting(settings, key) is not None
    ended = apply_override(settings, key, True)
    assert ended.assistant.envelope.live_suggestions is True
