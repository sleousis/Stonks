"""Live options at a real broker (roadmap 17.8). Off in every portfolio
until its own trader turns them on.

Every path passes one gate (``gate.py``): the portfolio's options approval
level (``approval.py``), its live stage (``live_small`` or higher) and the
admin's off switch ``[production.options] live``. Closing a position never
needs them.
See ``docs/design/options.md`` section 11.
"""
