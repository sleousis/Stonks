"""The console listens to every topic the server names (REQ-QUAL-LIFT-5).

The console drops a topic it does not know, so a topic added on one side
only would fail in silence: the page would just stay old.
"""

from __future__ import annotations

import re
from pathlib import Path

from stonks.app.console_events import TOPICS

WEB = Path(__file__).resolve().parents[2] / "web" / "src" / "app"


def test_the_console_knows_every_topic_the_server_names():
    source = (WEB / "core" / "live" / "console-events.service.ts").read_text(encoding="utf-8")
    listed = re.search(r"CONSOLE_TOPICS: readonly ConsoleTopic\[\] = \[(.*?)\];", source, re.S)
    assert listed is not None
    assert tuple(re.findall(r"'(\w+)'", listed[1])) == TOPICS


def test_every_topic_has_a_listener():
    code = [
        p.read_text(encoding="utf-8")
        for p in WEB.rglob("*.ts")
        if not p.name.endswith(".spec.ts") and "generated" not in p.parts
    ]
    heard = {t for text in code for t in re.findall(r"(?:events|Service\))\.on\('(\w+)'", text)}
    heard |= {t for text in code for t in re.findall(r"^\s+liveReads\('(\w+)'", text, re.M)}
    assert heard == set(TOPICS)
