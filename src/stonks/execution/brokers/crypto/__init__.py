"""Crypto exchanges, all through one adapter family (REQ-LEAD-COIN-5).

- ``profiles/`` holds one module per exchange: who it is in the EU register
  of crypto firms, how its keys look, which of its endpoints Stonks may
  call and how its key permissions are read. A new exchange is one new
  module there and nothing else.
- ``library.py`` is the only door to the exchange library (CCXT).
- ``broker.py`` is the ``Broker`` every exchange shares, spot orders only.
- ``register.py`` reads the EU register and says whether buys may go out.

The connection side is ``stonks.connections.providers.crypto``. See
``docs/design/crypto-exchanges.md``.
"""
