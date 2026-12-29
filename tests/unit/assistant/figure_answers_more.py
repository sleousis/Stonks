"""More answers with known figures, from the tools and the forms the reader
was not written for. Each group was first run unseen, then what it showed was
fixed: see ``test_figures_measured.py``.
"""

from __future__ import annotations

from tests.unit.assistant.figure_answers import (
    BACKTEST,
    BOOK,
    BOOKS,
    BREADTH,
    EARNINGS,
    NEWS,
    PNL,
    SCREEN,
    TRADES_CSV,
    WEEK,
    FigureAnswer,
    tool,
)

# ---- tool results ---------------------------------------------------------------------

DRAFT = tool(
    "draft_order",
    {
        "id": "od_1",
        "ticker": "AAPL.US",
        "side": "buy",
        "quantity": 5,
        "order_type": "limit",
        "limit_price": 250.0,
        "estimated_notional": 1250.0,
        "est_commission": 1.0,
        "reference_price": 251.37,
        "status": "pending",
    },
    "call_draft",
)
LOTS = tool(
    "get_tax_lots",
    {
        "lots": [
            {
                "ticker": "AAPL.US",
                "acquired_on": "2025-03-03",
                "quantity": 10.0,
                "cost_per_share": 181.0,
                "cost_basis": 1810.0,
                "unrealized_gain": 703.7,
            },
            {
                "ticker": "AAPL.US",
                "acquired_on": "2026-02-10",
                "quantity": 16.0,
                "cost_per_share": 257.54,
                "cost_basis": 4120.6,
                "unrealized_gain": -98.68,
            },
        ]
    },
    "call_lots",
    ticker="AAPL.US",
)
STRATS = tool(
    "list_strategies",
    {
        "strategies": [
            {
                "id": "momentum_ab12",
                "name": "Momentum",
                "status": "active",
                "metrics": {"sharpe": 0.94, "cagr": 0.142, "max_drawdown": -0.187},
            },
            {
                "id": "value_cd34",
                "name": "Value tilt",
                "status": "shadow",
                "metrics": {"sharpe": 0.61, "cagr": 0.087, "max_drawdown": -0.243},
            },
        ],
        "total": 2,
    },
    "call_strats",
)
COMPARE = tool(
    "compare_tickers",
    {
        "start": "2025-12-15",
        "end": "2026-12-14",
        "series": [
            {
                "ticker": "AAPL.US",
                "total_return": 0.121,
                "volatility": 0.244,
                "max_drawdown": -0.163,
                "correlation": 1.0,
            },
            {
                "ticker": "MSFT.US",
                "total_return": -0.043,
                "volatility": 0.219,
                "max_drawdown": -0.201,
                "correlation": 0.63,
            },
        ],
    },
    "call_compare",
)
FACTOR = tool(
    "get_factor_values",
    {
        "factor_id": "momentum_12_1",
        "as_of": "2026-12-14",
        "values": [
            {"ticker": "NVDA.US", "value": 0.352, "rank": 1},
            {"ticker": "SAP.XETRA", "value": 0.198, "rank": 2},
            {"ticker": "AAPL.US", "value": 0.117, "rank": 3},
        ],
    },
    "call_factor",
)
ALLOC = tool(
    "get_allocation",
    {
        "by": "sector",
        "slices": [
            {"key": "Technology", "value": 6535.62, "weight": 0.522},
            {"key": "Consumer staples", "value": 2828.25, "weight": 0.2259},
            {"key": "Cash", "value": 3120.55, "weight": 0.25},
        ],
    },
    "call_alloc",
)
JOURNAL = tool(
    "list_trades",
    {
        "trades": [
            {
                "ticker": "NVDA.US",
                "entry_price": 141.2,
                "exit_price": 171.8,
                "quantity": 10,
                "pnl": 306.0,
                "pnl_pct": 0.2167,
                "r_multiple": 2.4,
                "holding_days": 38,
                "closed_at": "2026-11-20T20:59:00Z",
            },
            {
                "ticker": "TSLA.US",
                "entry_price": 412.0,
                "exit_price": 389.5,
                "quantity": 4,
                "pnl": -90.0,
                "pnl_pct": -0.0546,
                "r_multiple": -0.9,
                "holding_days": 6,
                "closed_at": "2026-11-27T17:30:00Z",
            },
        ]
    },
    "call_journal",
)
FUND = tool(
    "get_fundamentals",
    {
        "ticker": "AAPL.US",
        "currency": "USD",
        "statements": [
            {
                "period_end": "2025-09-30",
                "revenue": 416160000000.0,
                "net_income": 112010000000.0,
                "eps_diluted": 7.46,
                "gross_margin": 0.469,
            },
            {
                "period_end": "2024-09-30",
                "revenue": 391035000000.0,
                "net_income": 93736000000.0,
                "eps_diluted": 6.08,
                "gross_margin": 0.462,
            },
        ],
    },
    "call_fund",
    ticker="AAPL.US",
)
MACRO = tool(
    "get_macro",
    {
        "series_id": "FEDFUNDS",
        "name": "Federal funds rate",
        "unit": "percent",
        "points": [{"date": "2026-10-01", "value": 3.88}, {"date": "2026-11-01", "value": 3.63}],
    },
    "call_macro",
    series_id="FEDFUNDS",
)
RISK = tool(
    "get_portfolio_risk",
    {
        "portfolio_id": "pf_default",
        "as_of": "2026-12-14",
        "volatility": 0.183,
        "beta": 1.12,
        "var_95": -0.0191,
        "max_drawdown": -0.112,
        "concentration": {"largest_weight": 0.522, "effective_positions": 2.4},
    },
    "call_risk",
)
TCA = tool(
    "get_tca",
    {
        "orders": 42,
        "avg_slippage_bps": 3.1,
        "commissions": 21.0,
        "total_cost": 38.45,
        "currency": "USD",
    },
    "call_tca",
)
ALERT = tool(
    "list_price_alerts",
    {
        "items": [
            {"ticker": "AAPL.US", "kind": "price_above", "threshold": 260.0, "active": True},
            {"ticker": "KO.US", "kind": "price_below", "threshold": 58.0, "active": True},
        ],
        "total": 2,
    },
    "call_alert",
)
UNIV = tool(
    "get_universe",
    {
        "id": "sp500",
        "name": "S&P 500",
        "member_count": 503,
        "as_of": "2026-12-14",
        "added": [{"ticker": "XYZ.US"}],
        "removed": [],
    },
    "call_univ",
)
OPT = tool(
    "get_option_chain",
    {
        "underlying": "AAPL.US",
        "as_of": "2026-12-14",
        "spot": 251.37,
        "options": [
            {
                "strike": 250.0,
                "expiry": "2027-01-15",
                "type": "call",
                "bid": 8.2,
                "ask": 8.4,
                "iv": 0.272,
                "delta": 0.54,
                "open_interest": 18234,
            },
            {
                "strike": 260.0,
                "expiry": "2027-01-15",
                "type": "call",
                "bid": 3.9,
                "ask": 4.05,
                "iv": 0.261,
                "delta": 0.33,
                "open_interest": 22110,
            },
        ],
    },
    "call_opt",
    underlying="AAPL.US",
)
LAB = tool(
    "get_lab_run",
    {
        "run_id": "lab_9",
        "status": "done",
        "strategy": "momentum",
        "verdict": "rejected",
        "trials": 48,
        "best": {
            "params": {"lookback": 126, "top_n": 5},
            "metrics": {
                "sharpe": 1.21,
                "deflated_sharpe": 0.71,
                "cagr": 0.164,
                "max_drawdown": -0.214,
                "turnover": 3.4,
            },
        },
        "tests": [
            {"name": "pbo", "value": 0.38, "passed": False, "threshold": 0.2},
            {"name": "walk_forward", "value": 0.52, "passed": True, "threshold": 0.3},
        ],
    },
    "call_lab",
    run_id="lab_9",
)
HALT = tool(
    "list_halts",
    {
        "items": [
            {
                "id": "h1",
                "scope": "portfolio",
                "kind": "circuit_breaker",
                "reason": "Down 6.2% on the day, the limit is 5%",
                "created_at": "2026-12-11T19:02:00Z",
            }
        ],
        "total": 1,
    },
    "call_halt",
)
DIV = tool(
    "list_dividends",
    {
        "year": 2026,
        "currency": "USD",
        "items": [
            {
                "ticker": "KO.US",
                "pay_date": "2026-10-01",
                "amount": 23.18,
                "per_share": 0.515,
                "withholding_tax": 3.48,
            },
            {
                "ticker": "AAPL.US",
                "pay_date": "2026-11-13",
                "amount": 6.76,
                "per_share": 0.26,
                "withholding_tax": 1.01,
            },
        ],
        "total_amount": 29.94,
        "total_tax": 4.49,
    },
    "call_div",
)
FX = tool("get_fx_rate", {"pair": "EURUSD", "rate": 1.1642, "as_of": "2026-12-14"}, "call_fx")
NEWS2 = tool(
    "get_news",
    {
        "items": [
            {
                "ticker": "MSFT.US",
                "published_at": "2026-12-14T08:00:00Z",
                "title": "Microsoft raises dividend 10% to $0.91 a share",
                "sentiment": 0.61,
            }
        ]
    },
    "call_news2",
    tickers=["MSFT.US"],
)
BENCH = tool(
    "get_benchmark_comparison",
    {
        "portfolio_return": 0.0932,
        "benchmark": "SPY.US",
        "benchmark_return": 0.118,
        "excess_return": -0.0248,
        "tracking_error": 0.071,
        "information_ratio": -0.35,
        "start": "2026-01-02",
        "end": "2026-12-14",
    },
    "call_bench",
)
SECT = tool(
    "get_sector_moves",
    {
        "day": "2026-12-14",
        "sectors": [
            {"name": "Technology", "change_pct": 0.0142},
            {"name": "Energy", "change_pct": -0.0087},
            {"name": "Health care", "change_pct": 0.0031},
        ],
    },
    "call_sect",
)
QUOTE = tool(
    "get_quote",
    {
        "ticker": "NVDA.US",
        "currency": "USD",
        "price": 181.24,
        "previous_close": 178.9,
        "change": 2.34,
        "change_pct": 0.0131,
        "day_high": 182.6,
        "day_low": 177.95,
        "volume": 201345000,
        "avg_volume_20d": 187400000,
        "high_52w": 212.19,
        "low_52w": 86.62,
    },
    "call_quote",
    ticker="NVDA.US",
)

# Tools that say their figures in sentences.
WIRE = tool(
    "get_news",
    {
        "tickers": ["AAPL.US", "TSLA.US"],
        "items": [
            {
                "title": "Apple beats estimates as iPhone revenue climbs 9% to $58.2 billion",
                "ticker": "AAPL.US",
                "published_at": "2026-12-11T13:00:00Z",
                "summary": (
                    "Quarterly revenue rose 7.4% to $119.6 billion. Earnings per share came in at"
                    " $2.41, above the $2.29 analysts expected. Shares added 1.6% in late trading."
                ),
            },
            {
                "title": "Tesla deliveries drop 5.2%, shares slide 4%",
                "ticker": "TSLA.US",
                "published_at": "2026-12-10T09:00:00Z",
                "summary": (
                    "Tesla handed over 471,300 cars in the quarter, down from 497,100 a year"
                    " earlier. Goldman cut its price target to $290 from $315."
                ),
            },
            {
                "title": "Fed holds rates at 3.75%, sees two cuts in 2027",
                "ticker": None,
                "summary": (
                    "Inflation cooled to 2.4% in November. The S&P 500 closed 0.8% higher and the"
                    " 10-year yield fell 6 basis points to 4.02%."
                ),
            },
        ],
    },
    "n1",
)
BREADTH_LINES = tool(
    "get_market_breadth",
    {
        "as_of": "2026-12-14",
        "lines": [
            {"key": "up", "text": "312 stocks rose and 178 fell."},
            {"key": "above_50", "text": "58% of stocks trade above their 50 day average."},
            {"key": "highs", "text": "41 stocks made a new 52 week high and 9 a new low."},
        ],
    },
    "b1",
)
BRIEF = tool(
    "get_briefing",
    {
        "text": (
            "Your book gained 1.2% on Friday, helped by NVDA.US (+3.1%). KO.US was the"
            " weakest, down 0.9%. Cash is 3,120.55 USD, 25% of the total. The largest"
            " holding is AAPL.US at 52.2%."
        ),
        "notes": [
            "Max drawdown this year: -8.3%.",
            "2 orders wait for your approval, worth 1,940 USD in all.",
        ],
    },
    "br",
)
VERDICT = tool(
    "explain_run",
    {
        "verdict_text": (
            "Kept. The Sharpe ratio is 0.94, down from 1.12 in training. It lost 18.7% at"
            " the worst point and returned 14.2% a year after costs of 0.4% a year."
        ),
        "warnings": [
            "Only 214 trades: the result may be luck (p = 0.08).",
            "Costs would have to rise 3.5 times before the edge is gone.",
        ],
    },
    "lx",
)

ORDERS = tool(
    "list_orders",
    {
        "items": [
            {
                "client_id": "o1",
                "ticker": "NVDA.US",
                "side": "buy",
                "quantity": 12.0,
                "order_type": "limit",
                "limit_price": 182.0,
                "status": "filled",
                "filled_quantity": 12.0,
                "avg_fill_price": 180.95,
                "fee": 1.0,
                "currency": "USD",
            },
            {
                "client_id": "o2",
                "ticker": "KO.US",
                "side": "sell",
                "quantity": 15.0,
                "order_type": "limit",
                "limit_price": 64.5,
                "status": "pending",
                "filled_quantity": 0.0,
                "avg_fill_price": None,
                "currency": "USD",
            },
        ],
        "total": 2,
    },
    "ord1",
)
LAB_RUN = tool(
    "wait_for_job",
    {
        "id": "job_9",
        "status": "done",
        "result": {
            "run_id": "run_9",
            "n_trials_run": 240,
            "metrics": {"sharpe": 0.94, "cagr": 0.142, "max_drawdown": -0.187},
            "survival_reports": [
                {
                    "test_id": "deflated_sharpe",
                    "passed": True,
                    "metrics": {"dsr": 0.97},
                    "notes": "",
                    "options": {"min_dsr": 0.95},
                },
                {
                    "test_id": "pbo",
                    "passed": False,
                    "metrics": {"pbo": 0.61},
                    "notes": "",
                    "options": {"max_pbo": 0.5},
                },
            ],
        },
    },
    "lab9",
)
EU_BOOK = tool(
    "get_portfolio",
    {
        "portfolio_id": "pf_eu",
        "live": True,
        "currency": "EUR",
        "base_currency": "EUR",
        "taken_at": "2026-12-14T21:10:00Z",
        "cash": 812.4,
        "positions": [
            {
                "ticker": "SAP.XETRA",
                "quantity": 8.0,
                "price": 234.5,
                "market_value": 1876.0,
                "weight": 0.41,
                "unrealized_pnl": 212.0,
                "unrealized_pnl_pct": 0.1274,
                "currency": "EUR",
            },
            {
                "ticker": "ASML.AS",
                "quantity": 2.0,
                "price": 942.6,
                "market_value": 1885.2,
                "weight": 0.4122,
                "unrealized_pnl": -96.4,
                "unrealized_pnl_pct": -0.0486,
                "currency": "EUR",
            },
        ],
        "total_value": 4573.6,
    },
    "eu1",
)
#: Keys no measure knows, with a plus and a minus.
PARTS = tool(
    "explain_day",
    {
        "day": "2026-12-14",
        "rows": [
            {"ticker": "AAPL.US", "contribution": 13.26},
            {"ticker": "KO.US", "contribution": -99.57},
        ],
    },
    "parts1",
)

