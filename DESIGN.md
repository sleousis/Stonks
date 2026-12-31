---
name: Stonks
description: A trading console that runs on the trading day, with an ink chrome bar, flat ruled sections, mono figures and brass kept for real money.
colors:
  ink-chrome: "#0e1116"
  chrome-raised: "#1a1f27"
  chrome-rule: "#262c36"
  chrome-ink: "#e8ebf0"
  chrome-muted: "#9aa3b1"
  chrome-accent: "#8d9bff"
  brand-mark: "#4f61ff"
  cobalt-accent: "#2a3ee0"
  cobalt-soft: "#e7eaff"
  cobalt-line: "#b9c1ff"
  on-accent: "#ffffff"
  ground: "#f6f7f9"
  sunk-well: "#eceef2"
  raised-sheet: "#ffffff"
  hairline: "#dfe2e8"
  ink-rule: "#0e1116"
  field-edge: "#838b97"
  ink: "#0e1116"
  ink-secondary: "#3a414c"
  muted-ink: "#59616e"
  gain-green: "#0a7a52"
  gain-soft: "#dff3ea"
  buy-fill: "#0a7a52"
  on-buy: "#ffffff"
  loss-red: "#c22d2d"
  loss-soft: "#fbe5e5"
  warn-orange: "#a14a00"
  warn-soft: "#fdebd9"
  brass-text: "#8a5f0c"
  brass-fill: "#c9952f"
  brass-soft: "#f6ecd6"
  on-brass: "#1a1405"
  halt-band: "#7a1a1f"
  halt-rule: "#9b2a30"
  on-halt-muted: "#f2c4c6"
  chrome-warn: "#ffa05a"
  chart-violet: "#6a3fa0"
typography:
  display:
    fontFamily: "Archivo Expanded, Archivo, system-ui, sans-serif"
    fontSize: "clamp(2.25rem, 1.1rem + 3.6vw, 4rem)"
    fontWeight: 800
    lineHeight: 0.98
    letterSpacing: "-0.04em"
  headline:
    fontFamily: "Archivo Expanded, Archivo, system-ui, sans-serif"
    fontSize: "2.125rem"
    fontWeight: 800
    lineHeight: 1.15
    letterSpacing: "-0.02em"
  title:
    fontFamily: "Archivo, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 650
    lineHeight: 1.15
    letterSpacing: "-0.01em"
  lead:
    fontFamily: "Archivo, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.47
  body:
    fontFamily: "Archivo, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
  cell:
    fontFamily: "Archivo, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.84375rem"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "Archivo, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 550
    lineHeight: 1.3
  figure-headline:
    fontFamily: "Archivo Condensed, Arial Narrow, sans-serif"
    fontSize: "3.25rem"
    fontWeight: 700
    lineHeight: 1.08
    letterSpacing: "0em"
    fontFeature: "tnum"
  figure-stat:
    fontFamily: "Martian Mono, ui-monospace, monospace"
    fontSize: "1.375rem"
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: "-0.03em"
    fontFeature: "tnum, zero"
  figure:
    fontFamily: "Martian Mono, ui-monospace, monospace"
    fontSize: "1em"
    letterSpacing: "-0.01em"
    fontFeature: "tnum, zero"
  stamp:
    fontFamily: "Martian Mono, ui-monospace, monospace"
    fontSize: "0.6875rem"
    fontWeight: 600
    lineHeight: 1
    letterSpacing: "0.12em"
rounded:
  stamp: "3px"
  tag: "4px"
  control: "6px"
  sheet: "10px"
  pill: "999px"
spacing:
  "1": "4px"
  "2": "8px"
  "3": "12px"
  "4": "16px"
  "5": "20px"
  "6": "24px"
  "7": "32px"
  "8": "40px"
  "9": "48px"
  "10": "64px"
  gutter: "32px"
  section-gap: "40px"
  column-gap: "56px"
components:
  button-secondary:
    backgroundColor: "{colors.raised-sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 14px"
    height: "36px"
    typography: "{typography.cell}"
  button-primary:
    backgroundColor: "{colors.cobalt-accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    padding: "0 14px"
    height: "36px"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.control}"
    padding: "0 14px"
    height: "36px"
  button-ghost-hover:
    backgroundColor: "{colors.sunk-well}"
    textColor: "{colors.ink}"
  button-danger:
    backgroundColor: "{colors.raised-sheet}"
    textColor: "{colors.loss-red}"
    rounded: "{rounded.control}"
    height: "36px"
  button-danger-fill:
    backgroundColor: "{colors.loss-red}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    height: "36px"
  button-live:
    backgroundColor: "{colors.brass-fill}"
    textColor: "{colors.on-brass}"
    rounded: "{rounded.control}"
    height: "36px"
  input:
    backgroundColor: "{colors.raised-sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "40px"
    typography: "{typography.cell}"
  filter-pill:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.pill}"
    padding: "0 12px"
    height: "32px"
  filter-pill-selected:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.ground}"
  ticker-tag:
    backgroundColor: "{colors.raised-sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.tag}"
    padding: "0 6px"
    height: "22px"
    typography: "{typography.stamp}"
  side-tag-buy:
    backgroundColor: "{colors.buy-fill}"
    textColor: "{colors.on-buy}"
    rounded: "{rounded.tag}"
    size: "18px"
  side-tag-sell:
    backgroundColor: "transparent"
    textColor: "{colors.loss-red}"
    rounded: "{rounded.tag}"
    size: "18px"
  mode-stamp-paper:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.stamp}"
    padding: "3px 6px 2px"
    typography: "{typography.stamp}"
  mode-stamp-live:
    backgroundColor: "{colors.brass-fill}"
    textColor: "{colors.on-brass}"
    rounded: "{rounded.stamp}"
    padding: "3px 6px 2px"
    typography: "{typography.stamp}"
  mode-stamp-sm:
    rounded: "{rounded.stamp}"
    padding: "1px 4px"
    typography: "{typography.stamp}"
  status-pill:
    rounded: "{rounded.pill}"
    padding: "0 9px 0 7px"
    height: "22px"
    typography: "{typography.label}"
  sheet:
    backgroundColor: "{colors.raised-sheet}"
    rounded: "{rounded.sheet}"
    padding: "20px"
  callout:
    backgroundColor: "{colors.sunk-well}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.sheet}"
    padding: "16px"
  band:
    backgroundColor: "{colors.cobalt-soft}"
    rounded: "{rounded.sheet}"
    padding: "12px 12px 12px 16px"
  ticket:
    backgroundColor: "{colors.sunk-well}"
    rounded: "{rounded.sheet}"
    padding: "16px"
  scheduler-stopped-chip:
    backgroundColor: "{colors.ink-chrome}"
    textColor: "{colors.chrome-warn}"
    typography: "{typography.label}"
  chrome-bar:
    backgroundColor: "{colors.ink-chrome}"
    textColor: "{colors.chrome-ink}"
    height: "56px"
