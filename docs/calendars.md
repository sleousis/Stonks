# Calendars and news

Stonks keeps three event calendars in the lake: company earnings, ex-dividend dates and economic releases (CPI, payrolls, rate decisions). You read them for your holdings, a watchlist, some tickers or the whole market. News and daily sentiment come from the tables the metadata update already fills.

```mermaid
flowchart LR
  S[DataSource calendars] -->|calendars_refresh job| L[(Lake: earnings_calendar, dividend_calendar, economic_events)]
  L --> R[Reads: API, CLI, MCP]
  L --> A[Upcoming-event alerts]
  L --> T[Order ticket: earnings before the next open]
  N[(news, news_sentiment)] --> R
```

## Company filings

With `stonks ingest edgar`, the calendar also lists the current reports (8-K) your companies filed in the window, with each item's meaning (2.02 is earnings, 5.02 an officer change). Times are the SEC acceptance times. The list is empty for scope `all`. See [EDGAR filings](edgar.md).

## Tables

Lake migration 020 adds three tables. Every source fills the same columns with the same values.

| Table | Key | What it holds |
|---|---|---|
| `earnings_calendar` | `ticker, period_end` | Report date, `before_after_market` (`before`, `during`, `after` or empty), `date_status` (`confirmed`, `estimated` or empty), EPS estimate and actual, surprise |
| `dividend_calendar` | `ticker, ex_date` | Amount, currency, record, pay and declaration dates. Missing values never overwrite stored ones |
| `economic_events` | `country, event_time, event_type, comparison` | ISO alpha-2 country (or a region such as `EU`), UTC time, `comparison` (`mom`, `qoq`, `yoy`, `none`), actual, previous, estimate, change |

The report date of an earnings row can move. The fiscal period is the key, so a moved date updates the row in place.

Lake migration 038 gives `earnings_calendar` and `dividend_calendar` a `_versions` twin (P12). Each change is kept with `known_at`, the time Stonks first saw it. Writing the same values again adds no version. A backtest reads the calendar as it was known at its decision: `PointInTimeLake.get_earnings_calendar_as_known()` returns the report date and estimate of that moment, even when they moved later.

An event its source stops listing (a cancelled report) leaves the calendar pages, the feeds and the alerts. After a refresh of the whole market, Stonks notes each future event in those days that the answer no longer holds in `calendar_withdrawals` (lake migration 047), and closes the note when the event is listed again. The row and its versions stay, so a backtest still reads what was known. An empty answer withdraws nothing. Nor does one that lost more than 20 events and more than a fifth of them, since that looks like a vendor outage. It is logged as `calendars.answer_looks_cut`. A refresh for a few tickers withdraws nothing either.

`date_status` says whether the company confirmed the report date. The console shows "Estimated" on an estimated date. The EODHD calendar does not say, so the daily refresh asks a second source about the companies people hold or watch, the next reports first. Yahoo says whether its date is an estimate. `[calendars]` sets the source (`date_status_source`, empty turns it off), how many companies it asks about a run (`date_status_tickers`, 60) and after how many failures it stops (`date_status_failures`, 3). A date counts as confirmed only when both sources name the same day. An answer stays until the stored date moves. This never changes a date and never fails the refresh.

Strategies read `earnings_calendar` point in time (`stonks.calendars.known`). A report counts from the latest moment its timing allows: 14:30 UTC for `before`, 21:00 UTC for `during`, and the end of the day for `after` or empty. The `earnings_drift` strategy trades on it.

## Refresh

The `calendars_refresh` job pulls the calendars and then sends the event alerts. It runs every day at 06:00 UTC by default, from a week back to five weeks ahead. It needs a paid EODHD plan: the free tier has no calendars.

Job params: `days_back` (7), `days_ahead` (35), `source` (`eodhd`), `tickers`, `countries`, `kinds` (`earnings`, `dividends`, `economic`), `alerts` (true) and `alert_days` (look-ahead days per alert kind, 0 turns one off).

A calendar the vendor fails on is a soft fail. The run row counts it in `tickers_failed` and the other calendars still land.

## Scopes

Every read takes a scope:

| Scope | Tickers |
|---|---|
| `holdings` (default) | What your portfolios hold now. `portfolio_id` picks one of them |
| `watchlists` | Your watchlists. `watchlist_id` picks one |
| `tickers` | The tickers you name |
| `all` | Every event in the lake (not for news) |

