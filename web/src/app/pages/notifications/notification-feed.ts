import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';
import { Router, RouterLink, type UrlTree } from '@angular/router';

import type { FeedItemView, ListNotificationsData } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatAgo, formatDateTime, formatTime, formatWeekday } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';
import { queryState } from '../../core/router/url-state';
import { nextTradingRun } from '../../core/schedule/job-labels';
import { TradingDayService } from '../../core/schedule/trading-day.service';
import { NotificationFeedService, appLink } from '../../core/notify/notification-feed.service';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { levelPill } from '../../shared/ui/alerts-panel';
import { ModeStamp } from '../../shared/ui/mode-stamp';
import { Segmented, type SegmentOption } from '../../shared/ui/segmented';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { CategoryGlyph } from './category-glyph';

/** Items per page; the API allows up to 200. */
export const FEED_PAGE = 30;

const CATEGORY_LABELS: Record<string, string> = {
  signal: msg('Signal'),
  price_alert: msg('Price alert'),
  event_alert: msg('Upcoming event'),
  screen_alert: msg('Screen alert'),
  order: msg('Order'),
  fill: msg('Fill'),
  risk: msg('Risk'),
  briefing: msg('Briefing'),
  system: msg('System'),
  deploy: msg('Update'),
};

type FeedQuery = NonNullable<ListNotificationsData['query']>;
type FeedCategory = NonNullable<FeedQuery['category']>[number];

/**
 * The feed's kinds filter (REQ-NOTIF-FEED-6): each choice and the
 * categories it shows. Fills sit with orders, briefings and updates with
 * system news.
 */
export const KIND_FILTERS: readonly {
  value: string;
  label: string;
  categories: readonly FeedCategory[];
}[] = [
  { value: 'all', label: msg('All kinds'), categories: [] },
  { value: 'signal', label: msg('Signals'), categories: ['signal'] },
  { value: 'order', label: msg('Orders and fills'), categories: ['order', 'fill'] },
  { value: 'risk', label: msg('Risk alerts'), categories: ['risk'] },
  { value: 'system', label: msg('System'), categories: ['system', 'briefing', 'deploy'] },
  { value: 'price', label: msg('Price alerts'), categories: ['price_alert'] },
  { value: 'event', label: msg('Upcoming events'), categories: ['event_alert'] },
  { value: 'screen', label: msg('Screen alerts'), categories: ['screen_alert'] },
];

/** The categories one kinds choice asks the API for; undefined for all. */
export function kindCategories(kind: string): FeedCategory[] | undefined {
  const found = KIND_FILTERS.find((k) => k.value === kind);
  return found && found.categories.length ? [...found.categories] : undefined;
}

/** "Signal", "Order", or the category itself with a capital. */
export function categoryLabel(category: string | null): string {
  if (!category) return t('General');
  const label = CATEGORY_LABELS[category];
  return label ? t(label) : category[0].toUpperCase() + category.slice(1);
}

/**
 * The inbox, newest first: everything the server sent the trader, whatever
 * the push, email and webhook settings are. Each row has its category's
 * glyph; unread rows carry an accent tint and the word "Unread"; a deep
 * link opens the page it is about.
 */
