import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  InjectionToken,
  computed,
  effect,
  inject,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { MarketSessionsView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { ServerClockService } from '../../core/http/server-clock';
import { exchangeTime, formatTime, formatWeekday } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { StopTradingService } from '../../core/halts/stop-trading.service';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { jobLabel, nextTradingRun } from '../../core/schedule/job-labels';
import { DaySpine, daySpine } from './day-spine';
import { KillSheet } from './kill-sheet';
import { StopTradingVisibility } from '../../shell/stop-visibility';
import { PortfolioPicker } from './portfolio-picker';
import { StripHaltActions } from './strip-halt-actions';
import { LiveRegion, type Politeness } from '../live-region/live-region';

/** How often the rail re-reads the schedule (the countdown ticks every second). */
export const SCHEDULE_POLL_MS = new InjectionToken<number>('SCHEDULE_POLL_MS', {
  providedIn: 'root',
  factory: () => 5 * 60_000,
});

export { nextJob } from '../../core/schedule/job-labels';

/** After-hours trading runs four hours past the close. */
const POST_MS = 4 * 3_600_000;

/** "2h 05m", "4m 09s", "12s", "now". */
export function countdown(ms: number): string {
  if (ms <= 0) return t('now');
  const s = Math.floor(ms / 1000);
  const d = Math.floor(s / 86_400);
  const h = Math.floor((s % 86_400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const two = (n: number) => String(n).padStart(2, '0');
  if (d) return t('{d}d {h}h', { d, h });
  if (h) return t('{h}h {m}m', { h, m: two(m) });
  if (m) return t('{m}m {s}s', { m, s: two(sec) });
  return t('{s}s', { s: sec });
}

/** Where the trading day stands, for the rail. */
export interface SessionPhase {
  phase: 'pre' | 'open' | 'post' | 'closed';
  /** "Pre-market", "Market open", "After hours", "Market closed". */
  label: string;
  /** What happens next and when: "Opens", "Closes", with its time. */
  event: string;
  at: string;
  /** The same moment in the exchange's zone, for the tooltip (REQ-UX-DS-7). */
  atExchange: string | null;
  /** Milliseconds until that event. */
  inMs: number;
  /** Today's session, or null on a day without one. */
  track: {
    preOpen: string;
    open: string;
    close: string;
    /** 0..1 from pre-open to close; where the open mark and "now" sit. */
    openAt: number;
    now: number;
  } | null;
}

/** The phase of the trading day at `now`, from the schedule's market sessions. */
export function sessionPhase(market: MarketSessionsView, now: number): SessionPhase {
  const today = market.today;
  const day = today
    ? {
        pre: Date.parse(today.pre_open),
        open: Date.parse(today.open),
        close: Date.parse(today.close),
      }
    : null;
  const track =
    today && day && day.close > day.pre
      ? {
          preOpen: formatTime(today.pre_open),
          open: formatTime(today.open),
          close: formatTime(today.close),
          openAt: (day.open - day.pre) / (day.close - day.pre),
          now: Math.min(1, Math.max(0, (now - day.pre) / (day.close - day.pre))),
        }
      : null;
  const nextOpen = (phase: 'closed' | 'post', label: string): SessionPhase => {
    const future = day && now < day.open ? today! : market.next;
    const openAt = Date.parse(future.open);
    const sameDay = day && now < day.open;
    return {
      phase,
      label,
      event: msg('Opens'),
      at: sameDay
        ? formatTime(future.open)
        : `${formatWeekday(future.open)} ${formatTime(future.open)}`,
      atExchange: exchangeTime(future.open, market.time_zone),
      inMs: openAt - now,
      track,
    };
  };
  if (day && now >= day.close && now < day.close + POST_MS) {
    return nextOpen('post', msg('After hours'));
  }
  if (!day || now >= day.close) return nextOpen('closed', msg('Market closed'));
  if (now >= day.open) {
    return {
      phase: 'open',
      label: msg('Market open'),
      event: msg('Closes'),
      at: formatTime(today!.close),
      atExchange: exchangeTime(today!.close, market.time_zone),
      inMs: day.close - now,
      track,
    };
  }
  if (now >= day.pre) {
    return {
      phase: 'pre',
      label: msg('Pre-market'),
      event: msg('Opens'),
      at: formatTime(today!.open),
      atExchange: exchangeTime(today!.open, market.time_zone),
      inMs: day.open - now,
      track,
    };
  }
  return nextOpen('closed', msg('Market closed'));
}

/** What the rail says to a screen reader, compared between two readings. */
export interface StripState {
  /** The portfolio on screen: another one is a new baseline, not news. */
  book: string | null;
  /** The halt's title and text, or null while nothing is halted. */
  halt: string | null;
  /** The halt state could not be read. */
  unknown: boolean;
  /** "Market open": the phase's name, never its ticking times. */
  phase: string | null;
}

/**
 * What changed between two readings of the rail, for the live region, or
 * null. A new halt is said at once, everything else politely. The first
 * reading (`before` null) is the baseline and says nothing, and so are the
 * first reading for another portfolio and a phase that only now loaded (REQ-UX-A11Y-12, REQ-QUAL-A11Y-6).
 */
export function stripAnnouncement(
  before: StripState | null,
  after: StripState,
): { text: string; how: Politeness } | null {
  if (!before || before.book !== after.book) return null;
  if (after.halt && after.halt !== before.halt) return { text: after.halt, how: 'assertive' };
  if (!after.halt && before.halt) return { text: t('Trading resumed'), how: 'polite' };
  if (after.unknown && !before.unknown) return { text: t('Halt state unknown'), how: 'polite' };
  if (after.phase && before.phase && after.phase !== before.phase) {
    return { text: after.phase, how: 'polite' };
  }
  return null;
}

/** "16:45" for today, "Mon 16:45" for another day. */
function runTime(iso: string, now: number): string {
  const sameDay =
    Math.abs(Date.parse(iso) - now) < 86_400_000 &&
    formatWeekday(iso) === formatWeekday(new Date(now).toISOString());
  return sameDay ? formatTime(iso) : `${formatWeekday(iso)} ${formatTime(iso)}`;
}

/**
 * The session rail under the chrome bar, on every page: the portfolio
 * switcher with its PAPER or LIVE stamp, the market session chip (closed,
 * pre-market, open, after hours, halted), the day spine over the local day
 * (desktop), the next trading run with a live countdown (UX-08) and Stop
 * trading (UX-01): one tap opens the kill switch sheet, with a brass ring
 * when the shown portfolio trades real money. While trading is halted the
 * rail turns red and a halt band under it says why, with Resume.
 */
@Component({
  selector: 'app-session-strip',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, PortfolioPicker, KillSheet, StripHaltActions, DaySpine, TranslatePipe],
  template: `
    @let halt = halted();
    @let day = phase();
    <!-- Not a live region: the clock ticks every second. State changes are
         said once through the shell's live region (REQ-UX-A11Y-12). -->
    <div>
      @if (
        halt ||
        unknown() ||
        othersText() ||
        next() ||
        noRun() ||
        stopped() ||
        day ||
        holding() ||
        portfolios.options().length ||
        canKill()
      ) {
        <div class="strip" [attr.data-tone]="halt?.tone ?? (unknown() ? 'unknown' : 'calm')">
          <div class="rail" [class.two-lines]="!portfolios.noBook()">
            @if (portfolios.options().length) {
              <span class="pick"><app-portfolio-picker /></span>
            } @else if (!portfolios.noBook()) {
              <!-- Holds the picker's place until the list is read. -->
              <span class="pick hold" aria-hidden="true"></span>
            }
            @if (halt && narrow()) {
              <!-- Below 640px the halt folds into the rail: this status line and Resume. -->
              <p class="halt-line" [class.told]="receipt()">
                @if (receipt(); as r) {
                  <strong>{{ r }}</strong>
                } @else {
                  <strong>{{ halt.title }}</strong> <span>{{ haltShort() }}</span>
                }
              </p>
            } @else if (day) {
              <p
                class="rail-chip phase"
                [attr.data-phase]="halt ? 'halted' : day.phase"
                [attr.data-day]="day.phase"
                [attr.title]="phaseTitle(day)"
              >
                <span class="glyph" aria-hidden="true"></span>
                @if (halt) {
                  <span class="phase-label">{{ 'Halted' | t }}</span>
                  <span class="meta phase-day">{{ day.label | t }}</span>
                } @else {
                  <span class="phase-label">{{ day.label | t }}</span>
                }
                <span class="meta phase-event">
                  {{ day.event | t }} <span class="num">{{ day.at }}</span>
                </span>
              </p>
            } @else if (holding()) {
              <!-- Holds the phase's place until the schedule is read, so pages do not jump. -->
              <p class="rail-chip phase hold" aria-hidden="true">
                <span class="glyph"></span><span class="phase-label">{{ 'Market' | t }}</span>
                <span class="meta">{{ 'Opens' | t }} <span class="num">00:00</span></span>
              </p>
            }
            @if (spine(); as s) {
              <app-day-spine class="spine" [spine]="s" [halted]="!!halt" />
            } @else {
              <span class="gap"></span>
            }
            @if (halt && narrow()) {
              <!-- Folded halt: the next run waits on Today and Stop and resume. -->
            } @else if (stopped()) {
              <!-- No scheduler alive: never a countdown the server cannot keep (F5).
                   Admins only: they can start it; Today tells everyone else (ux-ease). -->
              @if (isAdmin()) {
                <a
                  class="rail-chip next stopped"
                  routerLink="/ops/schedule"
                  [attr.aria-label]="'Scheduler stopped: no run will fire. Open the schedule.' | t"
                  [attr.title]="'Scheduler stopped: no run will fire' | t"
                >
                  <span class="stopped-mark" aria-hidden="true"></span>
                  <span class="job in-full">{{ 'Scheduler stopped: no run will fire' | t }}</span>
                  <span class="job in-short">{{ 'Scheduler stopped' | t }}</span>
                </a>
              }
            } @else if (next(); as n) {
              <a class="rail-chip next" [routerLink]="schedulePath()" [attr.title]="n.title">
                <!-- The name comes from the visible text plus hidden words, never an
                     aria-label (axe label-content-name-mismatch). -->
                <span class="visually-hidden">{{ 'Next:' | t }} </span>
                <span class="job">{{ n.label | t }}</span>
                <span class="visually-hidden"> {{ 'at' | t }} </span>
                <span class="at num meta">{{ n.at }}</span>
                <span class="in" aria-hidden="true">{{ 'in' | t }}</span>
                <span class="clock num" aria-hidden="true">{{ n.in }}</span>
                <span class="visually-hidden">. {{ nextHint() }}</span>
              </a>
            } @else if (noRun()) {
              <a
                class="rail-chip next none"
                [routerLink]="schedulePath()"
                [attr.title]="'No trading run scheduled' | t"
                ><span class="job">{{ 'No trading run scheduled' | t }}</span></a
              >
            } @else if (holding()) {
              <span class="rail-chip next hold" aria-hidden="true">
                <span class="job">{{ 'Trading run' | t }}</span>
                <span class="clock num">0h 00m</span>
              </span>
            }
            @if (unknown(); as u) {
              <!-- A read failed or the browser is offline: never shown as clear (REQ-PORT-UX-12). -->
              <p class="rail-chip unknown" data-tone="warn" [attr.title]="u">
                <span class="unknown-mark" aria-hidden="true"></span
                ><span class="words">{{ u }}</span>
              </p>
            }
            @if (othersText(); as o) {
              <!-- A halt on another portfolio: neutral, never red (ux-ease, Halt scope). -->
              <a class="rail-chip others" [routerLink]="haltsPath()" [attr.title]="o">
                <span class="others-mark" aria-hidden="true"></span
                ><span class="words">{{ o }}</span>
              </a>
            }
            @if (halt && narrow()) {
              <span class="rail-resume">
                @defer (on immediate) {
                  <app-strip-halt-actions />
                }
              </span>
            } @else if (canKill()) {
              @if (!killOn()) {
                <button
                  type="button"
                  class="stop"
                  [class.live]="live()"
                  aria-haspopup="dialog"
                  [attr.aria-label]="'Stop trading' | t"
                  (click)="sheetOpen.set(true)"
                >
                  <span class="stop-mark" aria-hidden="true"></span>
                  <span
                    >{{ 'Stop' | t
                    }}<span class="stop-long" aria-hidden="true"> {{ 'trading' | t }}</span></span
                  >
                </button>
              }
            }
          </div>
          @if (halt && !narrow()) {
            <div class="halt" role="region" [attr.aria-label]="'Trading halted' | t">
              <svg
                class="warn"
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                aria-hidden="true"
              >
                <path d="M8 1.8 15 14H1z" stroke-linejoin="round" />
                <path d="M8 6.2v3.6M8 11.6v.4" stroke-linecap="round" />
              </svg>
              <p class="text">
                <strong>{{ halt.title }}</strong> <span>{{ halt.text }}</span>
                @if (receipt(); as r) {
                  <!-- What the person's own Stop did, in plain words (REQ-UX-SAFE-11). -->
                  <span class="receipt">{{ r }}</span>
                }
              </p>
              <span class="halt-actions">
                <!-- One resume ticket for every role (F85). Loaded only while halted,
                     so the ticket stays out of the first download. -->
                @defer (on immediate) {
                  <app-strip-halt-actions />
                }
              </span>
            </div>
          }
        </div>
      }
    </div>
    @if (canKill()) {
      <!-- Part of the first download, never a lazy chunk: a person who goes
           offline before the page is idle still gets the sheet, with its
           Telegram /kill fallback (REQ-UX-RESIL-2). -->
      <app-kill-sheet [(open)]="sheetOpen" />
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    .strip {
      --stamp-ink: var(--chrome-ink);
      border-top: 1px solid var(--chrome-rule);
      background: var(--chrome);
      color: var(--chrome-ink);
    }
    .strip[data-tone='kill'],
    .strip[data-tone='halt'] {
      border-top-color: var(--halt-rule);
      background: var(--halt-band);
    }
    .rail {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      max-width: var(--content-max);
      min-height: var(--rail-h);
      margin: 0 auto;
      padding: var(--space-1) var(--gutter);
      padding-left: calc(var(--gutter) + env(safe-area-inset-left));
      padding-right: calc(var(--gutter) + env(safe-area-inset-right));
    }
    /*
     * One row that always holds Stop trading in full, in every language: the
     * chips give way first, with an ellipsis and their words in the title,
     * then the portfolio's name down to 4rem. Stop never does (REQ-UX-SHELL-18).
     */
    .pick {
      display: inline-flex;
      flex: 0 1 auto;
    }
    .rail > .rail-chip {
      flex: 0 2 auto;
      min-width: var(--touch-min);
    }
    .rail > .unknown,
    .rail > .others,
    .rail > .stopped {
      flex-shrink: 6;
    }
    .phase-label,
    .job,
    .words {
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .phase-event,
    .in,
    .clock,
    .at {
      flex: none;
    }
    .in-short {
      display: none;
    }
    /* Too narrow for every word beside the day spine: the short ones say it. */
    @include bp.from-tablet {
      @include bp.below-xwide {
        .in-full {
          display: none;
        }
        .in-short {
          display: inline;
        }
      }
      @include bp.below-desktop {
        .phase-event {
          display: none;
        }
        .stop-long {
          display: none;
        }
      }
    }
    .phase {
      margin: 0;
    }
    .glyph {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      border: 1.5px solid var(--chrome-muted);
    }
    .phase[data-phase='open'] .glyph {
      border-color: var(--chrome-up);
      background: var(--chrome-up);
    }
    .phase[data-phase='pre'] .glyph,
    .phase[data-phase='post'] .glyph {
      border-color: var(--chrome-up);
      background: linear-gradient(90deg, var(--chrome-up) 50%, transparent 50%);
    }
    .phase[data-phase='halted'] {
      border-color: var(--halt-rule);
      background: var(--chrome-halted);
    }
    .phase[data-phase='halted'] .glyph {
      border-color: var(--on-halt);
      border-radius: 1px;
      background: var(--on-halt);
    }
    .strip:not([data-tone='calm']) .meta {
      color: var(--on-halt-muted);
    }
    /* Halted: the market's own state stays beside the red word. */
    .phase-day {
      padding-left: var(--space-2);
      border-left: 1px solid var(--halt-rule);
      white-space: nowrap;
    }
    .gap {
      flex: 1 1 auto;
    }
    .hold {
      visibility: hidden;
    }
    .next {
      background: none;
    }
    /* Orange, never brass: the scheduler is stopped, so no run will fire. */
    .next.stopped {
      margin: 0;
      border-color: var(--chrome-warn);
      color: var(--chrome-warn);
      /* Wraps on a phone: the Greek words are wider than 375px. */
      @include bp.phone {
        max-width: 100%;
        height: auto;
        .job {
          white-space: normal;
        }
      }
      font-weight: var(--weight-semibold);
    }
    .stopped-mark {
      flex: none;
      width: 8px;
      height: 8px;
      border-radius: 1px;
      background: currentColor;
    }
    a.next.stopped:hover .job {
      text-decoration: underline;
    }
    .next:hover .job,
    .next.none:hover {
      text-decoration: underline;
    }
    .clock {
      color: var(--chrome-accent);
      font-weight: var(--weight-semibold);
    }
    .strip:not([data-tone='calm']) .clock {
      color: var(--on-halt);
    }
    .strip:not([data-tone='calm']) .in {
      color: var(--on-halt-muted);
    }
    .in {
      color: var(--chrome-muted);
      font-weight: var(--weight-medium);
    }
    /* With the spine on screen the run's time is on it already. */
    @include bp.from-desktop {
      .spine ~ .next .at {
        display: none;
      }
    }

    /* The halt state could not be read: amber, never the calm look. */
    .strip[data-tone='unknown'] {
      border-top-color: var(--chrome-warn);
    }
    .unknown {
      gap: var(--space-1);
      border-color: var(--chrome-warn);
      color: var(--chrome-warn);
      font-weight: var(--weight-semibold);
    }
    .unknown-mark {
      flex: none;
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--chrome-warn);
    }
    .strip[data-tone='kill'] .unknown,
    .strip[data-tone='halt'] .unknown {
      border-color: var(--on-halt);
      color: var(--on-halt);
    }
    .strip[data-tone='kill'] .unknown-mark,
    .strip[data-tone='halt'] .unknown-mark {
      background: var(--on-halt);
    }
    .halt .receipt {
      display: block;
      margin-top: var(--space-1);
      font-weight: var(--weight-semibold);
    }
    /* Halts on other portfolios: a neutral chip, the rail stays calm. */
    .others {
      color: var(--chrome-ink);
      text-decoration: none;
      white-space: nowrap;
    }
    .others:hover {
      text-decoration: underline;
    }
    .others-mark {
      flex: none;
      width: 8px;
      height: 8px;
      border: 1.5px solid currentColor;
      border-radius: 1px;
    }
    /* The folded halt on a narrow phone: one line, the title always shows. */
    .halt-line {
      order: 3;
      flex: 1 1 100%;
      min-width: 0;
      min-height: var(--touch-min);
      margin: 0;
      overflow: hidden;
      color: var(--on-halt);
      font-size: var(--text-md);
      line-height: var(--touch-min);
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    /* What the person's own Stop did may name an order still at a broker: all of it shows. */
    .halt-line.told {
      padding-block: var(--space-2);
      line-height: var(--leading-body);
      white-space: normal;
    }
    .halt-line strong {
      margin-right: 0.35em;
      font-weight: var(--weight-bold);
    }
    .rail-resume {
      order: 2;
      display: inline-flex;
      flex: none;
      margin-left: auto;
      margin-bottom: var(--space-1);
    }

    /* Stop trading: outlined red on the ink, a stop square. Brass ring for real money. */
    .stop {
      display: inline-flex;
      flex: none;
      align-items: center;
      gap: var(--space-2);
      min-height: 34px;
      padding: 0 var(--space-3);
      border: 1px solid var(--chrome-stop-line);
      border-radius: var(--r-ctl);
      background: none;
      color: var(--chrome-stop);
      font: inherit;
      font-size: var(--text-compact);
      font-weight: var(--weight-semibold);
      white-space: nowrap;
      text-decoration: none;
      cursor: pointer;
    }
    .stop:hover {
      background: var(--chrome-stop-hover);
    }
    .stop.live {
      box-shadow:
        0 0 0 2px var(--chrome),
        0 0 0 4px var(--brass-fill);
    }
    .stop-mark {
      width: 9px;
      height: 9px;
      flex: none;
      border-radius: 2px;
      background: currentColor;
    }

    /* The halt band: full width under the rail. */
    .halt {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      max-width: var(--content-max);
      min-height: 44px;
      margin: 0 auto;
      padding: var(--space-2) var(--gutter);
      border-top: 1px solid var(--halt-rule);
      color: var(--on-halt);
      font-size: var(--text-md);
    }
    .warn {
      flex: none;
      width: 16px;
      height: 16px;
    }
    .text {
      flex: 1 1 18rem;
      min-width: 0;
      overflow-wrap: anywhere;
    }
    .text strong {
      margin-right: 0.35em;
      font-weight: var(--weight-bold);
    }
    .halt-actions {
      display: inline-flex;
      gap: var(--space-2);
    }
    @include bp.below-desktop {
      .spine {
        display: none;
      }
    }
    @include bp.from-tablet {
      @include bp.below-desktop {
        /* Greek words are longer: the run chip gives way first, never the
           portfolio, the market or Stop, and the page never scrolls sideways. */
        .pick {
          flex: 0 0 auto;
          max-width: 40%;
        }
        .next {
          flex: 0 1 auto;
          min-width: 0;
        }
        .next .job {
          overflow: hidden;
          text-overflow: ellipsis;
        }
      }
    }
    @include bp.coarse {
      .stop,
      a.rail-chip {
        min-height: var(--touch-min);
      }
      /* The height its 44px controls give it, from the first paint: the page
         under it must not move when they arrive. */
      @include bp.from-tablet {
        .rail {
          min-height: calc(var(--touch-min) + 2 * var(--space-1));
        }
      }
    }
    @media (forced-colors: active) {
      .stop-mark,
      .stopped-mark,
      .unknown-mark {
        background: CanvasText;
        forced-color-adjust: none;
      }
    }
    /*
     * Phones: line 1 the portfolio and a red Stop, line 2 one quiet status
     * line (the session on the left, the next run on the right) as plain
     * text on the ink, not two more boxes. The run link keeps a 44px target.
     */
    @include bp.phone {
      .rail {
        flex-wrap: wrap;
        gap: 0 var(--space-2);
        padding: var(--space-2) var(--space-4) 0;
      }
      /* Both lines stand from the first paint, whatever has been read yet. */
      .rail.two-lines {
        align-content: flex-start;
        min-height: var(--rail-phone-h);
      }
      .rail-chip.phase,
      .rail-chip.next {
        min-height: var(--touch-min);
        padding: 0;
        border: 0;
        background: none;
      }
      .rail-chip.phase[data-phase='halted'] {
        padding: 0 var(--space-2);
        border-radius: var(--r-ctl);
      }
      .rail-chip.next {
        margin-left: auto;
        padding-left: var(--space-2);
      }
      /* Wide enough that only Stop fits beside it: the chips wrap below. */
      .pick {
        order: 1;
        flex: 1 0 calc(100% - 7rem);
        min-width: 0;
        min-height: var(--touch-min);
        margin-bottom: var(--space-1);
      }
      /* No Stop on this rail: the picker takes the line, the chips go below. */
      .rail:not(:has(> .stop, > .rail-resume)) > .pick {
        flex-basis: 100%;
      }
      .stop {
        order: 2;
        min-height: var(--touch-min);
        margin-left: auto;
        margin-bottom: var(--space-1);
      }
      .stop {
        border-color: var(--chrome-stop-line);
        background: var(--chrome-stop-fill);
        color: var(--on-halt);
      }
      .stop-long {
        display: none;
      }
      .phase {
        order: 3;
      }
      .phase-event {
        display: none;
      }
      .gap {
        display: none;
      }
      .next {
        order: 4;
      }
      .next .at {
        display: none;
      }
      .halt {
        padding: var(--space-3) var(--space-4);
      }
      .halt-actions,
      .halt-actions > * {
        width: 100%;
      }
      .others {
        order: 5;
        min-height: var(--touch-min);
        padding: 0;
        border: 0;
        background: none;
      }
    }
  `,
})
export class SessionStrip {
  private readonly halts = inject(HaltStateService);
  private readonly pollMs = inject(SCHEDULE_POLL_MS);
  private readonly session = inject(SessionService);
  protected readonly portfolios = inject(PortfolioContextService);

  private readonly day = inject(TradingDayService);
  private readonly jobs = this.day.jobs;
  private readonly market = this.day.market;
  /** Countdowns count on the server's clock, never a phone's wrong one (REQ-UX-RESIL-10). */
  private readonly clock = inject(ServerClockService);
  private readonly now = signal(this.clock.now());

  protected readonly halted = this.halts.summary;
  protected readonly killOn = this.halts.killOn;
  /** What the person's own Stop trading did, while that halt holds. */
  protected readonly receipt = this.halts.receipt;
  /**
   * "Halt state unknown. Last read 14:02" once a read failed or the browser
   * went offline; null while the state is known or still loading.
   */
  protected readonly unknown = computed(() => {
    if (this.halts.status() !== 'unknown') return null;
    const at = this.halts.readAt();
    return at === null
      ? t('Halt state unknown')
      : t('Halt state unknown. Last read {time}', {
          time: formatTime(new Date(at).toISOString()),
        });
  });
  /** "1 other portfolio stopped": halts that do not cover the picked portfolio. */
  protected readonly othersText = this.halts.othersText;
  /** The folded halt's line: who it covers, without the long sentence. */
  protected readonly haltShort = computed(() => {
    const text = this.halted()?.text ?? '';
    const cut = text.indexOf('. ');
    return cut < 0 ? text : text.slice(0, cut + 1);
  });
  /** Below 640px a halt folds into the rail: no separate banner (ux-ease, flow 1). */
  protected readonly narrow = signal(false);
  /**
   * Traders and admins can stop trading; viewers never see the control. A
   * trader sees it once something trades for them (FR-06).
   */
  protected readonly canKill = inject(StopTradingVisibility).show;
  /** Real money on the shown portfolio: the Stop control wears the brass ring. */
  protected readonly live = this.portfolios.live;
  protected readonly sheetOpen = inject(StopTradingService).open;

  /** The chip's words in full, with what happens next in the exchange's own time. */
  protected phaseTitle(day: SessionPhase): string {
    const next = `${t(day.label)}. ${t(day.event)} ${day.at}`;
    return day.atExchange ? `${next}. ${day.atExchange}` : next;
  }

  protected readonly phase = computed(() => {
    const market = this.market();
    return market ? sessionPhase(market, this.now()) : null;
  });

  /** The next trading run: the countdown that matters to a trader (UX-08). */
  private readonly nextRun = computed(() => nextTradingRun(this.jobs(), this.now()));

  protected readonly next = computed(() => {
    const now = this.now();
    const job = this.nextRun();
    if (!job?.next_run_at) return null;
    const exchange = exchangeTime(job.next_run_at, this.market()?.time_zone);
    const title = [job.trigger_text, exchange].filter(Boolean).join('. ');
    return {
      label: jobLabel(job),
      at: runTime(job.next_run_at, now),
      in: countdown(Date.parse(job.next_run_at) - now),
      title: title || null,
    };
  });

  /** The day spine: the session's hours over the local day, now and the next run. */
  protected readonly spine = computed(() => {
    const market = this.market();
    // A stopped scheduler fires nothing, so the spine marks no run.
    const run = this.stopped() ? null : (this.nextRun()?.next_run_at ?? null);
    return market ? daySpine(market, this.now(), run) : null;
  });

  /** A trading run is scheduled but no scheduler is alive to fire it (F5). */
  protected readonly stopped = this.day.schedulerStopped;
  /** The schedule loaded and holds no trading run: say so plainly. */
  protected readonly noRun = computed(() => this.day.loaded() && !this.next() && !this.stopped());
  /** Signed in and the schedule not read yet: hold the rail's height. */
  protected readonly waiting = computed(() => this.session.canRead() && !this.day.settled());
  /**
   * Also before the console knows who is signed in: the rail has its full
   * height from the first paint, so nothing under it moves (REQ-UX-PAGE-8).
   */
  protected readonly holding = computed(
    () => this.waiting() || this.session.status() === 'unknown',
  );

  /** Traders and admins can stop trading; admins also reach the Halts and Schedule pages. */
  protected readonly isAdmin = computed(() => this.session.isAdmin());

  /** Admins see every halt; everyone else sees their own on Stop and resume. */
  protected readonly haltsPath = computed(() => (this.isAdmin() ? '/ops/halts/all' : '/ops/halts'));

  /** Admins open the schedule; everyone else opens Today, where the next run leads the day (F11). */
  protected readonly schedulePath = computed(() => (this.isAdmin() ? '/ops/schedule' : '/'));

  /** Screen readers get a stable label; the ticking clock is hidden from them. */
  /** Where the next-run chip leads, read out after its visible text. */
  protected readonly nextHint = computed(() =>
    this.isAdmin() ? t('Open the schedule.') : t('Open Today.'),
  );

  constructor() {
    // State changes go to the shell's live region once each; the rail
    // itself is never live, so the countdown is never read (REQ-UX-A11Y-12).
    const live = inject(LiveRegion);
    let last: StripState | null = null;
    effect(() => {
      if (this.halts.status() === 'loading') return;
      const halt = this.halted();
      const day = this.phase();
      const state: StripState = {
        book: this.portfolios.current()?.id ?? null,
        halt: halt ? `${halt.title} ${halt.text}`.trim() : null,
        unknown: this.unknown() !== null,
        phase: day ? t(day.label) : null,
      };
      const said = stripAnnouncement(last, state);
      last = state;
      if (said) untracked(() => live.say(said.text, said.how));
    });
    // Nothing is asked of the API before sign-in (BUG-1).
    effect(() => {
      if (this.session.canRead()) {
        untracked(() => {
          void this.load();
          void this.portfolios.load();
        });
      }
    });
    const narrow = globalThis.matchMedia?.('(max-width: 639.98px)');
    this.narrow.set(narrow?.matches ?? false);
    const onNarrow = (e: MediaQueryListEvent) => this.narrow.set(e.matches);
    narrow?.addEventListener?.('change', onNarrow);
    const ticker = setInterval(() => this.now.set(this.clock.now()), 1000);
    const poll = this.pollMs > 0 ? setInterval(() => void this.load(), this.pollMs) : null;
    inject(DestroyRef).onDestroy(() => {
      narrow?.removeEventListener?.('change', onNarrow);
      clearInterval(ticker);
      if (poll) clearInterval(poll);
    });
  }

  private async load(): Promise<void> {
    if (!this.session.canRead()) return;
    await this.day.load();
  }
}
