"""Server sentences in the reader's language (REQ-QUAL-I18N-9)."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

from stonks.i18n import Catalogue, catalogue, languages, said_in_every_language, translated
from stonks.notify.events import BODY_MAX, Audience, Event
from stonks.notify.router import NotificationRouter
from stonks.store.state import SqliteState
from tools import server_words


@pytest.fixture(scope="module")
def texts():
    return dict(server_words.every_text())


@pytest.mark.parametrize("part", ["errors", "notifications", "emails"])
def test_every_server_text_has_its_words_in_every_language(texts, part):
    assert server_words.problems(part, texts[part]) == []


def test_the_reader_finds_texts_built_in_steps(texts):
    said = texts["notifications"].texts
    assert "Your password was changed" in said  # a module table
    assert "Trading stopped: {0}" in said  # a helper's return
    assert "Not you? Sign out everywhere else and change your password." in said
    assert len(texts["errors"].texts) > 500


def test_a_missing_text_is_a_problem():
    found = server_words.Found({"A sentence nobody put in Greek yet.": "x.py"})
    assert len(server_words.problems("errors", found)) == len(languages())


def test_the_most_exact_template_wins():
    words = Catalogue({"no job {0}": "J {0}", "no job {0} in lane {1}": "L {1} {0}"})
    assert words.text("no job a1 in lane lab") == "L lab a1"


def test_a_text_of_known_sentences_is_put_together():
    words = Catalogue({"Sold {0}.": "S {0}.", "Nothing else.": "N."})
    assert words.text("Sold A.US. Nothing else.") == "S A.US. N."


def test_a_text_with_one_unknown_sentence_stays_whole_in_english():
    words = Catalogue({"Nothing else.": "N."})
    assert words.text("Something new. Nothing else.") is None


def test_words_inside_a_part_are_translated_too():
    words = Catalogue({"{0} held": "H {0}", "{0} orders": "{0} O"})
    assert words.text("3 orders held") == "H 3 O"


def test_a_part_with_backslashes_or_braces_is_kept_as_it_is():
    words = Catalogue({"no file {0}": "F {0}"})
    assert words.text(r"no file C:\1\{0}") == r"F C:\1\{0}"


def test_an_error_is_said_in_both_languages():
    said = said_in_every_language("no draft with id d7")
    assert said is not None
    assert said["en"] == "no draft with id d7"
    assert "d7" in said["el"]
    assert said["el"] != said["en"]
    assert said_in_every_language("words nobody knows here") is None


def test_no_language_and_english_change_nothing():
    assert translated("notifications", "Trading stopped", None) == "Trading stopped"
    assert translated("notifications", "Trading stopped", "en") == "Trading stopped"
    assert translated("notifications", "Trading stopped", "xx") == "Trading stopped"


def test_an_email_keeps_its_lines_and_its_link():
    from stonks.signup.mailer import reset_email, security_email

    link = "https://stonks.example/reset#token=abc"
    body = translated("emails", reset_email(link, 30).body, "el")
    assert f":\n{link}\n\n" in body
    assert "30 λεπτά" in body
    assert body.endswith("\n")
    mail = security_email("Your password was changed", "From Home network.", link)
    assert translated("emails", mail.subject, "el") == "Stonks: Ο κωδικός σας άλλαξε"


def test_greek_text_has_no_long_dash():
    for part in ("errors", "notifications", "emails"):
        words = catalogue(part, "el")
        assert words is not None
        for target in words._texts.values():
            assert "\u2014" not in target


NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def _person(state: SqliteState, uid: str, language: str | None) -> str:
    state.execute(
        "INSERT INTO users (id, email, display_name, role, kind, created_at, language)"
        " VALUES (?, ?, ?, 'trader', 'human', ?, ?)",
        [uid, f"{uid}@example.com", uid, NOW.isoformat(), language],
    )
    return uid


def _sent(state: SqliteState, uid: str) -> tuple[str, str]:
    row = state.sql("SELECT title, body FROM notification_outbox WHERE user_id = ?", [uid])[0]
    return row["title"], row["body"]


def test_each_person_hears_in_their_own_language(state: SqliteState):
    people = [_person(state, "u_en", None), _person(state, "u_el", "el")]
    NotificationRouter(state, {}, clock=lambda: NOW).publish(
        Event(
            category="system",
            title="Your password was changed",
            body="From Home network. Not you? Sign out everywhere else and change your password.",
            audience=Audience.users(*people),
        )
    )
    assert _sent(state, "u_en")[0] == "Your password was changed"
    title, body = _sent(state, "u_el")
    assert title == "Ο κωδικός σας άλλαξε"
    assert "Αποσυνδεθείτε" in body
    feed = state.sql("SELECT title FROM alerts WHERE user_id = 'u_el'")
    assert feed[0]["title"] == title


def test_a_text_longer_than_its_limit_is_translated_from_the_whole_of_it(state: SqliteState):
    uid = _person(state, "u_el", "el")
    long = (
        "Check every risk limit and its last change, the halts that tripped this quarter, the"
        " newest restore test and the soak of each real-money portfolio, and run the Stop trading"
        " drill (stonks halts drill). Then sign the review off on the Halts page. Nothing is"
        " blocked while it waits."
    )
    assert len(long) > BODY_MAX
    NotificationRouter(state, {}, clock=lambda: NOW).publish(
        Event(category="system", title="Trading stopped", body=long, audience=Audience.users(uid))
    )
    assert _sent(state, uid)[1].startswith("Ελέγξτε κάθε όριο")


def test_hidden_amounts_stay_hidden_in_greek(state: SqliteState):
    from stonks.notify.prefs import PreferenceStore

    uid = _person(state, "u_el", "el")
    state.execute(
        "INSERT INTO notification_settings (user_id, hide_amounts, updated_at) VALUES (?, 1, ?)",
        [uid, NOW.isoformat()],
    )
    assert PreferenceStore(state).settings(uid).hide_amounts
    NotificationRouter(state, {}, clock=lambda: NOW).publish(
        Event(
            category="risk",
            title="Trading stopped",
            body="New buys are blocked for My $12,345.67 book.",
            audience=Audience.users(uid),
        )
    )
    body = _sent(state, uid)[1]
    assert "12,345" not in body
    assert body.startswith("Οι νέες αγορές")


@pytest.mark.parametrize(
    "text",
    ["a. " * 60, "a. " * 1300, "in lane " * 480, "no job " * 500 + ". ", "x: " * 900],
    ids=["sentences", "many sentences", "one word again", "a template's start", "colons"],
)
def test_no_text_from_outside_keeps_a_message_waiting(text):
    """Names and headlines reach these texts. With regular expressions 600
    characters once took 46 seconds."""
    import time

    from stonks.i18n import catalogue

    catalogue("notifications", "el"), catalogue("errors", "el")  # read before the clock starts
    begun = time.process_time()
    translated("notifications", text, "el")
    said_in_every_language(text)
    assert time.process_time() - begun < 2


def test_a_hole_takes_the_least_it_can_and_a_repeated_one_must_agree():
    words = Catalogue({"from {0} to {1}": "A {0} B {1}", "{0} is like {0}": "S {0}"})
    assert words.text("from a to b to c") == "A a B b to c"
    assert words.text("tea is like tea") == "S tea"
    assert words.text("tea is like milk") is None
    assert words.text("from  to b") is None


def test_a_screen_alert_about_names_that_left_is_all_greek():
    from stonks.screener.alerts import finding_text, finding_title

    for new, dropped in ((["A.US"], ["B.US"]), ([], ["B.US"]), ([], ["B.US", "C.US"])):
        for text in (
            finding_title("Φθηνές", len(new), len(dropped)),
            finding_text(new, dropped, 7),
        ):
            greek = translated("notifications", text, "el")
            assert not re.search(r"\b(name|names|left|match|matches|longer)\b", greek), greek
