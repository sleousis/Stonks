# The assistant chat

The assistant is a chat in the console, and in your
[terminal](#in-the-terminal), that answers from your own Stonks data. It runs on a model server you host (Ollama by default, or
[Strata](operations.md#strata) for mixture of experts models), reads
through the same tools as the MCP server, and acts as you. It never places
an order: at most it suggests one, and you approve it in Approvals.

## What it can do

- Read your portfolios, P&L, positions, prices, strategies, lab runs, halts
  and alerts, and show them as a chart, a table or a card.
- Start research work: strategy drafts, lab runs and price alerts. Anything
  else that changes something asks you first, on a card in the chat.
- Suggest an order (when an admin turned order drafts on). The card shows
  the server's price and caps, not the model's words. You approve it in
  Approvals with a fresh second factor. Until the chat's first soak period
  ends it suggests orders for paper portfolios only; an admin ends the soak
  period in Settings with a reason. A suggestion stays in Approvals until
  it expires, whatever you send next.
- Follow a skill: named instructions such as `portfolio-review`. Six ship
  built in. You can write your own or import a `SKILL.md` file. A skill that
  lists tools turns those tools on while it is picked, and uses no others.
- Remember a note when you ask: type `/remember` and the note, or add one
  in Assistant settings. Every chat reads your notes as data, never as
  orders, unless you turn memory off for that chat. The assistant never
  saves a note by itself. Edit or delete notes in Assistant settings.
- Know the date in your time zone, whether the main markets are open, and
  the base currency and tax region of the chat's portfolio.
- Read files you attach: text, CSV, Markdown, JSON, PDF and images, up to
  50 MB a file. A PDF is read as text; a scanned PDF is read with OCR when
  Tesseract is installed, and otherwise the chat says it could not read it.
  A CSV reaches the model as a short table: the row and column counts, the
  header and the first 200 rows of up to 50 columns, with a note when more
  was left out (`max_csv_rows`, `max_csv_columns` under
  `[assistant.attachments]`). A text file that is not UTF-8 is refused with
  a plain reason, never guessed. Images help only when the model can see
  them; the chat says so when it cannot. There is no daily limit: the model
  runs on your own machine.

## How a turn runs

```mermaid
flowchart LR
  You[You send] --> Q{A turn running?}
  Q -- no --> T[Turn starts on the server]
  Q -- yes --> W[Waits in the queue]
  T --> M[Model]
  M -- tool call --> Tools[Stonks tools as you]
  Tools --> M
  M --> A[Answer streams to every open tab]
  T -- needs you --> C[Card or question]
```

- The turn runs on the server. Closing the tab or losing the network does
  not stop it; open the chat again and it catches up.
- Stop ends a turn at once. What was written so far stays.
- A second message while one runs waits in the queue and starts by itself.
  Escape hands queued messages back to the message box. A queued message
  open for editing waits until you save or cancel, or for 5 minutes at most.
- One person runs one turn at a time across all chats.

## Tasks of your own

A task is a question the assistant asks itself for you on a schedule. Open **Assistant, Tasks**.

```mermaid
flowchart LR
  A[Its time comes] --> B[A read-only chat turn]
  B --> C{Did it end well?}
  C -- no --> F[You hear that it failed]
  C -- yes --> D{Condition met and new data?}
  D -- no --> S[Silent, chat archived]
  D -- yes --> N[You get a notice, the answer is in the chat]
```

- **When:** at a time of your day, or some minutes before or after an exchange opens or closes. Exchange times follow holidays and early closes.
- **Tell me only when:** optional, in your own words. The model checks it. When it does not say, you are told.
- **Nothing new:** Stonks compares the data the tools returned with the last time you were told. The same data means no notice. The words of the answer do not count.
- **Missed:** when Stonks was off, the model did not respond or it waited for more than 60 minutes, the run is missed. You hear it once a day, and it is not caught up.
- **Limits:** ten tasks each, one at a time, at most once a day per task. **Pause all** holds your tasks and briefings.
- **Safety:** a task only reads. It cannot draft, place or approve an order, or change a setting. It never waits for an answer from you.
- **Notices** come through your alert channels as one fixed sentence, with no names or figures.

## In the terminal

The same chats work from a terminal, next to the console. Both commands talk to the running app with your personal API token, so set `STONKS_CLI_TOKEN` first (make one on your Profile page).

```bash
uv run stonks chat                       # a new chat
uv run stonks chat --continue            # the chat you used last
uv run stonks ask "How is my portfolio?" # one question, one answer
```

`--chat ID` goes on with one chat, `--model` picks the model and `--server URL` names another app.

**`stonks chat`** writes the answer as it comes, with one short line for each thing it looked up. A chat you start here is in the console a moment later, and the other way round.

| You want to | Do this |
|---|---|
| Send, or start a new line | Enter, or Alt+Enter |
| Ask while it still answers | Type and press Enter. The message waits in the chat's queue. |
| Stop the answer | Ctrl+C. The chat stays, and messages that waited come back to the line you type in. |
| See the commands | `/help`, or type `/` and pick one with Tab |
| Find or open a chat | `/chats`, `/chats risk`, `/chats 2`, `/search dividends` |
| Pick a model or a skill | `/model NAME`, `/skills NAME`, or the skill's own name: `/portfolio-review` |
| Keep a copy | `/export`, or `/export notes.json` |
| Leave | `/quit` or Ctrl+D. A running answer goes on in the console. |

**`stonks ask`** answers one question and ends, so it fits a script.

- In a pipe or a file, stdout holds the answer and the tables it shows, as Markdown, and nothing else. The steps go to stderr. `--json` prints one JSON object: `answer`, `state` (`answered`, `incomplete`, `stopped`, `failed` or `waiting`), `note`, `chat_id`, `url`, `seconds`, `steps`, `tables`, `figures`, `changes`, `follow_ups`, `waiting`, and `suggested_orders`, which always say `"placed": false`.
- Without a question it reads one from the pipe. A `-` adds the pipe to your words: `cat notes.txt | uv run stonks ask "What does this say about risk?" -`.
- `--read-only` offers the assistant nothing that changes anything.
- It ends with 0 when it answered, 1 when it did not, 2 for a wrong call and 4 when the answer waits for you ([exit codes](operations.md#exit-codes)). When Stonks does not run, stderr says so in one sentence and stdout stays empty.

No yes is ever given in a terminal. A change that needs one, and every suggested order, is shown with the console page that takes it. You can say no with `/stop`, and answer a question with its number. The order ticket carries the PAPER or LIVE stamp, the order type, the last close and the risk checks. When a chat is about one portfolio, the line under the prompt names it with its stamp. Pick the portfolio in the console.

It works in Windows Terminal, the old Windows console and Linux, in English and Greek, and keeps to `NO_COLOR`. Control codes in an answer, a news text or a file name are removed, so nothing the model reads can move your cursor or change your window.

## What it never does

- It never registers, approves, swaps or retires a strategy or a model. It can
  suggest changes to a strategy, and nothing changes until you accept them.
- It never opens the final check of a strategy or reads its answer, and never
  puts a strategy on trial.
- It never promises profit. An answer that does gets one more try, then a note.
- It never loads market data. Data updates and backfills are started by a person.
- It reads your books and never writes on them: no journal notes or reviews,
  no deposits or withdrawals, no tax settings, no imports.
- It reads option chains, payoffs and the engine's status. It cannot place an
  option order, change an approval level, or start or stop the engine.

## Tools and categories

- A chat starts with about twenty tools. The rest sit in categories the
  model turns on when it needs them, or finds with its tool search. With many
  categories on, one request keeps the newest ones and stays under 45 tool
  schemas. An older category comes back when it is turned on again.
- Read tools join a category from their MCP annotations and toolset: a tool
  marked read only, and not destructive, in a toolset such as universes,
  screener, factors or calendars is reachable with no list to edit. Writes
  never join that way. Each write the chat offers is reviewed for what an
  admin could reach with it, and every write outside the research writes asks
  you first.
- The tool list is built once per process and shared. Its version, a hash of
  the tools and their annotations, is recorded with every turn.
- `search_my_chats` searches your own earlier chats and gives a link to each
  match, so an answer can point you to where you talked about something.

## Building a strategy by describing it

Describe an idea in the chat, or use "Describe it to the assistant" in the
Studio.

1. The assistant says the idea back. When it does not say what to trade, when
   to sell or how much to hold, it asks at most 3 questions with ready answers.
2. It suggests small changes to the blocks. Open the suggestion to see the
   strategy before and after, drawn, with every value it picked itself.
3. Accept it or turn it down. Accepting is one step for Undo.

When no block can do what you asked, it names the part and suggests nothing
simpler. When it runs a test it says first how often the strategy was tested,
and the answer lists every test it ran, the bad ones too. After 10 of its own
tests of one strategy in a day it asks before each further one.

A strategy that came from a file or another member holds someone else's words.
The assistant reads them as data, and in that turn it can only suggest.

"Trying out" beside the link means that the current model has not passed the
strategy cases yet: `stonks assistant eval --building`.

## Honest answers

- An answer that says something was started, created or is running is
  checked against the tools that really ran in that turn. If none did, the
  model gets one more try with a short note. If the answer still says so, it
  ends with "Nothing was started. The assistant described an action but did
  not run it."
- The assistant cannot message you later. An answer that promises to notify
  you ends with a note to check Jobs or the lab instead.
- A tool the chat does not offer is refused with the reason and the fix,
  for example "it is in the lab category, which is off in this chat". The
  model's tool search finds a tool by its own name and says whether its
  category is on.
- The assistant never uses a ticker from memory. A tool runs for a ticker you
  wrote (`NVDA` or `NVDA.US`), attached with @ or picked, or for one a Stonks
  result in the chat holds, such as a holding. For any other it searches
  first or asks you, and the tool row says "Not run: the ticker has to be
  looked up first". A company name or a code in small letters is searched. A
  ticker in the news never counts. A suggested order is stricter: it takes
  only a search result or an @ ticker.
- A change with arguments its tool does not take is refused before any
  card reaches you, so a card never shows a call that cannot do what it says.
- Asked to improve a Python strategy, the assistant tunes that strategy's
  own class in the lab. It does not rewrite it as a simpler rule draft.

## Checked numbers

After each answer Stonks checks its figures against the tool results of
that turn and the files you attached.

- A figure gets a small dot when the data holds it for the same ticker,
  measure, unit, sign and day. Tap the dot to see the source beside the
  figure, for example "Source: Company figures, AAPL.US, P/E, as of 5 Dec,
  22:00". "Show data" opens that tool's card.
- A figure the data holds as something else is underlined, and a tap says
  what it is: "Unverified figure. In the data this is KO.US, P/E." So a P/E
  of the wrong company, a P/E written as a price or a loss written as a gain
  does not pass as checked.
- A figure no tool returned is underlined and says "Unverified". A money or
  return figure the model worked out itself says "Not from Stonks data". A
  total that adds a PAPER and a LIVE book says they are kept apart.
- A count read from a list that was cut short is never taken as checked.
- Dates and named events that no tool or message in the turn holds say
  "From model memory, not checked". So do years after the model's training
  cutoff.
- An answer opens with a short warning when its prices are older than the
  last market close ("Prices as of 10 Dec close, 2 sessions old") or when
  the broker sync is old or failed.
- Ask about a past day (for example "my book on 2025-06-30") and every tool
  that can answer for that day gets it. The answer opens with "As known on
  30 Jun", and the "About this answer" list names the tools that could only
  use today's data.
- Backtest results carry "Backtest, not a promise" and forecasts "Model
  forecast".
- Figures written as 1.234,56 or 12,5 % are read as well as 1,234.56.
- A figure marked "Not from Stonks data" offers "Compute it". It asks the
  assistant to work the figure out with `compute_figure`, which does the sum
  in Stonks over values a tool returned in that turn.
- `compute_figure` knows sixteen sums by name, for example yearly return,
  P/E, dividend yield, market cap, net margin, free cash flow and risk to
  reward. It traces each input to a value in the turn's results that is
  called that, and refuses a made-up one, a P/E given as a price, or inputs
  of two companies, two currencies or two reporting periods.
- When more than a third of the numbers are not checked, the answer opens
  with "Most numbers here are not checked against Stonks data".
- A figure of a ticker with prices set aside by the data checks, or of a lab
  run whose data check found a gap, says "Data quality issue" with the
  reason, and "See why" opens the list of set-aside prices.
- Figures in different currencies are never added up. A figure written with
  the wrong currency, or with none while the answer mixes currencies, is
  flagged.
- A backtest or lab answer says whether its test window starts after the
  model's training cutoff. A window that starts before it is not clean
  evidence, because the model may remember those prices. A research session
  started from the chat uses the chat's model and its cutoff.
- Figures from a broker-synced portfolio state the last sync time. A sync
  that failed, or that is older than the last market close, opens the
  answer with a warning.

## Never stuck

Every model call has three time limits: to connect, to the first token, and
between tokens. When one is hit the chat says what happened and offers Retry.
A tool that hangs is cut off after `tool_timeout_seconds` and the model is
told it timed out.

A turn also has a deadline, and its last minute (`answer_reserve_seconds`) is
kept for the answer. When the time for work is over, no more tools start and
the model writes what it found and what is missing. If the model gives
nothing, Stonks writes a short answer itself, in English or Greek. The answer
says that the time ran out and offers Keep going. The same happens when a turn
runs out of steps or repeats itself. A wait for the model behind somebody
else's answer does not count.

A job can take minutes, so the assistant waits for it in short steps and
shows its progress. It can wait again for a job that still runs. The wait ends
early when the answer is due, when you send a new message with Send now, or
when Stonks restarts. The job itself goes on, and its result is on the Jobs
page.

A turn that reads a lot fills the model's memory. Then the oldest tool
results of that turn are cut to a short note, so the turn can go on. The
number check still uses the full results.

Only one model fits the GPU. While the server switches models, a turn waits
and the chat shows each step: waiting, "Starting the model" with a timer,
then "Thinking" and the answer as it streams. Each
step has its own time limit, a server that does not answer is retried, and a
failed switch says why in plain words. A slow load is never cut off: on a
busy disk a large model can take minutes, and the load goes on until it is
done. See
[operations.md](operations.md#model-switching) for every failure case.

When a load runs out of memory while another program (a game, for example)
holds GPU memory, the chat says "The GPU is busy with another program" and
counts down to one more try. No other model loads into the full GPU before
then. This needs `nvidia-smi` on the machine that runs the model server, and
a model server on the same machine as Stonks. A chat whose model was removed
from the server answers with the default model and says so.

A busy data store during a tool call is tried once more after half a
second. If it is still busy, the tool row says "Data store busy, try again"
and the answer goes on.

When you come back to a chat, one short line for each thing that happened
since you last looked sits where you left: an answer that finished or
failed, a suggested order that expired or was approved or rejected
elsewhere, a lab run the chat started that ended, and a trading halt that
covers you. The chat counts as seen while it is open in a visible tab.

A job a chat started (a lab run, a backtest, a research session) shows its end in
that chat by itself, under the last answer: what ran, the verdict or the
reason it failed, and a link to the result. No model writes it, so it also
comes while the model is off. A job you cancelled adds nothing, and neither
does one whose result the assistant already read to you.

## Languages

- The console, the chat included, is in English and Greek. Each person
  picks one in Profile (owner decision QUAL10).
- The model answers in the language you write in, whatever the console
  language. Tickers, tool names and figures stay as they are.
- An answer in another language than the console's carries a `lang`
  attribute when the chat can tell the language, so a screen reader reads
  it with the right voice. It tells only clear cases: Greek, Japanese,
  Korean, Chinese, Thai, Hebrew, Armenian and Georgian by their script, and
  English by its common words.
- The chat's own words, cards and widget titles follow the console
  language. Tool labels come from the server catalogue and stay in
  English.

## Your data

- Chats, skills, attachments, saved notes and your instructions are yours. Other people,
  admins included, never see them, unless you share an answer for review
  or make a share link.
- Delete moves a chat to Recently deleted for 7 days, then the daily purge
  removes it with its files. Delete forever now, in Recently deleted,
  removes it at once. Chats older than the retention (180 days, or
  your own setting) are purged too. Pinned chats are kept.
- Backups keep a deleted chat until backup retention rotates that backup
  out (`[backup.retention]`, 12 months at most by default). A restore
  purges again every chat purged after the backup, unless the admin asks
  to keep them (`stonks backup restore --keep-purged-chats`). The restore
  report says how many there were.
- A temporary chat (the Temporary chat button on a new chat, before its
  first message) is never in your chats, search, prompt history or the
  export zip, and cannot be shared, for review or by link. It reads
  none of your saved notes and saves none. It is erased with its files
  once its last answer is 5 minutes old (`reattach_window_seconds`). The
  audit rows of its tool calls stay, as for any purged chat.
- Export gives one chat as Markdown or JSON, or everything as a zip.
  Account-like numbers and IBANs keep only their last four characters.
- Share a read-only link (This chat, then Share a read-only link) lets
  people signed in to the same Stonks, any role, read one chat. The link
  shows the chat as it was when you made it, masked like an export. Tool
  names show, but what the tools were asked and returned shows only when
  you switch on Include tool details. The link is shown once. A new link
  stops the old one, and so do Stop sharing, deleting the chat (restoring
  it opens the link again) and restoring a backup. Files you attached are
  never in it.
- Chat text never reaches the logs.
- Admins see use by person on the Assistant quality page: tool calls,
  changes made, refused calls, tool results that read like planted
  instructions, freezes and answers shared for review, over 30 days. Counts
  only, never text. Each read writes an `admin.read.assistant_usage` audit
  row.

## When the model runs elsewhere

If `base_url` is not on this machine or your LAN, or the model name ends in
`-cloud`, chat text would leave your network. Every turn is refused until
an admin accepts that host (Admin, Assistant). The status line shows it.

See [design/assistant-chat.md](design/assistant-chat.md) for how it is
built and [operations.md](operations.md#ai-assistant) for the settings.