---

# Design System: Stonks

## Overview

**Creative North Star: "The Ticket and the Tape"**

Stonks looks like the working surface of a small trading desk: a dark session bar that carries the trading day across the top of every page, and beneath it a pale, flat ledger of ruled sections where every price, quantity and time is set in tabular mono. Nothing floats. Structure comes from rules, not boxes: a 2px ink rule opens each section, 1px hairlines separate its rows, and the few boxes that exist (a sheet, a callout, a band, an order ticket) each have one job.

The palette is cool and quiet so that the three loud signals stay unmistakable. Cobalt means you or Stonks acting. Red means loss, and a deep red band means a halt. Brass means real money and nothing else: the LIVE stamp, live figures, the live confirm and the kill switch ring. Paper and research never touch it. Money confirmations look like order tickets stamped PAPER or LIVE, so the difference between simulated and real money reads in text as well as colour. The landing sign-in is a ticket too, but it moves no money, so it carries the neutral Sign in stamp instead, never PAPER, LIVE or brass.

Density is that of an operating tool: 13.5px cells, 52px rows, 36px controls on a mouse and 44px on touch. Phones are first-class: the chrome collapses to a 52px bar with a bottom nav, tables turn into cards, and the session rail shrinks to a picker, a Stop button and one status line. Motion is short and functional (150 to 320ms), and stops entirely under reduced motion.

**Key Characteristics:**
- An ink chrome bar and session rail in both themes; the page body is cool grey and flat.
- Sections are a title on a 2px ink rule with hairlines between rows. No cards as structure.
- Every figure is Martian Mono with tabular digits.
- One cobalt accent for action, focus and "now".
- Brass is reserved for real money; warnings are orange.
- Stamps are the one uppercase use.
- Light theme by default, a full dark palette under the OS preference or a forced theme.

## Colors

A cool grey ledger under an ink bar, with cobalt for action and brass held back for real money.

### Primary
- **Cobalt Accent** (`cobalt-accent`): primary buttons, links and text actions, the focus ring, the selected tab underline, the "done" part of the session track, the caret and native checks. In dark it lifts to a periwinkle so it holds 6.5:1 on raised surfaces.
- **Cobalt Soft** and **Cobalt Line** (`cobalt-soft`, `cobalt-line`): the setup band's fill and edge, text selection, current-step halos, the flash a tape row gives as it prints.

### Secondary
- **Brass** (`brass-fill`, `brass-text`, `brass-soft`, `on-brass`): real money only. The solid LIVE stamp, the live confirm button, the 2px live frame on a live portfolio, broker or ticket, live headline figures in brass text, the Stop trading ring when live.

### Tertiary (state)
- **Gain Green** and **Loss Red** (`gain-green`, `gain-soft`, `loss-red`, `loss-soft`): signed figures, positive and negative status pills, the outlined sell tag, danger buttons.
- **Buy Fill** (`buy-fill`, `on-buy`; CSS `--up-fill`, `--on-up`): the solid B side tag only, a white letter on deep green. In dark it is a deeper green than the gain text so white still passes.
- **Warn Orange** (`warn-orange`, `warn-soft`): warnings and warn callouts. Deliberately orange so it is never mistaken for brass.
- **Halt Band** (`halt-band`, `halt-rule`, `on-halt-muted`): the deep red band a halt draws across the session rail, and the one red row on the sample tape.
- **Chrome Warn** (`chrome-warn`): orange on the ink rail, the same in both themes. Only the "Scheduler stopped" chip uses it.
- **Chart Violet** (`chart-violet`): a categorical chart line when cobalt is already taken; never brass or amber.

### Neutral
- **Ink Chrome** (`ink-chrome`, `chrome-raised`, `chrome-rule`, `chrome-ink`, `chrome-muted`, `chrome-accent`, `brand-mark`): the chrome bar and session rail, the same ink in both themes. The page sits a step above it in dark so the bar still reads as its own band.
- **Ground**, **Sunk Well**, **Raised Sheet** (`ground`, `sunk-well`, `raised-sheet`): the page, callouts and tickets, and sheets, inputs and secondary buttons.
- **Hairline**, **Ink Rule**, **Field Edge** (`hairline`, `ink-rule`, `field-edge`): row separators, the 2px section rule, and the 3:1 edge of inputs.
- **Ink**, **Ink Secondary**, **Muted Ink** (`ink`, `ink-secondary`, `muted-ink`): text in three steps, all checked for WCAG AA on every surface.