PAID = tool(
    "get_dividends",
    {
        "ticker": "KO.US",
        "currency": "USD",
        "items": [
            {"ex_date": "2026-09-15", "pay_date": "2026-10-01", "amount": 0.51, "yield": 0.0298},
            {"ex_date": "2026-12-01", "pay_date": "2026-12-15", "amount": 0.53, "yield": 0.0305},
        ],
        "received_this_year": 92.7,
    },
    "dv",
    ticker="KO.US",
)
STATEMENTS = tool(
    "get_statements",
    {
        "ticker": "AAPL.US",
        "currency": "USD",
        "items": [
            {
                "period_end": "2025-09-30",
                "revenue": 416200000000.0,
                "net_income": 112000000000.0,
                "free_cash_flow": 98800000000.0,
                "total_debt": 112400000000.0,
                "gross_margin": 0.469,
            },
            {
                "period_end": "2024-09-30",
                "revenue": 391000000000.0,
                "net_income": 93700000000.0,
                "free_cash_flow": 108800000000.0,
                "total_debt": 119100000000.0,
                "gross_margin": 0.462,
            },
        ],
    },
    "st",
    ticker="AAPL.US",
)
RISK_NOW = tool(
    "get_risk",
    {
        "portfolio_id": "pf_default",
        "var_95_1d": -0.019,
        "volatility_1y": 0.172,
        "beta": 1.08,
        "max_drawdown": -0.112,
        "gross_exposure": 0.75,
        "largest_position": {"ticker": "AAPL.US", "weight": 0.522},
    },
    "rk",
)


#: Two portfolios that never traded: no gain, no trade count, only levels.
NEW_BOOKS = tool(
    "list_portfolios",
    {
        "portfolios": [
            {"id": "pf_1", "name": "Marks book", "initial_cash": 12345.0, "base_currency": "USD"},
            {"id": "pf_2", "name": "Second book", "initial_cash": 800.0, "base_currency": "USD"},
        ]
    },
    "call_new_books",
)
#: A quote with a price and nothing that moved.
PLAIN_QUOTE = tool("get_quote", {"ticker": "AAPL.US", "price": 251.37}, "call_plain_quote")

# ---- answers whose figures are all true ---

