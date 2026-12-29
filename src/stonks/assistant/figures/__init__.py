"""Ties every figure of a chat answer to its ticker, measure, unit, sign and
day (CHAT-GRND-1, CHAT-GRND-2). No model and no tool call takes part.

What the data holds:

- :mod:`.facts` walks the tool results into figures that know what they are.
- :mod:`.files` turns attached tables and notes into the same shape.
- :mod:`.told` reads the titles, notes and summaries among them.

What the answer says:

- :mod:`.page` finds every name, measure and day in the text by position.
- :mod:`.claims` reads what sentences and lists say about each figure, and
  :mod:`.tables` what a table says. :mod:`.phrases` holds their words for
  gains, losses, time and units, :mod:`.layout` the shape of the markdown.
- :mod:`.free` finds numbers that are no figures ("the last 30 days").

Both sides are read into the same terms: :mod:`.measures` is the small tree of
measures, :mod:`.dates` reads written days, and :mod:`.words` folds accents
and case so one pattern reads English and Greek.

:mod:`.binding` then finds the fact a figure comes from, or what is wrong.
:mod:`stonks.assistant.chat_grounding` uses it all to build the value the
console draws.
"""