### Named Rules
**The Brass Is Money Rule.** Brass appears only where real money is involved: the LIVE stamp, the live confirm, the live frame, live figures and the live Stop ring. A paper, research or decorative use of brass is a defect.

**The One Cobalt Rule.** Cobalt means "you or Stonks acting": an action, a focus, the current position in the day. It never decorates.

**The Orange Warning Rule.** Warnings use orange, never amber or brass, so a warning is never read as live money.

## Typography

Owner decision, 2026-12-05 ("Exchange Board"). Archivo and Martian Mono, both OFL, self-hosted from `web/public/fonts` as instances of the official variable fonts (`web/scripts/brand-fonts.py`). Each face has a size-adjusted local fallback (Arial, Consolas or Menlo) so text keeps its width and line box when the face swaps in. Neither face has Greek letters, so the fallback draws every Greek word for good: it has a regular file up to 599 and a bold one from 600, or a Greek title would read as plain text. `index.html` preloads Archivo text and Martian Mono; the rest load when a page uses them.

**Display Font:** Archivo Expanded (width 112 to 118, weight 800), token `--font-display` with `font-stretch: var(--stretch-display)`: the page H1, the landing thesis and the wordmark (as outlines).
**Body Font:** Archivo (width 100, weights 400 to 700), token `--font-sans`.
**Label/Mono Font:** Martian Mono (width 87.5, weights 400 to 700), token `--font-mono`: figures, tickers, the tape and stamps, and nothing else. Inline figures (`.num`) run at `--mono-scale` 0.92em so the taller mono sits level with the text. Every ticker uses the shared `.ticker` class (the data table sets it on `ticker` columns itself). Words next to figures ("1h ago", "2 of 3 done", "Close of 2026-12-04", a column header) stay in Archivo with tabular figures (`.num-text`). A missing value is the en dash, never "n/a" in mono.
**Headline Figure Font:** Archivo Condensed (width 62, weight 700, tabular digits), token `--font-figure`. Used ONLY for the page's headline figure (`.headline-figure` and the featured `app-stat-tile`).

**Character:** An exchange board: a wide, heavy grotesk for headlines, a plain grotesk for words, a condensed cut for the board figure and a mono for every number. Titles are heavy and tightly tracked; figures sit in fixed-width columns so prices and quantities line up down a tape.

### Hierarchy
- **Display** (Expanded 800, fluid 36 to 64px, 0.98): the signed-out landing thesis only, with its second line in muted ink.
- **Headline** (Expanded 800, 34px, 26px on phones): the single H1 on each page.
- **Title** (650, 17px): section titles on the ink rule, with a muted count beside them: mono when it is a bare number, Archivo with tabular figures when it has words ("1 snapshot", "0 of 20").
- **Lead** (400, 15px, 1.47, max 68ch): the one standfirst sentence under a page title, built from data.
- **Body** (400, 14px, 1.5) and **Cell** (13.5px): running text, table cells and controls. Phone inputs go to 16px so iOS does not zoom.
- **Label** (550, 12px): field labels, table headers, meta, chips. Sentence case.
- **Figure headline** (Archivo Condensed 700, 52px, 40px on phones, tabular): the page's headline figure, the one condensed display face in the console. Cents are smaller in the same ink, so a live figure stays brass throughout.
- **Figure stat** (mono 600, 22px): summary strip figures, shrinking inside narrow cells rather than breaking.
- **Figure** (mono, inherits size): every price, quantity, percent, time and countdown.
- **Ticker** (mono 600, 0.92em, `.ticker`): every ticker in a table, list or tag.
- **Stamp** (mono 600, 11px, 0.12em, capitals): PAPER, LIVE, READ ONLY, SAMPLE DAY. The compact row stamp keeps 11px and only tightens its box.

### Named Rules
**The Figure Rules.** Currency, rounding and signs follow `docs/design/figures.md`: every amount names its currency, rounding is for display only, and a gain has a plus.

**The Mono Figure Rule.** Every number a trader reads (price, quantity, percent, time, countdown) is Martian Mono with tabular digits. A proportional figure in a column is a defect. The one exception is the headline figure, set in the condensed face (`--font-figure`), still tabular.

**The One Condensed Face Rule.** Archivo Condensed appears only on the headline figure. Never on headings, labels, buttons, table figures or the values of a strategy's blocks. `web/scripts/check-tokens.mjs` refuses it anywhere else.

**The Stamp Is The Only Capital Rule.** Uppercase belongs to stamps alone. Headings, labels and buttons are sentence case.

**The Eleven Pixel Floor Rule.** No text is smaller than 11px (`--text-2xs`), the smallest step of the scale. Stamps, count badges and the field error mark sit on that floor; nothing goes below it. A size in em from 0.85 up is fine, a smaller one is held with `max(var(--text-2xs), ...)`. `npm run lint` checks it (`web/scripts/check-tokens.mjs`).

## Layout

Mobile first, on breakpoints at 768 (tablet), 1100 (desktop), 1280 (wide) and 1440 (extra wide). Pages never write raw media queries.

