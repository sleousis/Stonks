"""Hits of a chat search the full text index cannot make (REQ-QUAL-I18N-10)."""

from __future__ import annotations

from stonks.assistant.word_match import search_words, snippet


def test_a_long_text_is_cut_around_the_first_hit():
    text = " ".join(
        [*(f"λέξη{i}" for i in range(20)), "Μέρισμα.", *(f"τέλος{i}" for i in range(20))]
    )
    got = snippet(text, search_words("μερισ"))
    assert got == (
        "...λέξη16 λέξη17 λέξη18 λέξη19 \x02Μέρισμα\x03. "
        + " ".join(f"τέλος{i}" for i in range(7))
        + "..."
    )


def test_every_word_must_start_a_word():
    assert (
        snippet("οι τιμές ανεβαίνουν", search_words("ΤΙΜΕΣ ανεβ")) == "οι \x02τιμές\x03 ανεβαίνουν"
    )
    assert snippet("οι τιμές ανεβαίνουν", search_words("τιμες πεφτουν")) is None
    assert snippet("οι τιμές", search_words("…")) is None


def test_accents_in_pieces_stay_in_the_word():
    decomposed = "με\u0301ρισμα τώρα"
    assert snippet(decomposed, search_words("μέρισμα")) == "\x02με\u0301ρισμα\x03 τώρα"
