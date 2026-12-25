"""CSV attachments (CHAT-ATT-17): parsed with a row and a column cap, the
model gets the header, the row count and the first rows with a note when
rows or columns were left out, and a file that is not UTF-8 is refused with
the place of the first bad byte, never decoded by a guess."""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.assistant import tabular
from stonks.assistant.attachments import AttachmentError, AttachmentStore
from stonks.assistant.chat_store import ChatStore
from stonks.assistant.settings import AttachmentSettings
from tests.unit.assistant.chat_support import OWNER, make_state


def _store(tmp_path: Path, **settings: object) -> AttachmentStore:
    s = AttachmentSettings(dir=tmp_path / "att", min_free_disk_mb=0, **settings)  # type: ignore[arg-type]
    return AttachmentStore(ChatStore(make_state(tmp_path)), s, tmp_path, ocr=None)


def _csv(rows: int, cols: int = 3, sep: str = ",") -> bytes:
    head = sep.join(f"c{j}" for j in range(cols))
    body = [sep.join(f"r{i}v{j}" for j in range(cols)) for i in range(rows)]
    return ("\n".join([head, *body]) + "\n").encode()


# ---- the summary ------------------------------------------------------------------------


def test_a_small_csv_reaches_the_model_whole_with_its_counts():
    out = tabular.summarize(_csv(2), delimiter=None, max_rows=10, max_columns=10)
    assert out.rows == 2 and out.columns == 3
    assert out.truncated is False
    text = out.as_text()
    assert text.splitlines()[0] == "CSV table: 2 data rows, 3 columns."
    assert "c0,c1,c2\nr0v0,r0v1,r0v2\nr1v0,r1v1,r1v2" in text
    assert "truncated" not in text


def test_rows_past_the_cap_are_counted_and_left_out_with_a_note():
    out = tabular.summarize(_csv(25), delimiter=None, max_rows=10, max_columns=10)
    assert out.rows == 25 and out.shown_rows == 10 and out.truncated
    text = out.as_text()
    assert "CSV table: 25 data rows, 3 columns." in text
    assert "r9v0" in text and "r10v0" not in text
    assert "[truncated: the first 10 of 25 data rows are shown]" in text
    # the note sits under the counts, so a cut at the end of a long table keeps it
    assert text.splitlines()[1].startswith("[truncated:")


def test_columns_past_the_cap_are_left_out_with_a_note():
    out = tabular.summarize(_csv(2, cols=6), delimiter=None, max_rows=10, max_columns=4)
    assert out.columns == 6 and out.truncated
    text = out.as_text()
    assert "c0,c1,c2,c3\n" in text and "c4" not in text and "r0v5" not in text
    assert "[truncated: the first 4 of 6 columns are shown]" in text


def test_the_separator_is_read_from_the_file():
    semi = tabular.summarize(_csv(2, sep=";"), delimiter=None, max_rows=10, max_columns=10)
    assert semi.columns == 3
    tab = tabular.summarize(_csv(2, sep="\t"), delimiter="\t", max_rows=10, max_columns=10)
    assert tab.columns == 3 and "c0,c1,c2" in tab.as_text()


def test_quoted_fields_with_commas_and_newlines_stay_one_cell():
    data = b'name,note\n"Acme, Inc.","line one\nline two"\n'
    out = tabular.summarize(data, delimiter=None, max_rows=10, max_columns=10)
    assert out.rows == 1 and out.columns == 2
    assert '"Acme, Inc.","line one\nline two"' in out.as_text()


def test_a_byte_order_mark_is_not_part_of_the_first_header():
    out = tabular.summarize(b"\xef\xbb\xbfa,b\n1,2\n", delimiter=None, max_rows=10, max_columns=10)
    assert out.as_text().splitlines()[1] == "a,b"


def test_an_empty_csv_says_so():
    out = tabular.summarize(b"", delimiter=None, max_rows=10, max_columns=10)
    assert out.rows == 0 and out.columns == 0
    assert out.as_text().splitlines()[0] == "CSV table: 0 data rows, 0 columns."


def test_a_broken_encoding_is_reported_with_its_place_not_guessed():
    data = "price,name\n10,Soci\u00e9t\u00e9\n".encode("latin-1")
    with pytest.raises(tabular.EncodingProblem) as err:
        tabular.decode_utf8(data)
    assert err.value.position == data.index(b"\xe9")


# ---- through the attachment store -------------------------------------------------------


def test_a_csv_attachment_sends_the_summary_and_keeps_the_file(tmp_path):
    store = _store(tmp_path, max_csv_rows=5, max_csv_columns=10)
    data = _csv(40)
    att = store.add(OWNER, None, "prices.csv", "text/csv", data)
    assert att.kind == "text" and att.mime == "text/csv"
    assert att.meta == {"rows": 40, "columns": 3, "truncated": True}
    assert store.path(att.rel_path).read_bytes() == data  # the download is the file itself
    (part,), images = store.for_model(OWNER, [att.id], vision=False)
    assert part.startswith('<attachment trust="untrusted" name="prices.csv">')
    assert "CSV table: 40 data rows, 3 columns." in part
    assert "[truncated: the first 5 of 40 data rows are shown]" in part
    assert "r5v0" not in part and images == ()
    assert store.delete(OWNER, att.id)
    assert not [p for p in (tmp_path / "att").rglob("*") if p.is_file()]


def test_a_tsv_is_read_with_tabs(tmp_path):
    store = _store(tmp_path)
    att = store.add(OWNER, None, "t.tsv", "text/tab-separated-values", _csv(1, sep="\t"))
    assert att.meta["columns"] == 3


def test_a_csv_that_is_not_utf8_is_refused_with_a_plain_reason(tmp_path):
    store = _store(tmp_path)
    data = "price,name\n10,Soci\u00e9t\u00e9\n".encode("latin-1")
    with pytest.raises(AttachmentError) as err:
        store.add(OWNER, None, "fr.csv", "text/csv", data)
    assert err.value.code == "bad_encoding" and err.value.status == 422
    assert "UTF-8" in str(err.value) and f"byte {data.index(b'\xe9') + 1}" in str(err.value)


def test_any_text_file_that_is_not_utf8_gets_the_same_code(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(AttachmentError) as err:
        store.add(OWNER, None, "notes.txt", "text/plain", b"caf\xe9\n")
    assert err.value.code == "bad_encoding"


def test_plain_text_files_are_not_summarised(tmp_path):
    store = _store(tmp_path)
    att = store.add(OWNER, None, "notes.txt", "text/plain", b"a,b\n1,2\n")
    assert att.model_rel_path is None and att.meta == {}
    (part,), _ = store.for_model(OWNER, [att.id], vision=False)
    assert "CSV table" not in part


def test_the_caps_are_settings_with_sane_defaults():
    s = AttachmentSettings()
    assert s.max_csv_rows == 200 and s.max_csv_columns == 50