The shell owns the frame: a sticky 56px ink chrome bar and a 48px session rail, then `main`, at most 1440px wide with a 32px gutter (24 on tablet, 16 on phones). On phones the bar is 52px, the rail scrolls away and a 64px bottom nav takes over; `main` clears it. Pages do not add their own horizontal padding or max width.

Every page opens with one page header (H1, one standfirst, actions: one primary, then secondary, then ghost; on phones the actions become a two-column grid with the primary spanning). `web/scripts/check-page-headers.mjs` checks it for every route in `npm run lint`; the exceptions are the landing page, the sign-in and sign-up cards and the chat. Below it the body is a stack of sections 40px apart (28 on phones). From 1100px bodies can split into a 12-column grid with 56px column gaps, a content column plus a 380px side column, or a content column plus a 320px facts column; below 1100 everything is one column. Summary strips are 3 to 4 figure cells under an ink rule with hairlines between them, 2 by 2 on phones.

Spacing runs on a 4px base (4, 8, 12, 16, 20, 24, 32, 40, 48, 64). Tables are 36px headers over 52px rows; on phones they become cards, or scroll inside a fading region, never the page.

**The No Page Scroll Rule.** At 360 to 430px nothing scrolls the page sideways. Wide content scrolls inside its own region.

## Elevation & Depth

Flat by default. Depth comes from tone (ground, sunk well, raised sheet) and from rules, not from shadow. A shadow appears only where one surface really sits over another: menus, sheets, dialogs, the command palette, toasts, and the landing sign-in ticket that overlaps the tape. Current steps in a stage path wear a soft 4px halo ring in cobalt soft, or brass soft for a live step.

### Shadow Vocabulary
- **Overlay** (`box-shadow: 0 1px 2px rgb(14 17 22 / 6%), 0 16px 40px -12px rgb(14 17 22 / 22%)`; in dark `inset 0 0 0 1px rgb(255 255 255 / 4%), 0 20px 48px -12px rgb(0 0 0 / 65%)`): any surface laid over the page.
- **Live frame** (`box-shadow: inset 0 0 0 2px` brass fill): the frame on anything that holds real money.
- **Focus ring** (`2px` cobalt outline, `2px` offset; inputs draw it as a box-shadow with a gap in the page colour): keyboard focus only.

### Named Rules
**The Flat Ledger Rule.** Sections, tables and strips never carry a shadow. If it does not sit over something, it is flat.

## Shapes

Square structure, gently rounded objects. Sections, tables, strips and the tape are square and bounded by rules. Objects a person handles are rounded on one ladder: stamps 3px, tags and checkboxes 4px, buttons, inputs and selects 6px, sheets, menus, dialogs, callouts, bands and tickets 10px, chips, filter pills, status pills, switches and count badges fully round. Dashed edges carry meaning: a dashed stamp is paper, a dashed ticket head separates kind from lines, a dashed button edge is disabled.

## Components

### Buttons
Quiet and certain: secondary by default, one cobalt primary per view.
- **Shape:** gently rounded (6px), 36px tall (32 compact in rows, 44 on phones and touch), labels never wrap.
- **Primary:** cobalt fill, white label, semibold. Hover mixes 12% ink into the cobalt.
- **Secondary:** raised sheet with a hairline edge that darkens to the field edge on hover; presses down 1px.
- **Ghost:** no fill, secondary ink; a sunk wash on hover. On phones in the header grid it gains a hairline.
- **Danger:** outlined red; filled red inside a dialog or as the confirm step.
- **Live:** brass fill with dark brass ink. Only for confirming a move of real money.
- **Disabled:** faded to half and dashed.

### Chips and Tags
- **Filter pill:** fully round, 32px (44 on phones), hairline edge, label plus a mono muted count. The picked one fills with ink and the page colour.
- **Ticker tag:** a 22px outlined mono tag with 4px corners.
- **Status pill:** a 22px fully round pill in its tone's soft colour with a small drawn glyph (lamp, receipt, working, alarm) so state never rests on colour alone.

### Cards / Containers
There are no cards. The only boxes are:
- **Sheet** (raised, 10px, hairline, 20px padding): dialogs, menus, forms edited in place.
- **Callout** (sunk, 10px, 16px padding, 68ch measure): a plain explanation. With a warn or loss tone it tints and gains a 45% hairline in that tone all the way round.
- **Band** (cobalt soft, cobalt line, 10px): a one-time prompt or setup step.

### Inputs / Fields
- **Style:** 40px (44 and 16px text on phones), raised fill, 6px corners, field-edge stroke at 3:1.
- **Focus:** the edge turns cobalt with a 2px cobalt ring set off by a 2px gap in the page colour.
- **Error:** red edge, and a red message below led by a small round "!" mark. Disabled fields sit on the sunk well.
- **Labels** above in secondary ink at 550, hints below in muted ink.