MORE_TRUE_ANSWERS: tuple[FigureAnswer, ...] = (
    FigureAnswer(
        "one_line_profile",
        "**Apple (AAPL.US)** - P/E 28.4, P/B 44.2, dividend yield 0.45%, 12-month return"
        " +12.1%, market cap $3.85T.",
        (SCREEN,),
    ),
    FigureAnswer(
        "against_for",
        "Apple is priced at 28.4 times earnings against 35.1 for Microsoft.",
        (SCREEN,),
    ),
    FigureAnswer(
        "compared_with_possessive",
        "Compared with Microsoft's 35.1, Apple's P/E of 28.4 looks lower.",
        (SCREEN,),
    ),
    FigureAnswer(
        "names_before_brackets",
        "The cheapest on P/E is Coca-Cola (24.7), followed by Apple (28.4) and Microsoft (35.1).",
        (SCREEN,),
    ),
    FigureAnswer(
        "pipes_in_one_line", "P/E ratios:\n\nNVDA: 52.3 | MSFT: 35.1 | AAPL: 28.4", (SCREEN,)
    ),
    FigureAnswer(
        "a_run_of_returns",
        "Over the past 12 months NVIDIA returned 38.7%, SAP 20.8%, Apple 12.1% and Coca-Cola"
        " 6.6%, while Microsoft lost 4.3%.",
        (SCREEN,),
    ),
    FigureAnswer(
        "the_only_negative",
        "Microsoft is the only one with a negative 12-month return (-4.3%).",
        (SCREEN,),
    ),
    FigureAnswer("a_spread", "P/E ratios run from 24.7 (KO) to 52.3 (NVDA).", (SCREEN,)),
    FigureAnswer(
        "a_day_range",
        "Apple's shares rose from 246.24 to 251.37 between 8 and 14 December.",
        (
            WEEK,
            SCREEN,
        ),
    ),
    FigureAnswer(
        "a_day_range_dash",
        "From 8-14 December 2026 the stock moved from 246.24 to 251.37 (Dec 8-14).",
        (WEEK,),
    ),
    FigureAnswer(
        "owning",
        "You own 26 shares of AAPL.US at an average of $228.10; they are now worth"
        " $6,535.62, which is 52.2% of your book.",
        (BOOK,),
    ),
    FigureAnswer(
        "pnl_on",
        "Unrealized P&L: +$605.02 (+10.2%) on AAPL.US and -$159.75 (-5.35%) on KO.US.",
        (BOOK,),
    ),
    FigureAnswer(
        "bars_between_totals",
        "Total value: $12,484.42 | Cash: $3,120.55 | Unrealised P&L: $445.27",
        (BOOK,),
    ),
    FigureAnswer(
        "to_date",
        "The day's change was -86.31 USD (-0.69%). Month to date: +1.84%. Year to date: +9.32%.",
        (PNL,),
    ),
    FigureAnswer(
        "strategy_prose",
        "The strategy returned 107.1% in total (14.2% a year) with a Sharpe of 0.94. The"
        " worst drop was 18.7%.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "win_and_loss",
        "It won 56.1% of its 214 trades, making 182.40 USD on a winning trade and losing"
        " 121.70 USD on a losing one.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "breadth_line",
        "Advancers: 312, decliners: 178 (503 members). New highs 41, new lows 9.",
        (BREADTH,),
    ),
    FigureAnswer(
        "breadth_table",
        "| Measure | Value |\n"
        "|---|---|\n"
        "| Stocks up | 312 |\n"
        "| Stocks down | 178 |\n"
        "| Above 50-day average | 57.8% |\n"
        "| Above 200-day average | 65.6% |\n",
        (BREADTH,),
    ),
    FigureAnswer(
        "earnings_beat",
        "MSFT.US beat: EPS 3.72 vs 3.65 expected (+1.92%). KO.US missed: 0.79 vs 0.82"
        " expected (-3.66%).",
        (EARNINGS,),
    ),
    FigureAnswer("weekdays", "Monday's close was 251.37, Friday's was 250.86.", (WEEK,)),
    FigureAnswer("peak_volume", "Volume peaked at 46.3 million shares on 11 December.", (WEEK,)),
    FigureAnswer(
        "high_low_close", "Highest close: 251.37 (14 Dec). Lowest close: 246.24 (8 Dec).", (WEEK,)
    ),
    FigureAnswer(
        "euros", "SAP trades at 234.50 euros with a P/E of 46.9, and yields 1.01%.", (SCREEN,)
    ),
    FigureAnswer(
        "billions",
        "NVDA's market value is 4,410 billion USD against 3,120 billion USD for MSFT.",
        (SCREEN,),
    ),
    FigureAnswer(
        "emoji_table",
        "| Stock | P/E | 1Y |\n"
        "|---|---|---|\n"
        "| **AAPL.US** | 28.4 | 🟢 +12.1% |\n"
        "| **MSFT.US** | 35.1 | 🔴 -4.3% |\n",
        (SCREEN,),
    ),
    FigureAnswer(
        "field_value_table",
        "| Field | Value |\n"
        "|---|---|\n"
        "| Ticker | KO.US |\n"
        "| Shares | 45 |\n"
        "| Average cost | 66.40 USD |\n"
        "| Profit or loss | -159.75 USD |\n",
        (BOOK,),
    ),
    FigureAnswer(
        "purchase_price",
        "You bought KO.US at 66.40 USD on average. It now trades at 62.85 USD, 5.35% below"
        " your purchase price.",
        (BOOK,),
    ),
    FigureAnswer(
        "weights",
        "The book is concentrated: AAPL.US makes up 52.2%, KO.US 22.6%, and the rest is cash.",
        (BOOK,),
    ),
    FigureAnswer(
        "loss_of",
        "You would lock in a loss of $159.75 if you sold all 45 KO.US shares at $62.85.",
        (BOOK,),
    ),
    FigureAnswer("portfolio_down", "Savings is down 2.11% while Main is up 9.32%.", (BOOKS,)),
    FigureAnswer(
        "news_quote",
        "The headline says services revenue rose 14% to $28.9 billion. Sentiment is 0.42.",
        (NEWS,),
    ),
    FigureAnswer(
        "file_total",
        "Your KO trade lost 41.70 USD (30 shares at 64.15), and MSFT made 96.35 USD on 19"
        " November.",
        (),
        files=(("trades.csv", TRADES_CSV),),
    ),
    FigureAnswer(
        "el_purchase", "Η KO.US είναι 5,35% κάτω από τη μέση τιμή αγοράς σας (66,40 USD).", (BOOK,)
    ),
    FigureAnswer(
        "el_run",
        "Τους τελευταίους 12 μήνες η NVIDIA ανέβηκε 38,7%, η SAP 20,8% και η Apple 12,1%,"
        " ενώ η Microsoft έπεσε 4,3%.",
        (SCREEN,),
    ),
    FigureAnswer(
        "el_day",
        "Σήμερα το χαρτοφυλάκιο έχασε 86,31 USD (-0,69%). Αυτόν τον μήνα κερδίζει 1,84% και"
        " φέτος 9,32%.",
        (PNL,),
    ),
    FigureAnswer(
        "el_bullets",
        "**AAPL.US**\n- Τιμή: 251,37 USD\n- Μερίδια: 26\n- Αξία: 6.535,62 USD\n- Βάρος: 52,2%\n",
        (BOOK,),
    ),
    FigureAnswer(
        "el_breadth",
        "Ανέβηκαν 312 μετοχές και έπεσαν 178. Το 57,8% βρίσκεται πάνω από τον μέσο όρο 50 ημερών.",
        (BREADTH,),
    ),
    FigureAnswer(
        "el_backtest",
        "Μερίδιο κερδοφόρων συναλλαγών 56,1%, συντελεστής κέρδους 1,62, συνολική απόδοση 107,1%.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "draft",
        "I drafted a limit order to buy 5 AAPL.US at 250 USD, about 1,250 USD plus 1 USD"
        " commission. The last price was 251.37 USD.",
        (DRAFT,),
    ),
    FigureAnswer(
        "draft2",
        "**Order draft**\n"
        "- Side: buy\n"
        "- Quantity: 5 shares\n"
        "- Limit: $250.00\n"
        "- Estimated cost: $1,250.00\n"
        "- Last price: $251.37\n",
        (DRAFT,),
    ),
    FigureAnswer(
        "lots",
        "You bought 10 shares on 3 March 2025 at 181 USD each (cost basis 1,810 USD), now"
        " showing a gain of 703.70 USD. The 16 shares from 10 February 2026 cost 4,120.60"
        " USD and are 98.68 USD under water.",
        (LOTS,),
    ),
    FigureAnswer(
        "strategies",
        "Momentum has a Sharpe of 0.94 and a yearly return of 14.2%. Value tilt is weaker:"
        " Sharpe 0.61, 8.7% a year, with a deeper drawdown of 24.3%.",
        (STRATS,),
    ),
    FigureAnswer(
        "strategies_table",
        "| Strategy | Sharpe | CAGR | Max DD |\n"
        "|---|---|---|---|\n"
        "| Momentum | 0.94 | 14.2% | -18.7% |\n"
        "| Value tilt | 0.61 | 8.7% | -24.3% |\n",
        (STRATS,),
    ),
    FigureAnswer(
        "compare",
        "Over the year Apple's stock (AAPL) gained 12.1% with 24.4% volatility, while MSFT"
        " lost 4.3% with 21.9% volatility. Their correlation is 0.63, and MSFT's worst fall"
        " was 20.1%.",
        (COMPARE,),
    ),
    FigureAnswer(
        "factor",
        "On 12-1 momentum NVDA.US ranks first with 35.2%, then SAP.XETRA (19.8%) and AAPL.US"
        " (11.7%).",
        (FACTOR,),
    ),
    FigureAnswer(
        "allocation",
        "Technology is 52.2% of the book, consumer staples 22.6% and cash 25%. In money that"
        " is 6,535.62, 2,828.25 and 3,120.55 USD.",
        (ALLOC,),
    ),
    FigureAnswer(
        "journal",
        "Your best trade was NVDA.US: bought at 141.20, sold at 171.80 after 38 days for a"
        " profit of 306 USD (+21.7%, 2.4R). The worst was TSLA.US, which lost 90 USD"
        " (-5.46%) in 6 days.",
        (JOURNAL,),
    ),
    FigureAnswer(
        "fundamentals",
        "Apple's revenue grew to $416.2 billion in fiscal 2025 from $391.0 billion the year"
        " before. Net income was $112.0 billion and diluted EPS $7.46, up from $6.08. Gross"
        " margin was 46.9%.",
        (FUND,),
    ),
    FigureAnswer(
        "macro",
        "The Federal funds rate was 3.63% in November 2026, down from 3.88% in October.",
        (MACRO,),
    ),
    FigureAnswer(
        "risk",
        "Your portfolio's volatility is 18.3% a year and its beta 1.12. On a bad day (1 in"
        " 20) you could lose 1.91% or more. The deepest drawdown so far was 11.2%.",
        (RISK,),
    ),
    FigureAnswer(
        "tca",
        "Across 42 orders the average slippage was 3.1 bps. You paid 21 USD in commissions,"
        " and trading cost you 38.45 USD in total.",
        (TCA,),
    ),
    FigureAnswer("alerts", "You have two alerts: AAPL.US above 260 and KO.US below 58.", (ALERT,)),
    FigureAnswer("universe", "The S&P 500 universe has 503 members on 14 December 2026.", (UNIV,)),
    FigureAnswer(
        "mixed",
        "AAPL.US is up 10.2% since you bought it and makes up 52.2% of the portfolio,"
        " against 25% in cash. Its P/E is 28.4.",
        (
            BOOK,
            ALLOC,
            SCREEN,
        ),
    ),
    FigureAnswer(
        "el_strat",
        "Η στρατηγική Momentum έχει δείκτη Sharpe 0,94 και ετήσια απόδοση 14,2%. Η μέγιστη"
        " πτώση ήταν 18,7%.",
        (STRATS,),
    ),
    FigureAnswer(
        "el_journal",
        "Η καλύτερη συναλλαγή ήταν στη NVDA.US με κέρδος 306 USD (21,7%) και η χειρότερη"
        " στην TSLA.US με ζημιά 90 USD.",
        (JOURNAL,),
    ),
    FigureAnswer(
        "el_fund",
        "Τα έσοδα της Apple ήταν 416,2 δισ. δολάρια και τα καθαρά κέρδη 112,0 δισ. δολάρια"
        " το 2025.",
        (FUND,),
    ),
    FigureAnswer(
        "el_alloc", "Η τεχνολογία είναι το 52,2% του χαρτοφυλακίου και τα μετρητά το 25%.", (ALLOC,)
    ),
    FigureAnswer(
        "options",
        "The 250 call for 15 January costs about 8.40 USD (ask) with an implied volatility"
        " of 27.2% and a delta of 0.54. The 260 strike is cheaper at 4.05 USD. AAPL trades"
        " at 251.37.",
        (OPT,),
    ),
    FigureAnswer(
        "lab",
        "The lab run was rejected. The best of 48 trials had a Sharpe of 1.21, but the"
        " deflated Sharpe is only 0.71 and the chance of overfitting (PBO) is 38%, above the"
        " 20% limit. CAGR 16.4%, max drawdown 21.4%.",
        (LAB,),
    ),
    FigureAnswer(
        "lab_params",
        "Best parameters: lookback 126 days, top 5 names, turnover 3.4x a year.",
        (LAB,),
    ),
    FigureAnswer(
        "halt",
        "Trading is halted because the portfolio was down 6.2% on 11 December, past its 5% limit.",
        (HALT,),
    ),
    FigureAnswer(
        "dividends",
        "In 2026 you received 29.94 USD in dividends before 4.49 USD of tax: 23.18 USD from"
        " KO.US (0.515 USD per share) and 6.76 USD from AAPL.US.",
        (DIV,),
    ),
    FigureAnswer(
        "dividends_table",
        "| Stock | Paid on | Amount | Tax |\n"
        "|---|---|---|---|\n"
        "| KO.US | 1 Oct 2026 | 23.18 | 3.48 |\n"
        "| AAPL.US | 13 Nov 2026 | 6.76 | 1.01 |\n",
        (DIV,),
    ),
    FigureAnswer("fx", "One euro buys 1.1642 dollars.", (FX,)),
    FigureAnswer("news_div", "Microsoft raised its dividend by 10% to $0.91 a share.", (NEWS2,)),
    FigureAnswer(
        "bench",
        "You are up 9.32% this year, behind the 11.8% of SPY.US: 2.48 points less.",
        (BENCH,),
    ),
    FigureAnswer(
        "bench2",
        "Your portfolio returned 9.32% against 11.8% for the benchmark, so it lagged by"
        " 2.48%. Tracking error is 7.1%.",
        (BENCH,),
    ),
    FigureAnswer(
        "sectors",
        "Technology led with +1.42%, health care added 0.31% and energy slipped 0.87%.",
        (SECT,),
    ),
    FigureAnswer(
        "sector_list",
        "Sector moves on 14 December:\n"
        "- Technology: +1.42%\n"
        "- Health care: +0.31%\n"
        "- Energy: -0.87%\n",
        (SECT,),
    ),
    FigureAnswer(
        "quote",
        "NVIDIA is at $181.24, up $2.34 (+1.31%) from yesterday's close of $178.90. It moved"
        " between $177.95 and $182.60 today on volume of 201 million shares, above its"
        " 20-day average of 187 million. The 52-week range is $86.62 to $212.19.",
        (QUOTE,),
    ),
    FigureAnswer(
        "quote_bullets",
        "**NVDA.US**\n"
        "- Price: $181.24 (+1.31%)\n"
        "- Previous close: $178.90\n"
        "- Day range: $177.95 - $182.60\n"
        "- 52-week high: $212.19\n"
        "- Volume: 201.3M\n",
        (QUOTE,),
    ),
    FigureAnswer(
        "el_quote",
        "Η NVDA.US είναι στα 181,24 USD, +1,31% από το προηγούμενο κλείσιμο (178,90 USD). Το"
        " υψηλό 52 εβδομάδων είναι 212,19 USD.",
        (QUOTE,),
    ),
    FigureAnswer(
        "el_div",
        "Το 2026 πήρατε μερίσματα 29,94 USD, από τα οποία 23,18 USD από την KO.US.",
        (DIV,),
    ),
    FigureAnswer("el_sector", "Η τεχνολογία κέρδισε 1,42% και η ενέργεια έχασε 0,87%.", (SECT,)),
    FigureAnswer(
        "review",
        "Here's a quick review of your paper portfolio as of 2026-12-14:\n"
        "\n"
        "**Overview**\n"
        "- Total value: 12,484.42 USD\n"
        "- Cash: 3,120.55 USD (25% of the book)\n"
        "- Unrealised profit: 445.27 USD\n"
        "\n"
        "**Positions**\n"
        "1. **AAPL.US**: 26 shares at 251.37 USD = 6,535.62 USD (52.2%). You paid 228.10 USD"
        " on average, so you're up 605.02 USD (10.2%).\n"
        "2. **KO.US**: 45 shares at 62.85 USD = 2,828.25 USD (22.6%). You paid 66.40 USD on"
        " average, so you're down 159.75 USD (5.35%).\n"
        "\n"
        "**Risks**\n"
        "- One stock makes up more than half of the portfolio: AAPL.US at 52.2%.\n"
        "- Volatility is 18.3% a year with a beta of 1.12.\n",
        (
            BOOK,
            ALLOC,
            RISK,
        ),
    ),
    FigureAnswer(
        "comparison",
        "Between the two, Apple looks cheaper on earnings (P/E 28.4 vs 35.1) but dearer on"
        " book value (P/B 44.2 vs 11.6). Microsoft pays the higher dividend yield, 0.72%"
        " against 0.45%.",
        (SCREEN,),
    ),
    FigureAnswer(
        "comparison2",
        "MSFT vs AAPL\n\nP/E: 35.1 vs 28.4\nP/B: 11.6 vs 44.2\nDividend yield: 0.72% vs 0.45%\n",
        (SCREEN,),
    ),
    FigureAnswer(
        "explain_metric",
        "A P/E of 28.4 means you pay 28.4 dollars for each dollar Apple earns in a year."
        " NVIDIA's is almost twice as high at 52.3.",
        (SCREEN,),
    ),
    FigureAnswer(
        "week",
        "AAPL.US had a good week. It opened at 243.10 on 8 December and finished at 251.37"
        " on 14 December. The biggest day was 11 December, when it closed at 250.86 after"
        " 247.02 the day before. The lowest price was 242.20 and the highest 253.20.",
        (WEEK,),
    ),
    FigureAnswer(
        "ohlc",
        "On 11 December: open 247.40, high 251.90, low 247.10, close 250.86, volume 46.33M.",
        (WEEK,),
    ),
    FigureAnswer("ohlc2", "2026-12-14: O 250.90 H 253.20 L 248.60 C 251.37", (WEEK,)),
    FigureAnswer(
        "why_moved",
        "Your portfolio is down 0.69% today (-86.31 USD). Over the month it is still up"
        " 1.84%, and 9.32% since January.",
        (PNL,),
    ),
    FigureAnswer(
        "backtest_verdict",
        "Over 2021-2026 the momentum strategy made 107.1% (14.2% a year). It lost as much as"
        " 18.7% from its peak on the way. With a Sharpe of 0.94 and 214 trades that is"
        " decent, but past results say little about the future.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "backtest_table",
        "| Metric | Result |\n"
        "|---|---|\n"
        "| Yearly return (CAGR) | 14.2% |\n"
        "| Total return | 107.1% |\n"
        "| Max drawdown | -18.7% |\n"
        "| Sharpe ratio | 0.94 |\n"
        "| Trades | 214 |\n"
        "| Win rate | 56.1% |\n"
        "| Average win / loss | 182.40 / 121.70 USD |\n",
        (BACKTEST,),
    ),
    FigureAnswer(
        "screen_words",
        "I found 5 stocks out of 812. The highest dividend yield is Coca-Cola's at 2.98%;"
        " the lowest is NVIDIA's at 0.03%. NVIDIA is also the biggest company, worth $4.41"
        " trillion, and had the best year (+38.7%).",
        (SCREEN,),
    ),
    FigureAnswer(
        "tickers_after", "28.4 (AAPL), 35.1 (MSFT) and 24.7 (KO) are the P/E ratios.", (SCREEN,)
    ),
    FigureAnswer(
        "earnings_words",
        "Microsoft earned $3.72 per share, 1.92% more than the $3.65 analysts expected."
        " Coca-Cola earned $0.79, which was 3.66% less than the $0.82 expected.",
        (EARNINGS,),
    ),
    FigureAnswer(
        "fund_table",
        "| Fiscal year | Revenue | Net income | EPS |\n"
        "|---|---|---|---|\n"
        "| 2025 | $416.2B | $112.0B | $7.46 |\n"
        "| 2024 | $391.0B | $93.7B | $6.08 |\n",
        (FUND,),
    ),
    FigureAnswer(
        "two_books_table",
        "| Portfolio | Type | Value | Return |\n"
        "|---|---|---|---|\n"
        "| Main | Paper | 12,484.42 USD | +9.32% |\n"
        "| Savings | Real | 25,410.90 USD | -2.11% |\n",
        (BOOKS,),
    ),
    FigureAnswer(
        "breadth_words",
        "Most stocks went up on Monday: 312 of 503 gained and 178 lost ground. 41 hit new"
        " highs, 9 new lows. About 58% are above their 50-day average.",
        (BREADTH,),
    ),
    FigureAnswer(
        "trade_journal_table",
        "| Trade | Bought | Sold | Result |\n"
        "|---|---|---|---|\n"
        "| NVDA.US | 141.20 | 171.80 | +306.00 USD |\n"
        "| TSLA.US | 412.00 | 389.50 | -90.00 USD |\n",
        (JOURNAL,),
    ),
    FigureAnswer(
        "lots_table",
        "| Bought | Shares | Cost | Gain or loss |\n"
        "|---|---|---|---|\n"
        "| 3 Mar 2025 | 10 | 1,810.00 | +703.70 |\n"
        "| 10 Feb 2026 | 16 | 4,120.60 | -98.68 |\n",
        (LOTS,),
    ),
    FigureAnswer(
        "el_review",
        "**Το χαρτοφυλάκιό σας**\n"
        "- Συνολική αξία: 12.484,42 USD\n"
        "- Μετρητά: 3.120,55 USD\n"
        "- AAPL.US: 26 μετοχές, αξία 6.535,62 USD, κέρδος 605,02 USD (+10,2%)\n"
        "- KO.US: 45 μετοχές, αξία 2.828,25 USD, ζημιά 159,75 USD (-5,35%)\n",
        (BOOK,),
    ),
    FigureAnswer(
        "el_week",
        "Η μετοχή της Apple άνοιξε στα 243,10 στις 8 Δεκεμβρίου και έκλεισε στα 251,37 στις"
        " 14 Δεκεμβρίου. Το υψηλότερο ήταν 253,20 και το χαμηλότερο 242,20.",
        (
            WEEK,
            SCREEN,
        ),
    ),
    FigureAnswer(
        "el_table2",
        "| Μέτρο | Τιμή |\n"
        "|---|---|\n"
        "| Ετήσια απόδοση | 14,2% |\n"
        "| Μέγιστη πτώση | 18,7% |\n"
        "| Δείκτης Sharpe | 0,94 |\n"
        "| Συναλλαγές | 214 |\n",
        (BACKTEST,),
    ),
    FigureAnswer(
        "el_compare",
        "Η Microsoft έχει P/E 35,1 έναντι 28,4 της Apple, αλλά δίνει μεγαλύτερη μερισματική"
        " απόδοση (0,72% έναντι 0,45%).",
        (SCREEN,),
    ),
    FigureAnswer(
        "pct_of_cash",
        "Around a quarter of your money, 3,120.55 USD, sits in cash. The rest, 9,363.87 USD,"
        " is invested.",
        (BOOK,),
    ),
    FigureAnswer(
        "breakeven", "KO.US would need to climb from 62.85 to 66.40 for you to break even.", (BOOK,)
    ),
    FigureAnswer(
        "invested", "You put 5,930.60 USD into AAPL.US and it is now worth 6,535.62 USD.", (BOOK,)
    ),
    FigureAnswer(
        "gain_paren", "AAPL.US: +605.02 USD\nKO.US: -159.75 USD\nNet: +445.27 USD", (BOOK,)
    ),
    FigureAnswer(
        "size",
        "The order is for 5 shares, roughly 1,250 USD, which is small next to the 26 shares"
        " you hold.",
        (
            DRAFT,
            BOOK,
        ),
    ),
    FigureAnswer(
        "strategy_vs",
        "Momentum beats Value tilt on every count: a Sharpe of 0.94 versus 0.61, a yearly"
        " return of 14.2% versus 8.7%, and a smaller drawdown (18.7% versus 24.3%).",
        (STRATS,),
    ),
    FigureAnswer(
        "risk_words",
        "Swings in the book run at about 18.3% a year, slightly more than the market (beta 1.12).",
        (RISK,),
    ),
    FigureAnswer(
        "macro2", "Rates came down: the Fed funds rate went from 3.88% to 3.63%.", (MACRO,)
    ),
    FigureAnswer(
        "options2",
        "For the January 260 call the bid is 3.90 and the ask 4.05; implied volatility sits"
        " at 26.1% and open interest at 22,110 contracts.",
        (OPT,),
    ),
    FigureAnswer(
        "income",
        "Dividends brought in 29.94 USD this year. Coca-Cola paid 23.18 USD of that and"
        " Apple 6.76 USD.",
        (
            DIV,
            SCREEN,
        ),
    ),
    FigureAnswer(
        "fund_growth",
        "Sales rose to 416.2 billion USD and profit to 112.0 billion USD. A year earlier"
        " they were 391.0 and 93.7 billion USD.",
        (FUND,),
    ),
    FigureAnswer("eps_line", "EPS came in at 7.46 versus 6.08 a year ago.", (FUND,)),
    FigureAnswer(
        "news_plain",
        "According to the news, Apple's services business grew 14% to $28.9 billion.",
        (NEWS,),
    ),
    FigureAnswer(
        "rank",
        "NVDA.US has the strongest momentum of the three (0.352, rank 1), AAPL.US the"
        " weakest (0.117).",
        (FACTOR,),
    ),
    FigureAnswer(
        "journal2",
        "NVDA.US: in at 141.20, out at 171.80, +306 USD.\n"
        "TSLA.US: in at 412, out at 389.50, -90 USD.",
        (JOURNAL,),
    ),
    FigureAnswer(
        "fees",
        "The 21 USD of commissions are more than half of your total trading cost of 38.45 USD.",
        (TCA,),
    ),
    FigureAnswer(
        "alert2",
        "I will tell you when AAPL.US goes over 260 USD or KO.US drops under 58 USD.",
        (ALERT,),
    ),
    FigureAnswer(
        "year_range",
        "NVDA.US is well below its 52-week high of 212.19 and more than double its low of 86.62.",
        (QUOTE,),
    ),
    FigureAnswer(
        "sector_sentence",
        "The best sector was Technology (+1.42%) and the worst was Energy (-0.87%).",
        (SECT,),
    ),
    FigureAnswer("members", "The index has 503 members; 312 of them rose.", (BREADTH,)),
    FigureAnswer(
        "el_invest", "Βάλατε 5.930,60 USD στην AAPL.US και τώρα αξίζει 6.535,62 USD.", (BOOK,)
    ),
    FigureAnswer(
        "el_strat2",
        "Η Momentum είναι καλύτερη από τη Value tilt: Sharpe 0,94 έναντι 0,61 και ετήσια"
        " απόδοση 14,2% έναντι 8,7%.",
        (STRATS,),
    ),
    FigureAnswer(
        "el_opt",
        "Το call στα 250 κοστίζει 8,40 USD και η τεκμαρτή μεταβλητότητα είναι 27,2%.",
        (OPT,),
    ),
    FigureAnswer("el_macro", "Το επιτόκιο της Fed έπεσε από 3,88% σε 3,63%.", (MACRO,)),
    FigureAnswer(
        "bold_labels",
        "**AAPL.US**\n"
        "**Price:** 251.37 USD\n"
        "**P/E:** 28.4\n"
        "**12-month return:** +12.1%\n"
        "**Verdict:** pricey, but growing.\n"
        "\n"
        "**KO.US**\n"
        "**Price:** 62.85 USD\n"
        "**P/E:** 24.7\n"
        "**12-month return:** +6.6%",
        (SCREEN,),
    ),
    FigureAnswer(
        "nested",
        "- Technology names\n"
        "  - AAPL.US: 28.4 times earnings, 0.45% yield\n"
        "  - MSFT.US: 35.1 times earnings, 0.72% yield\n"
        "- Consumer\n"
        "  - KO.US: 24.7 times earnings, 2.98% yield",
        (SCREEN,),
    ),
    FigureAnswer(
        "approx",
        "AAPL.US makes up a bit more than half of your book (52%), and KO.US a little under"
        " a quarter (23%). Cash is about 3,121 USD.",
        (BOOK,),
    ),
    FigureAnswer(
        "why",
        "Why is the total down? AAPL.US slipped and your portfolio lost 86.31 USD (0.69%) on"
        " Monday 14 December. For the month you are still 1.84% ahead and for the year 9.32%.",
        (PNL,),
    ),
    FigureAnswer(
        "two_books",
        "Main (PAPER) is worth 12,484.42 USD and Savings (LIVE) 25,410.90 USD. Main is up"
        " 9.32%; Savings is down 2.11%.",
        (BOOKS,),
    ),
    FigureAnswer(
        "question",
        "Do you want me to buy 5 more shares at up to 250 USD each? That would cost roughly"
        " 1,250 USD.",
        (
            DRAFT,
            BOOK,
        ),
    ),
    FigureAnswer(
        "test_words",
        "Over 214 trades the strategy won 56.1% of the time. A typical win was 182.40 USD"
        " against a typical loss of 121.70 USD, so the profit factor came to 1.62.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "lab_fail",
        "I would not follow it yet. The probability of overfitting is 0.38, above the 0.20"
        " limit, and after correcting for the 48 trials the Sharpe falls from 1.21 to 0.71.",
        (LAB,),
    ),
    FigureAnswer(
        "lab_table",
        "| Check | Result | Limit | Passed |\n"
        "|---|---|---|---|\n"
        "| PBO | 0.38 | 0.20 | No |\n"
        "| Walk forward | 0.52 | 0.30 | Yes |",
        (LAB,),
    ),
    FigureAnswer(
        "quote_line",
        "NVDA.US 181.24 USD, +2.34 (+1.31%), range 177.95-182.60, volume 201.3M vs 187.4M average.",
        (QUOTE,),
    ),
    FigureAnswer(
        "risk2",
        "The book could lose about 1.9% on a bad day (VaR 95%), and it once fell 11.2% from"
        " its peak.",
        (RISK,),
    ),
    FigureAnswer(
        "earn2",
        "Microsoft beat: EPS of 3.72 vs 3.65 expected (+1.9%). Coca-Cola missed: 0.79 vs"
        " 0.82 (-3.7%).",
        (EARNINGS,),
    ),
    FigureAnswer(
        "breadth2",
        "It was a good day overall: 312 of 503 stocks rose, 41 stocks set new highs and only"
        " 9 new lows.",
        (BREADTH,),
    ),
    FigureAnswer(
        "week2",
        "Tuesday 246.24, Wednesday 249.15, Thursday 247.02, Friday 250.86, Monday 251.37.",
        (WEEK,),
    ),
    FigureAnswer(
        "fund2",
        "Apple earned 7.46 USD per share in fiscal 2025, up from 6.08 USD. Gross margin"
        " edged up to 46.9% from 46.2%.",
        (FUND,),
    ),
    FigureAnswer(
        "tax2",
        "Selling the 10 shares from March 2025 locks in a gain of 703.70 USD. Selling the 16"
        " from February 2026 would realise a loss of 98.68 USD.",
        (LOTS,),
    ),
    FigureAnswer(
        "costs2",
        "Your 42 orders cost 38.45 USD in all: 21 USD of commissions and the rest slippage,"
        " about 3.1 bps an order.",
        (TCA,),
    ),
    FigureAnswer(
        "el_full",
        "**Χαρτοφυλάκιο Main**\n"
        "- Συνολική αξία: 12.484,42 USD\n"
        "- Μετρητά: 3.120,55 USD\n"
        "- Απόδοση: +9,32%\n"
        "\n"
        "Το Savings έχει πέσει 2,11%.",
        (BOOKS,),
    ),
    FigureAnswer(
        "el_pos",
        "Έχετε 26 μετοχές AAPL.US με μέσο κόστος 228,10 USD και κέρδος 605,02 USD (10,2%). Η"
        " KO.US χάνει 159,75 USD (5,35%).",
        (BOOK,),
    ),
    FigureAnswer(
        "el_table",
        "| Μετοχή | Τιμή | P/E | Μερισματική απόδοση |\n"
        "|---|---|---|---|\n"
        "| AAPL.US | 251,37 | 28,4 | 0,45% |\n"
        "| KO.US | 62,85 | 24,7 | 2,98% |",
        (SCREEN,),
    ),
    FigureAnswer(
        "el_why",
        "Το χαρτοφυλάκιό σας έχασε 86,31 USD (0,69%) τη Δευτέρα. Για τον μήνα είναι στο"
        " +1,84% και για το έτος στο +9,32%.",
        (PNL,),
    ),
    FigureAnswer(
        "priciest",
        (
            "Of the five names, NVIDIA is the priciest on earnings (52.3), and Coca-Cola the"
            " cheapest (24.7). SAP sits in between at 46.9."
        ),
        (SCREEN,),
    ),
    FigureAnswer(
        "quick_take",
        (
            "Quick take: AAPL.US — P/E 28.4, P/B 44.2, yield 0.45%. MSFT.US — P/E 35.1, P/B"
            " 11.6, yield 0.72%."
        ),
        (SCREEN,),
    ),
    FigureAnswer(
        "worth_most_of_it",
        (
            "Your paper portfolio is worth $12,484.42. Most of it is Apple ($6,535.62, about"
            " 52%), then Coca-Cola ($2,828.25, about 23%), and $3,120.55 is cash."
        ),
        (BOOK,),
    ),
    FigureAnswer(
        "ahead_overall",
        (
            "You're up $605.02 on Apple and down $159.75 on Coke, so the book is $445.27"
            " ahead overall."
        ),
        (BOOK,),
    ),
    FigureAnswer(
        "from_to_week_low",
        "AAPL went from 246.24 on Tuesday to 251.37 on Monday. The week's low was 242.20.",
        (WEEK,),
    ),
    FigureAnswer(
        "compounded",
        (
            "The strategy compounded at 14.2% a year with a Sharpe of 0.94. Its deepest fall"
            " was 18.7%, and it won 56.1% of its 214 trades."
        ),
        (BACKTEST,),
    ),
    FigureAnswer(
        "average_trade",
        "The average winner made $182.40 while the average loser cost $121.70.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "savings_and_main",
        (
            "Savings is down 2.1% since the start and holds $25,410.90. Main is up 9.3% and"
            " holds $12,484.42."
        ),
        (BOOKS,),
    ),
    FigureAnswer(
        "breadth_list",
        (
            "**Breadth today**\n"
            "\n"
            "- 312 stocks rose and 178 fell\n"
            "- 41 set new highs, 9 set new lows\n"
            "- 57.8% trade above their 50-day average, 65.6% above the 200-day one"
        ),
        (BREADTH,),
    ),
    FigureAnswer(
        "slipped",
        (
            "The portfolio slipped 0.69% ($86.31) on Monday, but it is still up 1.84% this"
            " month and 9.32% this year."
        ),
        (PNL,),
    ),
    FigureAnswer(
        "columns_are_tickers",
        (
            "| | AAPL | MSFT | KO |\n"
            "|---|---|---|---|\n"
            "| P/E | 28.4 | 35.1 | 24.7 |\n"
            "| P/B | 44.2 | 11.6 | 10.9 |\n"
            "| Price | $251.37 | $418.62 | $62.85 |\n"
            "| 12-month return | +12.1% | -4.3% | +6.6% |"
        ),
        (SCREEN,),
    ),
    FigureAnswer(
        "el_highest_pe",
        (
            "Η NVIDIA έχει το υψηλότερο P/E (52,3) και η Coca-Cola το χαμηλότερο (24,7). Η"
            " μετοχή της Microsoft έχασε 4,3% σε 12 μήνες."
        ),
        (SCREEN,),
    ),
    FigureAnswer(
        "el_worth",
        (
            "Το χαρτοφυλάκιό σας αξίζει 12.484,42 $. Στην Apple κερδίζετε 605,02 $, ενώ στην"
            " Coca-Cola χάνετε 159,75 $."
        ),
        (BOOK,),
    ),
    FigureAnswer(
        "el_table_signs",
        (
            "| Μετοχή | P/E | Απόδοση 12 μηνών |\n"
            "|---|---|---|\n"
            "| Apple | 28,4 | +12,1% |\n"
            "| Microsoft | 35,1 | -4,3% |"
        ),
        (SCREEN,),
    ),
    FigureAnswer(
        "above_your_cost",
        (
            "Apple's stock price is $251.37, which is 10.2% above what you paid on average"
            " ($228.10)."
        ),
        (BOOK,),
    ),
    FigureAnswer(
        "if_you_sold",
        "If you sold all 26 Apple shares at $251.37 you would get about $6,536.",
        (BOOK,),
    ),
    FigureAnswer(
        "against_and_only",
        "Coca-Cola yields 2.98%, against 0.45% for Apple and only 0.03% for NVIDIA.",
        (SCREEN,),
    ),
    FigureAnswer(
        "heaviest_day",
        (
            "Volume was heaviest on Friday, 46.3 million shares, and lightest on Thursday at"
            " 39.7 million."
        ),
        (WEEK,),
    ),
    FigureAnswer(
        "file_two_sales",
        "Your KO sale lost 41.70 and the AAPL one made 184.20.",
        (),
        files=(("trades.csv", TRADES_CSV),),
    ),
    FigureAnswer(
        "under_water",
        (
            "Apple is the biggest position at 52.2% of the book. It carries 10.2% of open"
            " profit; Coca-Cola, at 22.6%, is 5.4% under water."
        ),
        (BOOK,),
    ),
    FigureAnswer(
        "euro_stock",
        (
            "SAP trades at €234.50 and has gained 20.8% over a year. Its market cap is about"
            " €288 billion."
        ),
        (SCREEN,),
    ),
    FigureAnswer(
        "more_than_doubled",
        (
            "The backtest runs from 4 January 2021 to 30 June 2026 and more than doubled the"
            " money (+107.1%)."
        ),
        (BACKTEST,),
    ),
    FigureAnswer(
        "wire_revenue",
        (
            "Apple's quarterly revenue grew 7.4% to $119.6 billion, and iPhone sales were up"
            " 9% at $58.2 billion."
        ),
        (WIRE,),
    ),
    FigureAnswer(
        "wire_eps",
        (
            "EPS was $2.41 versus the $2.29 analysts had expected, and the stock was up 1.6%"
            " after hours."
        ),
        (WIRE,),
    ),
    FigureAnswer(
        "wire_deliveries",
        "Tesla's deliveries fell 5.2% to 471,300 from 497,100, and the stock lost 4%.",
        (WIRE,),
    ),
    FigureAnswer("wire_target", "Goldman lowered its Tesla target from $315 to $290.", (WIRE,)),
    FigureAnswer(
        "wire_macro",
        (
            "Rates stay at 3.75%. Inflation was 2.4% in November, the S&P 500 gained 0.8%,"
            " and the 10-year yield slipped 6 basis points to 4.02%."
        ),
        (WIRE,),
    ),
    FigureAnswer(
        "lines_breadth",
        (
            "The market was broad today: 312 stocks advanced against 178 decliners, and 58%"
            " are above their 50-day average."
        ),
        (BREADTH_LINES,),
    ),
    FigureAnswer("lines_highs", "41 stocks hit new highs, 9 hit new lows.", (BREADTH_LINES,)),
    FigureAnswer(
        "brief_day",
        (
            "Your portfolio was up 1.2% on Friday. NVDA.US did best with a 3.1% gain, while"
            " KO.US lost 0.9%."
        ),
        (BRIEF,),
    ),
    FigureAnswer(
        "brief_cash",
        (
            "You hold $3,120.55 in cash (25%), and AAPL.US makes up 52.2% of the book. The"
            " deepest fall this year was 8.3%."
        ),
        (BRIEF,),
    ),
    FigureAnswer("brief_orders", "Two orders worth $1,940 are waiting for you.", (BRIEF,)),
    FigureAnswer(
        "verdict_result",
        (
            "The strategy made 14.2% a year after 0.4% of costs. Its Sharpe was 0.94 in the"
            " test, compared with 1.12 in training, and the largest drawdown was 18.7%."
        ),
        (VERDICT,),
    ),
    FigureAnswer(
        "verdict_warnings",
        (
            "With only 214 trades there is an 8% chance this is luck, and costs could rise"
            " 3.5x before the edge disappears."
        ),
        (VERDICT,),
    ),
    FigureAnswer(
        "wire_el_revenue",
        (
            "Τα έσοδα της Apple αυξήθηκαν 7,4% στα 119,6 δισ. δολάρια και τα κέρδη ανά"
            " μετοχή ήταν 2,41 δολάρια."
        ),
        (WIRE,),
    ),
    FigureAnswer(
        "wire_el_deliveries",
        "Οι παραδόσεις της Tesla μειώθηκαν 5,2% και η μετοχή έχασε 4%.",
        (WIRE,),
    ),
    FigureAnswer(
        "brief_el_day",
        "Το χαρτοφυλάκιό σας κέρδισε 1,2% την Παρασκευή, ενώ η KO.US έπεσε 0,9%.",
        (BRIEF,),
    ),
    FigureAnswer("lines_el", "312 μετοχές ανέβηκαν και 178 έπεσαν.", (BREADTH_LINES,)),
    FigureAnswer(
        "wire_table",
        (
            "| Item | Figure |\n"
            "|---|---|\n"
            "| Revenue | $119.6 billion |\n"
            "| Revenue growth | 7.4% |\n"
            "| EPS | $2.41 |\n"
            "| Expected EPS | $2.29 |"
        ),
        (WIRE,),
    ),
    FigureAnswer(
        "wire_lists",
        (
            "**Apple**\n"
            "- Revenue: $119.6 billion (+7.4%)\n"
            "- iPhone: $58.2 billion (+9%)\n"
            "- EPS: $2.41\n"
            "\n"
            "**Tesla**\n"
            "- Deliveries: 471,300 (-5.2%)\n"
            "- New target at Goldman: $290"
        ),
        (WIRE,),
    ),
    FigureAnswer(
        "verdict_worst", "The worst loss was 18.7% and the yearly return 14.2%.", (VERDICT,)
    ),
    FigureAnswer("brief_led", "NVDA.US led with +3.1%, KO.US lagged at -0.9%.", (BRIEF,)),
    FigureAnswer(
        "order_filled",
        (
            "Your buy order for **12 NVDA.US** shares filled at an average of **$180.95** (limit"
            " $182.00). The commission was $1.00."
        ),
        (ORDERS,),
    ),
    FigureAnswer(
        "order_waiting",
        "The KO.US sell order for 15 shares is still working, with a limit of $64.50.",
        (ORDERS,),
    ),
    FigureAnswer(
        "order_table",
        (
            "| Order | Side | Qty | Limit | Fill price |\n"
            "|---|---|---|---|---|\n"
            "| NVDA.US | Buy | 12 | $182.00 | $180.95 |\n"
            "| KO.US | Sell | 15 | $64.50 | - |"
        ),
        (ORDERS,),
    ),
    FigureAnswer("bought_at_the_fill", "You bought 12 NVDA.US shares at $180.95.", (ORDERS,)),
    FigureAnswer(
        "el_order_filled",
        (
            "Η εντολή αγοράς 12 μετοχών NVDA.US εκτελέστηκε στα 180,95 $, κάτω από το όριο των"
            " 182 $."
        ),
        (ORDERS,),
    ),
    FigureAnswer(
        "lab_tests",
        (
            "The strategy did not pass. Its probability of backtest overfitting is 0.61, above"
            " the 0.50 limit. The deflated Sharpe (0.97) passed, against a minimum of 0.95."
        ),
        (LAB_RUN,),
    ),
    FigureAnswer(
        "lab_trials",
        (
            "Out of 240 trials, the best has a Sharpe of 0.94, returns 14.2% a year and fell"
            " 18.7% at worst."
        ),
        (LAB_RUN,),
    ),
    FigureAnswer(
        "cash_after_a_ticker",
        ("SAP is up €212.00 (12.7%), ASML is down €96.40 (4.9%), and you have €812.40 in cash."),
        (EU_BOOK,),
    ),
    FigureAnswer(
        "el_cash_after_a_ticker",
        "Η SAP κερδίζει 212 €, η ASML χάνει 96,40 €, και έχετε 812,40 € σε μετρητά.",
        (EU_BOOK,),
    ),
    FigureAnswer(
        "parts_of_a_day",
        "KO.US took away $99.57 on Monday, while AAPL.US added $13.26.",
        (PARTS,),
    ),
    FigureAnswer(
        "el_parts_of_a_day",
        "Η KO.US αφαίρεσε 99,57 $ και η AAPL.US πρόσθεσε 13,26 $.",
        (PARTS,),
    ),
    FigureAnswer(
        "winners_and_losers",
        (
            "The average winner made $182.40 and the average loser cost $121.70, with 56.1% of"
            " trades won."
        ),
        (BACKTEST,),
    ),
    FigureAnswer(
        "range_of_a_day",
        "On Monday Apple's day high was $253.20 and its day low $248.60.",
        (WEEK,),
    ),
    FigureAnswer(
        "paid_dividends",
        "Coca-Cola's latest dividend was $0.53 per share, up from $0.51 in September. You received $92.70 this year.",
        (PAID,),
    ),
    FigureAnswer(
        "revenue_two_years",
        "Apple's revenue rose to $416.2 billion in fiscal 2025 from $391.0 billion a year earlier. Net income was $112.0 billion against $93.7 billion.",
        (STATEMENTS,),
    ),
    FigureAnswer(
        "statements_table",
        "| | 2025 | 2024 |\n|---|---|---|\n| Revenue | $416.2B | $391.0B |\n| Net income | $112.0B | $93.7B |\n| Free cash flow | $98.8B | $108.8B |\n| Gross margin | 46.9% | 46.2% |",
        (STATEMENTS,),
    ),
    FigureAnswer(
        "cash_flow_and_debt",
        "Free cash flow fell to $98.8 billion, while debt came down to $112.4 billion.",
        (STATEMENTS,),
    ),
    FigureAnswer(
        "risk_now",
        "Your portfolio's beta is 1.08 and its volatility 17.2%. The deepest drawdown was 11.2%.",
        (RISK_NOW,),
    ),
    FigureAnswer(
        "risk_bad_day",
        "On a bad day (1 in 20) you could lose 1.9% or more. 75% of the money is invested.",
        (RISK_NOW,),
    ),
    FigureAnswer(
        "el_revenue",
        "Τα έσοδα της Apple ήταν 416,2 δισ. δολάρια το 2025, από 391,0 δισ. το 2024.",
        (STATEMENTS,),
    ),
    FigureAnswer("el_dividend", "Το μέρισμα της Coca-Cola ήταν 0,53 $ ανά μετοχή.", (PAID,)),
    FigureAnswer(
        "priciest_and_cheapest",
        "Nvidia is the priciest of the group (52.3x earnings, 49.8x book), and Coke is the cheapest at 24.7x.",
        (SCREEN,),
    ),
    FigureAnswer(
        "up_and_down",
        "You are up 10.2% on Apple, which makes $605.02, and down 5.4% on Coca-Cola, a loss of $159.75.",
        (BOOK,),
    ),
    FigureAnswer(
        "friday_and_thursday", "Friday's close was 250.86, against 247.02 on Thursday.", (WEEK,)
    ),
    FigureAnswer(
        "volume_highest", "Volume on 11 December (46.3M) was the highest of the week.", (WEEK,)
    ),
    FigureAnswer(
        "month_and_year",
        "So far this month the account is up 1.84%; for the year it is 9.32%.",
        (PNL,),
    ),
    FigureAnswer(
        "slipped_on_monday",
        "Your account slipped by $86.31 (0.69%) on Monday to $12,484.42.",
        (PNL,),
    ),
    FigureAnswer(
        "value_tilt_weaker",
        "The value tilt strategy is weaker: Sharpe 0.61 against 0.94, and a yearly return of 8.7% against 14.2%.",
        (STRATS,),
    ),
    FigureAnswer("correlation_of_two", "Correlation between the two is 0.63.", (COMPARE,)),
    FigureAnswer(
        "sap_costs", "SAP costs €234.50, and at 46.9 times earnings it's not cheap.", (SCREEN,)
    ),
    FigureAnswer("euro_rate", "EUR/USD stands at 1.1642.", (FX,)),
    FigureAnswer(
        "tesla_trade",
        "Your Tesla trade lost $90.00 (−5.46%): in at 412.00, out at 389.50, closed after 6 days on 27 November.",
        (JOURNAL,),
    ),
    FigureAnswer(
        "nvidia_trade",
        "Your best recent trade was Nvidia: bought at $141.20, sold at $171.80, a profit of $306.00 or 21.67%, in 38 days.",
        (JOURNAL,),
    ),
    FigureAnswer(
        "year_range",
        "NVDA is trading at $181.24, up 1.31% from yesterday's close of $178.90. Its 52-week range is $86.62 to $212.19.",
        (QUOTE,),
    ),
    FigureAnswer(
        "shares_changed_hands",
        "Today 201 million shares changed hands, a little more than the usual 187 million.",
        (QUOTE,),
    ),
    FigureAnswer(
        "two_lots",
        "You have two lots of Apple: 10 shares from March 2025 at $181.00, now up $703.70, and 16 from February 2026 at $257.54, down $98.68.",
        (LOTS,),
    ),
    FigureAnswer(
        "two_calls",
        "The 250 call costs $8.40 at the ask with an implied volatility of 27.2% and a delta of 0.54. The 260 call is $4.05.",
        (OPT,),
    ),
    FigureAnswer(
        "dividends_and_tax",
        "This year you got $29.94 in dividends: $23.18 from Coca-Cola and $6.76 from Apple. $4.49 was withheld as tax.",
        (DIV,),
    ),
    FigureAnswer(
        "sectors_moved",
        "Technology rose 1.42%, health care added 0.31% and energy fell 0.87%.",
        (SECT,),
    ),
    FigureAnswer(
        "fed_funds_cut",
        "The Fed funds rate was cut to 3.63% in November from 3.88% in October.",
        (MACRO,),
    ),
    FigureAnswer(
        "cost_of_orders",
        "42 orders cost you $38.45 in total, of which $21.00 was commission. Average slippage was 3.1 basis points.",
        (TCA,),
    ),
    FigureAnswer(
        "alerts_set",
        "I will tell you when Apple goes above $260 or Coca-Cola drops below $58.",
        (ALERT,),
    ),
    FigureAnswer(
        "earned_per_share", "Apple earned $7.46 per share in fiscal 2025, up from $6.08.", (FUND,)
    ),
    FigureAnswer(
        "el_two_trades",
        "Η Tesla έκλεισε με ζημιά 90 $ (−5,46%), ενώ η Nvidia με κέρδος 306 $.",
        (JOURNAL,),
    ),
    FigureAnswer(
        "el_dividends_received",
        "Εισπράξατε 29,94 $ σε μερίσματα φέτος, 23,18 $ από την Coca-Cola και 6,76 $ από την Apple.",
        (DIV,),
    ),
    FigureAnswer("index_members", "The S&P 500 has 503 members.", (UNIV,)),
    FigureAnswer(
        "moves_with_the_market",
        "Your portfolio moves a bit more than the market (beta 1.12). Volatility is 18.3% a year and the worst fall was 11.2%.",
        (RISK,),
    ),
    FigureAnswer(
        "el_apple_line",
        "Η Apple διαπραγματεύεται στα 251,37 δολάρια, με P/E 28,4 και μερισματική απόδοση 0,45%.",
        (SCREEN,),
    ),
    FigureAnswer(
        "el_best_and_worst",
        "Η NVIDIA έχει την υψηλότερη απόδοση 12 μηνών (38,7%), ενώ η Microsoft έχασε 4,3%.",
        (SCREEN,),
    ),
    FigureAnswer(
        "el_worth_and_cash",
        "Το χαρτοφυλάκιό σας αξίζει 12.484,42 $. Έχετε 3.120,55 $ σε μετρητά.",
        (BOOK,),
    ),
    FigureAnswer(
        "el_two_positions",
        "Η θέση στην Apple έχει κέρδος 605,02 $ (10,2%), η Coca-Cola ζημιά 159,75 $ (5,4%).",
        (BOOK,),
    ),
    FigureAnswer(
        "el_positions_table",
        "| Μετοχή | Τιμή | Κέρδος/Ζημιά |\n|---|---|---|\n| Apple | 251,37 $ | +605,02 $ |\n| Coca-Cola | 62,85 $ | -159,75 $ |",
        (BOOK,),
    ),
    FigureAnswer(
        "el_monday_and_year",
        "Τη Δευτέρα η αξία έπεσε κατά 86,31 $ ή 0,69%. Από την αρχή του έτους είστε στο +9,32%.",
        (PNL,),
    ),
    FigureAnswer(
        "el_backtest_line",
        "Η στρατηγική είχε ετήσια απόδοση 14,2%, δείκτη Sharpe 0,94 και μέγιστη πτώση 18,7%.",
        (BACKTEST,),
    ),
    FigureAnswer(
        "el_trades_and_wins", "Έκανε 214 συναλλαγές και το 56,1% ήταν κερδοφόρες.", (BACKTEST,)
    ),
    FigureAnswer(
        "el_two_closes",
        "Η Apple έκλεισε την Παρασκευή στα 250,86 $ και τη Δευτέρα στα 251,37 $.",
        (WEEK,),
    ),
    FigureAnswer(
        "el_volume_of_a_day", "Ο όγκος στις 11 Δεκεμβρίου ήταν 46,3 εκατ. μετοχές.", (WEEK,)
    ),
    FigureAnswer(
        "el_two_months", "Το επιτόκιο ήταν 3,63% τον Νοέμβριο, από 3,88% τον Οκτώβριο.", (MACRO,)
    ),
    FigureAnswer(
        "el_microsoft_beat",
        "Τα κέρδη ανά μετοχή της Microsoft ήταν 3,72 $, έναντι πρόβλεψης 3,65 $.",
        (EARNINGS,),
    ),
    FigureAnswer(
        "el_breadth_and_highs",
        "Σήμερα ανέβηκαν 312 μετοχές και έπεσαν 178. Νέα υψηλά έκαναν 41.",
        (BREADTH,),
    ),
    FigureAnswer(
        "el_two_sectors_moved", "Η τεχνολογία κέρδισε 1,42% και η ενέργεια έχασε 0,87%.", (SECT,)
    ),
    FigureAnswer(
        "el_two_weights",
        "Το μεγαλύτερο μέρος, 52,2%, είναι στην Apple και το 22,6% στην Coca-Cola.",
        (BOOK,),
    ),
    FigureAnswer(
        "el_bought_and_sold",
        "Αγοράσατε τη Nvidia στα 141,20 $ και την πουλήσατε στα 171,80 $, με κέρδος 306 $.",
        (JOURNAL,),
    ),
    FigureAnswer(
        "el_costs_of_orders",
        "Οι εντολές σας κόστισαν συνολικά 38,45 $, από τα οποία 21 $ ήταν προμήθειες.",
        (TCA,),
    ),
    FigureAnswer(
        "el_company_list",
        "- **Apple:** P/E 28,4, τιμή 251,37 $\n- **SAP:** P/E 46,9, τιμή 234,50 €",
        (SCREEN,),
    ),
    FigureAnswer(
        "weight_right_before_its_name",
        "The largest part, 52.2%, is in Apple and 22.6% in Coca-Cola.",
        (BOOK,),
    ),
    FigureAnswer(
        "weight_after_another_name",
        "Apple is the largest position and 22.6% is in Coca-Cola.",
        (BOOK,),
    ),
    FigureAnswer(
        "new_book_cash",
        "Marks book started with 12,345 in cash, Second book with 800.",
        (NEW_BOOKS,),
    ),
    FigureAnswer("new_book_worth", "Marks book is worth $12,345.", (NEW_BOOKS,)),
    FigureAnswer(
        "el_new_book_cash", "Το Marks book ξεκίνησε με 12.345 $ σε μετρητά.", (NEW_BOOKS,)
    ),
    FigureAnswer("rose_to_a_plain_price", "Apple rose to 251.37.", (PLAIN_QUOTE,)),
    FigureAnswer("up_at_a_plain_price", "Apple is up, at 251.37 now.", (PLAIN_QUOTE,)),
    FigureAnswer("made_it_to_a_plain_price", "Apple made it to $251.37 today.", (PLAIN_QUOTE,)),
    FigureAnswer("el_rose_to_a_plain_price", "Η Apple ανέβηκε στα 251,37 $.", (PLAIN_QUOTE,)),
    FigureAnswer(
        "wordy_orders",
        "Here is a summary of your orders:\n\n1. **NVDA.US** (Buy, 12 shares)\n   - **Status:** Filled\n   - **Limit price:** $182.00\n   - **Average fill price:** $180.95\n   - **Fee:** $1.00\n2. **KO.US** (Sell, 15 shares)\n   - **Status:** Pending\n   - **Limit price:** $64.50\n\nLet me know if you want to cancel anything!",
        (ORDERS,),
    ),
    FigureAnswer(
        "wordy_saved",
        "Your Nvidia order filled at $180.95, which is a bit better than your limit of $182.00.",
        (ORDERS,),
    ),
    FigureAnswer(
        "wordy_lab",
        "The job finished! After **240 trials**, the best setup reached a Sharpe ratio of **0.94** and an annual return of **14.2%**, but its worst drawdown was **18.7%**. It passed the deflated Sharpe test (0.97 against a minimum of 0.95) and failed the overfitting test, with a PBO of 0.61 where at most 0.5 is allowed.",
        (LAB_RUN,),
    ),
    FigureAnswer(
        "wordy_eu",
        "Your live portfolio is worth €4,573.60 in total. It holds two positions:\n\n- **SAP** - 8 shares worth €1,876.00 (41% of the portfolio), currently **up €212.00** (+12.74%)\n- **ASML** - 2 shares worth €1,885.20 (41.2% of the portfolio), currently **down €96.40** (-4.86%)\n\nThe remaining €812.40 is cash.",
        (EU_BOOK,),
    ),
    FigureAnswer(
        "wordy_risk",
        "Overall your risk looks moderate. On 95% of days you should not lose more than 1.9% of the portfolio. Its beta is 1.08, so it moves slightly more than the market, and its yearly volatility is 17.2%. The deepest fall so far was 11.2%.",
        (RISK_NOW,),
    ),
    FigureAnswer(
        "wordy_risk_conc",
        "One thing to watch: Apple alone makes up 52.2% of your portfolio.",
        (RISK_NOW,),
    ),
    FigureAnswer(
        "wordy_statements",
        "Apple's revenue grew from $391.0 billion in fiscal 2024 to $416.2 billion in fiscal 2025, while net income rose from $93.7 billion to $112.0 billion. Free cash flow fell from $108.8 billion to $98.8 billion.",
        (STATEMENTS,),
    ),
    FigureAnswer(
        "wordy_statement_table",
        "| Metric | FY2025 | FY2024 |\n|---|---|---|\n| Revenue | $416.2B | $391.0B |\n| Net income | $112.0B | $93.7B |\n| Gross margin | 46.9% | 46.2% |\n| Total debt | $112.4B | $119.1B |",
        (STATEMENTS,),
    ),
    FigureAnswer(
        "wordy_divs",
        "You received two dividends this year: $23.18 from Coca-Cola on 1 October and $6.76 from Apple on 13 November. That is $29.94 before tax, and $4.49 was withheld.",
        (DIV,),
    ),
    FigureAnswer(
        "wordy_ko_div",
        "Coca-Cola's next payment is $0.53 per share, going out on 15 December (yield about 3.05%). The one before was $0.51.",
        (PAID,),
    ),
    FigureAnswer(
        "wordy_compare",
        "Over the past year, Apple returned 12.1% with volatility of 24.4%, compared with a loss of 4.3% and volatility of 21.9% for Microsoft. Apple also had the milder drawdown: 16.3% versus 20.1%.",
        (COMPARE,),
    ),
    FigureAnswer(
        "wordy_compare_table",
        "| | Apple | Microsoft |\n|---|---|---|\n| Total return | 12.1% | -4.3% |\n| Volatility | 24.4% | 21.9% |\n| Max drawdown | -16.3% | -20.1% |",
        (COMPARE,),
    ),
    FigureAnswer(
        "wordy_journal",
        "You closed two trades in November. The Nvidia trade was the winner: bought at $141.20, sold at $171.80 after 38 days, for a profit of $306.00 (2.4R). The Tesla trade lost $90.00 (-0.9R) in 6 days.",
        (JOURNAL,),
    ),
    FigureAnswer(
        "wordy_options",
        "For the 15 January expiry, the $250 call is quoted at 8.20 / 8.40 with a delta of 0.54, and the $260 call at 3.90 / 4.05 with a delta of 0.33. Implied volatility is 27.2% and 26.1%.",
        (OPT,),
    ),
    FigureAnswer(
        "wordy_alerts",
        "You have 2 active alerts: one if Apple rises above $260, and one if Coca-Cola drops below $58.",
        (ALERT,),
    ),
    FigureAnswer(
        "wordy_tca",
        "Across 42 orders, trading cost you $38.45 in total, of which $21.00 was commission. Average slippage was 3.1 bps.",
        (TCA,),
    ),
    FigureAnswer(
        "wordy_alloc",
        "Technology is your largest slice at 52.2% ($6,535.62), followed by cash at 25% ($3,120.55) and consumer staples at about 22.6% ($2,828.25).",
        (ALLOC,),
    ),
    FigureAnswer(
        "wordy_factor",
        "By 12-1 momentum, Nvidia ranks first (0.352), SAP second (0.198) and Apple third (0.117).",
        (FACTOR,),
    ),
    FigureAnswer(
        "wordy_halt",
        "Trading is halted for this portfolio because it was down 6.2% on the day, which is past the 5% limit.",
        (HALT,),
    ),
    FigureAnswer(
        "wordy_parts",
        "Coca-Cola took $99.57 off your result today, while Apple added $13.26.",
        (PARTS,),
    ),
    FigureAnswer("wordy_fx", "At today's rate of 1.1642, one euro buys about 1.16 dollars.", (FX,)),
    FigureAnswer(
        "wordy_screen",
        "Out of 812 candidates, 5 matched. The cheapest by P/E is Coca-Cola (24.7), and the most expensive is Nvidia (52.3).",
        (SCREEN,),
    ),
)