Economic releases are market wide. Every scope shows them, filtered by `countries` when given. A calendar read spans at most 120 days and returns at most 2000 events per calendar (`truncated` says when it cut).

In the `holdings` scope, `held_in` names the portfolios that hold each ticker, each with `trading` `paper` or `live`. The console shows the name with its PAPER or LIVE stamp. With nothing held, the page says why the scope is empty and offers a watchlist or the tickers scope.

Every read also says when a refresh last stored events (`refreshed_at`, from the `calendars` data update runs) and whether that is `stale`: more than 26 hours ago, so the 06:00 UTC run was missed. The console shows the time, or an orange warning when stale. `not_refreshed` names the calendars the last refresh could not read, and the console says that what it shows of them is older.

## Order ticket warning

`GET /api/calendars/earnings-warnings?tickers=...` names the tickers that report earnings between now and the next open of their market. An order placed now fills after the report, so the order ticket shows a warning. A report with no time of day counts from the open to the close of its day.

## Event alerts

After each refresh, every active person gets one notification per upcoming event on a ticker they hold or watch, and per economic release they follow:

| Kind | Switch | Looks ahead |
|---|---|---|
| `earnings_upcoming` | `earnings` | 2 days |
| `ex_dividend_upcoming` | `dividends` | 1 day |
| `economic_release` | `economic` | 1 day |

Alerts use their own `event_alert` category, so you can turn them off for a channel and keep strategy signals. Quiet hours apply as for any alert. Each kind also follows one of your switches in Notifications, Alert settings, Upcoming events: `earnings`, `dividends` or `economic`. All are on until you turn one off, and off means none of that kind, not even in the app. The switches are in `GET /api/notifications/preferences` (`event_alerts`), changed with `PUT` on the same route or the MCP tool `set_event_alerts`. `GET /api/calendars/alert-kinds` names each kind's switch (`topic`).

The dedupe key holds the kind, ticker and date, so a second refresh the same day sends nothing new.

**A moved earnings date sends one update.** When a report you were told about gets another date, you get "AAPL.US: earnings moved to 2026-11-05", which also names the old date. If the new date is inside the look-ahead, the update takes the place of the usual alert. If it is later, the usual alert still comes when it is near. A report that moves past the days a refresh covers (five weeks) is not listed for a while. You hear about it when it is listed again. An ex-dividend date that moves is a new event, because the calendar has nothing that ties it to the old one.

**A cancelled event sends nothing more.**

