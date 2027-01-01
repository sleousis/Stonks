import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  input,
  output,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { RouterLink } from '@angular/router';

import { type MarketIndex, MarketService } from '../../../api/market.service';
import { UniversesService } from '../../../api/universes.service';
import { JobsService } from '../../../core/jobs/jobs.service';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { WatchlistContextService } from '../../../core/watchlists/watchlist-context.service';
import { type PageTab, PageTabs } from '../page-tabs';
import { Sheet } from '../sheet';
import { EmptyState, ErrorState, LoadingState } from '../states';
import { countLabel } from './ticker-parse';
import { PermissionNote } from '../permission-note';
import { BusyButton } from '../busy-button';

export type SourceKind = 'lists' | 'index' | 'universe';

/** What the picker hands back: the tickers and where they came from. */
export interface PickedTickers {
  kind: SourceKind;
  id: string;
  name: string;
  tickers: string[];
}

interface Choice {
  kind: SourceKind;
  id: string;
  name: string;
  /** Known member count, or null until fetched. */
  count: number | null;
  /** An index not stored yet: adding it calls the vendor. */
  fetches: boolean;
  /** Members already in hand (a list). */
  tickers?: readonly string[];
}

const TABS: PageTab[] = [
  { id: 'lists', label: msg('My lists') },
  { id: 'index', label: msg('Index') },
  { id: 'universe', label: msg('Universe') },
];

/** Well-known indices shown right after the stored ones. */
const POPULAR = ['sp500', 'gspc', 'nasdaq100', 'ndx', 'dow30', 'dji'];

/**
 * "Add from": a sheet with three tabs (My lists, Index, Universe). Picking a
 * row shows its count; the primary button reads the members and hands them
 * back with `picked`. The host merges them and closes the sheet.
 */
