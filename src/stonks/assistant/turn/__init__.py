"""One chat turn, in small parts.

:mod:`stonks.assistant.turn.kernel` is the loop: it asks the model, runs the
tools and asks again, and knows no rule of the product. Every rule lives in
a part beside it, and :mod:`stonks.assistant.chat_loop` puts them together.
``tests/unit/assistant/test_turn_parts.py`` holds what each may import.
"""
