import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, type ParamMap, Router } from '@angular/router';

import { JournalService } from '../../api/journal.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { ErrorState } from '../../shared/ui/states';
import { planLabel, sleeveLabel } from './journal-format';

export type TradeStatus = 'all' | 'open' | 'closed';

/**
 * The journal's filters (REQ-BOOKS-JRN-21), named as the API names them and
 * kept in the URL so a reload or a shared link shows the same list. Every
 * value is optional; an empty one means "any".
 */
export interface JournalFilters {
  status?: TradeStatus;
  side?: 'long' | 'short';
  outcome?: 'win' | 'loss';
  ticker?: string;
  since?: string;
  until?: string;
  sleeve?: string;
  origin?: 'strategy' | 'manual';
  tag?: string;
  mistake?: string;
  playbook_id?: string;
  plan?: 'followed' | 'broke' | 'not_said';
}

type FilterKey = keyof JournalFilters;

/** Each filter's allowed values, or null for free text. */
const ALLOWED: Readonly<Record<FilterKey, readonly string[] | null>> = {
  status: ['all', 'open', 'closed'],
  side: ['long', 'short'],
  outcome: ['win', 'loss'],
  ticker: null,
  since: null,
  until: null,
  sleeve: null,
  origin: ['strategy', 'manual'],
  tag: null,
  mistake: null,
  playbook_id: null,
  plan: ['followed', 'broke', 'not_said'],
};
export const FILTER_KEYS = Object.keys(ALLOWED) as FilterKey[];
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const MAX_TEXT = 64;

function clean(key: FilterKey, raw: string | null | undefined): string | undefined {
  const value = raw?.trim();
  if (!value || value.length > MAX_TEXT) return undefined;
  const allowed = ALLOWED[key];
  if (allowed) return allowed.includes(value) ? value : undefined;
  if ((key === 'since' || key === 'until') && !DAY.test(value)) return undefined;
  return value;
}

/** The filters a URL's query names; unknown or bad values are dropped. */
export function filtersFromParams(params: Pick<ParamMap, 'get'>): JournalFilters {
  const out: Record<string, string> = {};
  for (const key of FILTER_KEYS) {
    const value = clean(key, params.get(key));
    if (value !== undefined) out[key] = value;
  }
  return out as JournalFilters;
}

/** Query params for the router: every filter key, null when unset (so a merge clears it). */
export function filtersToParams(f: JournalFilters): Record<string, string | null> {
  const out: Record<string, string | null> = {};
  for (const key of FILTER_KEYS) {
    const value = f[key];
    out[key] = value && !(key === 'status' && value === 'all') ? value : null;
  }
  return out;
}

/** The API query of the filters: unset ones left out, and the status only where asked. */
export function filterQuery(
  f: JournalFilters,
  options: { status?: boolean } = {},
): Omit<JournalFilters, 'status'> & { status?: TradeStatus } {
  const out: Record<string, string> = {};
  for (const key of FILTER_KEYS) {
    if (key === 'status' && !options.status) continue;
    const value = f[key];
    if (value) out[key] = value;
  }
  if (options.status) out['status'] = f.status ?? 'all';
  return out;
}

/** True when both name the same filters (status "all" is the same as none). */
export function sameFilters(a: JournalFilters, b: JournalFilters): boolean {
  const x = filtersToParams(a);
  const y = filtersToParams(b);
  return FILTER_KEYS.every((k) => x[k] === y[k]);
}

/** How many filters narrow the list (status "all" is not one). */
export function activeCount(f: JournalFilters): number {
  return FILTER_KEYS.filter((k) => f[k] && !(k === 'status' && f[k] === 'all')).length;
}

/**
 * The filters as one signal backed by the URL. `set` changes them at once
 * and writes the URL (replacing the history entry, like the tabs do).
 */
export function journalFilterState() {
  const route = inject(ActivatedRoute);
  const router = inject(Router);
  const params = toSignal(route.queryParamMap);
  // The URL catching up with a filter already set is no change: equal
  // filters never ask the API twice.
  const filters = linkedSignal<JournalFilters>(
    () => (params() ? filtersFromParams(params()!) : {}),
    { equal: sameFilters },
  );
  return {
    filters: filters.asReadonly(),
    set(patch: Partial<JournalFilters>): void {
      const next: JournalFilters = { ...filters(), ...patch };
      for (const key of FILTER_KEYS) if (!next[key]) delete next[key];
      filters.set(next);
      void router.navigate([], {
        relativeTo: route,
        queryParams: filtersToParams(next),
        queryParamsHandling: 'merge',
        replaceUrl: true,
      });
    },
    /** Every filter off; the trades list keeps its status. */
    clear(): void {
      const off = Object.fromEntries(FILTER_KEYS.map((k) => [k, undefined]));
      this.set({ ...off, status: filters().status });
    },
  };
}

