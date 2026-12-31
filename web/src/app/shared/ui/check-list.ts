import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { CHECK_STATE_PILL, type CheckState } from '../check-status';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { AdminDetail } from './admin-detail';
import { StatusPill, type PillTone } from './status-pill';

/** One failure behind a failed check: when, what, and its page when it has one. */
export interface CheckFailure {
  key: string;
  /** When it happened, already formatted. */
  when: string;
  /** What failed and why, in plain words. */
  text: string;
  /** The failure's own page. */
  link?: string | null;
}

/** One row of a check list. */
export interface CheckListItem {
  /** Stable id for tracking. */
  key: string;
  /** What was checked, in plain words. */
  title: string;
  state: CheckState;
  /** What the check found. */
  detail?: string | null;
  /** One line on what the check watches. */
  meaning?: string | null;
  /** The limit it checks against ("Max 4 days"). */
  limit?: string | null;
  /** A failed check's way forward. */
  action?: { label: string; link: string } | null;
  /** Overrides the state's pill word ("Not enough data yet"). */
  label?: string | null;
  /** Overrides the state's tone (a failure that only needs a look soon is warn). */
  tone?: PillTone | null;
  /** A failed check's failures, folded inside its row (F82). */
  failures?: readonly CheckFailure[] | null;
  /** The fold's summary (default "Show the N failures"). */
  failuresLabel?: string | null;
  /** The raw error, folded under "Details for admins" (the API sends it to admins only). */
  adminDetail?: string | null;
}

/**
 * A list of checks on the one status model (F4): title first with the pill
 * inline, so the eye meets what was checked before its outcome (F97), then
 * what it found, then its limit in muted meta. Passed, failed or not run:
 * the pill carries the word, never colour alone. A failed check's failures
 * fold inside its row, so the page lists them once (F82).
 *
 *   <app-check-list label="System checks" [items]="rows()" />
 */
@Component({
  selector: 'app-check-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [AdminDetail, StatusPill, RouterLink, TranslatePipe],
  template: `
    <ul class="check-list" [attr.aria-label]="label() | t">
      @for (c of items(); track c.key) {
        <li
          [attr.data-state]="c.state"
          [attr.data-tone]="c.state === 'failed' ? (c.tone ?? 'negative') : null"
        >
          <p class="head">
            <span class="title">{{ c.title | t }}</span>
            <app-status-pill
              class="pill"
              form="receipt"
              [status]="c.state === 'passed' ? 'pass' : c.state === 'failed' ? 'fail' : 'not_yet'"
              [tone]="c.tone ?? pill[c.state].tone"
              [label]="c.label ?? pill[c.state].label"
            />
          </p>
          @if (c.meaning) {
            <p class="meaning">{{ c.meaning | t }}</p>
          }
          @if (c.detail) {
            <p class="detail">{{ c.detail | t }}</p>
          }
          @if (c.limit) {
            <p class="limit">
              <span class="visually-hidden">{{ 'Limit:' | t }} </span>{{ c.limit | t }}
            </p>
          }
          @if (c.state === 'failed' && c.failures?.length) {
            <details class="failures">
              <summary>
                <span class="disclosure-chev" aria-hidden="true"></span>
                {{
                  c.failuresLabel
                    ? (c.failuresLabel | t)
                    : c.failures!.length === 1
                      ? ('Show the 1 failure' | t)
                      : ('Show the {count} failures' | t: { count: c.failures!.length })
                }}
              </summary>
              <ul>
                @for (f of c.failures; track f.key) {
                  <li>
                    @if (f.link) {
                      <a class="text-link when num" [routerLink]="f.link">{{ f.when }}</a>
                    } @else {
                      <span class="when num">{{ f.when }}</span>
                    }
                    <span class="visually-hidden">, </span><span class="text">{{ f.text }}</span>
                  </li>
                }
              </ul>
            </details>
          }
          <app-admin-detail [text]="c.adminDetail" />
          @if (c.state === 'failed' && c.action; as a) {
            <a class="text-link action" [routerLink]="a.link">{{ a.label | t }}</a>
          }
        </li>
      }
    </ul>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
    }
    .check-list {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      gap: 2px;
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    li:last-child {
      border-bottom: 0;
    }
    /* A failed check: the row tinted in its tone. The pill carries the word. */
    li[data-tone] {
      padding-inline: var(--space-3);
      background: var(--down-soft);
    }
    li[data-tone='warn'] {
      background: var(--warn-soft);
    }
    p {
      margin: 0;
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
    }
    .title {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .meaning,
    .limit {
      color: var(--muted);
      font-size: var(--text-xs);
      max-width: var(--measure);
    }
    .limit {
      font-variant-numeric: tabular-nums;
    }
    .detail {
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    /* The failures fold under the row: a quiet summary, then one line each,
       time first in figures, the error after it. */
    .failures {
      margin-top: var(--space-1);
      font-size: var(--text-sm);
    }
    .failures summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: var(--touch-min);
      color: var(--ink-2);
      font-weight: var(--weight-semibold);
      cursor: pointer;
    }
    .failures ul {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-1) 0 0;
      padding: 0;
      list-style: none;
    }
    .failures li {
      display: grid;
      grid-template-columns: minmax(0, auto) minmax(0, 1fr);
      gap: var(--space-1) var(--space-3);
      padding: 0;
      border: 0;
      background: none;
    }
    .failures .when {
      white-space: nowrap;
    }
    .failures span.when {
      color: var(--muted);
    }
    .failures .text {
      color: var(--ink);
      overflow-wrap: anywhere;
    }
    @include bp.phone {
      .failures li {
        grid-template-columns: minmax(0, 1fr);
        gap: 0;
      }
    }
    .action {
      justify-self: start;
      margin-top: var(--space-1);
      font-size: var(--text-sm);
    }
  `,
})
export class CheckList {
  readonly items = input.required<readonly CheckListItem[]>();
  /** The list's accessible name. */
  readonly label = input<string | null>(null);
  protected readonly pill = CHECK_STATE_PILL;
}
