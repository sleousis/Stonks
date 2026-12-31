import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { LabChoices } from '../../api/lab-choices.service';
import { LabService } from '../../api/lab.service';
import type { LedgerRunDetail, LedgerRunView } from '../../api/models';
import { SystemService } from '../../api/system.service';
import { formatDateTime, humanizeTag } from '../../core/format/format';
import { ApiError } from '../../core/http/api-error';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { CompareResults } from '../../shared/lab-results/compare-results';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { LabNav } from './lab-nav';
import { strategyTitle } from './lab-requests';
import { className } from './ledger.page';
import { BlockNames } from '../studio/block-names';
import { type NamedRun, runGroups, runNames, runNote, runSide } from './run-compare';

/** How many recent runs the two lists offer. */
const PAGE = 100;

/**
 * Two recorded lab runs side by side (REQ-LAB-UI-7). `?a=` and `?b=` name
 * the runs, so a comparison can be bookmarked. With only one named, the
 * other is the newest other run of the same strategy, else the newest run.
 */
@Component({
  selector: 'app-lab-compare-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    CompareResults,
    EmptyState,
    ErrorState,
    LabNav,
    LoadingState,
    PageHeader,
    RouterLink,
    TranslatePipe,
  ],
  template: `
    <app-page-header
      [title]="'Compare lab runs' | t"
      backPath="/lab/ledger"
      [backLabel]="'Lab history' | t"
      [description]="
        'Two recorded runs side by side: settings, tries, test results and curves.' | t
      "
    />
    <app-lab-nav />

    @if (runs.error(); as err) {
      <app-error-state
        [title]="'Could not load the Lab history' | t"
        [error]="err"
        (retry)="runs.reload()"
      />
    } @else if (!runs.hasValue()) {
      <app-loading-state [label]="'Loading the Lab history' | t" [rows]="4" />
    } @else if (options().length < 2) {
      <app-empty-state
        [title]="'Nothing to compare yet' | t"
        [message]="'A comparison needs two recorded lab runs.' | t"
      >
        <a class="btn" routerLink="/lab">{{ 'Test a strategy' | t }}</a>
      </app-empty-state>
    } @else {
      <section class="panel" aria-labelledby="cmp-title">
        <div class="panel-head">
          <h2 id="cmp-title">{{ 'Side by side' | t }}</h2>
        </div>
        <div class="panel-body body">
          <div class="form-grid form-grid-2 wide">
            @for (side of ['a', 'b']; track side) {
              @let picked = side === 'a' ? idA() : idB();
              <div class="field">
                <label [for]="'cmp-' + side">{{ side === 'a' ? 'A' : 'B' }}</label>
                <select
                  class="input"
                  [id]="'cmp-' + side"
                  (change)="pick(side, $any($event.target).value)"
                >
                  @if (!listed(picked)) {
                    <option [value]="picked" selected>{{ 'An older run' | t }}</option>
                  }
                  @for (r of options(); track r.id) {
                    <option [value]="r.id" [selected]="r.id === picked">{{ nameOf(r) }}</option>
                  }
                </select>
              </div>
            }
          </div>
          @if (missing()) {
            <app-empty-state
              [title]="'No such lab run' | t"
              [message]="'It may have been removed. Pick another run above.' | t"
            />
          } @else if (pair.error(); as err) {
            <app-error-state
              [title]="'Could not load the two runs' | t"
              [error]="err"
              (retry)="pair.reload()"
            />
          } @else if (view(); as v) {
            <app-compare-results [a]="v.a" [b]="v.b" [groups]="v.groups" [note]="v.note" />
            <p class="links">
              <a [routerLink]="['/lab/ledger', idA()]">{{ 'Open run A' | t }}</a>
              <a [routerLink]="['/lab/ledger', idB()]">{{ 'Open run B' | t }}</a>
            </p>
          } @else {
            <app-loading-state [label]="'Loading the two runs' | t" [rows]="6" />
          }
        </div>
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .body {
      display: grid;
      gap: var(--space-4);
    }
    .form-grid.wide {
      max-width: none;
    }
    .links {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-5);
      margin: 0;
    }
    .links a {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      @include bp.phone {
        min-height: var(--touch-min);
      }
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class LabComparePage {
  private readonly lab = inject(LabService);
  private readonly system = inject(SystemService);
  private readonly choices = inject(LabChoices);
  private readonly names = inject(BlockNames);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  /** `?a=` and `?b=`: the two run ids. */
  readonly a = input<string>();
  readonly b = input<string>();

  private readonly classes = resource({ loader: () => this.system.strategyClasses() });
  protected readonly runs = resource({ loader: () => this.lab.ledgerRuns({ limit: PAGE }) });
  protected readonly options = computed<LedgerRunView[]>(() =>
    this.runs.hasValue() ? this.runs.value().items : [],
  );

  /** A run named in the address, else the run the other side suggests. */
  protected readonly idA = computed(() => this.a() || this.partner(this.b(), 1));
  protected readonly idB = computed(() => this.b() || this.partner(this.idA(), 0));

  protected readonly pair = resource({
    params: () => {
      const [a, b] = [this.idA(), this.idB()];
      return this.options().length > 1 && a && b ? { a, b } : undefined;
    },
    loader: async ({ params }) => {
      const [a, b] = await Promise.all([
        this.lab.ledgerRun(params.a),
        this.lab.ledgerRun(params.b),
      ]);
      return { a, b };
    },
  });
  protected readonly missing = computed(() => {
    const err = this.pair.error();
    return err instanceof ApiError && err.status === 404;
  });

  protected readonly view = computed(() => {
    if (!this.pair.hasValue()) return null;
    const { a, b } = this.pair.value();
    const [x, y] = [this.named(a), this.named(b)];
    const scoredBy = (name: string) => this.choices.objectiveLabel(name) ?? humanizeTag(name);
    return {
      a: runSide(x),
      b: runSide(y),
      groups: runGroups(x, y, scoredBy, this.names.measure()),
      note: runNote(a, b),
    };
  });

  protected listed(id: string): boolean {
    return this.options().some((r) => r.id === id);
  }

  private readonly runLabels = computed(() => runNames(this.options(), (r) => this.plainName(r)));

  protected nameOf(r: LedgerRunView): string {
    return this.runLabels().get(r.id) ?? this.plainName(r);
  }

  private plainName(r: LedgerRunView): string {
    return `${this.strategyName(r.strategy_class)}, ${formatDateTime(r.started_at)}`;
  }

  protected pick(side: string, id: string): void {
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { a: this.idA(), b: this.idB(), [side]: id },
      replaceUrl: true,
    });
  }

  private named(run: LedgerRunDetail): NamedRun {
    return { name: this.nameOf(run), strategy: this.strategyName(run.strategy_class), run };
  }

  private strategyName(path: string): string {
    const known = this.classes.hasValue()
      ? this.classes.value().find((c) => c.class_path === path)
      : undefined;
    return known ? strategyTitle(known) : className(path);
  }

  /** The newest other run of the same strategy as `id`, else the newest other run. */
  private partner(id: string | undefined, fallback: number): string {
    const runs = this.options();
    if (!id) return runs[fallback]?.id ?? '';
    const others = runs.filter((r) => r.id !== id);
    const cls = runs.find((r) => r.id === id)?.strategy_class;
    return (others.find((r) => r.strategy_class === cls) ?? others[0])?.id ?? '';
  }
}
