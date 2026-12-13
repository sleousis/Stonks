import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { PortfolioService } from '../../api/portfolio.service';
import { formatDate, formatNumber } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { bookState } from '../../shared/ui/no-book';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/**
 * Portfolio > Portfolios: how the latest trading run built the picked
 * portfolio (REQ-PORT-CON-16). The constructor's name, every knob value,
 * and for each knob that changed since the run before its old and new
 * value. Nothing loads without a portfolio.
 */
@Component({
  selector: 'app-construction-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, ErrorState, LoadingState],
  template: `
    @if (book() === 'ready') {
      <section class="page-section" aria-labelledby="construction-title">
        <div class="section-head">
          <h2 id="construction-title">{{ 'How the last run built this portfolio' | t }}</h2>
        </div>
        @if (view.error(); as err) {
          <app-error-state
            [title]="'Could not load how this portfolio is built' | t"
            [error]="err"
            (retry)="view.reload()"
          />
        } @else if (!view.hasValue()) {
          <app-loading-state [label]="'Loading how this portfolio is built' | t" [rows]="2" />
        } @else {
          @let c = view.value();
          @if (!c.recorded) {
            <p class="muted empty">
              {{ 'The constructor and its settings show here after the next trading run.' | t }}
            </p>
          } @else {
            <p class="lead">{{ lead() }}</p>
            @if (c.method_changed) {
              <p class="callout" data-tone="warn" role="status">
                {{ 'The constructor changed since the run before.' | t }}
              </p>
            }
            <ul class="knobs" [attr.aria-label]="'Constructor settings' | t">
              @for (k of c.knobs; track k.name) {
                <li [class.changed]="k.changed">
                  <span class="name">{{ k.name }}</span>
                  <span class="num value">{{ show(k.value) }}</span>
                  @if (k.changed) {
                    <span class="was">{{ 'was {value}' | t: { value: show(k.previous) } }}</span>
                  }
                </li>
              }
            </ul>
          }
        }
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .lead {
      margin: 0 0 var(--space-3, 0.75rem);
    }
    .knobs {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      gap: var(--space-1, 0.25rem);
    }
    .knobs li {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2, 0.5rem);
      align-items: baseline;
      min-height: 44px;
      padding: var(--space-1, 0.25rem) 0;
      border-bottom: 1px solid var(--border-subtle, transparent);
    }
    .name {
      flex: 1 1 12rem;
      overflow-wrap: anywhere;
    }
    .changed .value {
      font-weight: 600;
    }
    .was {
      color: var(--text-muted, inherit);
    }
  `,
})
export class ConstructionPanel {
  private readonly api = inject(PortfolioService);
  private readonly ctx = inject(PortfolioContextService);

  protected readonly book = computed(() => bookState(this.ctx));
  protected readonly view = resource({
    params: () => (this.book() === 'ready' ? { portfolio: this.ctx.selectedId() } : undefined),
    loader: () => this.api.construction(),
  });

  /** "Constructor inverse_vol, run of 4 Dec. Settings changed since the run of 3 Dec: 1." */
  protected readonly lead = computed(() => {
    if (!this.view.hasValue()) return '';
    const c = this.view.value();
    const head = t('Constructor {method}, run of {day}.', {
      method: c.method ?? '',
      day: c.as_of ? formatDate(c.as_of) : '',
    });
    if (!c.previous_as_of) return head;
    const changed = (c.knobs ?? []).filter((k) => k.changed).length;
    const before = formatDate(c.previous_as_of);
    const tail = changed
      ? t('Settings changed since the run of {day}: {n}.', { n: changed, day: before })
      : t('No setting changed since the run of {day}.', { day: before });
    return `${head} ${tail}`;
  });

  protected show(value: unknown): string {
    if (value === null || value === undefined) return t('not set');
    if (typeof value === 'number') return formatNumber(value, { digits: 4 });
    if (typeof value === 'object') return JSON.stringify(value);
    return String(value);
  }
}
