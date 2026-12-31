"""Source guards for the chat's intent rules:

- CHAT-SAFE-28: the assistant has no human name, face or persona. The
  prompt forbids one and the console draws no avatar for it.
- CHAT-SAFE-29: no streaks, usage badges or re-engagement notifications.
  Only two assistant blocks publish notifications: the admins' model-server
  incident notice and the briefing a person turned on themselves
  (``briefing_prefs``, research only). Anything new that notifies must be
  added here on purpose, with its reason.
"""

from __future__ import annotations

import re
from pathlib import Path

from stonks.assistant.prompt import CHAT_RULES

ROOT = Path(__file__).resolve().parents[3]
SERVER = [ROOT / "src/stonks/assistant", *sorted((ROOT / "src/stonks/app").glob("assistant*.py"))]
CONSOLE = ROOT / "web/src/app/pages/assistant"

#: Assistant modules that may publish a notification, and why.
NOTIFIERS = {
    "src/stonks/app/assistant.py": "tells admins once per model server incident",
    "src/stonks/app/briefings.py": "the briefing a person turned on, plus the admin notice",
    # a schedule the person made themselves, with one switch that pauses all
    "src/stonks/app/assistant_tasks.py": "the answer of a task the person set up (CHAT-TASK-5)",
    # "Tell me when an answer is ready" (off by default): only a turn the
    # person started, while they are away (CHAT-PHONE-10)
    "src/stonks/app/assistant_chat.py": "publishes the ready notice of a turn the person started",
    "src/stonks/assistant/ready_notice.py": "builds that notice: one fixed sentence",
}

#: notify modules that only read settings and never send anything: the
#: confirm card of a price alert shows which channels it would use.
READ_ONLY_NOTIFY = {"channels", "prefs"}

#: An import of stonks.notify, with the submodule when there is one.
_IMPORTS = re.compile(r"(?:from|import)\s+stonks\.notify(?:\.(\w+))?")


def _sends(text: str) -> list[str]:
    """The notify modules ``text`` imports that can send something."""
    return [m for m in _IMPORTS.findall(text) if m not in READ_ONLY_NOTIFY]


def _files(base: Path, suffix: str) -> list[Path]:
    if base.is_file():
        return [base]
    return [p for p in base.rglob(f"*{suffix}") if not p.name.endswith(".spec.ts")]


def _console() -> list[Path]:
    return _files(CONSOLE, ".ts") + _files(CONSOLE, ".html")


def test_the_prompt_forbids_a_persona_excitement_and_a_confidence():
    rules = CHAT_RULES.lower()
    assert "no persona, no name" in rules
    assert "no excitement" in rules and "never a\n  numeric confidence" in rules


def test_the_console_draws_no_avatar_or_persona_for_the_assistant():
    pattern = re.compile(r"avatar|persona|mascot", re.IGNORECASE)
    hits = [str(p.relative_to(ROOT)) for p in _console() if pattern.search(p.read_text("utf-8"))]
    assert hits == []


def test_no_streaks_or_usage_badges_in_the_chat():
    pattern = re.compile(r"streak|days in a row|usage badge|achievement|level up", re.IGNORECASE)
    files = _console() + [f for base in SERVER for f in _files(base, ".py")]
    hits = [str(p.relative_to(ROOT)) for p in files if pattern.search(p.read_text("utf-8"))]
    assert hits == []


def test_only_known_assistant_blocks_publish_notifications():
    files = [f for base in SERVER for f in _files(base, ".py")]
    files.append(ROOT / "src/stonks/app/briefings.py")
    found = {p.relative_to(ROOT).as_posix() for p in files if _sends(p.read_text("utf-8"))}
    assert found == set(NOTIFIERS)


def test_a_module_that_sends_is_caught_even_beside_a_read_only_import():
    text = "from stonks.notify.prefs import P\nfrom stonks.notify.router import r\n"
    assert _sends(text) == ["router"]
    assert _sends("from stonks.notify import router\n") == [""]


def test_briefings_go_only_to_people_who_turned_them_on():
    text = (ROOT / "src/stonks/app/briefings.py").read_text("utf-8")
    assert "briefings.subscribers(state, kind)" in text
    assert "briefings are off" in text  # off for the install by default
