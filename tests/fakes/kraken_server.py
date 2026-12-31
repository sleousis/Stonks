"""A fake Kraken for hermetic tests: a ``requests`` adapter the exchange
library sends to in place of the network. It also serves the EU register of
crypto firms, which Stonks reads with ``requests`` too.

It checks what Kraken checks: the key, the signature over the path, nonce
and body, and that nonces grow. ``script`` queues canned errors, ``down``
drops the connection, and ``lose_answers`` takes an order and then drops
the connection, which is how an unknown outcome happens. ``system`` and
``pair_status`` close the exchange or one market, ``settles`` moves the
balances with each fill, and ``coin_fees`` takes the fee in the coin
whatever the order asked for.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import requests
from requests.adapters import BaseAdapter

API_KEY = "Kr4kenPublicKeyABCDEF0123456789"
PRIVATE_KEY = base64.b64encode(b"a-very-private-kraken-signing-key").decode()
IBAN = "AA88 N84G WOAK NMOI"
TRADING_KEY = ("close-trades", "modify-trades", "query-closed-trades", "query-funds",
               "query-open-trades")  # fmt: skip
#: A key that may also read the account history (deposits, withdrawals).
LEDGER_KEY = (*TRADING_KEY, "query-ledger")
KRAKEN_LEI = "254900641D8KNHUZYX24"
REGISTER_HEADER = (
    "ae_competentAuthority,ae_homeMemberState,ae_lei_name,ae_lei,ac_authorisationNotificationDate,"
    "ac_authorisationEndDate"
)

#: pair -> (altname, base, quote, last price)
PAIRS = {
    "XXBTZEUR": ("XBTEUR", "XXBT", "ZEUR", 50_000.0),
    "XETHZEUR": ("ETHEUR", "XETH", "ZEUR", 2_000.0),
    "XXBTZUSD": ("XBTUSD", "XXBT", "ZUSD", 55_000.0),
}


def register_csv(*, kraken: bool = True, ends: str = "", firms: int = 60) -> bytes:
    """The register's columns that Stonks reads, with ``firms`` others."""
    lines = [REGISTER_HEADER]
    lines += [f"Some Authority,DE,Firm {i},5299{i:014d}00,01/02/2025," for i in range(firms)]
    if kraken:
        lines.append(
            f"Central Bank of Ireland (CBI),IE,Payward Europe Solutions Limited,{KRAKEN_LEI},"
            f"25/06/2025,{ends}"
        )
    return "\n".join(lines).encode("utf-8-sig")


