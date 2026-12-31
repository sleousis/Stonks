import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import { RouterLink } from '@angular/router';

import type { OutageView } from '../api/models';
import { SessionService } from '../core/auth/session.service';
import { formatTime, formatWeekday, isoDay } from '../core/format/format';
import { msg, t } from '../core/i18n/translate';
import { TranslatePipe } from '../core/i18n/translate.pipe';
import { RELOAD_PAGE } from '../core/pwa/app-update.service';
import { ConnectivityService } from '../core/pwa/connectivity.service';
import { OutagesService } from '../core/status/outages.service';
import { PressService } from '../core/status/press.service';
import { UpdateBannerService } from '../core/status/update-banner.service';

/** What each outage means for the person reading, by component key. */
const MEANING: Readonly<Record<string, string>> = {
  scheduler: msg('The scheduler is stopped, so no planned run starts.'),
  vendor: msg('The market data vendor does not answer, so new prices are late.'),
  lake: msg('The data store does not answer, so prices and charts may not load.'),
  broker: msg('The broker does not answer, so no order reaches it.'),
  assistant: msg('The assistant model is offline, so the assistant cannot answer.'),
};

/** Where an admin looks into each outage and can do something about it (REQ-UX-RESIL-11). */
const PLACE: Readonly<Record<string, { path: string; label: string }>> = {
  scheduler: { path: '/ops/schedule', label: msg('Open the schedule') },
  vendor: { path: '/data', label: msg('Open Data') },
  lake: { path: '/health', label: msg('Open the dashboard') },
  broker: { path: '/health', label: msg('Open the dashboard') },
  assistant: { path: '/health', label: msg('Open the dashboard') },
};

/** "14:02" today, else "Fri 14:02". */
export function sinceText(at: number, now = Date.now()): string {
  const iso = new Date(at).toISOString();
  const sameDay = isoDay(new Date(at)) === isoDay(new Date(now));
  return sameDay ? formatTime(iso) : `${formatWeekday(iso)} ${formatTime(iso)}`;
}

/** "The broker does not answer, so no order reaches it. Down since 14:02." */
export function outageText(o: Pick<OutageView, 'key' | 'message' | 'since'>): string {
  return `${t(MEANING[o.key] ?? o.message)} ${t('Down since {time}.', {
    time: sinceText(Date.parse(o.since)),
  })}`;
}

/**
 * The lines between the chrome and the page that say what does not work now:
 *
 * - Stonks itself is gone or too busy to answer, and from when the figures
 *   on the page are (REQ-QUAL-RES-12). It stays in view while scrolling.
 * - Stonks is back, but the page was left alone because someone worked on it:
 *   its figures may still be old, with Reload.
 * - Stonks is about to update (REQ-OPS-CD-30): the deployer says so about a
 *   minute ahead. While it is away for that update the lost line says it is
 *   updating and comes back on its own; the console reconnects by itself.
 * - A part behind Stonks is down, and since when (REQ-UX-RESIL-8). The rest
 *   of the console works, so this is one quiet line.
 *
 * Offline, the page says it and these lines rest. A line comes and goes only
 * between presses, so it never moves a button someone is pressing.
 */
@Component({
  selector: 'app-shell-notices',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    <div role="status">
      @if (shown().lost; as l) {
        <p class="notice lost" data-notice="lost">
          <strong>{{ l.title }}</strong> {{ l.text }}
        </p>
      } @else if (shown().stale) {
        <p class="notice lost" data-notice="stale">
          <span>{{
            'Stonks answers again. This page was kept as you left it, so its figures may be old.'
              | t
          }}</span>
          <button type="button" class="btn btn-compact" (click)="reload()">
            {{ 'Reload the page' | t }}
          </button>
        </p>
      } @else if (shown().updating) {
        <p class="notice" data-notice="update">
          <strong>{{ 'Stonks is updating.' | t }}</strong>
          {{ 'It goes away for about a minute and comes back on its own. Your work is kept.' | t }}
        </p>
      } @else if (shown().outages.length) {
        <div class="notice" data-notice="outage">
          @for (o of shown().outages; track o.key) {
            <p>
              {{ text(o) }}
              @if (admin() && place(o.key); as to) {
                <a class="text-link" [routerLink]="to.path">{{ to.label | t }}</a>
              }
            </p>
          }
        </div>
      }
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      position: sticky;
      z-index: calc(var(--z-sticky) - 1);
      top: var(--header-h, 0);
    }
    :host:has([data-notice='outage']) {
      position: static;
    }
    p {
      margin: 0;
    }
    .notice {
      padding: var(--space-2) var(--gutter);
      border-bottom: 1px solid var(--rule);
      background: var(--warn-soft);
      color: var(--ink);
      font-size: var(--text-md);
    }
    /* A low window: the line stays, the air around it goes. */
    @include bp.short {
      .notice {
        padding-block: 2px;
        font-size: var(--text-sm);
      }
    }
    .notice > * {
      max-width: 90ch;
    }
    .lost {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
      border-bottom-color: var(--warn);
      background: color-mix(in srgb, var(--warn) 14%, var(--raise));
    }
  `,
})
export class ShellNotices {
  private readonly connectivity = inject(ConnectivityService);
  private readonly outages = inject(OutagesService);
  private readonly update = inject(UpdateBannerService);
  protected readonly reload = inject(RELOAD_PAGE);
  /** Stonks came back to a page someone worked on: it was not read again. */
  readonly stale = input(false);
  protected readonly text = outageText;
  protected readonly admin = inject(SessionService).isAdmin;
  protected readonly place = (key: string) => PLACE[key] ?? null;

  private readonly lost = computed(() => {
    const api = this.connectivity.api();
    if (api === 'ok' || !this.connectivity.online()) return null;
    const at = this.connectivity.lostAt();
    if (this.update.recentlyAnnounced()) {
      return {
        title: t('Stonks is updating.'),
        text: t('It comes back on its own in a minute or two, and this page reconnects by itself.'),
      };
    }
    const time = at === null ? t('now') : sinceText(at);
    return {
      title: api === 'busy' ? t('Stonks is too busy to answer.') : t('Stonks cannot be reached.'),
      text: t(
        'No answer since {time}, so every figure on this page is from before then. It comes back on its own.',
        { time },
      ),
    };
  });

  protected readonly shown = inject(PressService).hold(() => ({
    lost: this.lost(),
    stale: this.stale(),
    updating: this.connectivity.online() && !!this.update.banner(),
    outages: this.connectivity.online() ? this.outages.outages() : [],
  }));
}
