import { ChangeDetectionStrategy, Component, inject, input, resource } from '@angular/core';
import { RouterLink } from '@angular/router';

import { MarketService } from '../../api/market.service';
import { formatDate } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

const TIMING: Record<string, string> = {
  before: msg('before the open'),
  during: msg('during the session'),
  after: msg('after the close'),
};

/** Only http and https links leave the console. */
export function webLink(url: string | null | undefined): string | null {
  return url && /^https?:\/\//i.test(url) ? url : null;
}

/**
 * The instrument page's facts next to the chart (REQ-UNIV-MKT-9): profile,
 * next earnings and ex-dividend dates, recent filings and news, and the
 * universes and screens it belongs to. Each part shows what it has.
 */
@Component({
  selector: 'app-instrument-facts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, LoadingState, ErrorState, EmptyState, TranslatePipe],
  template: `
    <section class="page-section facts" aria-labelledby="facts-title">
      <header class="section-head">
        <h2 id="facts-title">{{ 'About {ticker}' | t: { ticker: ticker() } }}</h2>
      </header>
      @if (info.error(); as err) {
        @if (notFound(err)) {
          <app-empty-state
            [title]="'No profile stored' | t"
            [message]="
              'Stonks has prices but no profile for this ticker yet. The next metadata update adds it.'
                | t
            "
          />
        } @else {
          <app-error-state
            [title]="'Could not load the profile' | t"
            [error]="err"
            (retry)="info.reload()"
          />
        }
      } @else if (!info.hasValue()) {
        <app-loading-state [label]="'Loading the profile' | t" [rows]="4" />
      } @else {
        @let o = info.value();
        @let universes = o.universes ?? [];
        @let screens = o.screens ?? [];
        @let filings = o.filings ?? [];
        @let news = o.news ?? [];
        @if (o.profile.name) {
          <p class="name">{{ o.profile.name }}</p>
        }
        <dl class="grid">
          <div>
            <dt>{{ 'Exchange' | t }}</dt>
            <dd>{{ o.profile.exchange ?? ('Not stored' | t) }}</dd>
          </div>
          <div>
            <dt>{{ 'Currency' | t }}</dt>
            <dd>{{ o.profile.currency ?? ('Not stored' | t) }}</dd>
          </div>
          <div>
            <dt>{{ 'Sector' | t }}</dt>
            <dd>{{ o.profile.sector ?? ('Not stored' | t) }}</dd>
          </div>
          <div>
            <dt>{{ 'Industry' | t }}</dt>
            <dd>{{ o.profile.industry ?? ('Not stored' | t) }}</dd>
          </div>
          <div>
            <dt>{{ 'Country' | t }}</dt>
            <dd>{{ o.profile.country ?? ('Not stored' | t) }}</dd>
          </div>
          <div>
            <dt>{{ 'Next earnings' | t }}</dt>
            <dd class="num-text">
              @if (o.next_earnings; as e) {
                {{ date(e.report_date)
                }}{{ e.before_after_market ? ', ' + timing(e.before_after_market) : '' }}
              } @else {
                {{ 'None in the next 4 months' | t }}
              }
            </dd>
          </div>
          <div>
            <dt>{{ 'Next ex-dividend' | t }}</dt>
            <dd class="num-text">
              @if (o.next_dividend; as d) {
                {{ date(d.ex_date) }}
              } @else {
                {{ 'None in the next 4 months' | t }}
              }
            </dd>
          </div>
          @if (link(o.profile.web_url); as href) {
            <div>
              <dt>{{ 'Website' | t }}</dt>
              <dd>
                <a [href]="href" target="_blank" rel="noopener noreferrer"
                  >{{ href
                  }}<span class="visually-hidden"> {{ '(opens in a new tab)' | t }}</span></a
                >
              </dd>
            </div>
          }
        </dl>
        @if (o.profile.description) {
          <details class="about">
            <summary>{{ 'What the company does' | t }}</summary>
            <p>{{ o.profile.description }}</p>
          </details>
        }
        <div class="links">
          <div>
            <h3>{{ 'Universes' | t }}</h3>
            @if (universes.length) {
              <ul>
                @for (u of universes; track u.id) {
                  <li>
                    <a [routerLink]="['/universes', u.id]">{{ u.name || u.id }}</a>
                  </li>
                }
              </ul>
            } @else {
              <p class="muted">{{ 'In none of the universes you can see today.' | t }}</p>
            }
          </div>
          <div>
            <h3>{{ 'Your screens' | t }}</h3>
            @if (screens.length) {
              <ul>
                @for (s of screens; track s.id) {
                  <li>
                    <a routerLink="/screener">{{ s.name }}</a>
                    <span class="muted num-text">
                      {{ 'since {date}' | t: { date: date(s.since) } }}</span
                    >
                  </li>
                }
              </ul>
            } @else {
              <p class="muted">
                {{ 'None of your screens with alerts matched it on their last run.' | t }}
              </p>
            }
          </div>
        </div>
        @if (filings.length) {
          <h3>{{ 'Recent filings' | t }}</h3>
          <ul class="list">
            @for (f of filings; track f.accepted_at + f.form) {
              <li>
                <span class="num-text">{{ date(f.accepted_at) }}</span>
                {{ f.form }}: {{ filingWhat(f) }}
                @if (link(f.url); as href) {
                  <a [href]="href" target="_blank" rel="noopener noreferrer"
                    >{{ 'Open on SEC' | t
                    }}<span class="visually-hidden"> {{ '(opens in a new tab)' | t }}</span></a
                  >
                }
              </li>
            }
          </ul>
        }
        @if (news.length) {
          <h3>{{ 'News' | t }}</h3>
          <ul class="list">
            @for (n of news; track n.published_at + n.title) {
              <li>
                <span class="num-text">{{ date(n.published_at) }}</span>
                @if (link(n.url); as href) {
                  <a [href]="href" target="_blank" rel="noopener noreferrer"
                    >{{ n.title
                    }}<span class="visually-hidden"> {{ '(opens in a new tab)' | t }}</span></a
                  >
                } @else {
                  {{ n.title }}
                }
              </li>
            }
          </ul>
        }
        <p class="more">
          <a routerLink="/calendar" [queryParams]="{ scope: 'tickers', tickers: ticker() }">{{
            'Its calendar and news' | t
          }}</a>
        </p>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .name {
      font-size: var(--text-md);
      margin: var(--space-2) 0;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(10rem, 1fr));
      gap: var(--space-3);
      margin: 0;
    }
    dt {
      font-size: var(--text-sm);
      color: var(--ink-2);
    }
    dd {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .links {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
      gap: var(--space-4);
      margin-top: var(--space-4);
    }
    h3 {
      font-size: var(--text-sm);
      margin: var(--space-4) 0 var(--space-2);
    }
    ul {
      margin: 0;
      padding-left: var(--space-4);
    }
    li {
      min-height: 44px;
      display: list-item;
      line-height: 44px;
    }
    /* The whole row height is the target, not the text alone. */
    .links li a {
      display: inline-flex;
      align-items: center;
      min-height: 44px;
      line-height: 1.5;
    }
    .list li {
      line-height: 1.5;
      padding: var(--space-1) 0;
    }
    .muted {
      color: var(--ink-2);
    }
    .about summary {
      min-height: 44px;
      cursor: pointer;
      display: flex;
      align-items: center;
    }
    .more a {
      display: inline-flex;
      min-height: 44px;
      align-items: center;
    }
  `,
})
export class InstrumentFacts {
  readonly ticker = input.required<string>();
  private readonly api = inject(MarketService);

  protected readonly info = resource({
    params: () => this.ticker() || undefined,
    loader: ({ params }) => this.api.instrumentOverview(params),
  });

  protected date(value: string): string {
    return formatDate(value);
  }

  protected timing(value: string): string {
    return TIMING[value] ? t(TIMING[value]) : value;
  }

  protected link(url: string | null | undefined): string | null {
    return webLink(url);
  }

  protected filingWhat(f: { item_names?: string[]; items?: string[] }): string {
    return (f.item_names ?? []).join(', ') || (f.items ?? []).join(', ');
  }

  protected notFound(err: unknown): boolean {
    return (err as { status?: number } | null)?.status === 404;
  }
}
