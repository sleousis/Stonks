import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';

import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ANNOUNCER } from '../../pages/assistant/contracts';
import { copyText, downloadText } from '../ui/copy-button';
import type { MdAlign, MdCell } from './markdown-renderer';

/** A cell's number with formatting removed ("1,234.50 USD" -> "1234.50"), or null when it is not a figure. */
export function unformattedNumber(text: string): string | null {
  const t = text.trim().replace(/\u2212/g, '-');
  const m =
    /^([+-]?)[^\d+-]{0,4}?([\d][\d,\u00a0\u202f ']*(?:\.\d+)?)\s*(%|[A-Za-z$\u20ac\u00a3\u00a5]{0,4})?$/.exec(
      t,
    );
  if (!m) return null;
  const digits = m[2].replace(/[,\u00a0\u202f ']/g, '');
  if (!/^\d+(\.\d+)?$/.test(digits)) return null;
  return `${m[1] === '-' ? '-' : ''}${digits}`;
}

/** Tab-separated values with unformatted numbers (CHAT-MSG-13). */
export function toTsv(head: readonly MdCell[], rows: readonly (readonly MdCell[])[]): string {
  const clean = (s: string) => s.replace(/[\t\r\n]+/g, ' ');
  const cell = (c: MdCell) => clean(unformattedNumber(c.text) ?? c.text);
  return [head.map((c) => clean(c.text)), ...rows.map((r) => r.map(cell))]
    .map((r) => r.join('\t'))
    .join('\n');
}

/** CSV that a spreadsheet cannot run: cells starting with =, +, - or @ are escaped (CHAT-MSG-13). */
export function toCsv(head: readonly MdCell[], rows: readonly (readonly MdCell[])[]): string {
  const esc = (raw: string) => {
    let s = raw;
    if (/^[=+\-@\t\r]/.test(s) && unformattedNumber(s) === null) s = `'${s}`;
    return /[",\n\r']/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const cell = (c: MdCell) => esc(unformattedNumber(c.text) ?? c.text);
  return [head.map((c) => esc(c.text)), ...rows.map((r) => r.map(cell))]
    .map((r) => r.join(','))
    .join('\r\n');
}

type Sort = { col: number; dir: 'ascending' | 'descending' } | null;

/**
 * A data table in an answer or a widget (CHAT-A11Y-22, CHAT-GENUI-4,
 * CHAT-MSG-13, CHAT-PHONE-2, CHAT-PHONE-5): real th with scope, tabular
 * figures, a sticky first column, sortable headers on desktop, a named
 * scroll region, stacked rows under 480 px, Copy as TSV and CSV export.
 */
@Component({
  selector: 'app-md-table',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="scroll" role="region" tabindex="0" [attr.aria-label]="label()">
      <table>
        @if (caption()) {
          <caption class="visually-hidden">
            {{
              caption()
            }}
          </caption>
        }
        <thead>
          <tr>
            @for (h of head(); track $index) {
              <th
                scope="col"
                [attr.aria-sort]="ariaSort($index)"
                [style.text-align]="align()[$index] ?? null"
              >
                @if (sortable()) {
                  <button type="button" class="sort" (click)="sortBy($index)">
                    <span [innerHTML]="h.html"></span>
                    <span class="arrow" aria-hidden="true">{{ arrow($index) }}</span>
                  </button>
                } @else {
                  <span [innerHTML]="h.html"></span>
                }
              </th>
            }
          </tr>
        </thead>
        <tbody>
          @for (row of sorted(); track $index) {
            <tr>
              @for (c of row; track $index) {
                @if ($first) {
                  <th
                    scope="row"
                    [attr.data-label]="head()[$index]?.text ?? ''"
                    [style.text-align]="align()[$index] ?? null"
                  >
                    <span [innerHTML]="c.html"></span>
                  </th>
                } @else {
                  <td
                    [attr.data-label]="head()[$index]?.text ?? ''"
                    [class.num]="isNum(c)"
                    [style.text-align]="align()[$index] ?? null"
                  >
                    <span [innerHTML]="c.html"></span>
                  </td>
                }
              }
            </tr>
          }
        </tbody>
      </table>
    </div>
    <div class="tools">
      <button type="button" class="tool" (click)="copy()">
        {{ copied() ? ('Copied' | t) : ('Copy as TSV' | t) }}
      </button>
      <button type="button" class="tool" (click)="exportCsv()">{{ 'Export CSV' | t }}</button>
    </div>
  `,
  styles: `
    :host {
      display: block;
      margin: var(--space-3) 0;
      max-width: 100%;
      min-width: 0;
    }
    .scroll {
      overflow-x: auto;
      max-width: 100%;
    }
    .scroll:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    table {
      border-collapse: collapse;
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
      min-width: 100%;
    }
    th,
    td {
      padding: var(--space-2) var(--space-3);
      border-bottom: 1px solid var(--rule);
      text-align: left;
      vertical-align: top;
      overflow-wrap: anywhere;
    }
    thead th {
      border-bottom: 2px solid var(--rule-strong);
      color: var(--ink-2);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
      white-space: nowrap;
    }
    tbody th {
      position: sticky;
      left: 0;
      background: var(--bg);
      font-weight: var(--weight-medium);
    }
    td.num {
      font-family: var(--font-mono);
      font-size: calc(var(--mono-scale) * 1em);
      text-align: right;
      white-space: nowrap;
    }
    .sort {
      display: inline-flex;
      gap: var(--space-1);
      align-items: center;
      min-width: 24px;
      min-height: 24px;
      padding: 0;
      border: 0;
      background: transparent;
      color: inherit;
      font: inherit;
      cursor: pointer;
    }
    .sort:focus-visible,
    .tool:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    .tools {
      display: flex;
      gap: var(--space-1);
      margin-top: var(--space-1);
    }
    .tool {
      min-height: 32px;
      padding: 0 var(--space-2);
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-xs);
      cursor: pointer;
    }
    .tool:hover {
      background: var(--hover);
      color: var(--ink);
    }
    @media (pointer: coarse) {
      .sort {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
      .tool {
        min-height: var(--touch-min);
      }
    }
    /* Under 480 px each row stacks as label and value lines (CHAT-PHONE-5). */
    @media (max-width: 479.98px) {
      thead {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip-path: inset(50%);
      }
      table,
      tbody,
      tr,
      th,
      td {
        display: block;
        min-width: 0;
      }
      tr {
        padding: var(--space-2) 0;
        border-bottom: 1px solid var(--rule);
      }
      tbody th,
      td {
        position: static;
        display: grid;
        grid-template-columns: minmax(6rem, 40%) 1fr;
        gap: var(--space-2);
        padding: var(--space-1) 0;
        border: 0;
        text-align: left !important;
        white-space: normal;
      }
      tbody th::before,
      td::before {
        content: attr(data-label);
        color: var(--muted);
        font-family: var(--font-sans);
        font-size: var(--text-xs);
        font-weight: var(--weight-label);
      }
    }
  `,
})
export class MdTable {
  readonly head = input.required<readonly MdCell[]>();
  readonly rows = input.required<readonly (readonly MdCell[])[]>();
  readonly align = input<readonly MdAlign[]>([]);
  readonly caption = input('');
  /** Sorting is for desktop pointers; phones read the stacked rows. */
  readonly sortable = input(
    typeof matchMedia === 'function' ? !matchMedia('(pointer: coarse)').matches : true,
  );

  private readonly announcer = inject(ANNOUNCER);
  protected readonly sort = signal<Sort>(null);
  protected readonly copied = signal(false);
  private timer: ReturnType<typeof setTimeout> | null = null;

  protected readonly label = computed(
    () =>
      this.caption() ||
      t('Table, {columns}', {
        columns: this.head()
          .map((h) => h.text)
          .join(', '),
      }),
  );

  protected readonly sorted = computed(() => {
    const s = this.sort();
    const rows = [...this.rows()];
    if (!s) return rows;
    const key = (r: readonly MdCell[]) => r[s.col]?.text ?? '';
    rows.sort((a, b) => {
      const na = unformattedNumber(key(a));
      const nb = unformattedNumber(key(b));
      const cmp =
        na !== null && nb !== null ? Number(na) - Number(nb) : key(a).localeCompare(key(b));
      return s.dir === 'ascending' ? cmp : -cmp;
    });
    return rows;
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => this.timer && clearTimeout(this.timer));
  }

  protected isNum(c: MdCell): boolean {
    return unformattedNumber(c.text) !== null;
  }

  protected ariaSort(col: number): string | null {
    const s = this.sort();
    if (!this.sortable()) return null;
    return s?.col === col ? s.dir : 'none';
  }

  protected arrow(col: number): string {
    const s = this.sort();
    return s?.col !== col ? '' : s.dir === 'ascending' ? '↑' : '↓';
  }

  sortBy(col: number): void {
    const s = this.sort();
    this.sort.set(
      s?.col === col
        ? s.dir === 'ascending'
          ? { col, dir: 'descending' }
          : null
        : { col, dir: 'ascending' },
    );
  }

  async copy(): Promise<void> {
    if (!(await copyText(toTsv(this.head(), this.sorted())))) return;
    this.copied.set(true);
    this.announcer.announce(t('Copied'));
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => this.copied.set(false), 2000);
  }

  exportCsv(): void {
    downloadText('table.csv', toCsv(this.head(), this.sorted()));
  }
}