### Navigation
- **Chrome bar:** ink in both themes. The brand (the Ticket alone below desktop, the lockup from desktop), workspace menu, workspace tabs with a cobalt underline on the current one (scrolling with arrow buttons on overflow), search (full field from 1440), bell, theme, account.
- **Session rail:** portfolio picker with its mode stamp, the session phase, the day spine with open, now and close (desktop), the next trading run countdown and Stop trading. A halt turns the rail red and adds the halt band. Stop trading is always in full view: the chips give way first, then the portfolio's name. Pages never draw their own session or halt strip.
- **Workspaces (2026-12-05):** Trade (Today, Orders, Journal), Markets (Charts, Lists, Calendar, Screener, Options), Strategies (Strategies, Build, Lab, Universes, Model versions, Assistant), Portfolio (Overview, Going live, Stop and resume), System for admins, and Account in the avatar menu only. A nav item lists the old addresses it holds (`also`); the longest match marks the tab.
- **Something new to read:** an 8px cobalt dot (`.unseen-dot`) on the avatar, on the phone's More and beside What's new, while there are notes the person has not seen. Always with hidden words beside it. It clears when the page opens, and it is the only sign: no toast, no push, no pop-up.
- **Scheduler stopped:** when no scheduler is alive the rail shows the orange "Scheduler stopped: no run will fire" chip (`chrome-warn`) instead of the countdown, and Health's verdict names the run that will not fire. Orange, never brass and never red.
- **Phones:** a 52px bar, a 64px bottom nav (Today, Orders with the waiting-tickets badge, Strategies, Portfolio, More), and a two-row rail: picker plus red Stop, then one quiet status line. More is the site map, one group per workspace.

### Brand: The Ticket (signature)
Owner decision, 2026-12-05. An order-ticket stub with two side notches and the rising line (`M7.5 20 12.5 15 16.5 18.5 24.5 11` on a 32 grid) cut clean through it. Cobalt (`--mark`: #2a3ee0 on light, #4f61ff on dark) and #4f61ff on ink (`--brand`), never brass. `<app-brand-mark>` draws it: `still` is the full Ticket, `line` the rising line alone (the empty-state mark), `loading` the line drawing itself, `broken` the line with its end dropping, in loss red. `<app-brand-lockup>` adds the wordmark: "Stonks" in Archivo Expanded 800 as outlines, the t crossbar notched like the ticket, used in the chrome bar (from desktop), sign-in and the landing page. The favicon is its own 16px drawing with a dark-scheme colour switch; the PWA icons are the Ticket on an ink tile (`web/scripts/brand-icons.py`).

### Mode Stamp (signature)
The text stamp that tells paper from real money. Mono capitals, 3px corners. PAPER (and BROKER PAPER) is dashed in secondary ink; LIVE is solid brass; READ ONLY is solid and muted. The `sm` size for table rows keeps the 11px type and tightens the box (1px 4px). Used for every broker, portfolio and ticket mode, never a pill.

### Order Ticket (signature)
Every money confirmation is an order ticket: a sunk 10px box with a head row (kind, side tag and ticker on the left, the mode stamp at the right) over a dashed rule, then label and value lines with mono values. A live ticket gets a 2px brass border and confirms with the live button. The landing sign-in is the same ticket idea: a raised sheet with an ink edge. It moves no money, so it carries the neutral Sign in stamp (muted ink), never PAPER, LIVE or brass.

### Side Tag (signature)
An 18px mono letter tag with 4px corners: B for buy, S for sell, with "Buy" or "Sell" for screen readers. B is solid: the buy fill with a white letter (`buy-fill`, `on-buy`). S is outlined: transparent, a 1.5px loss-red border and a red letter. Every surface uses the shared `<app-side-tag>`; never draw a third form.

### Ticker Pill
Every ticker a person can remove carries a tiny x named "Remove <ticker>", with a 44px hit area on touch. No ticker field is plain text: every one is the shared `<app-ticker-input>` (one ticker with `[single]="true"`), whose list action reads "Add a list or index". Read-only ticker labels and links have no x.

### Tape
The time-ordered row list of a trading day: mono time, event, side tag and ticker tag, mono quantity and price, a muted detail. Rows are hairline separated; a halt row is the one deep red band. On the landing page the sample day replays once on one clock: the strip's Now marker steps to each row's time and pauses while it prints with a short cobalt flash (the halt holds longer, in red, and the session turns red for it), then climbs to Now; "Replay the day" runs it again. Reading a row (hover, focus or tap) opens a second line on what Stonks did then, and Now steps to that time. Reduced motion shows the day settled.

**Order flow (landing background).** A plain WebGL 2 layer behind the hero (two small programs, no library), loaded after first paint on /landing only (`pages/landing/order-flow/`). Its shaders link in the background and the canvas fades in over 320 ms once they have; until then the SVG still frame shows. Fine ink and grey square points drift in from the right, wait beside the rising line, step onto it in cobalt and print out. The line replays the sample day on the strip's time axis, and a caption under the lead names it ("Replay of a sample day" with the sample's own time). The strip above it is real: the US session from the exchange calendar and the time now, in the visitor's zone (`pages/landing/market-clock.ts`, `GET /api/schedule/market`). The flow holds during the halt and keeps cycling after the day has printed, as the chosen mock does, for as long as the hero is visible. No glow, bloom or trails; cobalt only on the line. Inside the headline, lead and ticket boxes no pixel is more than 7.5% ink, so text keeps AA at every frame. It pauses when hidden or offscreen, caps the pixel ratio at 2 (lower on phones) and the frame rate at 60, steps quality down when frames run under 50 fps (and settles to the line alone if even 30 fps fails) and back up after steady good frames, draws one still frame under reduced motion, and without WebGL the same line shows as an SVG still frame. Lab, Paper and Live draw in with scroll where the browser supports scroll timelines; text never fades.

### Headline Figure and Summary Strip
The page's headline figure is 52px Archivo Condensed on split-flap board cells (`<app-flap-figure>`): one cell per digit, light on paper and dark on the ink chrome, with a hairline across the middle. Separators sit between cells; the currency, sign or percent is one small untracked label ("US$" stays one word) set flush with the top of the cells. Cents are smaller cells in the same ink, in brass text only when live. A changed digit flips: the top half folds down in 90ms, the new half lands in 90ms, 25ms apart left to right; the first figure prints in from blank cells; reduced motion crossfades in 120ms. Screen readers hear the figure once. It leads a summary strip of stat cells under the ink rule. Board cells are for headline figures only (the featured stat tile, Today's and Overview's value, the Going live allocation, Health's counts) and the landing: never in a table, a list or the tape.

