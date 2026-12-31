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
import { RouterLink } from '@angular/router';

import { FactorsService } from '../../../api/factors.service';
import { UniversesService } from '../../../api/universes.service';
import { WatchlistsService } from '../../../api/watchlists.service';
import { GuardedSection } from '../../../shared/ui/guarded-section';
import { PageHeader } from '../../../shared/ui/page-header';
import { t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../../shared/ui/states';
import { LabNav } from '../lab-nav';
import { FactorLabRun } from './factor-lab-run';
import { assetClassWords } from '../lab-requests';
import { BasketPicker } from './basket-picker';
import {
  type Basket,
  FORMULA_ROUTE,
  defaultBasket,
  factorMeaning,
  factorName,
  directionText,
  historyText,
} from './factor-requests';
import { FactorTearsheet } from './factor-tearsheet';
import { FactorValues } from './factor-values';
import { FormulaEditor } from './formula-editor';

/**
 * One factor, or a formula of your own (`/lab/factors/formula?expression=`):
 * what it measures, then its values on a date, a tear sheet and a lab run
 * of the `factor` strategy on it.
 */
@Component({
  selector: 'app-factor-detail-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    TranslatePipe,
    RouterLink,
    PageHeader,
    LabNav,
    FormulaEditor,
    FactorValues,
    FactorTearsheet,
    FactorLabRun,
    BasketPicker,
    ErrorState,
    LoadingState,
  ],
  template: `
    <app-page-header
      [title]="heading()"
      backPath="/lab/factors"
      [backLabel]="'Factor library' | t"
      [description]="
        'Check a factor on today’s names, test how well it ranked returns, then test it as a strategy.'
          | t
      "
    >
      @if (!isFormula() && info.hasValue()) {
        <span class="tag mono id-tag">{{ info.value().id }}</span>
      }
    </app-page-header>
    <app-lab-nav />

    @if (isFormula()) {
      <section *appSection class="panel" aria-labelledby="formula-title">
        <div class="panel-head">
          <h2 id="formula-title">{{ 'Expression' | t }}</h2>
        </div>
        <div class="panel-body">
          <p class="lead">
            {{
              'Write a factor in the expression language. It is checked as you type: it must read only the past and compare prices as ratios.'
                | t
            }}
          </p>
          <app-formula-editor [initial]="expression() ?? ''" (valid)="checked.set($event)" />
        </div>
      </section>
    } @else if (info.error(); as err) {
      <app-error-state
        [title]="'Could not load this factor' | t"
        [error]="err"
        (retry)="info.reload()"
      />
    } @else if (!info.hasValue()) {
      <app-loading-state [label]="'Loading the factor' | t" [rows]="4" />
    } @else {
      @let f = info.value();
      <section *appSection class="panel" aria-labelledby="factor-title">
        <div class="panel-head">
          <h2 id="factor-title">{{ 'About this factor' | t }}</h2>
        </div>
        <div class="panel-body">
          <dl class="facts">
            @if (meaning(f); as what) {
              <div>
                <dt>{{ 'What it measures' | t }}</dt>
                <dd>{{ what }}</dd>
              </div>
            }
            <div>
              <dt>{{ 'Why it should work' | t }}</dt>
              <dd>{{ f.hypothesis || ('None written' | t) }}</dd>
            </div>
            <div>
              <dt>{{ 'Better when' | t }}</dt>
              <dd>{{ direction(f.direction) }}</dd>
            </div>
            <div>
              <dt>{{ 'Family' | t }}</dt>
              <dd>{{ f.family }}</dd>
            </div>
            <div>
              <dt>{{ 'Needs' | t }}</dt>
              <dd>{{ history(f.lookback_bars) }}</dd>
            </div>
            <div>
              <dt>{{ 'Works on' | t }}</dt>
              <dd>{{ assets(f.asset_classes) || ('Any asset class' | t) }}</dd>
            </div>
            <div>
              <dt>{{ 'Kind' | t }}</dt>
              <dd>
                @switch (f.kind) {
                  @case ('fundamental') {
                    {{ 'Fundamentals score' | t }}
                  }
                  @case ('screen') {
                    {{ 'Screener figure' | t }}
                  }
                  @default {
                    {{ 'Price and volume formula' | t }}
                  }
                }
              </dd>
            </div>
          </dl>
          @if (f.expression) {
            <details class="formula-fold">
              <summary>
                <span class="disclosure-chev" aria-hidden="true"></span>{{ 'Show formula' | t }}
              </summary>
              <div class="formula">
                <code class="mono">{{ f.expression }}</code>
                <a
                  class="btn btn-tertiary"
                  [routerLink]="['/lab/factors', formulaRoute]"
                  [queryParams]="{ expression: f.expression }"
                  >{{ 'Edit as a formula' | t }}</a
                >
              </div>
            </details>
          }
        </div>
      </section>
    }

    @if (subject(); as s) {
      <section *appSection class="panel" [attr.aria-label]="'Tickers to test' | t">
        <div class="panel-body">
          <app-basket-picker
            idPrefix="fd"
            [basket]="basket()"
            [universes]="universeList()"
            [universesReady]="universes.hasValue()"
            [watchlists]="watchlistList()"
            (basketChange)="basket.set($event)"
          />
        </div>
      </section>

      <section *appSection class="panel" aria-labelledby="values-title">
        <div class="panel-head">
          <h2 id="values-title">{{ 'Values on a date' | t }}</h2>
        </div>
        <div class="panel-body">
          <app-factor-values
            [factor]="s"
            [universes]="universeList()"
            [watchlists]="watchlistList()"
            [sharedBasket]="basket()"
            [statements]="statements()"
          />
        </div>
      </section>

      <section *appSection class="panel" aria-labelledby="tearsheet-title">
        <div class="panel-head">
          <h2 id="tearsheet-title">{{ 'Tear sheet' | t }}</h2>
        </div>
        <div class="panel-body">
          <p class="lead">
            {{
              'How well the factor ranked the returns that followed, per look-ahead, per bucket and per group. Research only: nothing trades.'
                | t
            }}
          </p>
          <app-factor-tearsheet
            [factor]="s"
            [universes]="universeList()"
            [watchlists]="watchlistList()"
            [sharedBasket]="basket()"
          />
        </div>
      </section>

      <section *appSection class="panel" aria-labelledby="run-title">
        <div class="panel-head">
          <h2 id="run-title">{{ 'Test as a strategy' | t }}</h2>
        </div>
        <div class="panel-body">
          <p class="lead">
            {{
              'A lab run of the factor strategy: it holds the top slice of the names by this factor, equal weight, rebalanced on month ends. The lab tunes the slice and runs the robustness tests you pick. If it holds up, you can put it on trial.'
                | t
            }}
          </p>
          <app-factor-lab-run
            [factor]="s"
            [info]="isFormula() || !info.hasValue() ? null : info.value()"
            [universes]="universeList()"
            [watchlists]="watchlistList()"
            [sharedBasket]="basket()"
          />
        </div>
      </section>
    } @else if (isFormula()) {
      <p class="muted waiting">
        {{ 'Values, the tear sheet and a lab run open once the formula checks out.' | t }}
      </p>
    }
  `,
  styleUrl: '../ledger.page.scss',
  styles: `
    @use 'breakpoints' as bp;
    /* The page header and the lab tabs keep their own spacing; the sections
       after them stack on the section gap. */
    :host {
      display: block;
    }
    :host > .panel + .panel,
    :host > .panel + app-error-state,
    :host > .panel + .waiting {
      margin-top: var(--section-gap);
    }
    .mono {
      font-family: var(--font-mono);
      overflow-wrap: anywhere;
    }
    .id-tag {
      display: inline-block;
      margin-top: var(--space-2);
    }
    .tag {
      padding: 0 var(--space-2);
      border: 1px solid var(--rule);
      border-radius: var(--r-tag);
      font-size: var(--text-xs);
      color: var(--ink-2);
    }
    .formula-fold summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      cursor: pointer;
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    .formula {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      padding: var(--space-3);
      border-radius: var(--r-ctl);
      background: var(--sunk);
      .label {
        font-size: var(--text-xs);
        color: var(--ink-2);
      }
      code {
        flex: 1 1 16rem;
        min-width: 0;
      }
      .btn {
        @include bp.phone {
          min-height: var(--touch-min);
        }
      }
    }
    .waiting {
      margin: 0;
    }
  `,
})
export class FactorDetailPage {
  private readonly factors = inject(FactorsService);
  private readonly universesApi = inject(UniversesService);
  private readonly watchlistsApi = inject(WatchlistsService);

