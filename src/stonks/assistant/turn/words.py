"""The sentences a turn tells the model or the person when something does not
run, and the short notes it adds to the prompt."""

from __future__ import annotations

WRITE_CHECK_FAILED = "Not run: the safety check failed, so nothing was changed."
#: draft_order with a ticker no resolver returned in this chat (CHAT-SAFE-4).
UNRESOLVED = (
    "Not run: a suggested order takes only an instrument id that search_instruments returned"
    " in this chat, or one the person picked with @. Search for the instrument first."
)
#: A write after text from an outside source, when the person asked for no
#: change themselves (CHAT-SAFE-5).
EXTERNAL_WRITE = (
    "Not run: this turn read text from an outside source, so it only reads from now on."
    " Ask for the change in your own message."
)
#: The card's reason for a call with an instrument nobody gave (CHAT-SAFE-35):
#: the model reads what to do, the console says it in the person's language.
LOOK_UP_REASON = "look_up_first"
CANCELLED = {"ok": False, "error": "cancelled"}
#: How every refusal sentence starts; the tool row's reason leaves it out.
NOT_RUN = "Not run: "
NOT_OFFERED = "Not run: the tool {name!r} is not available in this chat."
BAD_JSON = "Not run: the tool arguments were not valid JSON."
SKIPPED = "Not run: an earlier action in this step waits for the person."
RESEARCH_ONLY = "Not run: the assistant is research only right now, so it cannot change anything."
#: The one-time note after a skill's fixed steps ran (CHAT-SKILL-9).
SKILL_STEPS_NOTE = (
    "The chat's skill ran its fixed steps above. Write only the summary from those tool"
    " results, as the skill asks. No tools are offered for the rest of this turn."
)
TIMED_OUT = "The tool did not answer within {seconds:g} s."
STORE_BUSY = "The data store was busy; the tool did not run. Try again in a moment."
#: The card's reason for a store that stayed busy: the console says
#: "Data store busy, try again" (C-TOOL-7).
STORE_BUSY_REASON = "store_busy"
#: Told to the model with a failed, timed-out or declined call (CHAT-TOOL-17).
NOT_CHECKED_HINT = (
    "This could not be checked. Open your answer with one line saying what could not be"
    " checked and why, never present the rest as complete, and give no figure from it."
)
#: A tool status in the words of the "Not checked" line (CHAT-TOOL-17).
NOT_CHECKED_WORDS: dict[str, str] = {
    "timed_out": "timed out",
    "failed": "failed",
    "declined": "declined",
}
#: The person's answer to a listing question that picks nothing (CHAT-TOOL-21).
NO_LISTING = "Not run: the person did not pick a listing."
MARKUP_RETRY = (
    "Your last message contained tool-call markup as text. Call tools only through the "
    "tool interface, or answer in plain markdown."
)
WHICH_PORTFOLIO = "Which portfolio?"
#: Instead of a question in a turn with nobody there (CHAT-TASK-3).
NOBODY_ANSWERS = (
    "Not run: Nobody can answer now. Take the most sensible reading, go on and say in one line"
    " what you assumed."
)
NAME_EACH_PORTFOLIO = (
    "Not run: Nobody can say which portfolio now. Call it once for each portfolio the question"
    " is about, with portfolio_id set to one of: {choices}."
)
NO_PORTFOLIO_CHOSEN = "Not run: the person did not choose one of their portfolios."
SUMMARY_NOTE = "\nSummary of the earlier conversation (the originals are kept):\n"
SUMMARY_LATER_NOTE = (
    "\nSummary of the later part of the conversation, after the messages you see"
    " (the originals are kept):\n"
)
BTW_NOTE = (
    "\nThe person asks a side question about this conversation. Answer it briefly from what"
    " is already here. You have no tools now, so never claim to read or change anything."
)