@Component({
  selector: 'app-notification-feed',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    RouterLink,
    Segmented,
    StatusPill,
    LoadingState,
    EmptyState,
    ErrorState,
    CategoryGlyph,
    ModeStamp,
    TranslatePipe,
    PrivateTextPipe,
  ],
  template: `
    <section class="page-section" aria-labelledby="feed-title">
      <header class="section-head head">
        <!-- The Inbox tab names this already; the heading stays for screen readers (F49). -->
        <h2 id="feed-title" class="feed-title">
          <span class="visually-hidden">{{ 'Inbox' | t }}</span>
          @if (unread() > 0) {
            <span class="count">{{ '{n} unread' | t: { n: unread() } }}</span>
          }
        </h2>
        @if (showTools()) {
          <div class="tools">
            <app-segmented
              [label]="'Show' | t"
              [options]="filters"
              [value]="show()"
              (valueChange)="setShow($event)"
            />
            <label class="kind-field">
              <span class="visually-hidden">{{ 'Kind of notification' | t }}</span>
              <select
                class="input kind-select"
                data-testid="feed-kind"
                [value]="kind()"
                (change)="setKind($any($event.target).value)"
              >
                @for (k of kinds; track k.value) {
                  <option [value]="k.value" [selected]="k.value === kind()">
                    {{ k.label | t }}
                  </option>
                }
              </select>
            </label>
            <button
              type="button"
              class="btn"
              [disabled]="unread() === 0 || !canMark()"
              [appBusy]="busy()"
              (click)="markAll()"
            >
              {{ 'Mark all read' | t }}
            </button>
            @if (items().length > 0) {
              <button type="button" class="btn btn-ghost" [appBusy]="busy()" (click)="clearAll()">
                {{ 'Clear feed' | t }}
              </button>
            }
          </div>
        }
      </header>

      @if (feed.error(); as err) {
        <div class="section-body">
          <app-error-state
            [title]="'Could not load notifications' | t"
            [error]="err"
            (retry)="feed.reload()"
          />
        </div>
      } @else if (!feed.hasValue()) {
        <div class="section-body">
          <app-loading-state [label]="'Loading notifications' | t" [rows]="5" />
        </div>
      } @else if (items().length === 0) {
        <div class="section-body">
          @if (kind() !== 'all') {
            <app-empty-state
              [title]="'None of this kind' | t"
              [message]="
                'Nothing of this kind is in your Inbox. Choose All kinds to see the rest.' | t
              "
            >
              <button type="button" class="btn" (click)="setKind('all')">
                {{ 'Show all kinds' | t }}
              </button>
            </app-empty-state>
          } @else if (unreadOnly()) {
            <app-empty-state
              tone="good"
              [title]="'Nothing unread' | t"
              [message]="'You are all caught up. Choose All to see older notifications.' | t"
            >
              <button type="button" class="btn" (click)="setShow('all')">
                {{ 'Show all' | t }}
              </button>
            </app-empty-state>
          } @else {
            <!-- Says when the first ones come, not "find strategies" to someone who follows some (F112). -->
            <app-empty-state [title]="'No notifications yet' | t" [message]="emptyMessage()">
              <a class="btn" routerLink="/strategies">{{ 'See strategies' | t }}</a>
            </app-empty-state>
          }
        </div>
      } @else {
        <ul class="feed">
          @for (n of items(); track n.id) {
            <li [class.unread]="!n.read_at">
              <app-category-glyph [category]="n.category" />
              <div class="text">
                <div class="meta">
                  <span class="category">{{ category(n.category) }}</span>
                  <!-- The book's PAPER or LIVE stamp (REQ-NOTIF-FEED-7). -->
                  @if (n.live !== null && n.live !== undefined) {
                    <app-mode-stamp size="sm" [live]="n.live" />
                  }
                  @if (!n.read_at) {
                    <span class="unread-tag">{{ 'Unread' | t }}</span>
                  }
                  @if (n.level !== 'info') {
                    <app-status-pill
                      [status]="n.level"
                      [tone]="pill(n.level).tone"
                      [label]="pill(n.level).label | t"
                    />
                  }
                </div>
                <p class="title">{{ n.title | t | privateText }}</p>
                @if (n.message) {
                  <p class="message">{{ n.message | t | privateText }}</p>
                }
              </div>
              <div class="actions">
                <time class="when num" [attr.datetime]="n.created_at" [title]="exact(n.created_at)">
                  {{ ago(n.created_at) }}
                </time>
                <span class="buttons">
                  @if (!n.read_at) {
                    <button
                      type="button"
                      class="btn btn-ghost btn-compact"
                      [disabled]="!canMark()"
                      [appBusy]="busy()"
                      (click)="markOne(n)"
                    >
                      {{ 'Mark read' | t
                      }}<span class="visually-hidden">: {{ n.title | t | privateText }}</span>
                    </button>
                  }
                  @if (link(n); as href) {
                    <a class="btn btn-compact open" [routerLink]="href" (click)="opened(n)">
                      {{ 'Open' | t
                      }}<span class="visually-hidden">: {{ n.title | t | privateText }}</span>
                    </a>
                  }
                </span>
              </div>
            </li>
          }
        </ul>
        @if (hasMore()) {
          <div class="more">
            <button type="button" class="btn" [disabled]="loadingMore()" (click)="loadOlder()">
              {{ loadingMore() ? ('Loading…' | t) : ('Show older' | t) }}
            </button>
          </div>
        }
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .tools {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .kind-select {
      min-height: var(--touch-min);
      width: auto;
    }
    .feed {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    /* One row: the category glyph, the text, then the time and actions. */
    li {
      display: grid;
      grid-template-columns: 32px minmax(0, 1fr) auto;
      gap: var(--space-1) var(--space-4);
      align-items: start;
      min-width: 0;
      padding: var(--space-4) var(--space-3) var(--space-4) var(--space-4);
      border-bottom: 1px solid var(--rule);
    }
    /* Unread: an accent tint, a dot before the word Unread and a semibold title. */
    li.unread {
      background: var(--accent-soft);
    }
    .text {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
      font-size: var(--text-xs);
    }
    .category {
      color: var(--muted);
      font-weight: var(--weight-medium);
    }
    .unread-tag {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      color: var(--accent);
      font-weight: var(--weight-semibold);
    }
    .unread-tag::before {
      content: '';
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: currentColor;
    }
    .title {
      max-width: var(--measure);
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
      overflow-wrap: anywhere;
    }
    li:not(.unread) .title {
      color: var(--ink-2);
      font-weight: var(--weight-medium);
    }
    .message {
      max-width: var(--measure);
      color: var(--ink-2);
      font-size: var(--text-md);
      overflow-wrap: anywhere;
    }
    .actions {
      display: grid;
      justify-items: end;
      gap: var(--space-2);
    }
    .when {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .buttons {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: var(--space-2);
    }
    /* Phones: the actions move under the text. */
    @include bp.phone {
      li {
        grid-template-columns: 32px minmax(0, 1fr);
        padding: var(--space-3);
      }
      .actions {
        grid-column: 2;
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
      }
    }
    /* Touch: Mark read and Open keep a 44px target (old .text-btn and .open). */
    @include bp.phone {
      .buttons .btn {
        min-height: var(--touch-min);
      }
    }
    @include bp.coarse {
      .buttons .btn {
        min-height: var(--touch-min);
      }
    }
    .more {
      display: flex;
      justify-content: center;
      padding: var(--space-4) 0;
    }
  `,
})
export class NotificationFeed {
  private readonly api = inject(NotificationsService);
  private readonly counter = inject(NotificationFeedService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);
  private readonly day = inject(TradingDayService);
  private readonly confirm = inject(ConfirmService);
  private readonly router = inject(Router);

