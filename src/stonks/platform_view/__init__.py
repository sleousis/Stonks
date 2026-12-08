"""The console's Platform view: the app reads the native platform monitor
(``stonks.platform_monitor``) over its token routes on loopback and shapes
the readings for admins (``platform.read``, containers plan section 5).

The monitor only reads, and so does this block: nothing here starts, stops
or restarts anything. A missing or silent monitor is an answer, never an
error.
"""