### Usual-day Gauge
How big a move is for this one instrument (`pages/home/moves-section.ts`, `moveGauge()`). The unit is its own usual day, never a percent: a sunk lane between two hairlines is one usual day each way, and it stands at the same place in every row, so down a list the lanes read as one column. A 6px bar runs from the middle in gain or loss ink. Past four usual days the bar is cut near its end, like an axis with a break. The words beside it carry the same fact ("3.5 times its usual day"), so colour and length are never the only signal. No gauge without enough days to compare.

### Empty State (signature)
Nothing to show yet reads as blank board rows waiting for the first print: the Ticket's rising line leads two rows of split-flap cells, four then a gap then six, each printing a faint "-" in the hair colour (one row when `compact`, the line in gain green for all-clear news), then the title in Archivo Expanded 800 at 17px, one sentence and one action. Never an icon or a cartoon.

### Check List and Status Model
Every list of checks uses `<app-check-list>` over `shared/check-status`: each check is passed, failed or not run. The title leads with the pill inline. One sentence sums the list everywhere ("All 12 checks passed", "10 passed, 2 not run yet"), and "All good" shows only when every check ran and passed.

### Evidence Rung
The Library groups its entries under rungs, best first. A rung head is five 8px squares in a row, filled in ink up to the rung reached and hairline for the rest, then its name in Archivo and one ink-2 sentence on what it means. The squares are never cobalt, brass or green: a level is evidence, not an action, real money or a gain, and the name carries the meaning for a screen reader. Entries are rows split by hairlines, never cards. No return stands on a row. Fell short of its test takes the orange warning tone in words.

### Paper Tape
How far a paper run has come, as a strip that prints one cell per trading day (`option-run.ts` on the Options page). Every day it needs is a cell from the start: empty cells are sunk with a hairline edge, a day that counted is solid ink, and the newest one is cobalt. The strip is 20px high, at most 36rem wide and shrinks to its column, with 3px between cells. It never moves on its own and is never brass, because paper is not real money. The PAPER stamp stands in the title above it, the count stands in words in the check list below it, and a screen reader hears the strip once as one sentence. A day that did not count leaves no cell: a line of text says how many and why.

### Resume Ticket
`<app-resume-sheet>` is the one ticket for resuming a kill switch (`resume`) and clearing a breaker (`clear`), from the red bar for every role and from Stop and resume. A paper resume goes in one tap with the reason filled in. A live book gets the LIVE stamp, the 2px brass frame and the brass button, never red, and asks for a reason, the typed words RESUME TRADING and the resume checks above them. A stale code is asked inside the ticket, which sends itself at the sixth digit. A clear asks for a reason only. From the red bar it also links "See all halts".

### Block and Step List
A block of a strategy (`<app-flow-steps>` rows and `<app-flow-map>` blocks) is a raised sheet with a hairline edge, no shadow and the 10px corner. Its name in Archivo semibold, one plain sentence of what it does under it in ink-2, and its state at the right as a word and a 12px glyph: Ready a filled dot in gain green, Needs setup an open ring in cobalt, Not used a dashed ring, Check this an amber triangle, Failed a red cross. Off a bar, on the same greyed ground as Not used. Check this never looks like Failed. Cobalt marks only the block whose settings are open: its whole edge in cobalt on a soft cobalt ground, never a bar down one side. A block that does not reach Holdings is greyed on the sunk ground. Never brass: nothing here is real money. The lanes (Choose from, Measure, Decide, How much, Holdings) are numbered circles on one hairline spine down the list, not cards, and conditions inside a block nest with a 2px rule and an indent, never a box in a box. A step that is off says so in its settings with one button back, and Switch it off stands beside Remove only for a step the strategy works without. An open connection offers the blocks that fit it as compact buttons under its field, the likeliest first. The How much block carries one select, How to split the money, which turns it into another way to size without moving it, and under the day's values the share each held stock takes, its name in ink-2 and its share in the mono figures, in columns that wrap. Settings open beside the list from 1100px and in a sheet below it. The Add list opens in place under the lane's Add button, on the sunk ground, grouped by question in sentence case. Undo and Redo sit in the page header; below 1100px the test button is fixed at the bottom. From 1100px a strategy opens on the map, with Map and Steps as a segmented choice above it: the five lanes run left to right as ruled columns on the sunk ground, each headed by its numbered circle, name and one line of what it is for. Every block on the map is the same size (its name clamps at two lines, its sentence at two, and its state stands at its foot), so the layout is worked out from the strategy alone and nothing overlaps; a lane wraps into another column after 8 blocks. Connections are hairlines in the control grey under the blocks, meeting a block's left edge at evenly spread points, and one that passes over a column runs along a track above the blocks. The open block, and the block under the pointer or the focus, light their connections in cobalt and dim the rest. Each lane ends in one dashed Add button in cobalt type; its list or the fitting rules open beside the map, where the settings open.

