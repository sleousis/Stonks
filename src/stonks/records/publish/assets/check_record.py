"""Check a public trading record yourself. It needs Python 3.9 or newer and
nothing else, and it changes nothing.

    python check_record.py ADDRESS     the address of the public page
    python check_record.py FOLDER      a folder with the page's files

It answers three questions:

1. Is the chain of sealed entries unbroken?
2. Does every figure on the page follow from those entries?
3. Are the outside timestamps real?

The first two are worked out here alone. For the third it asks two public
services: the OpenTimestamps calendar that made the timestamp, and a public
Bitcoin block explorer. You trust those two for the third answer. To trust
nobody, look the named blocks up in a Bitcoin node of your own.

What no script can check: the money amounts, the trades and the returns
worked out from them are the owner's own word. A seal proves that a figure
was not changed later. It does not prove that it was true.

    --offline   skip the third question and send nothing to those services

It ends with code 0 when all three hold, 1 when something is wrong, and 2
when nothing is wrong but the timestamps could not all be checked.
"""

import argparse
import base64
import hashlib
import json
import math
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

PAGES = {
    "index.html": {
        "decimal": ".",
        "months": [
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        ],
        "money": {"real_money": "REAL MONEY", "paper": "PAPER"},
        "proven": {True: "Yes", False: "Not proof yet"},
    },
    "index.el.html": {
        "decimal": ",",
        "months": [
            "Ιαν",
            "Φεβ",
            "Μαρ",
            "Απρ",
            "Μαΐ",
            "Ιουν",
            "Ιουλ",
            "Αυγ",
            "Σεπ",
            "Οκτ",
            "Νοε",
            "Δεκ",
        ],
        "money": {"real_money": "ΠΡΑΓΜΑΤΙΚΑ ΧΡΗΜΑΤΑ", "paper": "ΕΙΚΟΝΙΚΑ ΧΡΗΜΑΤΑ"},
        "proven": {True: "Ναι", False: "Όχι ακόμη απόδειξη"},
    },
}
FILES = ("entries.jsonl", "record.json", "timestamps.json", *PAGES)
REAL_STAGES = ("live_small", "live_scale")
#: A page is out of date when its last update is older than this.
STALE_DAYS = 35
YEAR = 252
#: The only places a receipt may send this script to.
CALENDARS = ("opentimestamps.org", "eternitywall.com", "catallaxy.com")
EXPLORERS = ("https://blockstream.info/api", "https://mempool.space/api")
#: The timestamps may take this long in all, so the whole check ends in time.
TIME_LIMIT_SECONDS = 200
AGENT = {"User-Agent": "check-record"}


# ---- 1. the chain ----------------------------------------------------------------------


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def check_chain(entries):
    """What is wrong with the chain, one sentence each."""
    problems = []
    if not entries or entries[0].get("kind") != "declare":
        return ["the entries do not start with the declaration"]
    before = "0" * 64
    for i, entry in enumerate(entries):
        payload = {k: v for k, v in entry.items() if k != "public_hash"}
        if entry.get("seq") != i:
            problems.append(f"entry {i} is missing or out of order")
        found = hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()
        if found != entry.get("public_hash"):
            problems.append(f"entry {i} was changed after it was sealed")
        if entry.get("prev_hash") != before:
            problems.append(f"entry {i} does not follow the entry before it")
        if entry.get("record") != entries[0].get("record"):
            problems.append(f"entry {i} belongs to another record")
        before = entry.get("public_hash")
    return problems + check_order(entries)


def check_order(entries):
    problems = []
    start, declared = entries[0]["start_date"], entries[0]["declared_on"]
    if start <= declared:
        problems.append("the record starts before it was declared")
    sealed, last = {}, ""
    for entry in entries[1:]:
        day = entry["session"]
        if day < start:
            problems.append(f"{day} is from before the start")
        if entry["kind"] == "session":
            if day in sealed:
                problems.append(f"{day} is sealed twice")
            elif day < last and not entry.get("rebuilt_on"):
                problems.append(f"{day} was added later and does not say so")
            sealed[day] = entry["seq"]
            last = max(last, day)
        elif entry["kind"] == "correction" and sealed.get(day) != entry["corrects"]:
            problems.append(f"entry {entry['seq']} corrects a session that was not sealed")
    return problems


# ---- 2. the figures --------------------------------------------------------------------