export type JournalFilterState = ReturnType<typeof journalFilterState>;

const STATUSES: readonly SegmentOption<TradeStatus>[] = [
  { value: 'all', label: msg('All') },
  { value: 'open', label: msg('Open') },
  { value: 'closed', label: msg('Closed') },
];

/**
 * The filter bar over the trades list and the calendar: status (trades
 * only), side, win or loss, ticker and dates in view, the rest (origin,
 * tag, mistake, playbook, plan) behind "More filters". The tag, mistake and
 * playbook lists load only when that opens.
 */
@Component({
  selector: 'app-journal-filters',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, Segmented, ErrorState],
  styleUrl: './journal.scss',
  template: `
    <div class="journal-filters" role="group" [attr.aria-label]="'Filter trades' | t">
      @if (withStatus()) {
        <app-segmented
          [label]="'Show trades' | t"
          [options]="statuses"
          [value]="f().status ?? 'all'"
          (valueChange)="state().set({ status: $event })"
        />
      }
      <div class="filter-row">
        <label class="filter-field">
          <span>{{ 'Side' | t }}</span>
          <select
            class="input"
            [value]="f().side ?? ''"
            (change)="pick('side', $any($event.target).value)"
          >
            <option value="">{{ 'Any' | t }}</option>
            <option value="long" [selected]="f().side === 'long'">{{ 'Long' | t }}</option>
            <option value="short" [selected]="f().side === 'short'">{{ 'Short' | t }}</option>
          </select>
        </label>
        <label class="filter-field">
          <span>{{ 'Result' | t }}</span>
          <select
            class="input"
            [value]="f().outcome ?? ''"
            (change)="pick('outcome', $any($event.target).value)"
          >
            <option value="">{{ 'Any' | t }}</option>
            <option value="win" [selected]="f().outcome === 'win'">{{ 'Wins' | t }}</option>
            <option value="loss" [selected]="f().outcome === 'loss'">{{ 'Losses' | t }}</option>
          </select>
        </label>
        <label class="filter-field">
          <span>{{ 'Ticker' | t }}</span>
          <input
            class="input"
            maxlength="64"
            autocapitalize="characters"
            [value]="f().ticker ?? ''"
            (change)="pick('ticker', $any($event.target).value.trim().toUpperCase())"
          />
        </label>
        <label class="filter-field">
          <span>{{ 'From' | t }}</span>
          <input
            class="input"
            type="date"
            [value]="f().since ?? ''"
            (change)="pick('since', $any($event.target).value)"
          />
        </label>
        <label class="filter-field">
          <span>{{ 'To' | t }}</span>
          <input
            class="input"
            type="date"
            [value]="f().until ?? ''"
            (change)="pick('until', $any($event.target).value)"
          />
        </label>
      </div>
      <details class="more-filters" (toggle)="more.set($any($event.target).open)">
        <summary>
          {{ 'More filters' | t }}
          @if (hidden() > 0) {
            <span class="count num">{{ hidden() }}</span>
          }
        </summary>
        <div class="filter-row">
          <label class="filter-field">
            <span>{{ 'Placed by' | t }}</span>
            <select
              class="input"
              [value]="f().origin ?? ''"
              (change)="pick('origin', $any($event.target).value)"
            >
              <option value="">{{ 'Any' | t }}</option>
              <option value="strategy" [selected]="f().origin === 'strategy'">
                {{ 'A strategy' | t }}
              </option>
              <option value="manual" [selected]="f().origin === 'manual'">
                {{ 'By hand' | t }}
              </option>
            </select>
          </label>
          <label class="filter-field">
            <span>{{ 'Tag' | t }}</span>
            <select
              class="input"
              [value]="f().tag ?? ''"
              (change)="pick('tag', $any($event.target).value)"
            >
              <option value="">{{ 'Any' | t }}</option>
              @for (tag of tagOptions(); track tag) {
                <option [value]="tag" [selected]="f().tag === tag">{{ tag }}</option>
              }
            </select>
          </label>
          <label class="filter-field">
            <span>{{ 'Mistake' | t }}</span>
            <select
              class="input"
              [value]="f().mistake ?? ''"
              (change)="pick('mistake', $any($event.target).value)"
            >
              <option value="">{{ 'Any' | t }}</option>
              @for (m of mistakeOptions(); track m) {
                <option [value]="m" [selected]="f().mistake === m">{{ m }}</option>
              }
            </select>
          </label>
          <label class="filter-field">
            <span>{{ 'Playbook' | t }}</span>
            <select
              class="input"
              [value]="f().playbook_id ?? ''"
              (change)="pick('playbook_id', $any($event.target).value)"
            >
              <option value="">{{ 'Any' | t }}</option>
              @for (p of playbookOptions(); track p.id) {
                <option [value]="p.id" [selected]="f().playbook_id === p.id">{{ p.name }}</option>
              }
            </select>
          </label>
          <label class="filter-field">
            <span>{{ 'Plan' | t }}</span>
            <select
              class="input"
              [value]="f().plan ?? ''"
              (change)="pick('plan', $any($event.target).value)"
            >
              <option value="">{{ 'Any' | t }}</option>
              @for (p of plans; track p) {
                <option [value]="p" [selected]="f().plan === p">{{ planText(p) }}</option>
              }
            </select>
          </label>
        </div>
        @if (labels.error() || playbooks.error(); as err) {
          <app-error-state
            [title]="'Could not load your playbooks and labels' | t"
            [error]="err"
            (retry)="reloadChoices()"
          />
        }
      </details>
      @if (f().sleeve) {
        <p class="filter-note">
          {{ 'Strategy: {name}' | t: { name: sleeveText(f().sleeve!) } }}
          <button type="button" class="btn btn-tertiary" (click)="pick('sleeve', '')">
            {{ 'Show every strategy' | t }}
          </button>
        </p>
      }
      @if (count() > 0) {
        <button type="button" class="btn btn-tertiary clear-filters" (click)="state().clear()">
          {{ 'Clear filters' | t }}
        </button>
      }
    </div>
  `,
})
export class JournalFilterBar {
  readonly state = input.required<JournalFilterState>();
  /** Show the All, Open, Closed switch (the trades list; the calendar counts closed trades). */
  readonly withStatus = input(false);

  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);
  protected readonly statuses = STATUSES;
  protected readonly plans = ['followed', 'broke', 'not_said'] as const;
  protected readonly f = computed(() => this.state().filters());
  protected readonly more = signal(false);

  protected readonly labels = resource({
    params: () => (this.more() ? { portfolio: this.ctx.selectedId() } : undefined),
    loader: () => this.journal.labels(),
  });
  protected readonly playbooks = resource({
    params: () => (this.more() ? {} : undefined),
    loader: () => this.journal.playbooks(true),
  });

  protected reloadChoices(): void {
    if (this.labels.error()) this.labels.reload();
    if (this.playbooks.error()) this.playbooks.reload();
  }

  /** The stored choice stays listed even before (or without) the lists loading. */
  protected readonly tagOptions = computed(() =>
    withChoice(this.labels.hasValue() ? this.labels.value().tags : [], this.f().tag),
  );
  protected readonly mistakeOptions = computed(() =>
    withChoice(this.labels.hasValue() ? this.labels.value().mistakes : [], this.f().mistake),
  );
  protected readonly playbookOptions = computed(() => {
    const list = this.playbooks.hasValue() ? this.playbooks.value() : [];
    const id = this.f().playbook_id;
    return id && !list.some((p) => p.id === id) ? [...list, { id, name: id }] : list;
  });

  protected readonly count = computed(() => activeCount(this.f()));
  /** Filters set behind "More filters". */
  protected readonly hidden = computed(
    () =>
      (['origin', 'tag', 'mistake', 'playbook_id', 'plan'] as const).filter((k) => this.f()[k])
        .length,
  );

  protected pick(key: keyof JournalFilters, value: string): void {
    this.state().set({ [key]: value || undefined });
  }

  protected planText(plan: string): string {
    return planLabel(plan === 'followed' ? true : plan === 'broke' ? false : null);
  }

  protected sleeveText(sleeve: string): string {
    return sleeveLabel(sleeve);
  }
}

function withChoice(list: readonly string[], choice: string | undefined): string[] {
  return choice && !list.includes(choice) ? [...list, choice] : [...list];
}