  /** When the first notifications come: after the next trading run, named when known. */
  protected readonly emptyMessage = computed(() => {
    const run = nextTradingRun(this.day.jobs(), Date.now());
    if (run?.next_run_at && !this.day.schedulerStopped()) {
      return t(
        'Signals from the strategies you follow arrive after the next trading run {when}, with fills, risk alerts and system news. They stay here even when push is off.',
        { when: `${formatWeekday(run.next_run_at)} ${formatTime(run.next_run_at)}` },
      );
    }
    return t(
      'Signals from the strategies you follow arrive after the next trading run, with fills, risk alerts and system news. They stay here even when push is off.',
    );
  });

  protected readonly filters: readonly SegmentOption<'all' | 'unread'>[] = [
    { value: 'all', label: msg('All') },
    { value: 'unread', label: msg('Unread only') },
  ];
  /** All or Unread only, kept in the address (`?show=unread`, REQ-UX-NAV-12). */
  protected readonly show = queryState<'all' | 'unread'>('show', 'all', ['all', 'unread']);
  protected readonly unreadOnly = computed(() => this.show() === 'unread');
  protected readonly kinds = KIND_FILTERS;
  /** The kinds filter (REQ-NOTIF-FEED-6): all, or one group of categories. */
  protected readonly kind = signal('all');
  /** Bumped when the filter changes, so an older page from the last filter is dropped (UX-33). */
  private filterEpoch = 0;
  protected readonly feed = resource({
    params: (): FeedQuery => ({
      unread_only: this.unreadOnly(),
      limit: FEED_PAGE,
      category: kindCategories(this.kind()),
    }),
    loader: ({ params }) => this.api.feed(params),
  });
  /** The first page plus any older pages loaded since. */
  protected readonly items = linkedSignal<FeedItemView[]>(() =>
    this.feed.hasValue() ? this.feed.value().items : [],
  );
  protected readonly hasMore = linkedSignal(
    () => this.feed.hasValue() && this.feed.value().items.length >= FEED_PAGE,
  );
  protected readonly unread = this.counter.unread;
  /** Your own inbox: the API lets every role mark it (REQ-NOTIF-FEED-5). */
  protected readonly canMark = computed(() => this.session.can('data.read'));
  /** The filter and Mark all read only once there is something to filter or mark. */
  protected readonly showTools = computed(
    () =>
      this.unreadOnly() ||
      this.kind() !== 'all' ||
      this.unread() > 0 ||
      !this.feed.hasValue() ||
      this.items().length > 0,
  );
  protected readonly busy = signal(false);
  protected readonly loadingMore = signal(false);
  protected readonly pill = levelPill;
  protected readonly category = categoryLabel;