@dataclass
class FakeKraken(BaseAdapter):
    permissions: tuple[str, ...] = TRADING_KEY
    balances: dict[str, tuple[float, float]] = field(
        default_factory=lambda: {"ZEUR": (10_000.0, 0.0), "XXBT": (0.5, 0.0)}
    )
    #: ``fill`` fills an order at once, ``rest`` leaves it working.
    fill_mode: str = "fill"
    register: bytes | None = field(default_factory=register_csv)
    down: bool = False
    #: The owner deleted the key at Kraken.
    revoked: bool = False
    lose_answers: bool = False
    #: What ``SystemStatus`` says, and the pairs that are not ``online``.
    system: str = "online"
    pair_status: dict[str, str] = field(default_factory=dict)
    #: Fills move ``balances``, as at the real exchange.
    settles: bool = False
    #: The fee is taken in the coin, which Kraken does when it must.
    coin_fees: bool = False
    #: Close per day (UTC date) for ``OHLC``, else the last price.
    closes: dict[str, float] = field(default_factory=dict)
    ledger: dict[str, dict[str, Any]] = field(default_factory=dict)
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    trades: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    requests: list[requests.PreparedRequest] = field(default_factory=list)
    script: dict[str, deque[Any]] = field(default_factory=lambda: defaultdict(deque))
    _nonce: int = 0

    def __post_init__(self) -> None:
        super().__init__()

    def close(self) -> None:
        pass

    # ---- the adapter -----------------------------------------------------------------

    def send(self, request: requests.PreparedRequest, **_: Any) -> requests.Response:
        url = urlsplit(request.url or "")
        self.requests.append(request)
        if url.netloc.endswith("esma.europa.eu"):
            if self.register is None:
                raise requests.ConnectionError("no route", request=request)
            return _answer(request, 200, self.register, {"Last-Modified": "Tue, 22 Dec 2026 17:17:50 GMT"})  # fmt: skip
        assert url.netloc == "api.kraken.com", request.url
        if self.down:
            raise requests.ConnectionError("connection refused", request=request)
        path = url.path.rsplit("/", 1)[-1]
        private = "/private/" in url.path
        raw = request.body or b""
        body = raw.decode() if isinstance(raw, bytes) else raw
        fields = {k: v[0] for k, v in parse_qs(body if private else url.query).items()}
        self.calls.append((path, fields))
        if self.script[path]:
            canned = self.script[path].popleft()
            if isinstance(canned, Exception):
                raise canned
            if isinstance(canned, int):
                return _answer(request, canned, b"<html>busy</html>")
            return _json(request, {"error": [canned]})
        if private:
            problem = self._refused(request, url.path, body, fields)
            if problem:
                return _json(request, {"error": [problem]})
        result = getattr(self, f"_{path}")(fields)
        if isinstance(result, str):
            return _json(request, {"error": [result]})
        if path == "AddOrder" and self.lose_answers and "txid" in result:
            raise requests.ConnectionError("Read timed out", request=request)
        return _json(request, {"error": [], "result": result})

    def _refused(
        self, request: requests.PreparedRequest, path: str, body: str, fields: dict[str, str]
    ) -> str | None:
        if self.revoked or request.headers.get("API-Key") != API_KEY:
            return "EAPI:Invalid key"
        digest = hashlib.sha256((fields["nonce"] + body).encode()).digest()
        want = hmac.new(base64.b64decode(PRIVATE_KEY), path.encode() + digest, hashlib.sha512)
        if request.headers.get("API-Sign") != base64.b64encode(want.digest()).decode():
            return "EAPI:Invalid signature"
        if int(fields["nonce"]) <= self._nonce:
            return "EAPI:Invalid nonce"
        self._nonce = int(fields["nonce"])
        return None

    # ---- public ----------------------------------------------------------------------

    def _Assets(self, _: dict[str, str]) -> Any:
        return {
            name: {"aclass": "currency", "altname": alt, "decimals": 10, "display_decimals": 5,
                   "status": "enabled"}
            for name, alt in {"XXBT": "XBT", "XETH": "ETH", "ZEUR": "EUR", "ZUSD": "USD"}.items()
        }  # fmt: skip

    def _SystemStatus(self, _: dict[str, str]) -> Any:
        return {"status": self.system, "timestamp": "2026-12-26T00:10:00Z"}

    def _OHLC(self, fields: dict[str, str]) -> Any:
        since = int(fields.get("since", "0"))
        pair = fields["pair"]
        rows: list[list[Any]] = []
        for day in range(since // 86400, since // 86400 + 3):
            on = datetime.fromtimestamp(day * 86400, UTC).date().isoformat()
            close = str(self.closes.get(on, PAIRS[pair][3]))
            if day * 86400 > since or since % 86400 == 0:
                rows.append([day * 86400, close, close, close, close, close, "1", 1])
        return {pair: rows, "last": since}

    def _AssetPairs(self, fields: dict[str, str]) -> Any:
        asked = fields.get("pair")
        return {
            pair: {
                "altname": alt, "wsname": alt, "aclass_base": "currency", "base": base,
                "aclass_quote": "currency", "quote": quote, "lot": "unit", "pair_decimals": 1,
                "lot_decimals": 8, "lot_multiplier": 1, "leverage_buy": [2, 3],
                "leverage_sell": [2, 3], "fees": [[0, 0.8]], "fees_maker": [[0, 0.4]],
                "ordermin": "0.0001", "costmin": "0.5", "tick_size": "0.1",
                "status": self.pair_status.get(pair, "online"),
            }
            for pair, (alt, base, quote, _) in PAIRS.items()
            if asked is None or pair in asked.split(",")
        }  # fmt: skip

    def _Ticker(self, _: dict[str, str]) -> Any:
        return {
            pair: {"a": [str(p + 1), "1", "1"], "b": [str(p - 1), "1", "1"], "c": [str(p), "0.1"],
                   "v": ["1", "1"], "p": [str(p), str(p)], "t": [1, 1], "l": [str(p), str(p)],
                   "h": [str(p), str(p)], "o": str(p)}
            for pair, (_, _, _, p) in PAIRS.items()
        }  # fmt: skip

    # ---- private ---------------------------------------------------------------------

    def _GetApiKeyInfo(self, _: dict[str, str]) -> Any:
        return {"api_key_name": "stonks", "api_key": API_KEY, "iban": IBAN,
                "permissions": list(self.permissions), "valid_until": "0"}  # fmt: skip

    def _BalanceEx(self, _: dict[str, str]) -> Any:
        return {
            asset: {"balance": str(total), "hold_trade": str(held)}
            for asset, (total, held) in self.balances.items()
        }

    def _AddOrder(self, fields: dict[str, str]) -> Any:
        if any(o["cl_ord_id"] == fields["cl_ord_id"] and o["status"] == "open"
               for o in self.orders.values()):  # fmt: skip
            return "EOrder:Duplicate order"
        if self.system != "online" or self.pair_status.get(fields["pair"]) == "cancel_only":
            return "EService:Market in cancel_only mode"
        volume, price = float(fields["volume"]), PAIRS[fields["pair"]][3]
        if fields["type"] == "sell" and volume > self.balances.get("XXBT", (0, 0))[0]:
            return "EOrder:Insufficient funds"
        if volume < 0.0001:
            return "EGeneral:Invalid arguments:volume minimum not met"
        if fields.get("validate") == "true":  # checked, and nothing placed
            said = f"{fields['type']} {fields['volume']} {PAIRS[fields['pair']][0]}"
            return {"descr": {"order": f"{said} @ {fields['ordertype']}"}}
        txid = f"OAAAAA-BBBBB-{len(self.orders):06d}"
        order = {
            "refid": None, "userref": None, "cl_ord_id": fields["cl_ord_id"], "status": "open",
            "opentm": 1766620800.0, "starttm": 0, "expiretm": 0,
            "descr": {"pair": PAIRS[fields["pair"]][0], "type": fields["type"],
                      "ordertype": fields["ordertype"], "price": fields.get("price", "0"),
                      "price2": "0", "leverage": "none", "close": "",
                      "order": f"{fields['type']} {fields['volume']} {PAIRS[fields['pair']][0]}"
                               f" @ {fields['ordertype']}"},
            "vol": fields["volume"], "vol_exec": "0.00000000", "cost": "0", "fee": "0",
            "price": "0", "stopprice": "0", "limitprice": "0", "misc": "",
            "oflags": "fcib" if self.coin_fees else fields.get("oflags", "fciq"), "trades": [],
        }  # fmt: skip
        self.orders[txid] = order
        if self.fill_mode == "fill":
            self.fill(txid, volume, price)
        return {"descr": {"order": order["descr"]["order"]}, "txid": [txid]}

    def _OpenOrders(self, fields: dict[str, str]) -> Any:
        return {"open": self._matching(fields, open_=True)}

    def _ClosedOrders(self, fields: dict[str, str]) -> Any:
        found = self._matching(fields, open_=False)
        return {"closed": found, "count": len(found)}

    def _CancelOrder(self, fields: dict[str, str]) -> Any:
        order = self.orders.get(fields.get("txid", ""))
        if order is None or order["status"] != "open":
            return "EOrder:Unknown order"
        order |= {"status": "canceled", "closetm": 1766624400.0}
        return {"count": 1}

    def _Ledgers(self, fields: dict[str, str]) -> Any:
        if "query-ledger" not in self.permissions:
            return "EGeneral:Permission denied"
        start, kind = float(fields.get("start", "0")), fields.get("type", "all")
        found = [
            (key, row)
            for key, row in sorted(self.ledger.items(), key=lambda kv: -float(kv[1]["time"]))
            if float(row["time"]) >= start and kind in ("all", row["type"])
        ]
        first = int(fields.get("ofs", "0"))
        return {"ledger": dict(found[first : first + 50]), "count": len(found)}

    def _TradesHistory(self, _: dict[str, str]) -> Any:
        return {"trades": self.trades, "count": len(self.trades)}

    # ---- scripting -------------------------------------------------------------------

    def fill(self, txid: str, volume: float, price: float) -> None:
        order = self.orders[txid]
        done = volume >= float(order["vol"]) - 1e-12
        before = float(order["vol_exec"])
        trade_id = f"T{txid[1:]}" + (f"-{len(order['trades'])}" if order["trades"] else "")
        order["trades"].append(trade_id)
        self._book(trade_id, order, volume - before, price)
        order |= {
            "status": "closed" if done else "open", "vol_exec": f"{volume:.8f}",
            "cost": f"{volume * price:.5f}", "fee": f"{volume * price * 0.008:.5f}",
            "price": f"{price:.5f}", "closetm": 1766620801.0,
        }  # fmt: skip
        self.trades[trade_id] = {
            "ordertxid": txid, "postxid": "x", "pair": order["descr"]["pair"],
            "time": 1766620801.0, "type": order["descr"]["type"], "ordertype": "market",
            "price": f"{price:.5f}", "cost": f"{volume * price:.5f}",
            "fee": f"{volume * price * 0.008:.5f}", "vol": f"{volume:.8f}", "margin": "0",
            "misc": "", "trade_id": len(self.trades) + 1, "maker": False,
        }  # fmt: skip

    def _book(self, trade_id: str, order: dict[str, Any], volume: float, price: float) -> None:
        """The two ledger rows of a trade, and the balances behind them."""
        base, quote = next(
            (b, q) for alt, b, q, _ in PAIRS.values() if alt == order["descr"]["pair"]
        )
        sign = 1.0 if order["descr"]["type"] == "buy" else -1.0
        in_coin = "fcib" in order["oflags"]
        coin_fee = round(volume * 0.008, 10) if in_coin else 0.0
        money_fee = 0.0 if in_coin else round(volume * price * 0.008, 5)
        for asset, amount, fee in (
            (base, sign * volume, coin_fee),
            (quote, -sign * volume * price, money_fee),
        ):
            self.enter("trade", asset, amount, fee=fee, refid=trade_id, at=1766620801.0)

    def enter(
        self, kind: str, asset: str, amount: float, *, fee: float = 0.0, refid: str = "",
        at: float = 1766620801.0,
    ) -> str:  # fmt: skip
        """One ledger row. Balances follow it while ``settles`` is on."""
        key = f"L{len(self.ledger):05d}"
        self.ledger[key] = {
            "refid": refid or f"R{key}", "time": at, "type": kind, "subtype": "",
            "aclass": "currency", "asset": asset, "amount": f"{amount:.10f}",
            "fee": f"{fee:.10f}", "balance": "0",
        }  # fmt: skip
        if self.settles:
            total, held = self.balances.get(asset, (0.0, 0.0))
            self.balances[asset] = (round(total + amount - fee, 10), held)
        return key

    def called(self, path: str) -> list[dict[str, str]]:
        return [fields for name, fields in self.calls if name == path]

    def _matching(self, fields: dict[str, str], *, open_: bool) -> dict[str, Any]:
        ref = fields.get("cl_ord_id")
        return {
            txid: order
            for txid, order in self.orders.items()
            if (order["status"] == "open") is open_ and ref in (None, order["cl_ord_id"])
        }


def _json(request: requests.PreparedRequest, payload: Any) -> requests.Response:
    return _answer(request, 200, json.dumps(payload).encode(), {"Content-Type": "application/json"})


def _answer(
    request: requests.PreparedRequest,
    status: int,
    content: bytes,
    headers: dict[str, str] | None = None,
) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.reason = "OK" if status == 200 else "Error"
    response.raw = io.BytesIO(content)
    response._content = content
    response.headers.update(headers or {})
    response.url = request.url or ""
    response.request = request
    return response
