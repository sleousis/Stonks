import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';

import type { MentionItem } from '../../../api/assistant-keys.service';
import { fold } from '../../../core/i18n/fold';
import { PortfolioContextService } from '../../../core/portfolio/portfolio-context.service';
import { ModeStamp } from '../../../shared/ui/mode-stamp';
import { COPY, copy } from '../shell/copy';
import { LIST_STYLES } from './command-palette';

/** The picker's groups in spec order, with the server kinds each holds. */
export const MENTION_GROUPS: readonly { id: string; kinds: readonly string[] }[] = [
  { id: 'instruments', kinds: ['ticker', 'instrument'] },
  { id: 'portfolios', kinds: ['portfolio'] },
  { id: 'strategies', kinds: ['strategy'] },
  { id: 'lab_runs', kinds: ['lab_run'] },
  { id: 'universes', kinds: ['universe'] },
  { id: 'screens', kinds: ['screen'] },
  { id: 'watchlists', kinds: ['watchlist'] },
  { id: 'factors', kinds: ['factor'] },
  { id: 'chats', kinds: ['chat'] },
];
/** Rows per group before "Show more in {group}" (spec 5.7). */
export const MENTION_PER_GROUP = 8;

/** One row of the picker: an item, or the "Show more" row of a group. */
export interface MentionRow {
  key: string;
  group: string;
  item?: MentionItem;
  moreOf?: string;
}

/**
 * Fuzzy order for a query: the id or label starting with it first, then a
 * word start, then anywhere, then letters in order ("aapl" finds "AAPL.US").
 */
export function mentionScore(q: string, m: MentionItem): number {
  const query = fold(q).replace(/^@/, '');
  if (!query) return 1;
  const hay = [fold(m.id), fold(m.label)];
  if (hay.some((h) => h.startsWith(query))) return 4;
  if (hay.some((h) => h.split(/[\s._:-]+/).some((w) => w.startsWith(query)))) return 3;
  if (hay.some((h) => h.includes(query))) return 2;
  return hay.some((h) => inOrder(query, h)) ? 1 : 0;
}

function inOrder(q: string, h: string): boolean {
  let i = 0;
  for (const ch of h) if (ch === q[i]) i++;
  return i === q.length;
}

/** The rows to show: grouped, ordered, 8 per group unless that group is expanded. */
export function mentionRows(
  items: readonly MentionItem[],
  q: string,
  expanded: string | null,
): MentionRow[] {
  const rows: MentionRow[] = [];
  for (const g of MENTION_GROUPS) {
    const mine = items
      .filter((m) => g.kinds.includes(m.kind))
      .map((m) => ({ m, s: mentionScore(q, m) }))
      .filter((x) => x.s > 0)
      .sort((a, b) => b.s - a.s)
      .map((x) => x.m);
    const cap = expanded === g.id ? mine.length : MENTION_PER_GROUP;
    for (const m of mine.slice(0, cap)) {
      rows.push({ key: `${m.kind}:${m.id}`, group: g.id, item: m });
    }
    if (mine.length > cap) rows.push({ key: `more:${g.id}`, group: g.id, moreOf: g.id });
  }
  return rows;
}

function groupLabel(id: string): string {
  const i = MENTION_GROUPS.findIndex((g) => g.id === id);
  return COPY['C-MENTION-groups'][i] ?? id;
}

/**
 * The @ picker (spec 5.7): Instruments, Portfolios (with their PAPER or LIVE
 * stamp), Strategies, Lab runs and the rest, in that order. Like the palette
 * it only draws; the composer keeps focus and moves the highlight.
 */
@Component({
  selector: 'app-mention-picker',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ModeStamp],
  template: `
    @if (!rows().length) {
      <div class="pop">
        <p class="empty" [id]="listId()">{{ loading() ? loadingText : noneText }}</p>
      </div>
    } @else {
      <div class="pop" role="listbox" [id]="listId()" [attr.aria-label]="label">
        @for (g of groups(); track g.id) {
          <div role="group" [attr.aria-labelledby]="listId() + '-' + g.id">
            <p class="group" role="presentation" [id]="listId() + '-' + g.id">{{ g.label }}</p>
            @for (r of g.rows; track r.row.key) {
              <!-- Options take virtual focus: the text box moves through them with aria-activedescendant. -->
              <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
              <div
                class="opt"
                role="option"
                [id]="optionId(r.index)"
                [attr.aria-selected]="r.index === active()"
                (pointerdown)="$event.preventDefault()"
                (pointerenter)="hover.emit(r.index)"
                (click)="pick.emit(r.index)"
              >
                @if (r.row.item; as m) {
                  <span class="name">{{ title(m) }}</span>
                  <span class="about">
                    @if (m.kind === 'portfolio') {
                      <app-mode-stamp [live]="isLive(m)" />
                    }
                    {{ about(m) }}
                  </span>
                } @else {
                  <span class="name more">{{ moreText(r.row.moreOf!) }}</span>
                }
              </div>
            }
          </div>
        }
      </div>
    }
  `,
  styles: [
    LIST_STYLES,
    `
      .name {
        font-family: inherit;
      }
      .more {
        color: var(--accent);
      }
    `,
  ],
})
export class MentionPicker {
  readonly rows = input<readonly MentionRow[]>([]);
  readonly active = input(-1);
  readonly loading = input(false);
  readonly listId = input('mentions');
  readonly pick = output<number>();
  readonly hover = output<number>();

  protected readonly label = COPY['C-MENTION-label'];
  protected readonly noneText = COPY['C-MENTION-none'];
  protected readonly loadingText = COPY['C-MENTION-loading'];
  protected readonly groups = computed(() => {
    const out: { id: string; label: string; rows: { row: MentionRow; index: number }[] }[] = [];
    this.rows().forEach((row, index) => {
      let g = out.find((x) => x.id === row.group);
      if (!g) {
        g = { id: row.group, label: groupLabel(row.group), rows: [] };
        out.push(g);
      }
      g.rows.push({ row, index });
    });
    return out;
  });

  optionId(i: number): string {
    return `${this.listId()}-opt-${i}`;
  }

  protected moreText(group: string): string {
    return copy.mentionMore(groupLabel(group));
  }

  private readonly portfolios = inject(PortfolioContextService, { optional: true });
  private readonly liveIds = computed(
    () =>
      new Set(
        (this.portfolios?.options() ?? []).filter((p) => p.trading === 'live').map((p) => p.id),
      ),
  );

  /** PAPER unless the console knows the portfolio trades real money. */
  protected title(m: MentionItem): string {
    return m.kind === 'ticker' ? m.id : m.label;
  }

  /** A ticker's company, or the id a person chose. Other ids are the system's own. */
  protected about(m: MentionItem): string {
    if (m.kind === 'ticker') return m.label;
    return m.kind === 'universe' || m.kind === 'factor' ? m.id : '';
  }

  protected isLive(m: MentionItem): boolean {
    return this.liveIds().has(m.id);
  }
}
