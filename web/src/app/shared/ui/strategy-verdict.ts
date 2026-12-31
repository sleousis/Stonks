import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { Verdict, VerdictLevel } from '../strategy-verdict';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { StatusPill } from './status-pill';

/**
 * The receipt a verdict shows: a tick, a triangle or a cross next to its
 * words. On trial shows the status lamp (information, R03).
 */
export const VERDICT_PILL: Readonly<Record<VerdictLevel, 'pass' | 'warn' | 'shadow' | 'fail'>> = {
  worth: 'pass',
  promising: 'warn',
  on_trial: 'shadow',
  not_yet: 'fail',
};

let nextId = 0;

/** Reasons shown before the rest fold under Details. */
export const REASONS_SHOWN = 4;

/**
 * One plain verdict for a strategy (F33): the headline, the reasons in plain
 * sentences, and the quant figures folded under "Details" (projected with a
 * `details` attribute). `compact` draws the pill alone (tables).
 *
 *   <app-strategy-verdict [verdict]="v">
 *     <div details>...check rows...</div>
 *   </app-strategy-verdict>
 *   <app-strategy-verdict compact [verdict]="v" />
 */
@Component({
  selector: 'app-strategy-verdict',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, TranslatePipe],
  host: { '[class.compact]': 'compact()', '[attr.data-level]': 'verdict().level' },
  template: `
    @if (compact()) {
      <app-status-pill [status]="pill()" [label]="verdict().label" />
    } @else {
      <section class="verdict" [attr.aria-labelledby]="id + '-title'">
        <h2 class="verdict-head" [id]="id + '-title'">
          <span class="visually-hidden">{{ heading() | t }}: </span>
          <app-status-pill class="headline" [status]="pill()" [label]="verdict().label" />
        </h2>
        @if (verdict().reasons.length) {
          <ul class="reasons">
            @for (r of firstReasons(); track $index) {
              <li>{{ r | t }}</li>
            }
          </ul>
        }
        @if (details() || moreReasons().length) {
          <details class="details">
            <summary>
              {{ 'Details' | t }}
              @if (moreReasons().length) {
                <span class="more">{{
                  moreReasons().length === 1
                    ? ('(1 more reason)' | t)
                    : ('({count} more reasons)' | t: { count: moreReasons().length })
                }}</span>
              }
            </summary>
            <div class="details-body">
              @if (moreReasons().length) {
                <ul class="reasons">
                  @for (r of moreReasons(); track $index) {
                    <li>{{ r | t }}</li>
                  }
                </ul>
              }
              <ng-content select="[details]" />
            </div>
          </details>
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host(.compact) {
      display: inline-flex;
      max-width: 100%;
    }
    /* The pill keeps its words on one line, centred in the row: its height is
       fixed, so a wrapped verdict would clip. Tables drop columns instead. */
    :host(.compact) app-status-pill {
      align-items: center;
      white-space: nowrap;
    }
    /* The full verdict has no frame of its own: the page puts it in a
       .callout toned by its level (verdictTone). */
    .verdict {
      display: grid;
      gap: var(--space-2);
    }
    .verdict-head {
      margin: 0;
      font-size: var(--text-lg);
    }
    .headline {
      font-size: var(--text-lg);
      font-weight: var(--weight-semibold);
      /* A long verdict wraps on a phone: the pill grows with it. */
      height: auto;
      min-height: 28px;
      padding-block: 3px;
      border-radius: var(--r-sheet);
      line-height: 1.3;
      white-space: normal;
    }
    .reasons {
      display: grid;
      gap: var(--space-1);
      margin: 0;
      padding-left: var(--space-4);
      color: var(--ink-2);
    }
    .details {
      border-top: 1px solid var(--rule);
      padding-top: var(--space-1);
    }
    .details summary {
      display: flex;
      align-items: center;
      min-height: var(--touch-min);
      cursor: pointer;
      font-weight: var(--weight-semibold);
    }
    .details-body {
      display: grid;
      gap: var(--space-2);
      padding-top: var(--space-2);
    }
    .more {
      margin-left: var(--space-1);
      color: var(--muted);
      font-weight: var(--weight-regular);
    }
  `,
})
export class StrategyVerdict {
  readonly verdict = input.required<Verdict>();
  /** The hidden heading read before the verdict ("Verdict"). */
  readonly heading = input(msg('Verdict'));
  /** Show the "Details" fold with the projected `[details]` content. */
  readonly details = input(false, { transform: (v: boolean | '') => v !== false });
  /** The pill alone. */
  readonly compact = input(false, { transform: (v: boolean | '') => v !== false });

  protected readonly id = `verdict-${nextId++}`;
  protected readonly pill = computed(() => VERDICT_PILL[this.verdict().level]);
  /** The most important reasons stay in view; the rest fold under Details. */
  protected readonly firstReasons = computed(() => this.verdict().reasons.slice(0, REASONS_SHOWN));
  protected readonly moreReasons = computed(() => this.verdict().reasons.slice(REASONS_SHOWN));
}
