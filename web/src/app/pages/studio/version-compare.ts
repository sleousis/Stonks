import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';

import type { VersionSide } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { formatNumber } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { pctOrNa } from '../../shared/lab-results/result-figures';
import { keepLatest } from '../../shared/ui/data-table/keep-latest';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { say } from './flow/flow-model';

/**
 * Two versions of a strategy (REQ-FLOW-VER-3): what was added, removed and
 * changed, in words, then their results side by side with how often the
 * strategy was checked by then.
 */
@Component({
  selector: 'app-version-compare',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ErrorState, LoadingState, TranslatePipe],
  template: `
    @if (view(); as v) {
      @if (v.changes.length) {
        <ul class="changes" [attr.aria-label]="'What changed' | t">
          @for (c of v.changes; track $index) {
            <li [attr.data-kind]="c.kind">
              <svg viewBox="0 0 12 12" aria-hidden="true">
                @switch (c.kind) {
                  @case ('added') {
                    <path d="M6 2v8M2 6h8" />
                  }
                  @case ('removed') {
                    <path d="M2 6h8" />
                  }
                  @default {
                    <path d="M2 4h8M2 8h8" />
                  }
                }
              </svg>
              <span>{{ say(c.text) }}</span>
            </li>
          }
        </ul>
      } @else {
        <p>{{ 'Both versions have the same rules.' | t }}</p>
      }

      @if (v.before.result || v.after.result) {
        <table>
          <caption class="visually-hidden">
            {{
              'Results of the two versions' | t
            }}
          </caption>
          <thead>
            <tr>
              <td></td>
              @for (s of [v.before, v.after]; track s.number) {
                <th scope="col">
                  {{ 'Version {n}' | t: { n: s.number } }}
                  @if (s.after_lockbox) {
                    <span class="mark">{{ 'Made after you looked' | t }}</span>
                  }
                </th>
              }
            </tr>
          </thead>
          <tbody>
            @for (r of rows(); track r.label) {
              <tr>
                <th scope="row">{{ r.label }}</th>
                <td [class.num]="figure(r.before)">{{ r.before }}</td>
                <td [class.num]="figure(r.after)">{{ r.after }}</td>
              </tr>
            }
          </tbody>
        </table>
      }
      @if (v.caveat; as c) {
        <p class="caveat">{{ say(c) }}</p>
      }
      @if (v.before.result && v.after.result) {
        <p class="caveat">
          {{
            'The more versions you try, the more likely the best one is luck. A lab run checks for that.'
              | t
          }}
        </p>
      }
    } @else if (read.error(); as err) {
      <app-error-state
        [title]="'Could not compare the versions' | t"
        [error]="err"
        (retry)="read.reload()"
      />
    } @else {
      <app-loading-state [label]="'Comparing the versions' | t" [rows]="3" />
    }
  `,
  styles: `
    :host {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-4);
      min-width: 0;
    }
    p {
      margin: 0;
      max-width: var(--measure);
    }
    .changes {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
      li {
        display: grid;
        grid-template-columns: 12px minmax(0, 1fr);
        gap: var(--space-2);
        align-items: baseline;
        overflow-wrap: anywhere;
      }
      svg {
        width: 12px;
        height: 12px;
        align-self: center;
        fill: none;
        stroke: var(--muted);
        stroke-width: 2;
        stroke-linecap: round;
      }
      [data-kind='added'] svg {
        stroke: var(--ink);
      }
      [data-kind='removed'] svg {
        stroke: var(--ink);
      }
    }
    table {
      width: 100%;
      max-width: 40rem;
      table-layout: fixed;
      border-collapse: collapse;
      font-size: var(--text-sm);
    }
    th,
    td {
      padding: var(--space-2) 0 var(--space-2) var(--space-3);
      border-top: 1px solid var(--rule);
      text-align: right;
      vertical-align: top;
      overflow-wrap: anywhere;
      &:first-child {
        padding-left: 0;
        text-align: left;
      }
    }
    thead th,
    thead td {
      border-top: 0;
      font-weight: var(--weight-semibold);
    }
    tbody th {
      font-weight: var(--weight-regular);
      color: var(--ink-2);
    }
    .num {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
      white-space: normal;
      overflow-wrap: anywhere;
    }
    .mark {
      display: block;
      font-weight: var(--weight-regular);
      color: var(--ink-2);
    }
    .caveat {
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
  `,
})
export class VersionCompare {
  private readonly studio = inject(StudioService);

  readonly draftId = input.required<string>();
  readonly first = input.required<number>();
  readonly second = input.required<number>();
  /** Changes when a version or its result may have changed. */
  readonly stamp = input<unknown>(null);

  protected readonly say = say;
  /** Mono is for figures: "Not tested" is words. */
  protected readonly figure = (text: string) => /\d/.test(text);
  protected readonly read = resource({
    params: () => ({
      id: this.draftId(),
      a: this.first(),
      b: this.second(),
      stamp: this.stamp(),
    }),
    loader: ({ params }) => this.studio.compareVersions(params.id, params.a, params.b),
  });
  protected readonly view = keepLatest(this.read);

  protected readonly rows = computed(() => {
    const v = this.view();
    if (!v) return [];
    const row = (label: string, of: (r: NonNullable<VersionSide['result']>) => string) => ({
      label,
      before: v.before.result ? of(v.before.result) : t('Not tested'),
      after: v.after.result ? of(v.after.result) : t('Not tested'),
    });
    return [
      row(t('Made'), (r) => pctOrNa(r.made, true)),
      row(t('Worst drop'), (r) => pctOrNa(r.worst_drop, true)),
      row(t('Sharpe ratio'), (r) =>
        r.sharpe === null || r.sharpe === undefined
          ? t('Too few trades')
          : formatNumber(r.sharpe, { digits: 2 }),
      ),
      row(t('Trades'), (r) => (r.n_trades === null ? t('Unknown') : String(r.n_trades))),
      row(t('Checks by then'), (r) => (r.n_checks === null ? t('Unknown') : String(r.n_checks))),
      row(t('Days tested'), (r) => t('{from} to {to}', { from: r.start, to: r.end })),
    ];
  });
}
