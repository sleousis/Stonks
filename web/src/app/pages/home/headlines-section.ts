import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  signal,
  booleanAttribute,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { formatAgoFull } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PLAN_COPY } from '../../shared/ui/data-plan-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { HomeStore } from './home-store';
import { UNREAD, httpsUrl } from './markets-view';

/** Headlines shown before "Show more". */
export const HEADLINES_SHOWN = 5;

/**
 * Headlines about what you hold and watch, newest first (REQ-UX-TODAY-15).
 * A headline is outside text: it is bound as text, never as markup, keeps
 * its own writing direction, and links only to an https address.
 */
@Component({
  selector: 'app-headlines-section',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink, ErrorState, LoadingState],
  template: `
    @if (shown && (lead() || !store.markets.error())) {
      <section class="page-section" aria-labelledby="home-headlines">
        <header class="section-head">
          <h2 id="home-headlines">{{ 'Headlines' | t }}</h2>
          <a routerLink="/calendar" class="text-link">{{ 'Calendar and news' | t }}</a>
        </header>
        @if (store.markets.error(); as err) {
          <div class="section-body">
            <app-error-state
              [title]="'Could not load the markets' | t"
              [error]="err"
              (retry)="store.markets.reload()"
            />
          </div>
        } @else if (!view()) {
          <div class="section-body">
            <app-loading-state [label]="'Loading the headlines' | t" [rows]="4" />
          </div>
        } @else if (all().length === 0) {
          <p class="hint">
            @if (unread()) {
              {{ unreadText | t }}
            } @else if (noSource()) {
              {{ plan.what | t }}
              @if (canLoad()) {
                {{ plan.admin | t }}
                <a class="text-link" [routerLink]="plan.link.path">{{ plan.link.label | t }}</a>
              } @else {
                {{ 'Your admin can add a plan that includes it.' | t }}
              }
            } @else {
              {{ 'No headlines in the last few days.' | t }}
            }
          </p>
        } @else {
          <ul class="stories" id="home-headline-list" [attr.aria-label]="'Headlines' | t">
            @for (h of stories(); track h.id) {
              <li>
                @if (h.url) {
                  <a class="title" [href]="h.url" target="_blank" rel="noopener noreferrer"
                    ><bdi>{{ h.title }}</bdi
                    ><span class="visually-hidden"> {{ '(opens in a new tab)' | t }}</span></a
                  >
                } @else {
                  <p class="title">
                    <bdi>{{ h.title }}</bdi>
                  </p>
                }
                <p class="meta">
                  <time class="num-text" [attr.datetime]="h.ago.datetime" [title]="h.ago.full">{{
                    h.ago.text
                  }}</time>
                  @if (h.source) {
                    <bdi>{{ h.source }}</bdi>
                  }
                  @for (ticker of h.tickers; track ticker) {
                    <span class="ticker">{{ ticker }}</span>
                  }
                </p>
              </li>
            }
          </ul>
          @if (all().length > few) {
            <button
              type="button"
              class="text-link more"
              aria-controls="home-headline-list"
              [attr.aria-expanded]="open()"
              (click)="open.set(!open())"
            >
              {{ open() ? ('Show fewer' | t) : ('Show {n} more' | t: { n: all().length - few }) }}
            </button>
          }
          @if (view()?.headlines_about === 'market') {
            <p class="hint">
              {{ 'About the indices, until you hold or watch something of your own.' | t }}
            </p>
          }
        }
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .stories {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      gap: var(--space-1);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .title {
      max-width: var(--measure);
      color: var(--ink);
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
      line-height: 1.4;
      overflow-wrap: anywhere;
      text-decoration: none;
    }
    a.title {
      @include bp.coarse {
        padding-block: calc((var(--touch-min) - 1.4em) / 2);
      }
    }
    a.title:hover,
    a.title:focus-visible {
      text-decoration: underline;
      text-underline-offset: 3px;
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 0 var(--space-3);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .meta .ticker {
      color: var(--ink-2);
    }
    .more {
      min-height: var(--touch-min);
      margin-block: 0;
    }
    .hint {
      padding-top: var(--space-3);
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .hint .text-link {
      margin-left: var(--space-1);

      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class HeadlinesSection {
  /** The first of the markets sections on the page: it says when the read failed. */
  readonly lead = input(false, { transform: booleanAttribute });

  protected readonly shown = true;
  protected readonly few = HEADLINES_SHOWN;
  protected readonly plan = PLAN_COPY.news;
  protected readonly open = signal(false);
  protected readonly store = inject(HomeStore);
  private readonly session = inject(SessionService);

  constructor() {
    this.store.need('markets');
  }

  protected readonly view = computed(() =>
    this.store.markets.hasValue() ? this.store.markets.value() : null,
  );
  protected readonly all = computed(() =>
    (this.view()?.headlines ?? []).map((h) => ({
      id: h.id,
      title: h.title,
      source: h.source_name ?? null,
      url: httpsUrl(h.url),
      tickers: h.tickers,
      ago: formatAgoFull(h.published_at),
    })),
  );
  protected readonly stories = computed(() =>
    this.open() ? this.all() : this.all().slice(0, HEADLINES_SHOWN),
  );
  protected readonly noSource = computed(() => !!this.view()?.missing.includes('news'));
  protected readonly unreadText = UNREAD;
  protected readonly unread = computed(() => !!this.view()?.unread.includes('news'));
  protected readonly canLoad = computed(() => this.session.can('operations.run'));
}