A suggestion from the assistant (`/studio/suggestion/<id>`) is that same map, for reading, with what would change marked on the blocks: a glyph and a word in ink (Added, Changed, Removed) on a block with a cobalt edge and soft cobalt ground. A removed block takes a dashed edge on the sunk ground and a struck name, never loss red, because nothing is lost yet. The blocks that stay as they are step back to the muted ink and stay readable. Before and After is a segmented choice above the map, and the changes stand beside it as plain sentences that light their block. The answer bar stays at the bottom on every width with Turn down as a quiet button and Accept as the one cobalt button. A strategy with a waiting suggestion says so in one band above its blocks. A copy from another member opens on a page of facts with one button, and its count of tests is a mono figure like every other.

**Connecting on the map.** Every block that gives something has a dot in the middle of its right edge: a 7px ring in the control grey in a 44 px target, a 14px cobalt disc for the block under the pointer, in focus or open. Pulling it draws one cobalt line, the only thing on the map that moves, and a small cobalt ticket travels with the pointer with the block's name and its value on the day shown in Martian Mono. A block that takes the connection turns into its places: its name on top, then one row per place on the soft cobalt ground, solid cobalt under the pointer or the focus, saying what the place reads today when the connection would take its place. Everything else steps back to the sunk ground with muted words, never by opacity, and its state and the Add buttons leave until the drag ends. Pressing the dot, or C on the block, opens the same places for single taps and the arrow keys. The left end of a connection has a cobalt ring to pull it off by. A block carried from the Add list puts a dashed cobalt frame around its own lane, solid once it is over it.

**The row above the map** (`<app-map-tools>`) is one 44 px line: Find a block, All blocks, the overview, the size and Fit. The overview is a 40px strip of the whole strategy with a cobalt frame on the part in view. It stands in the row so it never covers a block, and hides while nothing is out of view. While a connection is made, the row says in one sentence what to do and offers Cancel at the same height, so the map never jumps.

### Money against Risk
The ledger of What moves together (`<app-risk-ledger>`). The names stand on the left. The share of the money grows left in the control grey and the share of the risk grows right in ink from one spine, on one scale, so a holding that carries more than its money shows at once. Bars are 12px and flat, 5px for the holdings of a group. Every bar has its figure in mono. A negative share is an outlined bar with "Takes risk away" in words. Names that act like one stand under a semibold line with their sum. Cash is a line with money and no risk. Names without a figure close the list, each with its reason, never a zero. On phones the money amount stands on the first line across from the name and the two bars stack, both from the left on the same scale. Never brass, red or green: risk is not a loss.

### Likeness Stair
How alike each two names move (`<app-alike-grid>`): the lower triangle only, with the names as its steps. Names that move alike stand side by side, and a 2px ink outline follows the stair round each group that acts like one. A cell is 48 by 34px, carries its figure and sits on one of five ink tints (4, 11, 21, 34 and 80%). Violet tints mark names that move opposite ways. The open cell has a cobalt edge. A readout above it says the two names, the figure, the word and the range, on a line from opposite to the same (`<app-alike-line>`). Arrow keys move in it. On phones the list of the closest and the least alike pairs takes its place.

### Day View and Why
The values strip (`<app-values-strip>`) stands between the control row and the strategy, so the map, the steps or the sentences start as high on the page as they can. Its first row is the stock with Add a stock beside it, then the day with its two 44 px steps, which take a row of their own on a phone. Its second row is the counts and what happened to the stock in a few words, with See why as a cobalt link. While newer values are on their way, "Updating the values for your change" takes the place of those words, so the row keeps its height and nothing under it moves.

`<app-flow-day>` sits under the strategy, and See why goes to it. It is a tape, not a card: a hairline under it, the title in Archivo bold. The price of the stock shown is one ink line that stops at the chosen day. Along its foot, on a hairline, ink marks stand on the days the buy rule said yes, days in a row as one bar, and one short line under the dates says how many. They are the same marks as on a limit's chart, so Signal before and Next signal have something to jump between. "Show what happened next" adds the later prices as a muted dashed line, with a hairline in cobalt at the day, because the day is the current position. Under it a slider over the days, a 2px hairline with a 20px cobalt thumb that stands right under the day, and Signal before and Next signal as compact 44 px buttons. The decision is one sentence in Archivo semibold at most 70 characters a line, then the path as an ordered list of rows split by hairlines: the block's short name, what it said in small ink-2 type, and its sentence. The first block that said no wears the orange warning tone all round, never red and never brass. While they are on, "Show what happened next" and "Light the path on the map" stand on an ink ground, as a pressed chip does. A row opens its block, and a step of a tested rule that is gone from the strategy is a plain row that says so. "Light the path on the map" lights the same blocks on the map and the steps with an ink-2 edge and steps the rest back to the sunk ground with a hairline edge, never by opacity, so their words keep their contrast, and their connections light in cobalt. In words mutes the sentences off the path and tones the first one that said no. What a block says stands after its sentence on its own small sunk ground with the tag corner, so a No is never read as part of the prose. A block that stopped every stock is a warning note with one action, Open this step. Figures in the axis are Martian Mono.

`<app-final-check>` is the one tape that can be opened once. The practice years are paper with an ink rule, the months kept back are hatched behind a seal, and opening wipes the hatching away from the seal to the right (no motion with reduced motion). The answer stands above the figures in Archivo bold, and each figure stands under its own stretch in mono. It takes no brass, because it is never real money, and no green or red band: a worse answer uses the warning tone in words.

`<app-version-compare>` and `<app-draft-export>` open in place, under the row or button that asked for them, never as a dialog. The comparison says the changes as a plain list, then the two results in one ruled table with mono figures. The export lists what goes along before it saves the file.