  readonly factorId = input.required<string>();
  /** The formula to start from, on `/lab/factors/formula`. */
  readonly expression = input<string>();

  protected readonly formulaRoute = FORMULA_ROUTE;
  protected readonly direction = directionText;
  protected readonly meaning = factorMeaning;
  protected readonly history = historyText;
  protected readonly assets = assetClassWords;
  /** The one basket the three sections below share. */
  protected readonly basket = signal<Basket>(defaultBasket());

  protected readonly isFormula = computed(() => this.factorId() === FORMULA_ROUTE);

  /** The H1 and the tab title: what the factor measures, "Lab" while it loads. */
  protected readonly heading = computed(() => {
    if (this.isFormula()) return t('Your formula');
    if (!this.info.hasValue()) return t('Lab');
    const f = this.info.value();
    return factorName(f);
  });

  protected readonly info = resource({
    params: () => (this.isFormula() ? undefined : { id: this.factorId() }),
    loader: ({ params }) => this.factors.get(params.id),
  });

  /** The formula once it checks out (reset when the page opens another). */
  protected readonly checked = linkedSignal<string | undefined, string | null>({
    source: () => this.expression(),
    computation: () => null,
  });

  /** What the tools below work on: the library id, or the checked formula. */
  protected readonly subject = computed(() => {
    if (this.isFormula()) return this.checked();
    return this.info.hasValue() ? this.info.value().id : null;
  });

  /** The statement tables a library factor reads; a formula reads none. */
  protected readonly statements = computed(() =>
    !this.isFormula() && this.info.hasValue() ? (this.info.value().statements ?? []) : [],
  );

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
    effect(() => {
      if (this.isFormula() || this.info.hasValue()) title.setTitle(`${this.heading()} – Stonks`);
    });
    // No stored universes: start on typed tickers, not on an empty list.
    effect(() => {
      if (!this.universes.hasValue() || this.universes.value().length > 0) return;
      const b = untracked(this.basket);
      if (b.kind === 'universe' && !b.universeId) this.basket.set({ ...b, kind: 'tickers' });
    });
  }
}
