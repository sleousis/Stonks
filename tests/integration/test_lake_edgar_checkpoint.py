"""Large edgar-like upserts followed by a checkpoint must not abort the
process. DuckDB 1.5.6 killed the backfill (0xC0000409, an internal
'Duplicate key' error while merging checkpoint index deltas) after big
INSERT ... ON CONFLICT DO UPDATE batches into insider_transactions (an id
primary key plus the natural_key UNIQUE) and corporate_filings. The lake
work runs in a child process, so an abort fails this test instead of
killing the test worker. It did not reproduce the abort on 1.5.6 here; it
guards the version pin from now on. No network."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

_SCRIPT = textwrap.dedent(
    """
    import random, sys
    from datetime import date, datetime, timedelta
    from pathlib import Path
    import pandas as pd
    from stonks.store.lake import DuckDBLake

    rng = random.Random(7)
    tickers = [f"G{a}{b}.US" for a in "ABCDEFGHIJ" for b in "ABCDEFGHIJ"]
    d0 = date(2000, 1, 1)
    with DuckDBLake(Path(sys.argv[1])) as lake:
        lake.migrate()
        lake.con.execute("SET memory_limit = '1GB'")
        lake.con.execute("SET threads = 2")
        lake.con.execute("SET enable_progress_bar = false")
        for r in range(3):
            n = 20_000
            ins = pd.DataFrame({
                "ticker": [rng.choice(tickers) for _ in range(n)],
                "transaction_date": [d0 + timedelta(days=rng.randrange(9000)) for _ in range(n)],
                "filing_date": [d0 + timedelta(days=rng.randrange(9000)) for _ in range(n)],
                "owner_name": [f"Owner {rng.randrange(3000)}" for _ in range(n)],
                "owner_cik": None, "owner_relation": "Director", "owner_title": None,
                "transaction_code": [rng.choice("PSAMGF") for _ in range(n)],
                "acquired_disposed": [rng.choice("AD") for _ in range(n)],
                "shares": [float(rng.randrange(1, 10**6)) for _ in range(n)],
                "price": [rng.random() * 300 for _ in range(n)],
                "value": None, "post_transaction_amount": None,
                "sec_link": [f"https://www.sec.gov/{rng.randrange(10**12)}.txt" for _ in range(n)],
                "known_at": [datetime(2020, 1, 1) + timedelta(seconds=rng.randrange(10**8))
                             for _ in range(n)],
            })
            lake.upsert_insider_transactions(ins)
            fil = pd.DataFrame({
                "accession_number": [f"{rng.randrange(10**10):010d}-{rng.randrange(100):02d}-"
                                     f"{rng.randrange(10**6):06d}" for _ in range(n // 2)],
                "ticker": [rng.choice(tickers) for _ in range(n // 2)],
                "issuer_cik": [f"{rng.randrange(10**6):010d}" for _ in range(n // 2)],
                "known_at": datetime(2024, 1, 1), "url": "u",
                "form": [rng.choice(["4", "8-K", "10-Q"]) for _ in range(n // 2)],
                "filing_date": [d0 + timedelta(days=rng.randrange(9000)) for _ in range(n // 2)],
                "source": "edgar",
            })
            lake.upsert_corporate_filings(fil)
            # the retry of a unit writes the same keys again (the update path)
            lake.upsert_insider_transactions(ins.sample(frac=0.5, random_state=r))
            lake.upsert_corporate_filings(fil.sample(frac=0.5, random_state=r))
            lake.con.execute("CHECKPOINT")
        rows = lake.con.execute("SELECT count(*) FROM insider_transactions").fetchone()[0]
        keys = lake.con.execute(
            "SELECT count(DISTINCT natural_key) FROM insider_transactions"
        ).fetchone()[0]
        print(rows, keys)
    """
)


def test_large_upserts_then_a_checkpoint_do_not_abort(tmp_path: Path):
    src = Path(__file__).resolve().parents[2] / "src"
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import sys; sys.path.insert(0, {str(src)!r})\n" + _SCRIPT,
            str(tmp_path / "lake.duckdb"),
        ],
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert done.returncode == 0, (done.returncode, done.stderr[-2000:])
    rows, keys = (int(x) for x in done.stdout.split())
    assert rows == keys  # the natural key stays unique through the checkpoints
    assert rows > 50_000