  constructor() {
    // Each load carries the server's unread count: keep the bell in step.
    effect(() => {
      if (this.feed.hasValue()) this.counter.set(this.feed.value().unread_count);
    });
    // The filter came from the address (Back, a link): drop an older page still on its way.
    let lastShow = this.show();
    effect(() => {
      const show = this.show();
      if (show !== lastShow) this.filterEpoch += 1;
      lastShow = show;
    });
    // A link outside the console opened one of these rows: show it as read.
    effect(() => {
      const id = this.counter.opened();
      const items = this.items();
      if (id === null || !items.some((n) => n.id === id && !n.read_at)) return;
      const readAt = new Date().toISOString();
      this.items.set(items.map((n) => (n.id === id ? { ...n, read_at: readAt } : n)));
    });
  }

  protected setShow(value: 'all' | 'unread'): void {
    if (value === this.show()) return;
    this.filterEpoch += 1;
    this.show.set(value);
    // Back or a link can change the filter too: the effect above drops a stale page then.
  }

  protected setKind(value: string): void {
    if (value === this.kind()) return;
    this.filterEpoch += 1;
    this.kind.set(value);
  }

  protected link(n: FeedItemView): UrlTree | null {
    const link = appLink(n.deep_link);
    // parsed: as plain text the router would escape the ? and the # in it
    return link ? this.router.parseUrl(link) : null;
  }

  protected ago(value: string): string {
    return formatAgo(value);
  }

  protected exact(value: string): string {
    return formatDateTime(value);
  }

  protected async loadOlder(): Promise<void> {
    const last = this.items().at(-1);
    if (!last) return;
    const epoch = this.filterEpoch;
    this.loadingMore.set(true);
    try {
      const page = await this.api.feed({
        unread_only: this.unreadOnly(),
        limit: FEED_PAGE,
        before_id: last.id,
        category: kindCategories(this.kind()),
      });
      if (epoch !== this.filterEpoch) return;
      this.items.update((items) => [...items, ...page.items]);
      this.hasMore.set(page.items.length >= FEED_PAGE);
      this.counter.set(page.unread_count);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.loadingMore.set(false);
    }
  }

  /** Hide every notification here; Stonks keeps its audit copy (REQ-NOTIF-DELIV-9). */
  protected async clearAll(): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Clear your feed?'),
      message: t(
        'Every notification here is hidden from you. Stonks keeps its own copy for the audit trail. New ones still arrive.',
      ),
      confirmLabel: t('Clear feed'),
    });
    if (!ok) return;
    this.busy.set(true);
    try {
      const out = await this.api.clearFeed();
      this.filterEpoch += 1;
      this.items.set([]);
      this.hasMore.set(false);
      this.counter.set(out.unread_count);
      this.toasts.success(t('Cleared your feed.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected async markOne(n: FeedItemView): Promise<void> {
    if (await this.mark([n.id])) this.toasts.success(t('Marked read.'));
  }

  protected async markAll(): Promise<void> {
    if (await this.mark()) this.toasts.success(t('Marked all read.'));
  }

  /** Opening an unread item's link also marks it read, quietly. */
  protected opened(n: FeedItemView): void {
    if (!n.read_at && this.canMark()) void this.mark([n.id]);
  }

  private async mark(ids?: number[]): Promise<boolean> {
    this.busy.set(true);
    try {
      await this.counter.markRead(ids);
      const now = new Date().toISOString();
      const hit = (n: FeedItemView) => !ids || ids.includes(n.id);
      this.items.update((items) =>
        items.map((n) => (hit(n) && !n.read_at ? { ...n, read_at: now } : n)),
      );
      return true;
    } catch {
      // The error interceptor already showed the API's message.
      return false;
    } finally {
      this.busy.set(false);
    }
  }
}