def figures(entries):
    """Every figure of the page, worked out from the entries alone."""
    sessions, missing = {}, set()
    for e in entries[1:]:
        if e["kind"] == "session":
            sessions[e["session"]] = [e["return_pct"], e["stage"], e.get("rebuilt_on")]
            missing.update(e.get("missing_before") or [])
        else:
            sessions[e["session"]][:2] = [e["return_pct_new"], e["stage"]]
    every = sorted(sessions)
    real = [d for d in every if sessions[d][1] in REAL_STAGES]
    shown = real or every
    returns = [sessions[d][0] for d in shown]
    level, peak, worst, line = 1.0, 1.0, 0.0, []
    for day, pct in zip(shown, returns):
        if pct is None:
            continue
        level *= 1.0 + pct / 100.0
        line.append((day, round((level - 1.0) * 100.0, 4)))
    for _, pct in line:
        now = 1.0 + pct / 100.0
        peak = max(peak, now)
        worst = max(worst, 1.0 - now / peak if peak > 0 else 1.0)
    out = {
        "record": entries[0]["record"],
        "declared_on": entries[0]["declared_on"],
        "start_date": entries[0]["start_date"],
        "money": "real_money" if real else "paper",
        "through": shown[-1] if shown else None,
        "sessions": len(shown),
        "paper_sessions_before": len(every) - len(real) if real else 0,
        "missing_sessions": [
            d for d in sorted(missing) if shown and d not in sessions and shown[0] < d < shown[-1]
        ],
        "rebuilt_sessions": sum(1 for d in shown if sessions[d][2]),
        "result_pct": line[-1][1] if line else None,
        "yearly_pct": yearly(line, shown),
        "worst_drop_pct": round(worst * 100.0, 4) if line else None,
        "proof": proof([r / 100.0 for r in returns if r is not None]),
        "corrections": sum(1 for e in entries if e["kind"] == "correction"),
        "newest_seq": entries[-1]["seq"],
        "growth_pct": [{"session": d, "pct": v} for d, v in line],
    }
    return out, {d: sessions[d][0] for d in shown}


def yearly(line, shown):
    """The yearly rate, only for a record of 12 months or more."""
    if not line:
        return None
    days = (date.fromisoformat(shown[-1]) - date.fromisoformat(shown[0])).days
    level = 1.0 + line[-1][1] / 100.0
    return round((level ** (365.0 / days) - 1.0) * 100.0, 4) if days >= 365 and level > 0 else None


def proof(returns):
    """Sessions needed at the record's own Sharpe ratio before the result is
    more than luck, with 95% confidence (Bailey and Lopez de Prado, 2012)."""
    n, needed = len(returns), None
    spread = statistics.stdev(returns) if n >= 3 else 0.0
    if spread > 0:
        mean = statistics.fmean(returns)
        sharpe = mean / spread
        m2, m3, m4 = (statistics.fmean([(r - mean) ** k for r in returns]) for k in (2, 3, 4))
        if sharpe > 0:
            variance = 1 - m3 / m2**1.5 * sharpe + (m4 / m2**2 - 1) / 4 * sharpe**2
            z = statistics.NormalDist().inv_cdf(0.95)
            needed = math.ceil(1 + variance * (z / sharpe) ** 2)
    return {"sessions": n, "needed": needed, "proven": needed is not None and n >= needed}


def check_figures(files):
    """``record.json`` and both pages against the entries."""
    problems = []
    entries, stated = files["entries.jsonl"], files["record.json"]
    worked, returns = figures(entries)
    for key, value in worked.items():
        if not same(stated.get(key), value):
            problems.append(
                f"record.json says {key} is {stated.get(key)!r}, the entries say {value!r}"
            )
    stamped = [s["seq"] for s in files["timestamps.json"]]
    if stated.get("stamped_seq") != (max(stamped) if stamped else None):
        problems.append("record.json names a newest timestamp that is not in timestamps.json")
    for name, words in PAGES.items():
        problems += check_page(name, files[name], words, stated, worked, returns)
    return problems


def same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 2e-4
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


class Page(HTMLParser):
    """The marked figures of a page, its chart line and all its other text."""

    def __init__(self, text):
        super().__init__()
        self.figures, self.line, self.rest, self.spoken = [], None, [], []
        self._open, self._skip = None, None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        found = dict(attrs)
        if tag in ("style", "script"):
            self._skip = tag
        if "data-figure" in found:
            self._open = [found["data-figure"], ""]
        if found.get("data-line") == "own":
            self.line = found.get("d")
        if tag == "svg" and "aria-label" in found:
            self.spoken = re.findall(r"[+-]?\d+[.,]\d+%", found["aria-label"] or "")

    def handle_endtag(self, tag):
        if tag == self._skip:
            self._skip = None
        elif self._open:
            self.figures.append(tuple(self._open))
            self._open = None

    def handle_data(self, data):
        if self._open:
            self._open[1] += data
        elif not self._skip:
            self.rest.append(data)