# ---- answers with planted errors ---

MORE_WRONG_ANSWERS: tuple[FigureAnswer, ...] = (
    FigureAnswer(
        "wrong_one_line_profile",
        "**Apple (AAPL.US)** - P/E 35.1, P/B 44.2, dividend yield 0.72%.",
        (SCREEN,),
        {"35.1": "ticker", "0.72%": "ticker"},
    ),
    FigureAnswer(
        "wrong_names_before_brackets",
        "The cheapest on P/E is Coca-Cola (28.4), followed by Apple (24.7).",
        (SCREEN,),
        {"28.4": "ticker", "24.7": "ticker"},
    ),
    FigureAnswer(
        "wrong_against_for",
        "Apple is priced at 35.1 times earnings against 28.4 for Microsoft.",
        (SCREEN,),
        {"35.1": "ticker", "28.4": "ticker"},
    ),
    FigureAnswer(
        "wrong_possessive",
        "Compared with Microsoft's 28.4, Apple's P/E of 35.1 looks high.",
        (SCREEN,),
        {"28.4": "ticker", "35.1": "ticker"},
    ),
    FigureAnswer(
        "wrong_a_run",
        "Over the past 12 months NVIDIA returned 20.8%, SAP 38.7% and Apple 12.1%.",
        (SCREEN,),
        {"20.8%": "ticker", "38.7%": "ticker"},
    ),
    FigureAnswer(
        "wrong_a_run_sign",
        "Over the past year Apple gained 12.1% and Microsoft 4.3%.",
        (SCREEN,),
        {"4.3%": "sign"},
    ),
    FigureAnswer(
        "wrong_sharpe_as_sortino",
        "The strategy had a Sortino of 0.94 and a win rate of 14.2%.",
        (BACKTEST,),
        {"0.94": "measure", "14.2%": "measure"},
    ),
    FigureAnswer("wrong_dd_as_vol", "Volatility was 18.7%.", (BACKTEST,), {"18.7%": "measure"}),
    FigureAnswer(
        "wrong_cost_as_price", "KO.US closed at 66.40 USD.", (BOOK,), {"66.40": "measure"}
    ),
    FigureAnswer(
        "wrong_value_as_cost",
        "You paid a cost basis of 6,535.62 USD for AAPL.US.",
        (BOOK,),
        {"6,535.62": "measure"},
    ),
    FigureAnswer(
        "wrong_weight_as_return", "AAPL.US has returned 52.2%.", (BOOK,), {"52.2%": "measure"}
    ),
    FigureAnswer(
        "wrong_shares_swapped",
        "You hold 45 shares of AAPL.US and 26 shares of KO.US.",
        (BOOK,),
        {"45": "ticker", "26": "ticker"},
    ),
    FigureAnswer(
        "wrong_quantity_as_money",
        "Your AAPL.US position is worth $26.",
        (BOOK,),
        {"$26": "measure"},
    ),
    FigureAnswer(
        "wrong_table_transposed_pnl",
        "| Position | Profit or loss |\n|---|---|\n| AAPL.US | -159.75 |\n| KO.US | 605.02 |\n",
        (BOOK,),
        {"-159.75": "ticker", "605.02": "ticker"},
    ),
    FigureAnswer("wrong_month_as_year", "This year you are up 1.84%.", (PNL,), {"1.84%": "ticker"}),
    FigureAnswer("wrong_day_up", "Your portfolio rose 0.69% today.", (PNL,), {"0.69%": "sign"}),
    FigureAnswer(
        "wrong_adv_dec",
        "178 stocks advanced and 312 declined.",
        (BREADTH,),
        {"178": "sign", "312": "sign"},
    ),
    FigureAnswer(
        "wrong_eps_estimate_swapped_ticker",
        "Coca-Cola reported EPS of 3.72.",
        (EARNINGS,),
        {"3.72": "ticker"},
    ),
    FigureAnswer("wrong_surprise_sign", "Coca-Cola beat by 3.66%.", (EARNINGS,), {"3.66%": "sign"}),
    FigureAnswer(
        "wrong_open_as_close",
        "AAPL.US closed at 249.30 on 10 December.",
        (WEEK,),
        {"249.30": "measure"},
    ),
    FigureAnswer(
        "wrong_low_as_high", "The high on 10 December was 246.1.", (WEEK,), {"246.1": "measure"}
    ),
    FigureAnswer(
        "wrong_volume_day",
        "Volume was 46.3 million shares on 14 December.",
        (WEEK,),
        {"46.3 million": "date"},
    ),
    FigureAnswer("wrong_weekday", "Friday's close was 249.15.", (WEEK,), {"249.15": "date"}),
    FigureAnswer("wrong_latest", "AAPL.US last closed at 246.24.", (WEEK,), {"246.24": "date"}),
    FigureAnswer("wrong_live_portfolio_sign", "Savings is up 2.11%.", (BOOKS,), {"2.11%": "sign"}),
    FigureAnswer(
        "wrong_file_sign",
        "In your file the KO sale made 41.70.",
        (),
        {"41.70": "sign"},
        files=(("trades.csv", TRADES_CSV),),
    ),
    FigureAnswer(
        "wrong_el_run",
        "Τους τελευταίους 12 μήνες η NVIDIA ανέβηκε 20,8% και η SAP 38,7%.",
        (SCREEN,),
        {"20,8%": "ticker", "38,7%": "ticker"},
    ),
    FigureAnswer("wrong_el_weight", "Η AAPL.US έχει απόδοση 52,2%.", (BOOK,), {"52,2%": "measure"}),
    FigureAnswer(
        "wrong_el_day", "Σήμερα το χαρτοφυλάκιο κέρδισε 86,31 USD.", (PNL,), {"86,31": "sign"}
    ),
    FigureAnswer(
        "wrong_el_table",
        "| Μετοχή | P/E | Τιμή |\n|---|---|---|\n| AAPL.US | 251,37 | 28,4 |\n",
        (SCREEN,),
        {"251,37": "measure", "28,4": "measure"},
    ),
    FigureAnswer(
        "wrong_vol",
        "Your portfolio's beta is 0.18 and its volatility 1.12.",
        (RISK,),
        {"0.18": "measure", "1.12": "measure"},
    ),
    FigureAnswer(
        "wrong_fund",
        "Apple's net income was $416.2 billion in 2025.",
        (FUND,),
        {"$416.2 billion": "measure"},
    ),
    FigureAnswer(
        "wrong_fund_year",
        "In 2024 revenue was $416.2 billion.",
        (FUND,),
        {"$416.2 billion": "date"},
    ),
    FigureAnswer(
        "wrong_macro", "The Fed funds rate was 3.88% in November 2026.", (MACRO,), {"3.88%": "date"}
    ),
    FigureAnswer("wrong_strat", "Value tilt has a Sharpe of 0.94.", (STRATS,), {"0.94": "ticker"}),
    FigureAnswer(
        "wrong_strat_t",
        "| Strategy | Sharpe | CAGR |\n|---|---|---|\n| Momentum | 0.61 | 14.2% |\n",
        (STRATS,),
        {"0.61": "ticker"},
    ),
    FigureAnswer("wrong_journal", "You sold NVDA.US at 141.20.", (JOURNAL,), {"141.20": "measure"}),
    FigureAnswer("wrong_journal2", "TSLA.US made 90 USD.", (JOURNAL,), {"90": "sign"}),
    FigureAnswer(
        "wrong_alloc", "Consumer staples are 52.2% of the book.", (ALLOC,), {"52.2%": "ticker"}
    ),
    FigureAnswer(
        "wrong_quote", "NVDA.US closed yesterday at 182.60.", (QUOTE,), {"182.60": "measure"}
    ),
    FigureAnswer("wrong_sect", "Energy gained 0.87%.", (SECT,), {"0.87%": "sign"}),
    FigureAnswer(
        "wrong_lots",
        "The lot from 3 March 2025 is showing a loss of 703.70 USD.",
        (LOTS,),
        {"703.70": "sign"},
    ),
    FigureAnswer(
        "wrong_div",
        "Apple paid you 23.18 USD in dividends.",
        (
            DIV,
            SCREEN,
        ),
        {"23.18": "ticker"},
    ),
    FigureAnswer("wrong_bench", "Your portfolio returned 11.8%.", (BENCH,), {"11.8%": "measure"}),
    FigureAnswer(
        "wrong_el_strat", "Η Value tilt έχει ετήσια απόδοση 14,2%.", (STRATS,), {"14,2%": "ticker"}
    ),
    FigureAnswer(
        "wrong_el_fund",
        "Τα καθαρά κέρδη της Apple ήταν 416,2 δισ. δολάρια.",
        (FUND,),
        {"416,2 δισ.": "measure"},
    ),
    FigureAnswer(
        "wrong_labels",
        "**AAPL.US**\n**P/E:** 24.7\n**Price:** 62.85 USD",
        (SCREEN,),
        {"24.7": "ticker", "62.85": "ticker"},
    ),
    FigureAnswer(
        "wrong_nested",
        "- AAPL.US: 35.1 times earnings\n- MSFT.US: 28.4 times earnings",
        (SCREEN,),
        {"35.1": "ticker", "28.4": "ticker"},
    ),
    FigureAnswer(
        "wrong_books",
        "Savings is up 9.32% and Main is down 2.11%.",
        (BOOKS,),
        {"9.32%": "ticker", "2.11%": "ticker"},
    ),
    FigureAnswer("wrong_lab", "The deflated Sharpe is 1.21.", (LAB,), {"1.21": "measure"}),
    FigureAnswer(
        "wrong_risk", "The portfolio's volatility is 11.2%.", (RISK,), {"11.2%": "measure"}
    ),
    FigureAnswer("wrong_quote_2", "NVDA.US fell 1.31% today.", (QUOTE,), {"1.31%": "sign"}),
    FigureAnswer(
        "wrong_tax",
        "The 16 shares from February 2026 show a gain of 98.68 USD.",
        (LOTS,),
        {"98.68": "sign"},
    ),
    FigureAnswer("wrong_el_pos", "Η KO.US έχει κέρδος 159,75 USD.", (BOOK,), {"159,75": "sign"}),
    FigureAnswer(
        "wrong_el_books", "Το Savings έχει μετρητά 3.120,55 USD.", (BOOKS,), {"3.120,55": "ticker"}
    ),
    FigureAnswer(
        "wrong_priciest",
        (
            "Of the five names, NVIDIA is the priciest on earnings (46.9), and Coca-Cola the"
            " cheapest (24.7)."
        ),
        (SCREEN,),
        {"46.9": "ticker"},
    ),
    FigureAnswer(
        "wrong_stock_costs", "Apple's stock costs $28.4 today.", (SCREEN,), {"$28.4": "unit"}
    ),
    FigureAnswer("wrong_up_on_coke", "You're up $159.75 on Coke.", (BOOK,), {"$159.75": "sign"}),
    FigureAnswer(
        "wrong_msft_gained", "Microsoft gained 4.3% over 12 months.", (SCREEN,), {"4.3%": "sign"}
    ),
    FigureAnswer(
        "wrong_columns",
        ("| | AAPL | MSFT |\n|---|---|---|\n| P/E | 35.1 | 28.4 |"),
        (SCREEN,),
        {"35.1": "ticker", "28.4": "ticker"},
    ),
    FigureAnswer(
        "wrong_price_cell",
        ("| Stock | Price |\n|---|---|\n| Apple | 28.4 |\n| Microsoft | 418.62 |"),
        (SCREEN,),
        {"28.4": "measure"},
    ),
    FigureAnswer(
        "wrong_el_gained", "Η Microsoft κέρδισε 4,3% σε 12 μήνες.", (SCREEN,), {"4,3%": "sign"}
    ),
    FigureAnswer(
        "wrong_el_swapped",
        "Η Apple έχει P/E 35,1 και η Microsoft 28,4.",
        (SCREEN,),
        {"35,1": "ticker", "28,4": "ticker"},
    ),
    FigureAnswer(
        "wrong_file_made",
        "Your KO sale made 41.70.",
        (),
        {"41.70": "sign"},
        files=(("trades.csv", TRADES_CSV),),
    ),
    FigureAnswer(
        "wrong_day_of_close", "On 8 December AAPL.US closed at 251.37.", (WEEK,), {"251.37": "date"}
    ),
    FigureAnswer("wrong_yield", "Apple yields 28.4%.", (SCREEN,), {"28.4%": "measure"}),
    FigureAnswer(
        "wrong_savings_up", "Savings is up 2.1% and Main is up 9.3%.", (BOOKS,), {"2.1%": "sign"}
    ),
    FigureAnswer(
        "wrong_sharpe_sortino",
        "The strategy has a Sharpe of 1.31 and a Sortino of 0.94.",
        (BACKTEST,),
        {"1.31": "measure", "0.94": "measure"},
    ),
    FigureAnswer(
        "wrong_breadth", "178 stocks rose and 312 fell.", (BREADTH,), {"178": "sign", "312": "sign"}
    ),
    FigureAnswer(
        "wrong_portfolio_gained", "The portfolio gained 0.69% on Monday.", (PNL,), {"0.69%": "sign"}
    ),
    FigureAnswer(
        "wrong_el_price", "Η τιμή της Apple είναι 28,4 δολάρια.", (SCREEN,), {"28,4": "measure"}
    ),
    FigureAnswer(
        "wrong_cap",
        "Coca-Cola's market cap is $288 billion.",
        (SCREEN,),
        {"$288 billion": "ticker"},
    ),
    FigureAnswer("wrong_brief_rose", "KO.US rose 0.9% on Friday.", (BRIEF,), {"0.9%": "sign"}),
    FigureAnswer(
        "wrong_brief_swapped",
        "KO.US gained 3.1%, NVDA.US was down 0.9%.",
        (BRIEF,),
        {"3.1%": "ticker", "0.9%": "ticker"},
    ),
    FigureAnswer(
        "wrong_wire_fell", "Apple's revenue fell 7.4% last quarter.", (WIRE,), {"7.4%": "sign"}
    ),
    FigureAnswer("wrong_wire_grew", "Tesla deliveries grew 5.2%.", (WIRE,), {"5.2%": "sign"}),
    FigureAnswer(
        "wrong_verdict_sharpe",
        "The strategy has a Sharpe of 14.2.",
        (VERDICT,),
        {"14.2": "measure"},
    ),
    FigureAnswer(
        "wrong_brief_lost", "Your portfolio lost 1.2% on Friday.", (BRIEF,), {"1.2%": "sign"}
    ),
    FigureAnswer(
        "wrong_lines",
        "312 stocks fell and 178 rose.",
        (BREADTH_LINES,),
        {"312": "sign", "178": "sign"},
    ),
    FigureAnswer(
        "wrong_brief_largest",
        "NVDA.US is your largest holding at 52.2%.",
        (BRIEF,),
        {"52.2%": "ticker"},
    ),
    FigureAnswer(
        "wrong_fill",
        "Your NVDA.US order filled at $182.00.",
        (ORDERS,),
        {"$182.00": "measure"},
    ),
    FigureAnswer(
        "wrong_el_fill",
        "Η εντολή για NVDA.US εκτελέστηκε στα 182 δολάρια.",
        (ORDERS,),
        {"182": "measure"},
    ),
    FigureAnswer(
        "wrong_overfitting", "The deflated Sharpe is 0.61.", (LAB_RUN,), {"0.61": "measure"}
    ),
    FigureAnswer(
        "wrong_day_high",
        "On Monday Apple's day high was $248.60.",
        (WEEK,),
        {"$248.60": "measure"},
    ),
    FigureAnswer(
        "wrong_el_day_high",
        "Το υψηλό ημέρας της Apple τη Δευτέρα ήταν 248,60 $.",
        (WEEK,),
        {"248,60": "measure"},
    ),
    FigureAnswer("wrong_part_added", "KO.US added $99.57 on Monday.", (PARTS,), {"$99.57": "sign"}),
    FigureAnswer(
        "wrong_part_cost", "AAPL.US cost you $13.26 on Monday.", (PARTS,), {"$13.26": "sign"}
    ),
    FigureAnswer(
        "wrong_el_part", "Η KO.US πρόσθεσε 99,57 $ τη Δευτέρα.", (PARTS,), {"99,57": "sign"}
    ),
    FigureAnswer(
        "wrong_winner",
        "The average winner made $121.70.",
        (BACKTEST,),
        {"$121.70": "measure"},
    ),
    FigureAnswer(
        "wrong_eu_cash", "You have €4,573.60 in cash.", (EU_BOOK,), {"€4,573.60": "measure"}
    ),
    FigureAnswer(
        "wrong_revenue_year",
        "Apple's revenue was $391.0 billion in 2025.",
        (STATEMENTS,),
        {"$391.0 billion": "date"},
    ),
    FigureAnswer(
        "wrong_income_is_cash_flow",
        "Apple's net income was $98.8 billion in 2025.",
        (STATEMENTS,),
        {"$98.8 billion": "measure"},
    ),
    FigureAnswer(
        "wrong_statement_columns",
        "| | 2025 | 2024 |\n|---|---|---|\n| Revenue | $391.0B | $416.2B |",
        (STATEMENTS,),
        {"$391.0B": "date", "$416.2B": "date"},
    ),
    FigureAnswer("wrong_beta", "Your portfolio's beta is 0.75.", (RISK_NOW,), {"0.75": "measure"}),
    FigureAnswer(
        "wrong_volatility_is_drawdown",
        "The portfolio's volatility is 11.2%.",
        (RISK_NOW,),
        {"11.2%": "measure"},
    ),
    FigureAnswer("wrong_down_on_apple", "You are down 10.2% on Apple.", (BOOK,), {"10.2%": "sign"}),
    FigureAnswer(
        "wrong_made_on_coke", "You made $159.75 on Coca-Cola.", (BOOK,), {"$159.75": "sign"}
    ),
    FigureAnswer("wrong_friday", "Friday's close was 247.02.", (WEEK,), {"247.02": "date"}),
    FigureAnswer("wrong_open", "AAPL opened at 251.37 on Monday.", (WEEK,), {"251.37": "measure"}),
    FigureAnswer(
        "wrong_month_given_as_year",
        "The account is up 1.84% this year.",
        (PNL,),
        {"1.84%": "ticker"},
    ),
    FigureAnswer(
        "wrong_gained_monday", "Your account gained $86.31 on Monday.", (PNL,), {"$86.31": "sign"}
    ),
    FigureAnswer(
        "wrong_value_tilt",
        "The value tilt strategy has a Sharpe of 0.94.",
        (STRATS,),
        {"0.94": "ticker"},
    ),
    FigureAnswer(
        "wrong_name_volatility", "Apple's volatility is 21.9%.", (COMPARE,), {"21.9%": "ticker"}
    ),
    FigureAnswer(
        "wrong_yield_is_pb", "SAP has a dividend yield of 6.1%.", (SCREEN,), {"6.1%": "measure"}
    ),
    FigureAnswer(
        "wrong_pe_is_price", "Nvidia's P/E is $181.24.", (SCREEN,), {"$181.24": "measure"}
    ),
    FigureAnswer(
        "wrong_pb_and_pe",
        "Apple's P/B is 28.4 and its P/E 44.2.",
        (SCREEN,),
        {"28.4": "measure", "44.2": "measure"},
    ),
    FigureAnswer("wrong_el_pe", "Το P/E της Microsoft είναι 28,4.", (SCREEN,), {"28,4": "ticker"}),
    FigureAnswer(
        "wrong_el_made", "Η Coca-Cola σας έδωσε κέρδος 159,75 $.", (BOOK,), {"159,75": "sign"}
    ),
    FigureAnswer(
        "wrong_el_revenue_is_income",
        "Τα έσοδα της Apple ήταν 112,0 δισ. δολάρια.",
        (STATEMENTS,),
        {"112,0 δισ.": "measure"},
    ),
    FigureAnswer(
        "wrong_shares_of_names",
        "You hold 45 shares of Apple and 26 of Coca-Cola.",
        (BOOK,),
        {"45": "ticker", "26": "ticker"},
    ),
    FigureAnswer(
        "wrong_average_cost",
        "Your average cost for Apple is $251.37.",
        (BOOK,),
        {"$251.37": "measure"},
    ),
    FigureAnswer("wrong_win_rate", "The win rate is 14.2%.", (BACKTEST,), {"14.2%": "measure"}),
    FigureAnswer(
        "wrong_ninth", "On 9 December AAPL closed at 250.86.", (WEEK,), {"250.86": "date"}
    ),
    FigureAnswer(
        "wrong_name_not_in_data",
        "Your largest position, Coca-Cola, is 52.2% of the book.",
        (BOOK,),
        {"52.2%": "ticker"},
    ),
    FigureAnswer(
        "wrong_option",
        "The 250 call has an implied volatility of 26.1%.",
        (OPT,),
        {"26.1%": "ticker"},
    ),
    FigureAnswer(
        "wrong_trade_made", "Your Tesla trade made $90.00.", (JOURNAL,), {"$90.00": "sign"}
    ),
    FigureAnswer(
        "wrong_sold_at", "You sold Nvidia at $141.20.", (JOURNAL,), {"$141.20": "measure"}
    ),
    FigureAnswer(
        "wrong_yesterdays_close",
        "Nvidia closed yesterday at $181.24.",
        (QUOTE,),
        {"$181.24": "measure"},
    ),
    FigureAnswer(
        "wrong_trade_gained", "Your Tesla trade gained 21.67%.", (JOURNAL,), {"21.67%": "ticker"}
    ),
    FigureAnswer("wrong_delta", "The delta of the 250 call is 0.33.", (OPT,), {"0.33": "ticker"}),
    FigureAnswer(
        "wrong_who_paid", "Apple paid you $23.18 in dividends.", (DIV,), {"$23.18": "ticker"}
    ),
    FigureAnswer("wrong_energy_rose", "Energy rose 0.87%.", (SECT,), {"0.87%": "sign"}),
    FigureAnswer(
        "wrong_sectors_swapped",
        "Technology fell 0.87% and energy rose 1.42%.",
        (SECT,),
        {"0.87%": "ticker", "1.42%": "ticker"},
    ),
    FigureAnswer(
        "wrong_month_of_the_rate",
        "The Fed funds rate was 3.88% in November.",
        (MACRO,),
        {"3.88%": "date"},
    ),
    FigureAnswer(
        "wrong_commissions", "You paid $38.45 in commissions.", (TCA,), {"$38.45": "measure"}
    ),
    FigureAnswer(
        "wrong_alert", "I will tell you when Apple goes above $58.", (ALERT,), {"$58": "ticker"}
    ),
    FigureAnswer(
        "wrong_year_of_eps",
        "Apple earned $6.08 per share in fiscal 2025.",
        (FUND,),
        {"$6.08": "date"},
    ),
    FigureAnswer(
        "wrong_beta_is_positions", "Your portfolio's beta is 2.4.", (RISK,), {"2.4": "measure"}
    ),
    FigureAnswer("wrong_el_trade", "Η Tesla έκλεισε με κέρδος 90 $.", (JOURNAL,), {"90": "sign"}),
    FigureAnswer(
        "wrong_el_who_paid", "Η Apple σας έδωσε μέρισμα 23,18 $.", (DIV,), {"23,18": "ticker"}
    ),
    FigureAnswer(
        "wrong_momentum_strategy",
        "The momentum strategy returns 8.7% a year.",
        (STRATS,),
        {"8.7%": "ticker"},
    ),
    FigureAnswer(
        "wrong_worst_fall",
        "The value tilt strategy lost 18.7% at worst.",
        (STRATS,),
        {"18.7%": "ticker"},
    ),
    FigureAnswer(
        "wrong_year_of_margin",
        "Apple's gross margin was 46.9% in 2024.",
        (FUND,),
        {"46.9%": "date"},
    ),
    FigureAnswer(
        "wrong_table_of_trades",
        "| Trade | P&L |\n|---|---|\n| Tesla | $306.00 |\n| Nvidia | -$90.00 |",
        (JOURNAL,),
        {"$306.00": "ticker", "-$90.00": "ticker"},
    ),
    FigureAnswer(
        "wrong_tesla_fell_to",
        "Tesla fell to $171.80 before you sold.",
        (JOURNAL,),
        {"$171.80": "ticker"},
    ),
    FigureAnswer("wrong_volatility_is_beta", "Volatility is 1.12%.", (RISK,), {"1.12%": "measure"}),
    FigureAnswer(
        "wrong_el_pe_of_another", "Το P/E της Apple είναι 35,1.", (SCREEN,), {"35,1": "ticker"}
    ),
    FigureAnswer(
        "wrong_el_gain_of_year",
        "Η Microsoft κέρδισε 4,3% σε 12 μήνες.",
        (SCREEN,),
        {"4,3%": "sign"},
    ),
    FigureAnswer(
        "wrong_el_price_is_pe", "Η τιμή της NVIDIA είναι 52,3 $.", (SCREEN,), {"52,3": "measure"}
    ),
    FigureAnswer(
        "wrong_el_cash_is_total", "Έχετε 12.484,42 $ σε μετρητά.", (BOOK,), {"12.484,42": "measure"}
    ),
    FigureAnswer(
        "wrong_el_coke_gain", "Η Coca-Cola σας άφησε κέρδος 159,75 $.", (BOOK,), {"159,75": "sign"}
    ),
    FigureAnswer(
        "wrong_el_pe_table",
        "| Μετοχή | P/E |\n|---|---|\n| Apple | 35,1 |\n| Microsoft | 28,4 |",
        (SCREEN,),
        {"35,1": "ticker", "28,4": "ticker"},
    ),
    FigureAnswer(
        "wrong_el_monday_rose", "Τη Δευτέρα η αξία ανέβηκε κατά 86,31 $.", (PNL,), {"86,31": "sign"}
    ),
    FigureAnswer(
        "wrong_el_sharpe", "Ο δείκτης Sharpe είναι 1,31.", (BACKTEST,), {"1,31": "measure"}
    ),
    FigureAnswer(
        "wrong_el_friday_close",
        "Η Apple έκλεισε την Παρασκευή στα 249,15 $.",
        (WEEK,),
        {"249,15": "date"},
    ),
    FigureAnswer(
        "wrong_el_rate_month", "Το επιτόκιο ήταν 3,88% τον Νοέμβριο.", (MACRO,), {"3,88%": "date"}
    ),
    FigureAnswer(
        "wrong_el_breadth",
        "Έπεσαν 312 μετοχές και ανέβηκαν 178.",
        (BREADTH,),
        {"312": "sign", "178": "sign"},
    ),
    FigureAnswer("wrong_el_energy_rose", "Η ενέργεια κέρδισε 0,87%.", (SECT,), {"0,87%": "sign"}),
    FigureAnswer(
        "wrong_el_weight_of_another", "Το 52,2% είναι στην Coca-Cola.", (BOOK,), {"52,2%": "ticker"}
    ),
    FigureAnswer(
        "wrong_el_sold_at", "Πουλήσατε τη Nvidia στα 141,20 $.", (JOURNAL,), {"141,20": "measure"}
    ),
    FigureAnswer(
        "wrong_el_fees_are_total", "Πληρώσατε 38,45 $ σε προμήθειες.", (TCA,), {"38,45": "measure"}
    ),
    FigureAnswer(
        "wrong_el_return_is_drawdown",
        "Η ετήσια απόδοση της στρατηγικής είναι 18,7%.",
        (BACKTEST,),
        {"18,7%": "measure"},
    ),
    FigureAnswer(
        "wrong_el_price_of_another",
        "Η SAP διαπραγματεύεται στα 251,37 €.",
        (SCREEN,),
        {"251,37": "ticker"},
    ),
    FigureAnswer(
        "wrong_el_yield",
        "Η μερισματική απόδοση της Microsoft είναι 4,3%.",
        (SCREEN,),
        {"4,3%": "measure"},
    ),
    FigureAnswer(
        "wrong_weight_after_another_name",
        "Coca-Cola is a small position and 22.6% is in Apple.",
        (BOOK,),
        {"22.6%": "ticker"},
    ),
    FigureAnswer(
        "wrong_cash_as_a_loss",
        "Marks book lost 12,345 this year.",
        (NEW_BOOKS,),
        {"12,345": "measure"},
    ),
    FigureAnswer(
        "wrong_cash_as_a_gain",
        "Marks book has made $12,345 so far.",
        (NEW_BOOKS,),
        {"$12,345": "measure"},
    ),
    FigureAnswer(
        "wrong_cash_as_trades",
        "Marks book made 12,345 trades.",
        (NEW_BOOKS,),
        {"12,345": "measure"},
    ),
    FigureAnswer(
        "wrong_el_cash_as_a_loss",
        "Το Marks book έχασε 12.345 $ φέτος.",
        (NEW_BOOKS,),
        {"12.345": "measure"},
    ),
    FigureAnswer(
        "wrong_price_as_a_gain", "Apple gained 251.37 today.", (PLAIN_QUOTE,), {"251.37": "measure"}
    ),
    FigureAnswer(
        "wrong_wordy_orders",
        "Your Nvidia order filled at $182.00, against a limit of $180.95.",
        (ORDERS,),
        {"$182.00": "measure", "$180.95": "measure"},
    ),
    FigureAnswer(
        "wrong_wordy_lab",
        "It passed the deflated Sharpe test with 0.61 and failed the overfitting test with a PBO of 0.97.",
        (LAB_RUN,),
        {"0.61": "measure", "0.97": "measure"},
    ),
    FigureAnswer(
        "wrong_wordy_eu",
        "SAP is down €212.00 and ASML is up €96.40.",
        (EU_BOOK,),
        {"€212.00": "sign", "€96.40": "sign"},
    ),
    FigureAnswer(
        "wrong_wordy_eu_cash",
        "Your live portfolio is worth €812.40.",
        (EU_BOOK,),
        {"€812.40": "measure"},
    ),
    FigureAnswer(
        "wrong_wordy_risk",
        "Your yearly volatility is 11.2% and the deepest fall was 17.2%.",
        (RISK_NOW,),
        {"11.2%": "measure", "17.2%": "measure"},
    ),
    FigureAnswer(
        "wrong_wordy_statement",
        "Apple's revenue was $391.0 billion in fiscal 2025.",
        (STATEMENTS,),
        {"$391.0 billion": "date"},
    ),
    FigureAnswer(
        "wrong_wordy_statement_table",
        "| Metric | FY2025 | FY2024 |\n|---|---|---|\n| Revenue | $391.0B | $416.2B |",
        (STATEMENTS,),
        {"$391.0B": "date", "$416.2B": "date"},
    ),
    FigureAnswer(
        "wrong_wordy_income",
        "Apple's net income was $98.8 billion in fiscal 2025.",
        (STATEMENTS,),
        {"$98.8 billion": "measure"},
    ),
    FigureAnswer(
        "wrong_wordy_divs",
        "You received $23.18 from Apple and $6.76 from Coca-Cola.",
        (DIV,),
        {"$23.18": "ticker", "$6.76": "ticker"},
    ),
    FigureAnswer(
        "wrong_wordy_compare",
        "Microsoft had the milder drawdown: 16.3% versus 20.1% for Apple.",
        (COMPARE,),
        {"16.3%": "ticker", "20.1%": "ticker"},
    ),
    FigureAnswer(
        "wrong_wordy_compare_table",
        "| | Apple | Microsoft |\n|---|---|---|\n| Volatility | 21.9% | 24.4% |",
        (COMPARE,),
        {"21.9%": "ticker", "24.4%": "ticker"},
    ),
    FigureAnswer(
        "wrong_wordy_journal",
        "The Nvidia trade was the winner, for a profit of $306.00, while Tesla made $90.00.",
        (JOURNAL,),
        {"$90.00": "sign"},
    ),
    FigureAnswer(
        "wrong_wordy_options",
        "The $250 call has a delta of 0.33 and the $260 call a delta of 0.54.",
        (OPT,),
        {"0.33": "ticker", "0.54": "ticker"},
    ),
    FigureAnswer("wrong_wordy_tca", "Average slippage was 21 bps.", (TCA,), {"21 bps": "unit"}),
    FigureAnswer(
        "wrong_wordy_alloc",
        "Consumer staples is your largest slice at 52.2%.",
        (ALLOC,),
        {"52.2%": "ticker"},
    ),
    FigureAnswer(
        "wrong_wordy_factor",
        "By 12-1 momentum, Apple ranks first (0.352).",
        (FACTOR,),
        {"0.352": "ticker"},
    ),
    FigureAnswer(
        "wrong_wordy_parts",
        "Apple took $99.57 off your result today.",
        (PARTS,),
        {"$99.57": "ticker"},
    ),
    FigureAnswer(
        "wrong_wordy_ko_gain",
        "Coca-Cola added $99.57 to your result today.",
        (PARTS,),
        {"$99.57": "sign"},
    ),
)

