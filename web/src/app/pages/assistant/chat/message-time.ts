import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';

import { personZone, wordsLocale } from '../../../core/format/format';
import { activeLanguage } from '../../../core/i18n/language';

/**
 * Weekday and month words follow the console language (vocabulary.md):
 * English keeps the given locale, Greek takes the words locale.
 */
function wordsFor(locale: string): string {
  return activeLanguage() === 'en' ? locale : wordsLocale();
}

function fmt(
  ms: number,
  opts: Intl.DateTimeFormatOptions,
  timeZone: string,
  locale: string,
): string {
  try {
    return new Intl.DateTimeFormat(locale, { ...opts, timeZone }).format(ms);
  } catch {
    return new Intl.DateTimeFormat('en-GB', { ...opts, timeZone: 'UTC' }).format(ms);
  }
}

/** "14:02" in the person's zone (CHAT-MSG-7, CHAT-A11Y-12). */
export function shortTime(ms: number, timeZone = personZone(), locale = wordsLocale()): string {
  return fmt(ms, { hour: '2-digit', minute: '2-digit', hour12: false }, timeZone, locale);
}

/** "Fri 5 Dec 2026, 14:02" for hover, focus and tap. */
export function fullDate(ms: number, timeZone = personZone(), locale = wordsLocale()): string {
  return fmt(
    ms,
    {
      weekday: 'short',
      day: 'numeric',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    },
    timeZone,
    wordsFor(locale),
  );
}

/** "5 Dec" or "5 Dec 22:00" for as-of marks and stale lines. */
export function dayMonth(
  ms: number,
  timeZone = personZone(),
  locale = wordsLocale(),
  withTime = false,
): string {
  return fmt(
    ms,
    withTime
      ? { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }
      : { day: 'numeric', month: 'short' },
    timeZone,
    wordsFor(locale),
  );
}

/** The calendar day of an instant in a zone, "2026-12-05". */
export function dayKey(ms: number, timeZone = personZone()): string {
  return fmt(ms, { year: 'numeric', month: '2-digit', day: '2-digit' }, timeZone, 'en-CA');
}

/**
 * A message's time in mono with its full date on hover, focus and tap
 * (CHAT-MSG-7). Server time, so a skewed device clock never shows a wrong
 * time (CHAT-FAIL-23). Outside every live region (CHAT-A11Y-15).
 */
@Component({
  selector: 'app-message-time',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<button
      type="button"
      class="time"
      [attr.aria-label]="full()"
      [attr.aria-expanded]="open()"
      [title]="full()"
      (click)="open.set(!open())"
    >
      <time [attr.datetime]="iso()">{{ short() }}</time>
    </button>
    @if (open()) {
      <span class="full">{{ full() }}</span>
    }`,
  styles: `
    :host {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .time {
      min-height: 24px;
      padding: 0 var(--space-1);
      border: 0;
      border-radius: var(--r-tag);
      background: transparent;
      color: inherit;
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      cursor: pointer;
    }
    .time:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .time {
        min-height: var(--touch-min);
        min-width: var(--touch-min);
      }
    }
    .full {
      font-variant-numeric: tabular-nums;
    }
  `,
})
export class MessageTime {
  readonly at = input.required<number>();
  readonly timeZone = input(personZone());
  /** Unset: the person's own locale, from their account format (CHAT-A11Y-12). */
  readonly locale = input<string | null>(null);
  protected readonly open = signal(false);
  private readonly loc = computed(() => this.locale() ?? wordsLocale());
  protected readonly short = computed(() => shortTime(this.at(), this.timeZone(), this.loc()));
  protected readonly full = computed(() => fullDate(this.at(), this.timeZone(), this.loc()));
  protected readonly iso = computed(() => (this.at() ? new Date(this.at()).toISOString() : ''));
}