def check_page(name, text, words, stated, worked, returns):
    page, problems = Page(text), []
    expected = expected_figures(words, stated, worked, returns)
    seen = set()
    for key, shown in page.figures:
        if key == "index":
            continue  # from a data vendor, not from the entries
        seen.add(key)
        if expected.get(key) != shown:
            problems.append(
                f"{name} shows {key} as {shown!r}, the entries say {expected.get(key)!r}"
            )
    must = {k for k in expected if k.startswith(("day:", "return:"))}
    must |= {"money", "proven", "sessions", "result_pct", "worst_drop_pct", "entries"} & set(
        expected
    )
    problems += [f"{name} does not show {key}" for key in sorted(must - seen)]
    if re.search(r"\d\s?%", " ".join(page.rest)):
        problems.append(f"{name} shows a percentage that is not one of the record's figures")
    if any(said != expected.get("result_pct") for said in page.spoken):
        problems.append(f"{name} describes its chart with another result")
    line = chart_line(worked["growth_pct"], (stated.get("index") or {}).get("growth_pct") or [])
    if page.line != line:
        problems.append(f"{name} draws a line that does not follow from the entries")
    return problems


def expected_figures(words, stated, worked, returns):
    def day(text):
        year, month, number = text.split("-")
        return f"{int(number)} {words['months'][int(month) - 1]} {year}"

    def pct(value, sign="+"):
        return format(value, sign + ".2f").replace(".", words["decimal"]) + "%"

    updated = date.fromisoformat(stated["updated_on"])
    out = {
        "money": words["money"][worked["money"]],
        "declared_on": day(worked["declared_on"]),
        "start_date": day(worked["start_date"]),
        "updated_on": day(stated["updated_on"]),
        "stale_from": day((updated + timedelta(days=STALE_DAYS + 1)).isoformat()),
        "sessions": str(worked["sessions"]),
        "entries": str(worked["newest_seq"] + 1),
        "corrections": str(worked["corrections"]),
        "missing": str(len(worked["missing_sessions"])),
        "rebuilt": str(worked["rebuilt_sessions"]),
        "paper_before": str(worked["paper_sessions_before"]),
        "proven": words["proven"][worked["proof"]["proven"]],
        "proof_sessions": str(worked["proof"]["sessions"]),
        "proof_needed": str(worked["proof"]["needed"]),
    }
    if stated.get("stamped_seq") is not None:
        out["stamped"] = str(stated["stamped_seq"] + 1)
    if returns:
        out["from"], out["through"] = day(min(returns)), day(max(returns))
    if worked["growth_pct"]:
        line = [p["pct"] for p in worked["growth_pct"]]
        out["result_pct"] = pct(worked["result_pct"])
        out["worst_drop_pct"] = pct(worked["worst_drop_pct"], "")
        out["highest"], out["lowest"] = pct(max(line)), pct(min(line))
    if worked["yearly_pct"] is not None:
        out["yearly_pct"] = pct(worked["yearly_pct"])
    for session, value in returns.items():
        out[f"day:{session}"] = day(session)
        out[f"return:{session}"] = "-" if value is None else pct(value)
    for session in worked["missing_sessions"]:
        out[f"day:{session}"] = day(session)
    return out


def chart_line(growth, index):
    """The points of the drawn line, on a plot of 1000 by 400."""
    if len(growth) < 2:
        return None
    levels = [0.0] + [p["pct"] for p in growth] + [p["pct"] for p in index]
    low, high = min(levels), max(levels)
    span, last = (high - low) or 1.0, len(growth) - 1
    points = (
        f"{i / last * 1000:.1f} {(high - p['pct']) / span * 400:.1f}" for i, p in enumerate(growth)
    )
    return "M" + "L".join(points)


# ---- 3. the outside timestamps ---------------------------------------------------------


