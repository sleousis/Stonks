"""The assistant in a terminal: ``stonks chat`` and ``stonks ask``.

A thin client of the running app. It opens no database, runs no model and
decides nothing: chats, the queue, tools and permissions are the app's own
(``api/routers/assistant_chat.py``), so a chat here is the same chat the
console shows. Nothing here confirms an action or approves an order. Those
are shown with a link to the console.

- :mod:`clean` takes terminal control codes out of every text.
- :mod:`api` is the client, with the event stream that reconnects.
- :mod:`events` turns the app's events into what a person reads.
- :mod:`markdown` and :mod:`cards` lay that out in lines.
- :mod:`ask` answers one question, :mod:`chat` holds a conversation.
- :mod:`screen` is the seam to the terminal, and :mod:`prompt` the only
  module that knows ``prompt_toolkit``.
"""