@Component({
  selector: 'app-ticker-source-picker',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    PermissionNote,
    Sheet,
    PageTabs,
    RouterLink,
    NgTemplateOutlet,
    LoadingState,
    ErrorState,
    EmptyState,
    TranslatePipe,
  ],
  styleUrl: './ticker-source-picker.scss',
  template: `
    <app-sheet
      [open]="open()"
      [wide]="true"
      [labelledBy]="idPrefix() + '-src-title'"
      (dismiss)="dismiss.emit()"
    >
      <form
        class="sheet-form src"
        (submit)="$event.preventDefault(); $event.stopPropagation(); add()"
      >
        <div class="src-head">
          <h2 [id]="idPrefix() + '-src-title'">{{ 'Add tickers from' | t }}</h2>
          <button
            type="button"
            class="btn btn-ghost btn-icon"
            [attr.aria-label]="'Close' | t"
            (click)="dismiss.emit()"
          >
            <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.5" />
            </svg>
          </button>
        </div>

        <app-page-tabs
          #tabs
          [idPrefix]="idPrefix() + '-src'"
          [label]="'Where the tickers come from' | t"
          [tabs]="sourceTabs"
          [selected]="tab()"
          (selectedChange)="setTab($any($event))"
        />

        <div
          class="src-panel"
          role="tabpanel"
          [id]="tabs.panelId(tab())"
          [attr.aria-labelledby]="tabs.tabId(tab())"
        >
          @if (tab() !== 'lists') {
            <div class="field src-find">
              <label class="visually-hidden" [for]="idPrefix() + '-src-find'">{{
                'Find' | t
              }}</label>
              <input
                class="input"
                type="search"
                autocomplete="off"
                spellcheck="false"
                [id]="idPrefix() + '-src-find'"
                [placeholder]="tab() === 'index' ? ('Find an index' | t) : ('Find a universe' | t)"
                [value]="find()"
                (input)="find.set($any($event.target).value)"
              />
            </div>
          }

          @switch (tab()) {
            @case ('lists') {
              @if (lists.state() === 'loading' || lists.state() === 'idle') {
                <app-loading-state [label]="'Loading your lists' | t" [rows]="3" />
              } @else if (lists.state() === 'failed') {
                <app-error-state
                  [title]="'Could not load your lists' | t"
                  [error]="null"
                  (retry)="lists.load(true)"
                />
              } @else if (listChoices().length === 0) {
                <app-empty-state
                  compact
                  [title]="'No lists yet' | t"
                  [message]="'Make a list of your own tickers, then add it here in one step.' | t"
                />
              } @else {
                <ng-container *ngTemplateOutlet="rows; context: { $implicit: listChoices() }" />
              }
              <p class="src-new">
                <a class="text-link" routerLink="/watchlists" (click)="dismiss.emit()">{{
                  'New list' | t
                }}</a>
              </p>
            }
            @case ('index') {
              @if (indices.error(); as err) {
                <app-error-state
                  [title]="'Could not load the indices' | t"
                  [error]="err"
                  (retry)="indices.reload()"
                />
              } @else if (indices.isLoading() && !indices.hasValue()) {
                <app-loading-state [label]="'Loading indices' | t" [rows]="4" />
              } @else if (indexChoices().length === 0) {
                <app-empty-state
                  compact
                  [title]="find() ? ('No index matches' | t) : ('No indices yet' | t)"
                  [message]="
                    find()
                      ? ('Try a shorter name.' | t)
                      : ('Indices appear once their members are stored or a data source can fetch them.'
                        | t)
                  "
                />
              } @else {
                <ng-container *ngTemplateOutlet="rows; context: { $implicit: indexChoices() }" />
              }
            }
            @case ('universe') {
              @if (universes.error(); as err) {
                <app-error-state
                  [title]="'Could not load the universes' | t"
                  [error]="err"
                  (retry)="universes.reload()"
                />
              } @else if (universes.isLoading() && !universes.hasValue()) {
                <app-loading-state [label]="'Loading universes' | t" [rows]="4" />
              } @else if (universeChoices().length === 0) {
                <app-empty-state
                  compact
                  [title]="find() ? ('No universe matches' | t) : ('No universes yet' | t)"
                  [message]="
                    find()
                      ? ('Try a shorter name.' | t)
                      : ('Universes are made on the Data page.' | t)
                  "
                />
              } @else {
                <ng-container *ngTemplateOutlet="rows; context: { $implicit: universeChoices() }" />
              }
            }
          }
        </div>

        <ng-template #rows let-items>
          <ul class="src-rows" role="radiogroup" [attr.aria-label]="tabLabel() | t">
            @for (c of items; track c.kind + c.id) {
              <li role="none">
                <button
                  type="button"
                  role="radio"
                  class="src-row"
                  [attr.aria-checked]="isChosen(c)"
                  [class.chosen]="isChosen(c)"
                  (click)="choose(c)"
                  (dblclick)="choose(c); add()"
                >
                  <span class="src-name">{{ c.name }}</span>
                  @if (c.kind !== 'lists' && c.name !== c.id) {
                    <span class="src-id">{{ c.id }}</span>
                  }
                  <span class="src-count num-text">
                    @if (c.count !== null) {
                      {{ countLabel(c.count) }}
                    } @else if (c.fetches) {
                      {{ 'Not stored yet' | t }}
                    }
                  </span>
                </button>
              </li>
            }
          </ul>
        </ng-template>

        @if (chosen(); as c) {
          @if (c.fetches) {
            <p class="callout src-note" data-tone="warn">
              @if (canFetch()) {
                {{
                  '{name} is not stored yet. Adding it fetches the members from the data vendor first, which uses data calls from your plan.'
                    | t: { name: c.name }
                }}
              } @else {
                {{
                  '{name} is not stored yet, and fetching it needs lab rights.'
                    | t: { name: c.name }
                }}
              }
            </p>
            <app-permission-note permission="lab.run" />
          }
        }
        @if (failure(); as f) {
          <p class="callout src-note" data-tone="error" role="alert">{{ f }}</p>
        }

        <div class="sheet-actions">
          <button type="button" class="btn" (click)="dismiss.emit()">{{ 'Cancel' | t }}</button>
          <button
            type="submit"
            class="btn btn-primary"
            [disabled]="!chosen() || (chosen()!.fetches && !canFetch())"
            [appBusy]="busy()"
          >
            @if (busy()) {
              {{ chosen()?.fetches ? ('Fetching' | t) : ('Reading' | t) }}
            } @else {
              {{ addLabel() }}
            }
          </button>
        </div>
      </form>
    </app-sheet>
  `,
})
export class TickerSourcePicker {
  private readonly market = inject(MarketService);
  private readonly universeApi = inject(UniversesService);
  private readonly jobs = inject(JobsService);
  private readonly destroyRef = inject(DestroyRef);
  protected readonly lists = inject(WatchlistContextService);

  readonly open = input.required<boolean>();
  readonly idPrefix = input('tickers');
  /** May this person fetch an index that is not stored (`lab.run`)? */
  readonly canFetch = input(false);
  readonly picked = output<PickedTickers>();
  readonly dismiss = output<void>();

  protected readonly sourceTabs = TABS;
  protected readonly countLabel = countLabel;
  protected readonly tab = signal<SourceKind>('lists');
  protected readonly find = signal('');
  protected readonly chosen = signal<Choice | null>(null);
  protected readonly busy = signal(false);
  protected readonly failure = signal<string | null>(null);
  /** Which tabs were opened, so their reads start on first view. */
  private readonly seen = signal<ReadonlySet<SourceKind>>(new Set());

  protected readonly indices = resource({
    params: () => (this.seen().has('index') ? true : undefined),
    loader: () => this.market.indices(),
  });
  protected readonly universes = resource({
    params: () => (this.seen().has('universe') ? true : undefined),
    loader: () => this.universeApi.list(),
  });