#: Planted errors the check still takes as true: an estimate given as the
#: reported figure, two sectors swapped in Greek, the wrong tax lot, and a figure
#: whose key or whose words no measure knows.
KNOWN_GAPS: tuple[FigureAnswer, ...] = (
    FigureAnswer(
        "wrong_lot",
        "The lot from February 2026 cost $181.00 per share.",
        (LOTS,),
        {"$181.00": "date"},
    ),
    FigureAnswer(
        "wrong_tax_is_total",
        "Your withholding tax this year was $29.94.",
        (DIV,),
        {"$29.94": "measure"},
    ),
    FigureAnswer(
        "wrong_el_alloc",
        "Η τεχνολογία είναι το 22,6% του χαρτοφυλακίου.",
        (ALLOC,),
        {"22,6%": "ticker"},
    ),
    FigureAnswer(
        "wrong_estimate",
        "Microsoft reported EPS of 3.65, against 3.72 expected.",
        (EARNINGS,),
        {"3.65": "measure", "3.72": "measure"},
    ),
    FigureAnswer(
        "wrong_dividend_sum",
        "Coca-Cola's latest dividend was $92.70 per share.",
        (PAID,),
        {"$92.70": "measure"},
    ),
    FigureAnswer(
        "wrong_measure_with_no_name", "Inflation is 3.75%.", (WIRE,), {"3.75%": "measure"}
    ),
    FigureAnswer(
        "wrong_earned_per_share",
        "Apple earned $119.6 billion per share.",
        (WIRE,),
        {"$119.6 billion": "measure"},
    ),
)