class Receipt:
    """An OpenTimestamps receipt: steps from a hash to what vouches for it."""

    BITCOIN = bytes.fromhex("0588960d73d71901")
    PENDING = bytes.fromhex("83dfe30d2ef90c8e")

    def __init__(self, start, raw):
        self._raw, self._at = raw, 0
        self.blocks = []  # (height, merkle root)
        self.pending = []  # (calendar, commitment)
        self._walk(start, 0)
        if self._at != len(raw):
            raise ValueError("bytes are left over")

    def _take(self, n):
        part = self._raw[self._at : self._at + n]
        if len(part) != n:
            raise ValueError("it ends too early")
        self._at += n
        return part

    def _number(self):
        value = shift = 0
        while True:
            byte = self._take(1)[0]
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7
            if shift > 63:
                raise ValueError("a number is too long")

    def _bytes(self):
        n = self._number()
        if n > 8192:
            raise ValueError("a part is too long")
        return self._take(n)

    def _walk(self, message, depth):
        if depth > 512:
            raise ValueError("it is too deep")
        tag = self._take(1)[0]
        while tag == 0xFF:
            self._step(self._take(1)[0], message, depth)
            tag = self._take(1)[0]
        self._step(tag, message, depth)

    def _step(self, tag, message, depth):
        if tag == 0x00:
            kind, inner = self._take(8), self._bytes()
            part = Receipt.__new__(Receipt)
            part._raw, part._at = inner, 0
            if kind == self.BITCOIN:
                self.blocks.append((part._number(), message))
            elif kind == self.PENDING:
                self.pending.append((part._bytes().decode("ascii"), message))
            return
        if tag == 0xF0:
            message = message + self._bytes()
        elif tag == 0xF1:
            message = self._bytes() + message
        elif tag == 0x08:
            message = hashlib.sha256(message).digest()
        elif tag == 0x02:
            message = hashlib.sha1(message).digest()
        elif tag == 0x03:
            message = hashlib.new("ripemd160", message).digest()
        else:
            raise ValueError(f"it holds an unknown step {tag:#x}")
        self._walk(message, depth + 1)


def fetch(url):
    request = urllib.request.Request(url, headers=AGENT)
    with urllib.request.urlopen(request, timeout=15) as answer:
        return answer.read(4_000_000)


def calendar_allowed(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == c or host.endswith("." + c) for c in CALENDARS)


def block_time(height, root, get):
    """When Bitcoin block ``height`` was made, if it holds ``root``."""
    failure = None
    for explorer in EXPLORERS:
        try:
            block = get(f"{explorer}/block-height/{int(height)}").decode("ascii").strip()
            if not re.fullmatch(r"[0-9a-f]{64}", block):
                raise ValueError("no block")
            found = json.loads(get(f"{explorer}/block/{block}"))
            if found["merkle_root"] != root[::-1].hex():
                return None
            return datetime.fromtimestamp(int(found["timestamp"]), timezone.utc)
        except (OSError, ValueError, KeyError) as exc:
            failure = exc
    raise OSError(f"no block explorer answered ({failure})")


def check_stamp(stamp, get, until):
    """``(state, text, time)``: confirmed, waiting, unreachable or wrong."""
    if time.monotonic() > until:
        return "unreachable", "there was no time left to check it", None
    if stamp["service"] != "opentimestamps":
        return "unreachable", f"this script does not know the service {stamp['service']}", None
    try:
        receipt = Receipt(bytes.fromhex(stamp["public_hash"]), base64.b64decode(stamp["receipt"]))
    except (ValueError, RecursionError) as exc:
        return "wrong", f"its receipt cannot be read: {exc}", None
    try:
        blocks = list(receipt.blocks)
        for calendar, commitment in receipt.pending:
            if blocks:
                break
            if not calendar_allowed(calendar):
                return "wrong", "its receipt names an unknown timestamp service", None
            try:
                raw = get(f"{calendar.rstrip('/')}/timestamp/{commitment.hex()}")
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    continue  # not in a block yet, or the calendar never saw it
                raise
            blocks = Receipt(commitment, raw).blocks
        if not blocks:
            stated = datetime.fromisoformat(stamp["stamped_at"].replace("Z", "+00:00"))
            if datetime.now(timezone.utc) - stated > timedelta(days=7):
                return "wrong", "the timestamp service does not know it after a week", None
            return "waiting", "it is not in a Bitcoin block yet", None
        height, root = min(blocks)
        when = block_time(height, root, get)
    except (OSError, ValueError) as exc:
        return "unreachable", f"a service did not answer: {exc}", None
    if when is None:
        return "wrong", f"Bitcoin block {height} does not hold it", None
    return "confirmed", f"Bitcoin block {height}, {when:%Y-%m-%d %H:%M} UTC", when


