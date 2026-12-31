import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
  untracked,
} from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router } from '@angular/router';

import { FactorsService } from '../../../api/factors.service';
import type { FactorView, RankingSystemView, RankingVersionView } from '../../../api/models';
import { RankingsService } from '../../../api/rankings.service';
import { UniversesService } from '../../../api/universes.service';
import { WatchlistsService } from '../../../api/watchlists.service';
import { SessionService } from '../../../core/auth/session.service';
import { ConfirmService } from '../../../core/confirm/confirm.service';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ToastService } from '../../../core/notify/toast.service';
import { type HasUnsavedChanges, warnBeforeUnload } from '../../../core/router/unsaved-changes';
import { BusyButton } from '../../../shared/ui/busy-button';
import { GuardedSection } from '../../../shared/ui/guarded-section';
import { PageHeader } from '../../../shared/ui/page-header';
import { PermissionNote } from '../../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { BasketPicker } from '../factors/basket-picker';
import { FactorLabRun } from '../factors/factor-lab-run';
import { type Basket, defaultBasket } from '../factors/factor-requests';
import { LabNav } from '../lab-nav';
import { RankTest } from './rank-test';
import { RankedList } from './ranked-list';
import { RankingEditor } from './ranking-editor';
import { NEW_RANKING } from './ranking-route';
import {
  type GroupNode,
  type Missing,
  emptyTree,
  fromSpec,
  toSpec,
  treeErrors,
} from './ranking-tree';
import { RankingVersions } from './ranking-versions';

/** What the person edits: the name, the tree and the rule for missing values. */
interface Draft {
  name: string;
  tree: GroupNode;
  missing: Missing;
}

const print = (d: Draft) => JSON.stringify([d.name.trim(), toSpec(d.tree, d.missing)]);

/**
 * One ranking, top to bottom in the order a person works (REQ-LEAD-RANK-17):
 * pick the factors, see who comes first, test the groups, test it as a
 * strategy, put that on trial. Everything under the editor uses the saved
 * version by its number, so an edit never changes a test under way.
 */