**The limit line** (`<app-limit-line>`) is the condition's limit on the chart of what it reads: the values as one ink line, the highest and the lowest of them in muted Martian Mono on the left, level with where they are drawn, the limit as a dashed cobalt line with its figure on a cobalt tag, a faint cobalt tint on the side that says yes, and the days that pass as ink marks along the foot. A 44 px minus and plus stand under it, then how often it is true and how many stocks say yes. The line follows every tap at once, and only the count steps back to muted while a newer one is worked out. In the settings sheet of a phone the limit in use is pinned to the top while the conditions scroll, and the sheet ends above the keyboard, where the chart shrinks to 64 px.
**Let the lab try** (`<app-try-range>`) closes a block's settings, under the same ruled group title as Conditions and Settings. Each number the lab may try is one row split by hairlines: its words in ink, its value now in muted type, and one compact button, Try a range. A row with a range gains From and To, two 6rem fields in Martian Mono on a line of their own with the unit after them, and the button turns into a ghost Stop trying. The foot counts the ranges in use, 3 at most, and with all three in use the other buttons are off and the foot says why. No slider and no colour: it is a plan for a test, not a value of the strategy, and the block's sentence says it in every view.

**A note on a block** is the sentence a list of names carries when it was chosen knowing what happened later, with its date. It is orange warning type in the steps, under the sentence in the words, and in place of the sentence on the map, where a block has room for one. In the settings it is a warning callout.

**Rules of a strategy** (`<app-strategy-rules>`, the Rules tab of a strategy made of rules) draws the same map, steps and words with no Add button and no field. The block picked is read out in full under the map, on a hairline.

### Script File
`<app-tradingview-script>` hands a strategy over as a file. It stands under Ship and on the strategy's page as a plain section with one secondary button, Make the script, because the cobalt primary of the view belongs to Put on trial. Once made, the file is one line, its name in Martian Mono and which rules it holds beside it in ink-2, with Download and Copy under it. What the script leaves out and what differs follow at once as two hairline lists, side by side from 768px and never folded away, so nobody takes the file without passing them. The script itself is folded under Read the script: mono on the sunk ground, the comments in muted ink so the rules stand out, scrolling inside its own box. A strategy that cannot become a script gets one warning callout with the reasons and no buttons. TradingView is a word here, never a logo.

### Toasts
`success`, `info` and `error` take one optional action (a label plus a link or a function, such as "View halts", "Undo", "Reload"). A toast with an action stays at least 10 seconds. A small leading icon marks the tone, never a bar down one side.

### Terminal (`stonks chat`, `stonks ask`)
The Ticket and the Tape in a window of letters. The answer scrolls by like a tape and the terminal keeps it: no full-screen frame, no panes, no logo. The colors are the reader's own sixteen, so light and dark follow their theme. Cobalt becomes bright blue (your prompt mark, what Stonks does now, links and numbers to pick), brass becomes yellow and stands for LIVE alone, loss red marks a failed step or a refusal, grey is everything beside the answer. Weight carries titles and what you typed. Each state is a word first, so `NO_COLOR` loses nothing.

- One empty row between blocks. Steps stand together, one short row each, and a reply stands right under its command.
- A suggested order is the one box: what and the mode stamp over a rule, then its terms in the words of the console's ticket, at most 56 cells wide, the whole edge yellow for LIVE and grey for PAPER. The old Windows console gets `+`, `-` and `|`. Under it: "Not placed. Decide in the console:" and the address.
- An address is never broken over two rows. In a narrow window it takes its own row.
- Text runs to 100 cells at most. Numbers in a table align right.
- Live rows sit above the prompt: the row being written, what runs with its seconds, what waits in the queue. One grey row at the bottom names the chat's portfolio with its stamp, the chat, its model and its skill. The stamp comes first, so a narrow window never cuts it, and only LIVE is yellow there.
- Nothing animates but the seconds and the text itself. No spinner, no emoji.

## Do's and Don'ts

### Do:
- **Do** read tokens only: no raw hex, pixel font sizes, shadows or z-index values in a page. `npm run lint` fails on one. A ring or a line drawn as a box-shadow with no blur, in a token colour, is a border and passes.
- **Do** set every price, quantity, percent, time and countdown in Martian Mono with tabular digits.
- **Do** set every ticker with the shared `.ticker` class, and keep words (headers, "1h ago", "2 of 3 done") in Archivo with tabular figures.
- **Do** open every section with a title on a 2px ink rule and separate rows with 1px hairlines.
- **Do** mark money mode with the mode stamp: dashed PAPER, solid brass LIVE, muted READ ONLY.
- **Do** style every money confirmation as an order ticket, with the brass live button only for real money.
- **Do** give every target 44px on phones and touch, and keep every action reachable without hover.
- **Do** use one primary button per view, then secondary, then ghost.
- **Do** tint a warning or error note with a hairline in its tone all the way round.
- **Do** keep motion between 150 and 320ms on the shared ease, animating opacity and transform only, and zero it under reduced motion.

### Don't:
- **Don't** use brass for anything but real money: no brass for paper, research, warnings, charts or decoration.
- **Don't** use cards as page structure or nest one box inside another.
- **Don't** put a bar down one side of a box; tone the whole edge instead.
- **Don't** put an eyebrow or kicker above a heading.
- **Don't** use uppercase outside stamps.
- **Don't** put a shadow on a section, table or strip.
- **Don't** use gradient text.
- **Don't** open a modal for a task that needs no protected focus; disclose inline.
- **Don't** let anything scroll the page sideways on a phone.
- **Don't** draw a page's own session or halt strip; the shell's rail owns it.
- **Don't** use em dashes in copy.