For a lead time of your own, or a ticker you do not hold, make an event rule in the [price alert editor](operations.md#price-alerts).

A new kind is one module in `calendars/alert_kinds/` that names its `topic`. A kind that is not about tickers overrides `hits_for`, which gets the person's whole `AlertAudience`.

## Economic release alerts

Releases are market wide, so this kind reads two choices instead of your tickers:

```mermaid
flowchart LR
  E[(economic_events)] --> I[Importance from the release name]
  I --> F{Your countries and threshold}
  P[(economic_alert_prefs)] --> F
  F -->|once per release| R[Router: dedupe, quiet hours, channels]
```

- **Countries.** Until you pick, they follow the base currencies of your portfolios: USD gives `US`, EUR gives `EU` (the euro area), GBP gives `GB`, and so on. With no portfolio it is `US`. Any two or three letter code works.
- **Importance.** `high` by default, or `medium` (medium and high) or `low` (every release).

The vendor has no importance field, so Stonks rates each release from its name when it reads it (`calendars/importance.py`). High: inflation (CPI, PCE prices), payrolls, unemployment, GDP and rate decisions. Medium: retail sales, PMI, PPI, jobless claims, industrial production, confidence and a few more. Low: the rest. Every economic read now carries this `importance`. A source with its own rating can plug in another `ImportanceRater`.

A release the vendor lists twice (month on month and year on year) is one alert. The dedupe key adds the release name and time, so two releases of one country on one day are two alerts, each sent once. The alert links to `/calendar?country=US&date=...`.

State migration 036 adds `economic_alert_prefs (user_id, countries_json, min_importance)`. No row, or `countries_json` NULL, means the defaults. The switch stays in `event_alert_prefs`.

Change them in Notifications, Alert settings, Upcoming events (the Economic releases choices), with `PUT /api/notifications/preferences`:

```json
{"economic_alerts": {"countries": ["US", "DE"], "min_importance": "medium"}}
```

`{"economic_alerts": {"default_countries": true}}` follows your portfolios again. `GET` on the same route returns `economic_alerts` with your countries, whether they are the default, the threshold and the options the console offers. The MCP tool `set_event_alerts` takes `economic_countries`, `economic_importance` and `economic_default_countries`.

## Your calendar in other apps

Two ways, both on the Calendar page under "Add to your calendar app".

**Feed URL** (iCalendar, RFC 5545). Make a feed URL and subscribe to it in Apple Calendar, Outlook or Google Calendar. It lists the earnings and ex-dividend dates of what you hold and watch, a week back to 90 days ahead, as all-day events by ticker only: never a quantity or an amount. The URL works without signing in, so keep it private. It is shown once (Stonks stores only its SHA-256), a new URL replaces the old one, and Stop the URL ends it at once. A disabled account's feed stops too. Traders make a feed (`notifications.manage`).

```mermaid
flowchart LR
  A[Calendar app] -- GET /api/calendar-feed/TOKEN.ics --> S[Stonks]
  S -- earnings and ex-dividend dates, tickers only --> A
```

Add to Google Calendar opens Google's subscribe screen with the URL. Google fetches a subscribed feed from its own servers on its own schedule, often every several hours, and only when it can reach the URL. A Stonks your family reaches only over Tailscale is not reachable for Google: use the push instead.

**Google Calendar push.** Stonks writes the same events into a calendar you pick through the Google Calendar API, after every `calendars_refresh` and when you press Push now. Each person's push is a job of its own that you can cancel, so a slow Google never holds up the refresh or a data update. Pushes run one after the other on a lane of their own and leave the workers to backtests and lab runs. Changes show within minutes and the install can stay private. You connect with Google's consent screen; Stonks keeps only the refresh token, sealed with `STONKS_SECRET_KEYS`. Disconnect revokes the grant at Google. An event keeps its id from push to push, so a moved date updates it, and events that leave your calendar are removed. A push sends only new and changed events. When you pick another calendar, the next push removes the events from the one you used before, as long as the same Google account is connected. When Google is busy, Stonks waits and tries again, and a push that stops half way goes on where it stopped. One failed push is noted on your link and never stops the refresh. You are asked to connect again only when Google says the consent has ended.

The provider sits behind the `CalendarPushProvider` seam (`calendars/push/`). To turn Google on, an admin:

1. creates an OAuth client (web application) in a Google Cloud project with the Calendar API enabled;
2. adds `<public_base_url>/api/calendars/push/google/callback` as a redirect URI;
3. sets `STONKS_GOOGLE_CALENDAR_CLIENT_ID` (or `[calendar_push.google] client_id`) and `STONKS_GOOGLE_CALENDAR_CLIENT_SECRET`, plus `[notify.outbox] public_base_url` and `STONKS_SECRET_KEYS`.

The scopes are `calendar.calendarlist.readonly` and `calendar.events`.

## Commands

```bash
uv run stonks calendars show [--scope holdings|watchlists|tickers|all] [--tickers ...] [--start ... --end ...] [--countries US,DE]
uv run stonks calendars news [--scope ...] [--tickers ...] [--limit 20]
uv run stonks calendars earnings-check AAPL.US,MSFT.US
uv run stonks calendars refresh [--source eodhd] [--start ... --end ...] [--no-alerts]
```

`--user EMAIL` reads as that person. `refresh` writes the lake, so while `stonks serve` runs, the app does it as a job.

## API and MCP

- `GET /api/calendars`, `GET /api/calendars/news`, `GET /api/calendars/earnings-warnings`, `GET /api/calendars/alert-kinds`.
- `POST /api/calendars/refresh` (operators) queues the refresh job. `GET /api/calendars/refresh/{job_id}/result` returns its result.
- MCP: `get_calendar`, `get_news`, `get_earnings_warnings`, `list_event_alert_kinds`, and `get_notification_preferences` and `set_event_alerts` for the switches and the economic choices.

## Adding a source

A source that serves calendars overrides `fetch_earnings_calendar`, `fetch_dividend_calendar` and `fetch_economic_events` on `DataSource` and maps vendor values to the normalized ones at parse time. The EODHD adapter lives in `ingest/sources/eodhd_calendar.py`.