@Component({
  selector: 'app-ranking-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    BasketPicker,
    ErrorState,
    FactorLabRun,
    GuardedSection,
    LabNav,
    LoadingState,
    PageHeader,
    PermissionNote,
    RankTest,
    RankedList,
    RankingEditor,
    RankingVersions,
    TranslatePipe,
  ],
  host: { '(window:beforeunload)': 'onUnload($event)' },
  template: `
    <app-page-header
      [title]="heading()"
      backPath="/lab/rankings"
      [backLabel]="'Rankings' | t"
      [description]="
        'Pick the factors, see who comes first, then test the ranking and trade its best names on paper.'
          | t
      "
    >
      @if (current(); as r) {
        <span stamp class="version">{{ 'Version {n}' | t: { n: r.version } }}</span>
      }
      <!-- One root per block: a block with two buttons lands under the title. -->
      @if (canEdit() && current(); as r) {
        <button actions type="button" class="btn" [appBusy]="saving()" (click)="copy(r)">
          {{ 'Make a copy' | t }}
        </button>
      }
      @if (canEdit() && current(); as r) {
        <button
          actions
          type="button"
          class="btn btn-ghost"
          [appBusy]="saving()"
          (click)="remove(r)"
        >
          {{ 'Delete' | t }}
        </button>
      }
    </app-page-header>
    <app-lab-nav />

    @if (!isNew() && saved.error() && !current()) {
      <app-error-state
        [title]="'Could not load this ranking' | t"
        [error]="saved.error()"
        (retry)="saved.reload()"
      />
    } @else if (!isNew() && !current()) {
      <app-loading-state [label]="'Loading the ranking' | t" [rows]="6" />
    } @else {
      <section *appSection class="panel" aria-labelledby="rk-factors-title">
        <div class="panel-head">
          <h2 id="rk-factors-title">{{ 'Factors and weights' | t }}</h2>
        </div>
        <div class="panel-body">
          <form class="editor" novalidate (submit)="$event.preventDefault(); save()">
            <div class="field name-field">
              <label for="rk-name">{{ 'Name' | t }}</label>
              <input
                id="rk-name"
                class="input"
                maxlength="80"
                autocomplete="off"
                [placeholder]="'e.g. Trend and value' | t"
                [value]="draft().name"
                [disabled]="!canEdit()"
                [attr.aria-invalid]="!!errors()['name']"
                [attr.aria-describedby]="errors()['name'] ? 'rk-name-error' : null"
                (input)="patch({ name: $any($event.target).value })"
              />
              @if (errors()['name']; as e) {
                <span class="error" id="rk-name-error">{{ e }}</span>
              }
            </div>
            @if (factors.error(); as err) {
              <app-error-state
                [title]="'Could not load the factor library' | t"
                [error]="err"
                (retry)="factors.reload()"
              />
            } @else if (!factors.hasValue()) {
              <app-loading-state [label]="'Loading the factor library' | t" [rows]="4" />
            } @else {
              <app-ranking-editor
                [tree]="draft().tree"
                (treeChange)="patch({ tree: $event })"
                [name]="draft().name"
                (nameChange)="patch({ name: $event })"
                [catalog]="catalog()"
                [errors]="errors()"
                [readonly]="!canEdit()"
              />
            }
            <div class="field missing-field">
              <label for="rk-missing">{{ 'A name with no value for a factor' | t }}</label>
              <select
                id="rk-missing"
                class="input"
                [disabled]="!canEdit()"
                (change)="patch({ missing: $any($event.target).value })"
              >
                <option value="middle" [selected]="draft().missing === 'middle'">
                  {{ 'Goes in the middle for that factor' | t }}
                </option>
                <option value="lowest" [selected]="draft().missing === 'lowest'">
                  {{ 'Goes last for that factor' | t }}
                </option>
              </select>
            </div>
            <div class="actions">
              @if (canEdit()) {
                <button
                  class="btn btn-primary"
                  type="submit"
                  [disabled]="saving() || (!isNew() && !dirty())"
                >
                  {{ saveLabel() }}
                </button>
                @if (dirty() && current()) {
                  <button type="button" class="btn btn-ghost" (click)="undo()">
                    {{ 'Undo my changes' | t }}
                  </button>
                }
              } @else {
                <app-permission-note permission="lab.run" instead />
              }
            </div>
          </form>
        </div>
      </section>

      @if (current(); as r) {
        @if (dirty()) {
          <p class="callout waiting" data-tone="neutral" role="status">
            {{
              'Everything below uses version {n}. Save to use your changes.' | t: { n: r.version }
            }}
          </p>
        }
        <section *appSection class="panel" [attr.aria-label]="'Tickers to test' | t">
          <div class="panel-body">
            <app-basket-picker
              idPrefix="rk"
              [basket]="basket()"
              [universes]="universeList()"
              [universesReady]="universes.hasValue()"
              [watchlists]="watchlistList()"
              (basketChange)="basket.set($event)"
            />
          </div>
        </section>

        <!-- A new version starts these again: a result always belongs to the
             version it names. A job already running goes on in Jobs. -->
        @for (ref of refs(); track ref) {
          <section *appSection class="panel" aria-labelledby="rk-list-title">
            <div class="panel-head">
              <h2 id="rk-list-title">{{ 'Who comes first' | t }}</h2>
            </div>
            <div class="panel-body">
              <app-ranked-list
                [ref]="ref"
                [basket]="basket()"
                [watchlists]="watchlistList()"
                [catalog]="catalog()"
              />
            </div>
          </section>

          <section *appSection class="panel" aria-labelledby="rk-test-title">
            <div class="panel-head">
              <h2 id="rk-test-title">{{ 'Did it work before?' | t }}</h2>
            </div>
            <div class="panel-body">
              <p class="lead">
                {{
                  'A rank test splits the names into groups by score and trades each group on past prices. If the ranking works, the first group earns more than the last.'
                    | t
                }}
              </p>
              <app-rank-test [ref]="ref" [basket]="basket()" [watchlists]="watchlistList()" />
            </div>
          </section>

          <section *appSection class="panel" aria-labelledby="rk-run-title">
            <div class="panel-head">
              <h2 id="rk-run-title">{{ 'Test as a strategy' | t }}</h2>
            </div>
            <div class="panel-body">
              <p class="lead">
                {{
                  'The strategy holds the best names by this ranking and changes them each month end. It keeps version {n} for good, so later edits never change it. If it holds up, you can put it on trial and follow it on paper.'
                    | t: { n: r.version }
                }}
              </p>
              <app-factor-lab-run
                [factor]="ref"
                [name]="r.name"
                [universes]="universeList()"
                [watchlists]="watchlistList()"
                [sharedBasket]="basket()"
                (registered)="history.reload()"
              />
            </div>
          </section>
        }

        <section *appSection class="panel" aria-labelledby="rk-versions-title">
          <div class="panel-head">
            <h2 id="rk-versions-title">{{ 'Versions' | t }}</h2>
          </div>
          <div class="panel-body">
            @if (history.error(); as err) {
              <app-error-state
                [title]="'Could not load the versions' | t"
                [error]="err"
                (retry)="history.reload()"
              />
            } @else if (!history.hasValue()) {
              <app-loading-state [label]="'Loading the versions' | t" [rows]="2" />
            } @else {
              <app-ranking-versions
                [history]="history.value()"
                [catalog]="catalog()"
                [canEdit]="canEdit()"
                [busy]="saving()"
                (restore)="restore(r, $event)"
              />
            }
          </div>
        </section>
      } @else {
        <p class="muted waiting">
          {{ 'Save the ranking to see who comes first, test it and trade it on paper.' | t }}
        </p>
      }
    }
  `,
  styleUrl: '../ledger.page.scss',
  styles: `
    @use 'breakpoints' as bp;
    :host > .panel + .panel,
    :host > .panel + .waiting,
    :host > .waiting + .panel {
      margin-top: var(--section-gap);
    }
    .waiting {
      margin-bottom: 0;
    }
    .version {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .editor {
      display: grid;
      gap: var(--space-5);
    }
    .name-field,
    .missing-field {
      max-width: 28rem;
      margin: 0;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3);
      @include bp.phone {
        .btn-primary {
          flex: 1 1 100%;
        }
      }
    }
  `,
})
export class RankingPage implements HasUnsavedChanges {
  private readonly rankings = inject(RankingsService);
  private readonly library = inject(FactorsService);
  private readonly universesApi = inject(UniversesService);
  private readonly watchlistsApi = inject(WatchlistsService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly router = inject(Router);

  readonly rankingId = input.required<string>();

  protected readonly isNew = computed(() => this.rankingId() === NEW_RANKING);
  protected readonly canEdit = computed(() => this.session.can('lab.run'));
  protected readonly saving = signal(false);
  protected readonly tried = signal(false);

  protected readonly saved = resource({
    params: () => (this.isNew() ? undefined : { id: this.rankingId() }),
    loader: ({ params }) => this.rankings.get(params.id),
  });
  /** The saved ranking on screen, kept while the next one loads after a save. */
  protected readonly current = linkedSignal<
    { id: string; loaded: RankingSystemView | null },
    RankingSystemView | null
  >({
    source: () => ({
      id: this.rankingId(),
      loaded: this.saved.hasValue() ? (this.saved.value() ?? null) : null,
    }),
    computation: ({ id, loaded }, prev) =>
      loaded?.id === id ? loaded : prev?.value?.id === id ? prev.value : null,
  });
  /** What is saved, as a draft: the edits are measured against it. */
  private readonly base = computed<Draft>(() => {
    const r = this.current();
    return r
      ? { name: r.name, tree: fromSpec(r.spec), missing: r.spec.missing ?? 'middle' }
      : { name: '', tree: emptyTree(), missing: 'middle' };
  });
  protected readonly draft = linkedSignal<Draft>(() => this.base());
  protected readonly dirty = computed(() => print(this.draft()) !== print(this.base()));
  private readonly treeChanged = computed(() => {
    const spec = (d: Draft) => JSON.stringify(toSpec(d.tree, d.missing));
    return spec(this.draft()) !== spec(this.base());
  });
  protected readonly errors = computed(() =>
    this.tried() ? treeErrors(this.draft().name, this.draft().tree) : {},
  );

  protected readonly heading = computed(() => this.current()?.name ?? t('New ranking'));
  protected readonly saveLabel = computed(() => {
    if (this.saving()) return t('Saving');
    const r = this.current();
    if (!r) return t('Save the ranking');
    return this.treeChanged() ? t('Save as version {n}', { n: r.version + 1 }) : t('Save');
  });
  /** The saved version by number, `rks_...@3`, for everything under the editor. */
  protected readonly refs = computed(() => {
    const r = this.current();
    return r ? [`${r.id}@${r.version}`] : [];
  });

  protected readonly factors = resource({ loader: () => this.library.list() });
  protected readonly catalog = computed<ReadonlyMap<string, FactorView>>(
    () =>
      new Map((this.factors.hasValue() ? this.factors.value().factors : []).map((f) => [f.id, f])),
  );
  protected readonly history = resource({
    params: () => {
      const r = this.current();
      return r ? { id: r.id, version: r.version } : undefined;
    },
    loader: ({ params }) => this.rankings.versions(params.id),
  });

  protected readonly basket = signal<Basket>(defaultBasket());
  protected readonly universes = resource({ loader: () => this.universesApi.list() });
  private readonly watchlists = resource({ loader: () => this.watchlistsApi.list(true) });
  protected readonly universeList = computed(() =>
    this.universes.hasValue() ? this.universes.value() : [],
  );
  protected readonly watchlistList = computed(() =>
    this.watchlists.hasValue() ? this.watchlists.value() : [],
  );

  constructor() {
    const title = inject(Title);
    effect(() => title.setTitle(`${this.heading()} – Stonks`));
    // No stored universes: start on typed tickers, not on an empty list.
    effect(() => {
      if (!this.universes.hasValue() || this.universes.value().length > 0) return;
      const b = untracked(this.basket);
      if (b.kind === 'universe' && !b.universeId) this.basket.set({ ...b, kind: 'tickers' });
    });
  }

  hasUnsavedChanges(): boolean {
    return this.canEdit() && this.dirty();
  }

  protected onUnload(event: BeforeUnloadEvent): void {
    warnBeforeUnload(event, this.hasUnsavedChanges());
  }

  protected patch(p: Partial<Draft>): void {
    this.draft.update((d) => ({ ...d, ...p }));
  }

  protected undo(): void {
    this.draft.set(this.base());
    this.tried.set(false);
  }

  protected async save(): Promise<void> {
    if (!this.canEdit() || this.saving()) return;
    this.tried.set(true);
    const { name, tree, missing } = this.draft();
    if (Object.keys(treeErrors(name, tree)).length) return;
    const before = this.current();
    const spec = toSpec(tree, missing);
    await this.write(async () => {
      if (!before) {
        const made = await this.rankings.create({ name: name.trim(), spec });
        this.toasts.success(t('Saved {name}.', { name: made.name }));
        await this.open(made);
        return;
      }
      const now = await this.rankings.update(before.id, {
        name: name.trim(),
        spec: this.treeChanged() ? spec : undefined,
      });
      this.current.set(now);
      this.toasts.success(
        now.version === before.version
          ? t('Saved.')
          : t('Saved as version {n}.', { n: now.version }),
      );
    });
  }

  /** An older version comes back as the next one, so nothing is ever lost. */
  protected async restore(r: RankingSystemView, old: RankingVersionView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Bring back version {n}?', { n: old.version }),
      message: this.dirty()
        ? t(
            'It is saved as version {next}. Changes you have not saved are dropped. Strategies keep the version they have.',
            { next: r.version + 1 },
          )
        : t('It is saved as version {next}. Strategies keep the version they have.', {
            next: r.version + 1,
          }),
      confirmLabel: t('Bring back'),
    });
    if (!ok) return;
    await this.write(async () => {
      const now = await this.rankings.update(r.id, { spec: old.spec });
      this.current.set(now);
      this.toasts.success(
        now.version === r.version
          ? t('Version {n} is the same as the current one.', { n: old.version })
          : t('Saved as version {n}.', { n: now.version }),
      );
    });
  }

  protected async copy(r: RankingSystemView): Promise<void> {
    if (this.dirty() && !(await this.dropChanges())) return;
    await this.write(async () => {
      const made = await this.rankings.create({
        name: t('{name} copy', { name: r.name }).slice(0, 80),
        copy_of: r.id,
      });
      this.undo();
      this.toasts.success(t('Made {name}.', { name: made.name }));
      await this.open(made);
    });
  }

  protected async remove(r: RankingSystemView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Delete {name}?', { name: r.name }),
      message: t(
        'The ranking and its versions are gone for good. Strategies and saved screens that use it keep their own copy and go on as before.',
      ),
      confirmLabel: t('Delete'),
      tone: 'danger',
    });
    if (!ok) return;
    await this.write(async () => {
      await this.rankings.remove(r.id);
      this.undo();
      this.toasts.success(t('Deleted {name}.', { name: r.name }));
      await this.router.navigate(['/lab/rankings']);
    });
  }

  private dropChanges(): Promise<boolean> {
    return this.confirm.confirm({
      title: t('Copy the saved version?'),
      message: t('The copy has the saved version. Changes you have not saved are dropped.'),
      confirmLabel: t('Make a copy'),
    });
  }

  /** Shows a ranking just made. The draft is saved, so leaving asks nothing. */
  private async open(made: RankingSystemView): Promise<void> {
    this.current.set(made);
    this.tried.set(false);
    await this.router.navigate(['/lab/rankings', made.id], { replaceUrl: this.isNew() });
  }

  /** One write at a time. A refusal is already on screen as a toast. */
  private async write(work: () => Promise<void>): Promise<void> {
    this.saving.set(true);
    try {
      await work();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.saving.set(false);
    }
  }
}