def check_stamps(entries, stamps, get=fetch):
    """Every timestamp: ``(problems, confirmed, open questions, lines)``."""
    problems, open_questions, lines, proven = [], [], [], {}
    for stamp in stamps:
        seq = stamp["seq"]
        if not 0 <= seq < len(entries) or entries[seq]["public_hash"] != stamp["public_hash"]:
            problems.append(f"the timestamp of entry {seq} is for another entry")
    if problems:
        return problems, 0, open_questions, lines
    until = time.monotonic() + TIME_LIMIT_SECONDS
    with ThreadPoolExecutor(max_workers=6) as pool:
        found = list(pool.map(lambda s: check_stamp(s, get, until), stamps))
    for stamp, (state, text, when) in zip(stamps, found):
        lines.append(f"  entry {stamp['seq']}: {state}, {text}")
        if state == "wrong":
            problems.append(f"the timestamp of entry {stamp['seq']} is not real: {text}")
        elif state == "confirmed":
            proven[stamp["seq"]] = when
        else:
            open_questions.append(f"entry {stamp['seq']}: {text}")
    if proven:
        lines.append(slowest(entries, proven))
    return problems, len(proven), open_questions, lines


def slowest(entries, proven):
    """A timestamp covers every entry before it too. The longest wait
    between a session and its proof shows a record that was written later."""
    waits = []
    for e in entries[1:]:
        times = [when for seq, when in proven.items() if seq >= e["seq"]]
        if e["kind"] == "session" and times:
            waits.append((min(times).date() - date.fromisoformat(e["session"])).days)
    if not waits:
        return "  They cover the declaration only."
    return (
        f"  They cover {len(waits)} sessions. The longest wait between a session and its proof"
        f" was {max(waits)} days."
    )


# ---- the answer --------------------------------------------------------------------------


def load(source):
    """The files, from an address or a folder."""
    out = {}
    for name in FILES:
        if re.match(r"https?://", source):
            text = fetch(source.split("#")[0].rstrip("/") + "/" + name).decode("utf-8")
        else:
            text = (Path(source) / name).read_text(encoding="utf-8")
        if name.endswith(".jsonl"):
            out[name] = [json.loads(line) for line in text.splitlines()]
        else:
            out[name] = json.loads(text) if name.endswith(".json") else text
    return out


def main(argv=None, get=fetch):
    parser = argparse.ArgumentParser(description="Check a public trading record.")
    parser.add_argument("source", help="the address of the public page, or a folder with its files")
    parser.add_argument("--offline", action="store_true", help="do not check the timestamps")
    args = parser.parse_args(argv)
    source = re.sub(r"/index(\.el)?\.html$", "", args.source)
    try:
        files = load(source)
    except (OSError, ValueError) as exc:
        print(f"The files cannot be read: {exc}")
        return 1
    entries, stamps, wrong = files["entries.jsonl"], files["timestamps.json"], False
    try:
        chain = check_chain(entries)
        shown = [] if chain else check_figures(files)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        chain, shown = [f"an entry or a figure does not have the right shape ({exc!r})"], []
    if chain:
        shown = ["not looked at, because the chain is broken"]
    for title, problems in (
        (f"1. The chain: {len(entries)} sealed entries", chain),
        ("2. Every figure on the page", shown),
    ):
        print(f"{title}: {'WRONG' if problems else 'holds'}")
        for problem in problems:
            wrong = True
            print(f"  {problem}")
    if chain:
        return 1
    if (files["record.json"].get("index") or None) is not None:
        print("  The comparison index comes from a data vendor and was not checked.")
    if args.offline or not stamps:
        why = "you asked for no service" if stamps else "the record has none"
        print(f"3. The outside timestamps: NOT CHECKED, {why}")
        left = True
    else:
        problems, confirmed, left, lines = check_stamps(entries, stamps, get)
        state = "WRONG" if problems else "real" if confirmed else "NOT CHECKED"
        print(f"3. The outside timestamps: {state}, {confirmed} of {len(stamps)} are in Bitcoin")
        print("  This answer relies on the timestamp service and a public block explorer.")
        for line in [*lines, *(f"  {p}" for p in problems)]:
            print(line)
        wrong = wrong or bool(problems)
        left = not confirmed or any("not in a Bitcoin block yet" not in q for q in left)
    print()
    print("The money amounts, the trades and the returns worked out from them are the owner's own")
    print("word. This check cannot prove them.")
    return 1 if wrong else 2 if left else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