  protected readonly listChoices = computed<Choice[]>(() =>
    [...this.lists.lists()]
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .map((w) => ({
        kind: 'lists' as const,
        id: w.id,
        name: w.name,
        count: w.tickers.length,
        fetches: false,
        tickers: w.tickers,
      })),
  );

  protected readonly indexChoices = computed<Choice[]>(() => {
    const all = this.indices.hasValue() ? this.indices.value() : [];
    return sortIndices(all)
      .filter((i) => matches(this.find(), i.name, i.id))
      .map((i) => ({
        kind: 'index' as const,
        id: i.id,
        name: i.name || i.id,
        count: i.stored ? i.members : null,
        fetches: !i.stored,
      }));
  });

  protected readonly universeChoices = computed<Choice[]>(() => {
    const all = this.universes.hasValue() ? this.universes.value() : [];
    return all
      .filter((u) => matches(this.find(), u.name ?? '', u.id))
      .map((u) => ({
        kind: 'universe' as const,
        id: u.id,
        name: u.name || u.id,
        count: u.member_count ?? null,
        fetches: false,
      }));
  });

  protected readonly tabLabel = computed(
    () => TABS.find((t) => t.id === this.tab())?.label ?? msg('Sources'),
  );

  protected readonly addLabel = computed(() => {
    const c = this.chosen();
    if (!c) return t('Add tickers');
    if (c.fetches) return t('Fetch and add {name}', { name: c.name });
    return c.count !== null
      ? t('Add {count}', { count: countLabel(c.count) })
      : t('Add {name}', { name: c.name });
  });

  constructor() {
    effect(() => {
      if (!this.open()) return;
      untracked(() => {
        this.failure.set(null);
        this.markSeen(this.tab());
        void this.lists.load();
      });
    });
  }

  protected setTab(kind: SourceKind): void {
    this.tab.set(kind);
    this.find.set('');
    this.chosen.set(null);
    this.failure.set(null);
    this.markSeen(kind);
  }

  protected isChosen(c: Choice): boolean {
    const x = this.chosen();
    return !!x && x.kind === c.kind && x.id === c.id;
  }

  protected choose(c: Choice): void {
    this.chosen.set(c);
    this.failure.set(null);
  }

  protected async add(): Promise<void> {
    const c = this.chosen();
    if (!c || this.busy() || (c.fetches && !this.canFetch())) return;
    this.busy.set(true);
    this.failure.set(null);
    try {
      const tickers = await this.members(c);
      this.picked.emit({ kind: c.kind, id: c.id, name: c.name, tickers });
      this.chosen.set(null);
      // A fetched index is stored now: show its count next time.
      if (c.fetches) this.indices.reload();
    } catch (err) {
      this.failure.set(failureText(err, c));
    } finally {
      this.busy.set(false);
    }
  }

  private async members(c: Choice): Promise<string[]> {
    switch (c.kind) {
      case 'lists':
        return [...(c.tickers ?? [])];
      case 'index':
        if (c.fetches) await this.fetchIndex(c);
        return (await this.market.indexMembers(c.id)).tickers;
      case 'universe':
        return (await this.universeApi.members(c.id)).tickers;
    }
  }

  /** Stores the index first, as a background job. Throws the job's own sentence. */
  private async fetchIndex(c: Choice): Promise<void> {
    const queued = await this.market.fetchIndex(c.id);
    const handle = this.jobs.track(queued.id, this.destroyRef);
    const last = await handle.finished;
    if (last?.status !== 'succeeded') {
      throw new Error(
        handle.error() ?? t('Could not fetch {name}. Try again later.', { name: c.name }),
      );
    }
  }

  private markSeen(kind: SourceKind): void {
    if (this.seen().has(kind)) return;
    this.seen.update((s) => new Set([...s, kind]));
  }
}

/** Stored first, then the popular ones, then by name. */
export function sortIndices(all: readonly MarketIndex[]): MarketIndex[] {
  const pop = (i: MarketIndex) => {
    const k = POPULAR.indexOf(i.id.toLowerCase().split('.')[0]);
    return k < 0 ? POPULAR.length : k;
  };
  return [...all].sort(
    (a, b) =>
      Number(b.stored) - Number(a.stored) ||
      pop(a) - pop(b) ||
      (a.name || a.id).localeCompare(b.name || b.id),
  );
}

function matches(find: string, ...fields: string[]): boolean {
  const q = find.trim().toLowerCase();
  return !q || fields.some((f) => f.toLowerCase().includes(q));
}

function failureText(err: unknown, c: Choice): string {
  const status = (err as { status?: number } | null)?.status;
  const message = err instanceof Error && err.message ? err.message : null;
  if (status === 403) {
    return message ?? t('You may not fetch {name}. Traders and admins only.', { name: c.name });
  }
  if (status === 404) return t('{name} is not known any more. Pick another.', { name: c.name });
  return message ?? t('Could not read the members of {name}. Try again.', { name: c.name });
}
