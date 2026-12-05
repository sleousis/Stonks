import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { CHECK_STATE_PILL, type CheckState } from '../check-status';
import { StatusPill, type PillTone } from './status-pill';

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
}

/**
 * A list of checks on the one status model (F4): title first with the pill
 * inline, so the eye meets what was checked before its outcome (F97), then
 * what it found, then its limit in muted meta. Passed, failed or not run:
 * the pill carries the word, never colour alone.
 *
 *   <app-check-list label="System checks" [items]="rows()" />
 */
@Component({
  selector: 'app-check-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, RouterLink],
  template: `
    <ul class="check-list" [attr.aria-label]="label()">
      @for (c of items(); track c.key) {
        <li
          [attr.data-state]="c.state"
          [attr.data-tone]="c.state === 'failed' ? (c.tone ?? 'negative') : null"
        >
          <p class="head">
            <span class="title">{{ c.title }}</span>
            <app-status-pill
              class="pill"
              form="receipt"
              [status]="c.state === 'passed' ? 'pass' : c.state === 'failed' ? 'fail' : 'not_yet'"
              [tone]="c.tone ?? pill[c.state].tone"
              [label]="c.label ?? pill[c.state].label"
            />
          </p>
          @if (c.meaning) {
            <p class="meaning">{{ c.meaning }}</p>
          }
          @if (c.detail) {
            <p class="detail">{{ c.detail }}</p>
          }
          @if (c.limit) {
            <p class="limit"><span class="visually-hidden">Limit: </span>{{ c.limit }}</p>
          }
          @if (c.state === 'failed' && c.action; as a) {
            <a class="text-link action" [routerLink]="a.link">{{ a.label }}</a>
          }
        </li>
      }
    </ul>
  `,
  styles: `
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
      max-width: 70ch;
    }
    .limit {
      font-variant-numeric: tabular-nums;
    }
    .detail {
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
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
