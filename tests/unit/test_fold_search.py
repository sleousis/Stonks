"""Search text is folded one way on the server and in the console (REQ-QUAL-I18N-10)."""

from __future__ import annotations

import pytest

from stonks.core.text import fold_search
from stonks.store.state import SqliteState


@pytest.mark.parametrize(
    ("typed", "shown"),
    [("μερισμα", "Μέρισμα"), ("ΤΙΜΕΣ", "τιμές"), ("προιον", "Προϊόν"), ("nestle", "Nestlé")],
)
def test_case_accents_and_the_last_sigma_never_matter(typed, shown):
    assert fold_search(typed) == fold_search(shown)


def test_sqlite_can_match_folded_names(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as state:
        found = state.sql("SELECT fold('Μέρισμα') LIKE '%μερισ%', fold(NULL)")
    assert tuple(found[0]) == (1, None)
