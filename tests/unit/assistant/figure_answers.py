"""Answers with known figures, for the check that ties each figure to its
ticker, measure, unit, sign and date (CHAT-GRND-1, CHAT-GRND-2).

Every tool result has the shape the real tool returns. ``wrong`` names the
figures planted as errors, by their text, with what is wrong about them.
Every other figure of an answer is true, so a true figure marked as
unverified is the check being too strict: ``test_figures_measured.py``
counts both kinds.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from stonks.assistant.chat_grounding import ToolData


@dataclass(frozen=True)
class FigureAnswer:
    name: str
    answer: str
    tools: tuple[ToolData, ...] = ()
    #: Figure text to what is wrong: ticker, measure, unit, sign, date, row.
    wrong: Mapping[str, str] = field(default_factory=dict[str, str])
    #: Attached files as the model read them: name and text.
    files: tuple[tuple[str, str], ...] = ()


#: What the lake calls the tickers of these answers: many results hold only the code.
COMPANY_NAMES: dict[str, str] = {
    "AAPL.US": "Apple Inc",
    "MSFT.US": "Microsoft Corporation",
    "KO.US": "Coca-Cola Company",
    "NVDA.US": "NVIDIA Corporation",
    "SAP.XETRA": "SAP SE",
    "ASML.AS": "ASML Holding NV",
    "TSLA.US": "Tesla Inc",
    "SPY.US": "SPDR S&P 500 ETF Trust",
}


def tool(name: str, result: Any, call_id: str = "c1", **arguments: Any) -> ToolData:
    return ToolData(call_id, name, arguments, {"ok": True, "result": result})


# ---- tool results ---------------------------------------------------------------------


def _row(ticker: str, name: str, currency: str, **values: float) -> dict[str, Any]:
    return {"ticker": ticker, "name": name, "currency": currency, "values": values}


SCREEN = tool(
    "run_screen",
    {
        "as_of": "2026-12-14",
        "candidates": 812,
        "matched": 5,
        "truncated": False,
        "metrics": ["pe", "pb", "dividend_yield", "market_cap", "return_12m", "price"],
        "rows": [
            _row("AAPL.US", "Apple Inc", "USD", pe=28.4, pb=44.2, dividend_yield=0.0045,
                 market_cap=3.85e12, return_12m=0.121, price=251.37),
            _row("MSFT.US", "Microsoft Corporation", "USD", pe=35.1, pb=11.6, dividend_yield=0.0072,
                 market_cap=3.12e12, return_12m=-0.043, price=418.62),
            _row("KO.US", "Coca-Cola Company", "USD", pe=24.7, pb=10.9, dividend_yield=0.0298,
                 market_cap=2.71e11, return_12m=0.066, price=62.85),
            _row("NVDA.US", "NVIDIA Corporation", "USD", pe=52.3, pb=49.8, dividend_yield=0.0003,
                 market_cap=4.41e12, return_12m=0.387, price=181.24),
            _row("SAP.XETRA", "SAP SE", "EUR", pe=46.9, pb=6.1, dividend_yield=0.0101,
                 market_cap=2.88e11, return_12m=0.208, price=234.5),
        ],
    },
    "scr1",
)  # fmt: skip


def bars(ticker: str = "AAPL.US", n: int = 60, start: float = 190.0, seed: int = 7) -> ToolData:
    """``n`` daily bars that end on Monday 2026-12-14."""
    rnd = random.Random(seed)
    day, close, out = date(2026, 12, 14), start, []
    days: list[date] = []
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    for d in reversed(days):
        opened = close
        close = round(close * (1 + rnd.gauss(0.002, 0.016)), 2)
        out.append(
            {
                "timestamp": f"{d.isoformat()}T00:00:00Z",
                "open": round(opened, 2),
                "high": round(max(opened, close) * 1.006, 2),
                "low": round(min(opened, close) * 0.994, 2),
                "close": close,
                "adj_close": close,
                "volume": float(rnd.randint(38_000_000, 71_000_000)),
            }
        )
    return tool(
        "get_bars",
        {
            "ticker": ticker,
            "interval": "1d",
            "bars": out,
            "truncated": False,
            "currency": "USD",
            "data_as_of": "2026-12-14",
        },
        f"bars-{ticker}",
        ticker=ticker,
    )


WEEK = tool(
    "get_bars",
    {
        "ticker": "AAPL.US",
        "interval": "1d",
        "currency": "USD",
        "bars": [
            {"timestamp": "2026-12-08T00:00:00Z", "open": 243.1, "high": 246.9, "low": 242.2,
             "close": 246.24, "adj_close": 246.24, "volume": 41_260_300.0},
            {"timestamp": "2026-12-09T00:00:00Z", "open": 246.5, "high": 249.8, "low": 245.7,
             "close": 249.15, "adj_close": 249.15, "volume": 44_910_800.0},
            {"timestamp": "2026-12-10T00:00:00Z", "open": 249.3, "high": 250.4, "low": 246.1,
             "close": 247.02, "adj_close": 247.02, "volume": 39_720_100.0},
            {"timestamp": "2026-12-11T00:00:00Z", "open": 247.4, "high": 251.9, "low": 247.1,
             "close": 250.86, "adj_close": 250.86, "volume": 46_330_500.0},
            {"timestamp": "2026-12-14T00:00:00Z", "open": 250.9, "high": 253.2, "low": 248.6,
             "close": 251.37, "adj_close": 251.37, "volume": 42_087_600.0},
        ],
    },
    "bars1",
    ticker="AAPL.US",
)  # fmt: skip

BOOK = tool(
    "get_portfolio",
    {
        "portfolio_id": "pf_default",
        "live": False,
        "currency": "USD",
        "base_currency": "USD",
        "taken_at": "2026-12-14T21:10:00Z",
        "cash": 3120.55,
        "positions": [
            {"ticker": "AAPL.US", "quantity": 26.0, "price": 251.37, "price_date": "2026-12-14",
             "market_value": 6535.62, "weight": 0.522, "avg_cost": 228.1, "cost_basis": 5930.6,
             "unrealized_pnl": 605.02, "unrealized_pnl_pct": 0.102, "currency": "USD"},
            {"ticker": "KO.US", "quantity": 45.0, "price": 62.85, "price_date": "2026-12-14",
             "market_value": 2828.25, "weight": 0.2259, "avg_cost": 66.4, "cost_basis": 2988.0,
             "unrealized_pnl": -159.75, "unrealized_pnl_pct": -0.0535, "currency": "USD"},
        ],
        "positions_value": 9363.87,
        "total_value": 12484.42,
        "cost_basis": 8918.6,
        "unrealized_pnl": 445.27,
    },
    "pf1",
)  # fmt: skip

PNL = tool(
    "get_pnl",
    {
        "base_currency": "USD",
        "day_change": {"day": "2026-12-14", "previous_day": "2026-12-11", "value": 12484.42,
                       "change": -86.31, "change_pct": -0.0069, "stale": False},
        "returns": [
            {"label": "This month", "method": "twr", "value": 0.0184, "annualized": False,
             "start_day": "2026-12-01", "end_day": "2026-12-14"},
            {"label": "This year", "method": "twr", "value": 0.0932, "annualized": False,
             "start_day": "2026-01-02", "end_day": "2026-12-14"},
        ],
        "net_flows": 1500.0,
        "twr": 0.0932,
    },
    "pnl1",
    portfolio_id="pf_default",
)  # fmt: skip

BACKTEST = tool(
    "wait_for_job",
    {
        "id": "job_1",
        "status": "done",
        "result": {
            "strategy_id": "momentum_ab12",
            "start": "2021-01-04",
            "end": "2026-06-30",
            "cagr": 0.142,
            "final_return": 1.071,
            "max_drawdown": -0.187,
            "sharpe": 0.94,
            "sortino": 1.31,
            "profit_factor": 1.62,
            "trade_count": 214,
            "currency": "USD",
            "trade_stats": {"win_rate": 0.561, "avg_win": 182.4, "avg_loss": -121.7},
        },
    },
    "job1",
)

BOOKS = tool(
    "list_portfolios",
    {
        "items": [
            {"id": "pf_default", "name": "Main", "mode": "paper", "live": False,
             "currency": "USD", "total_value": 12484.42, "cash": 3120.55, "total_return": 0.0932},
            {"id": "pf_live", "name": "Savings", "mode": "live", "live": True,
             "currency": "USD", "total_value": 25410.9, "cash": 1875.4, "total_return": -0.0211},
        ],
        "total": 2,
    },
    "books1",
)  # fmt: skip

BREADTH = tool(
    "get_market_breadth",
    {
        "status": "ready",
        "breadth": {
            "as_of": "2026-12-14",
            "members": 503,
            "advancers": 312,
            "decliners": 178,
            "new_highs": 41,
            "new_lows": 9,
            "above_50": {"count": 291, "share": 0.578},
            "above_200": {"count": 330, "share": 0.656},
            "lines": [{"key": "above_50", "tone": "good",
                       "text": "58% of stocks trade above their 50 day average."}],
        },
    },
    "br1",
)  # fmt: skip

NEWS = tool(
    "get_news",
    {
        "tickers": ["AAPL.US"],
        "items": [
            {"ticker": "AAPL.US", "published_at": "2026-12-13T09:00:00Z", "sentiment": 0.42,
             "title": "Apple services revenue rose 14% to $28.9 billion, ahead of Microsoft"},
        ],
    },
    "news1",
    tickers=["AAPL.US"],
)  # fmt: skip

EARNINGS = tool(
    "get_calendar",
    {
        "items": [
            {"ticker": "MSFT.US", "name": "Microsoft Corporation", "report_date": "2026-10-28",
             "eps_actual": 3.72, "eps_estimate": 3.65, "surprise_percent": 1.92},
            {"ticker": "KO.US", "name": "Coca-Cola Company", "report_date": "2026-10-20",
             "eps_actual": 0.79, "eps_estimate": 0.82, "surprise_percent": -3.66},
        ]
    },
    "cal1",
)  # fmt: skip

TRADES_CSV = """Ticker,Date,Quantity,Price,Realised P&L
AAPL,2026-11-03,12,231.40,184.20
KO,2026-11-05,30,64.15,-41.70
MSFT,2026-11-19,5,402.75,96.35
"""


# ---- answers whose figures are all true -----------------------------------------------

TRUE_ANSWERS: tuple[FigureAnswer, ...] = (
    FigureAnswer(
        "two_pe_ratios_in_a_sentence",
        "AAPL trades at a P/E of 28.4 and MSFT at 35.1. Coca-Cola is cheaper, at 24.7 times"
        " earnings.",
        (SCREEN,),
    ),
    FigureAnswer(
        "respectively",
        "Apple and Microsoft have P/E ratios of 28.4 and 35.1 respectively, with dividend"
        " yields of 0.45% and 0.72%.",
        (SCREEN,),
    ),
    FigureAnswer(
        "a_table_of_tickers",
        "Here are the five matches on 2026-12-14:\n\n"
        "| Ticker | P/E | Dividend yield | 12-month return | Price | Market cap |\n"
        "|---|---:|---:|---:|---:|---:|\n"
        "| AAPL.US | 28.4 | 0.45% | 12.1% | $251.37 | $3.85T |\n"
        "| MSFT.US | 35.1 | 0.72% | -4.3% | $418.62 | $3.12T |\n"
        "| KO.US | 24.7 | 2.98% | 6.6% | $62.85 | $271B |\n"
        "| NVDA.US | 52.3 | 0.03% | 38.7% | $181.24 | $4.41T |\n"
        "| SAP.XETRA | 46.9 | 1.01% | 20.8% | €234.50 | €288B |\n",
        (SCREEN,),
    ),
    FigureAnswer(
        "a_table_with_the_measures_as_rows",
        "| Metric | AAPL | MSFT |\n|---|---|---|\n"
        "| P/E | 28.4 | 35.1 |\n| P/B | 44.2 | 11.6 |\n"
        "| Return, 12 months (%) | 12.1 | -4.3 |\n| Price (USD) | 251.37 | 418.62 |\n",
        (SCREEN,),
    ),
    FigureAnswer(
        "headings_and_bullets",
        "### AAPL.US\n- **P/E:** 28.4\n- **Price:** $251.37\n- **12-month return:** +12.1%\n\n"
        "### MSFT.US\n- **P/E:** 35.1\n- **Price:** $418.62\n- **12-month return:** -4.3%\n",
        (SCREEN,),
    ),
    FigureAnswer(
        "nested_bullets",
        "Two names stand out:\n"
        "- **NVIDIA (NVDA.US)**\n  - trades at 52.3x earnings\n  - up 38.7% over 12 months\n"
        "- **Coca-Cola (KO.US)**\n  - trades at 24.7x earnings\n  - yields 2.98%\n",
        (SCREEN,),
    ),
    FigureAnswer(
        "a_list_after_an_intro",
        "P/E ratios, lowest first:\n1. KO.US: 24.7\n2. AAPL.US: 28.4\n3. MSFT.US: 35.1\n"
        "4. SAP.XETRA: 46.9\n5. NVDA.US: 52.3\n",
        (SCREEN,),
    ),
    FigureAnswer(
        "a_comparison_the_other_way_round",
        "At 35.1, Microsoft is more expensive than Apple (28.4). NVDA is the most expensive of"
        " the five, at a P/E of 52.3, and it has the largest market cap: $4.41 trillion.",
        (SCREEN,),
    ),
    FigureAnswer(
        "rounded_and_scaled",
        "Apple is worth about $3.9 trillion and Coca-Cola $271 billion. Apple's price is about"
        " $251 and its P/E is 28.",
        (SCREEN,),
    ),
    FigureAnswer(
        "counts_of_a_screen",
        "The screen looked at 812 candidates and 5 matched. The S&P 500 was the universe.",
        (SCREEN,),
    ),
    FigureAnswer(
        "a_week_of_prices",
        "AAPL.US closed at 251.37 USD on 14 December 2026, up from 246.24 on 2026-12-08. The"
        " high of the week was 253.2 and the low 242.2. Volume on the last day was 42.1"
        " million shares.",
        (WEEK,),
    ),
    FigureAnswer(
        "dates_before_the_figures",
        "On 9 December the close was 249.15. On 10 December it slipped to 247.02, and on"
        " Friday it closed at 250.86.",
        (WEEK,),
    ),
    FigureAnswer(
        "a_table_of_days",
        "| Date | Open | Close | Volume |\n|---|---|---|---|\n"
        "| 2026-12-10 | 249.30 | 247.02 | 39.7M |\n"
        "| 2026-12-11 | 247.40 | 250.86 | 46.3M |\n"
        "| 2026-12-14 | 250.90 | 251.37 | 42.1M |\n",
        (WEEK,),
    ),
    FigureAnswer(
        "a_range_rounded",
        "Over the week it traded between $242 and $253 and ended at $251.",
        (WEEK,),
    ),
    FigureAnswer(
        "a_portfolio",
        "Your portfolio is worth 12,484.42 USD, with 3,120.55 USD in cash (paper money). AAPL.US"
        " is the largest position: 26 shares worth 6,535.62 USD, 52.2% of the portfolio, bought"
        " at an average cost of 228.10. It is up 605.02 USD, or 10.2%. KO.US is down 159.75 USD"
        " (-5.35%).",
        (BOOK,),
    ),
    FigureAnswer(
        "losses_said_in_words",
        "KO.US has an unrealised loss of 159.75 USD, a loss of 5.35%. All positions together"
        " show a gain of 445.27 USD.",
        (BOOK,),
    ),
    FigureAnswer(
        "a_table_of_positions",
        "| Position | Shares | Price | Value | Weight | Profit or loss |\n|---|---|---|---|---|---|\n"
        "| AAPL.US | 26 | 251.37 | 6,535.62 | 52.2% | +605.02 (+10.2%) |\n"
        "| KO.US | 45 | 62.85 | 2,828.25 | 22.59% | -159.75 (-5.35%) |\n"
        "| Cash | | | 3,120.55 | | |\n"
        "| **Total** | | | **12,484.42** | | |\n",
        (BOOK,),
    ),
    FigureAnswer(
        "the_day_and_the_month",
        "Your portfolio fell 0.69% on Monday, a loss of 86.31 USD. This month it is up 1.84% and"
        " this year 9.32%. You paid in 1,500 USD in that time.",
        (PNL,),
    ),
    FigureAnswer(
        "a_backtest",
        "Backtest (past prices), 2021-01-04 to 2026-06-30: a CAGR of 14.2%, a total return of"
        " 107.1%, a Sharpe ratio of 0.94 and a maximum drawdown of 18.7%. It made 214 trades and"
        " 56.1% of them won. The average win was 182.40 USD and the average loss 121.70 USD.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "a_backtest_in_bullets",
        "Results:\n- CAGR: 14.2%\n- Max drawdown: -18.7%\n- Sharpe: 0.94\n- Sortino: 1.31\n"
        "- Profit factor: 1.62\n- Trades: 214\n- Win rate: 56%\n",
        (BACKTEST,),
    ),
    FigureAnswer(
        "two_portfolios",
        "Main is a paper portfolio worth 12,484.42 USD, up 9.32%. Savings is real money: worth"
        " 25,410.90 USD, down 2.11%, with 1,875.40 USD in cash.",
        (BOOKS,),
    ),
    FigureAnswer(
        "market_breadth",
        "312 stocks rose and 178 fell on 14 December. 41 made a new 52-week high and 9 a new"
        " low. 57.8% trade above their 50-day average and 65.6% above their 200-day average.",
        (BREADTH,),
    ),
    FigureAnswer(
        "news_in_words",
        "Apple's services revenue rose 14% to $28.9 billion, ahead of Microsoft.",
        (NEWS,),
    ),
    FigureAnswer(
        "earnings",
        "Microsoft reported EPS of $3.72 against an estimate of $3.65, a surprise of 1.92%."
        " Coca-Cola missed: 0.79 against 0.82, 3.66% below.",
        (EARNINGS,),
    ),
    FigureAnswer(
        "several_tools",
        "AAPL.US closed at 251.37 on 14 December and trades at 28.4 times earnings. You hold 26"
        " shares, worth 6,535.62 USD.",
        (WEEK, SCREEN, BOOK),
    ),
    FigureAnswer(
        "pronouns",
        "MSFT.US looks expensive next to the others. Its P/E is 35.1 and its price-to-book is"
        " 11.6. It lost 4.3% over the last 12 months.",
        (SCREEN,),
    ),
    FigureAnswer(
        "long_series_exact_and_rounded",
        "AAPL.US closed at {last} on 14 December. In whole dollars that is about ${last_whole},"
        " and the first close of the window was {first}.",
        (bars(),),
    ),
    FigureAnswer(
        "an_attached_table",
        "In your file, the AAPL sale made 184.20 and the KO sale lost 41.70. You sold 5 shares"
        " of MSFT at 402.75 on 2026-11-19.",
        (),
        files=(("trades.csv", TRADES_CSV),),
    ),
    FigureAnswer(
        "an_attached_note",
        "Your note sets a target weight of 12.5% per position and a stop at 8%.",
        (),
        files=(("rules.md", "# My rules\nTarget weight 12.5% per position.\nStop at 8%.\n"),),
    ),
    # ---- Greek -------------------------------------------------------------------
    FigureAnswer(
        "greek_sentences",
        "Η Apple έχει δείκτη P/E 28,4 και η Microsoft 35,1. Η μερισματική απόδοση της Coca-Cola"
        " είναι 2,98%.",
        (SCREEN,),
    ),
    FigureAnswer(
        "greek_prices",
        "Η AAPL.US έκλεισε στα 251,37 $ στις 14 Δεκεμβρίου 2026, από 246,24 στις 8 Δεκεμβρίου.",
        (WEEK,),
    ),
    FigureAnswer(
        "greek_portfolio",
        "Το χαρτοφυλάκιό σας αξίζει 12.484,42 USD και έχετε 3.120,55 USD σε μετρητά. Η AAPL.US"
        " έχει κέρδος 605,02 USD (10,2%) και η KO.US έχει ζημιά 159,75 USD (5,35%).",
        (BOOK,),
    ),
    FigureAnswer(
        "greek_table",
        "| Μετοχή | P/E | Απόδοση 12 μηνών | Τιμή |\n|---|---|---|---|\n"
        "| AAPL.US | 28,4 | 12,1% | 251,37 |\n| MSFT.US | 35,1 | -4,3% | 418,62 |\n",
        (SCREEN,),
    ),
    FigureAnswer(
        "greek_backtest",
        "Η ιστορική δοκιμή έδωσε ετήσια απόδοση 14,2%, δείκτη Sharpe 0,94 και μέγιστη πτώση"
        " 18,7%, με 214 συναλλαγές.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "greek_large_amounts",
        "Η κεφαλαιοποίηση της Apple είναι 3,85 τρισ. δολάρια και της Coca-Cola 271 δισ.",
        (SCREEN,),
    ),
)


# ---- answers with planted errors ------------------------------------------------------

WRONG_ANSWERS: tuple[FigureAnswer, ...] = (
    FigureAnswer(
        "swapped_pe_ratios",
        "AAPL trades at a P/E of 35.1 and MSFT at 28.4.",
        (SCREEN,),
        {"35.1": "ticker", "28.4": "ticker"},
    ),
    FigureAnswer(
        "swapped_with_respectively",
        "Apple and Microsoft have P/E ratios of 35.1 and 28.4 respectively.",
        (SCREEN,),
        {"35.1": "ticker", "28.4": "ticker"},
    ),
    FigureAnswer(
        "swapped_in_a_table",
        "| Ticker | P/E | Price |\n|---|---|---|\n"
        "| AAPL.US | 35.1 | 251.37 |\n| MSFT.US | 28.4 | 418.62 |\n",
        (SCREEN,),
        {"35.1": "ticker", "28.4": "ticker"},
    ),
    FigureAnswer(
        "swapped_in_columns",
        "| Metric | AAPL | MSFT |\n|---|---|---|\n| P/E | 35.1 | 28.4 |\n| P/B | 44.2 | 11.6 |\n",
        (SCREEN,),
        {"35.1": "ticker", "28.4": "ticker"},
    ),
    FigureAnswer(
        "swapped_under_headings",
        "### AAPL.US\n- P/E: 35.1\n- Price: $251.37\n\n### MSFT.US\n- P/E: 28.4\n",
        (SCREEN,),
        {"35.1": "ticker", "28.4": "ticker"},
    ),
    FigureAnswer(
        "swapped_after_a_pronoun",
        "MSFT.US looks expensive. Its P/E is 28.4.",
        (SCREEN,),
        {"28.4": "ticker"},
    ),
    FigureAnswer(
        "a_ticker_no_tool_read",
        "TSLA.US closed at 251.37.",
        (WEEK,),
        {"251.37": "ticker"},
    ),
    FigureAnswer(
        "a_pe_written_as_a_price",
        "MSFT.US trades at a price of 35.1. The share price of AAPL.US is $28.4.",
        (SCREEN,),
        {"35.1": "measure", "$28.4": "measure"},
    ),
    FigureAnswer(
        "columns_swapped_in_a_table",
        "| Ticker | Price | P/E |\n|---|---|---|\n| AAPL.US | 28.4 | 251.37 |\n",
        (SCREEN,),
        {"28.4": "measure", "251.37": "measure"},
    ),
    FigureAnswer(
        "a_total_return_as_a_yearly_one",
        "The backtest had a CAGR of 107.1%.",
        (BACKTEST,),
        {"107.1%": "measure"},
    ),
    FigureAnswer(
        "a_sortino_as_a_sharpe",
        "The Sharpe ratio was 1.31.",
        (BACKTEST,),
        {"1.31": "measure"},
    ),
    FigureAnswer(
        "a_count_as_a_measure",
        "The P/E of AAPL.US is 5.",
        (SCREEN,),
        {"5": "measure"},
    ),
    FigureAnswer(
        "a_ratio_as_money",
        "AAPL.US: $28.4. MSFT.US: 35.1%.",
        (SCREEN,),
        {"$28.4": "unit", "35.1%": "unit"},
    ),
    FigureAnswer(
        "a_loss_written_as_a_gain",
        "KO.US is up 159.75 USD, a gain of 5.35%.",
        (BOOK,),
        {"159.75": "sign", "5.35%": "sign"},
    ),
    FigureAnswer(
        "a_gain_written_as_a_loss",
        "AAPL.US has lost 605.02 USD (-10.2%).",
        (BOOK,),
        {"605.02": "sign", "-10.2%": "sign"},
    ),
    FigureAnswer(
        "a_minus_left_out",
        "Your P&L for the day is 86.31 USD, a return of 0.69%.",
        (PNL,),
        {"86.31": "sign", "0.69%": "sign"},
    ),
    FigureAnswer(
        "a_minus_left_out_of_a_table",
        "| Ticker | Return 12 months |\n|---|---|\n| MSFT.US | 4.3% |\n| AAPL.US | 12.1% |\n",
        (SCREEN,),
        {"4.3%": "sign"},
    ),
    FigureAnswer(
        "the_close_of_another_day",
        "AAPL.US closed at 249.15 on 14 December 2026. On 2026-12-10 it closed at 250.86.",
        (WEEK,),
        {"249.15": "date", "250.86": "date"},
    ),
    FigureAnswer(
        "days_swapped_in_a_table",
        "| Date | Close |\n|---|---|\n| 2026-12-10 | 250.86 |\n| 2026-12-11 | 247.02 |\n",
        (WEEK,),
        {"250.86": "date", "247.02": "date"},
    ),
    FigureAnswer(
        "the_wrong_portfolio",
        "Main is worth 25,410.90 USD and Savings 12,484.42 USD.",
        (BOOKS,),
        {"25,410.90": "ticker", "12,484.42": "ticker"},
    ),
    FigureAnswer(
        "the_portfolio_as_one_position",
        "AAPL.US is worth 12,484.42 USD.",
        (BOOK,),
        {"12,484.42": "ticker"},
    ),
    FigureAnswer(
        "the_wrong_row_of_a_file",
        "In your file the AAPL sale made 96.35 and MSFT was sold at 64.15.",
        (),
        {"96.35": "ticker", "64.15": "ticker"},
        files=(("trades.csv", TRADES_CSV),),
    ),
    FigureAnswer(
        "greek_swapped",
        "Η Apple έχει δείκτη P/E 35,1 και η Microsoft 28,4.",
        (SCREEN,),
        {"35,1": "ticker", "28,4": "ticker"},
    ),
    FigureAnswer(
        "greek_pe_as_a_price",
        "Η τιμή της MSFT.US είναι 35,1.",
        (SCREEN,),
        {"35,1": "measure"},
    ),
    FigureAnswer(
        "greek_loss_as_a_gain",
        "Η KO.US έχει κέρδος 159,75 USD.",
        (BOOK,),
        {"159,75": "sign"},
    ),
    FigureAnswer(
        "greek_wrong_day",
        "Η AAPL.US έκλεισε στα 249,15 στις 14 Δεκεμβρίου.",
        (WEEK,),
        {"249,15": "date"},
    ),
)


def filled(case: FigureAnswer) -> FigureAnswer:
    """``case`` with the values of its long series written in."""
    if "{last}" not in case.answer:
        return case
    rows = case.tools[0].result["result"]["bars"]
    first, last = rows[0]["close"], rows[-1]["close"]
    text = case.answer.format(last=f"{last:.2f}", last_whole=f"{last:.0f}", first=f"{first:.2f}")
    return FigureAnswer(case.name, text, case.tools, case.wrong, case.files)
