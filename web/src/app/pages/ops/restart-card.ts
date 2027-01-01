import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';

import { DeploysService } from '../../api/deploys.service';
import type { BrokerInfo, DrainItem, DrainStatus, ResumeReport } from '../../api/models';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { StatusPill } from '../../shared/ui/status-pill';
import { withLiveImpact } from './deploy-labels';

/** What the admin types to force a restart. The server checks the same words. */
export const FORCE_PHRASE = 'FORCE RESTART';
/** While a restart is under way the card asks this often. */
export const DRAIN_POLL_MS = 3_000;

const ACTIVE = new Set<string>(['draining', 'drained', 'exiting']);

const ITEM_WORDS: Readonly<Record<DrainItem['state'], string>> = {
  busy: msg('Finishing'),
  held: msg('Held until after the restart'),
  parked: msg('Paused, continues after the restart'),
  quiet: msg('Quiet'),
  finished: msg('Finished'),
};

const OUTCOME_WORDS: Readonly<Record<string, string>> = {
  resumed: msg('Continued'),
  pending: msg('Continuing'),
  not_resumed: msg('Did not continue'),
};

interface DrainView {
  drain: DrainStatus | null;
  /** What continued after the start, once the app is back. */
  report: ResumeReport | null;
  /** The app does not answer: it is between its exit and its start. */
  away: boolean;
}

/**
 * Operations > Deploys, "Restart Stonks" (REQ-OPS-CD-55): the app prepares
 * first, so nothing running is killed, then leaves and its launcher starts
 * it again. Shows what the restart waits for with Cancel, and Force with a
 * reason and a typed phrase (CD-56).
 */
@Component({
  selector: 'app-restart-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [StatusPill, TranslatePipe],
  template: `
    <section class="page-section" aria-labelledby="restart-title">
      <div class="section-head">
        <h2 id="restart-title">{{ 'Restart Stonks' | t }}</h2>
      </div>
      <p class="hint">
        {{
          'Running work finishes or pauses first, and continues after the restart. Work that cannot finish before the deadline puts the restart off.'
            | t
        }}
      </p>
      <div class="live" role="status" aria-live="polite">
        @if (view().away) {
          <p class="callout" data-testid="restart-away">
            {{ 'Stonks is restarting. This page continues by itself.' | t }}
          </p>
        } @else if (active(); as d) {
          <p class="callout" data-testid="restart-active">{{ activeWords(d) }}</p>
        } @else if (lastWords()) {
          <p class="callout" [attr.data-tone]="lastTone()" data-testid="restart-last">
            {{ lastWords() }}
          </p>
        }
      </div>
      @if (!view().away) {
        @if (active()) {
          @if (items().length) {
            <ul class="items" [attr.aria-label]="'What the restart waits for' | t">
              @for (i of items(); track $index) {
                <li>
                  <app-status-pill
                    [status]="i.state"
                    [tone]="i.state === 'busy' ? 'progress' : 'neutral'"
                    [label]="itemWords(i)"
                  />
                  <strong>{{ i.label }}</strong>
                  @if (itemDetail(i); as detail) {
                    <span class="muted">{{ detail }}</span>
                  }
                </li>
              }
            </ul>
          }
          @if (active()?.state !== 'exiting') {
            <div class="actions">
              <button type="button" class="btn" [disabled]="sending()" (click)="cancel()">
                {{ 'Cancel the restart' | t }}
              </button>
              <button
                type="button"
                class="btn btn-danger"
                [disabled]="sending() || active()?.force"
                (click)="force()"
              >
                {{ 'Force the restart' | t }}
              </button>
            </div>
          }
        } @else {
          @if (resumed().length) {
            <ul class="items" [attr.aria-label]="'What continued after the restart' | t">
              @for (i of resumed(); track $index) {
                <li>
                  <app-status-pill
                    [status]="i.outcome"
                    [tone]="i.outcome === 'not_resumed' ? 'warn' : 'positive'"
                    [label]="outcomeWords(i.outcome)"
                  />
                  <strong>{{ i.label }}</strong>
                  @if (i.reason) {
                    <span class="muted">{{ i.reason }}</span>
                  }
                </li>
              }
            </ul>
          }
          <div class="actions">
            <button type="button" class="btn" [disabled]="sending()" (click)="restart()">
              {{ 'Restart' | t }}
            </button>
          </div>
        }
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .hint,
    .muted {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .hint {
      max-width: 48rem;
    }
    .items {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-3) 0 0;
      padding: 0;
      list-style: none;
      li {
        display: flex;
        flex-wrap: wrap;
        gap: var(--space-2);
        align-items: center;
      }
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin-top: var(--space-3);
      @include bp.phone {
        .btn {
          flex: 1 1 100%;
          min-height: var(--touch-min);
        }
      }
    }
  `,
})
export class RestartCard {
  private readonly api = inject(DeploysService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  /** Whether a restart touches real money, named in the confirmations. */
  readonly brokerInfo = input<BrokerInfo | null>(null);

  private last: DrainStatus | null = null;
  private readonly data = resource({ loader: () => this.load() });
  protected readonly view = computed<DrainView>(() =>
    this.data.hasValue() ? this.data.value() : { drain: null, report: null, away: false },
  );
  protected readonly sending = signal(false);

  protected readonly active = computed(() => {
    const drain = this.view().drain;
    return drain && ACTIVE.has(drain.state) ? drain : null;
  });
  protected readonly items = computed(() =>
    (this.active()?.items ?? []).filter((i) => i.state !== 'quiet' && i.state !== 'finished'),
  );
  protected readonly resumed = computed(() => this.view().report?.items ?? []);

  constructor() {
    effect((onCleanup) => {
      const { report, away } = this.view();
      // also until the app has tried every paused item after the start
      if (!this.active() && !away && report?.complete !== false) return;
      const timer = setInterval(() => this.data.reload(), DRAIN_POLL_MS);
      onCleanup(() => clearInterval(timer));
    });
  }

  private async load(): Promise<DrainView> {
    try {
      const drain = await this.api.drain();
      this.last = drain;
      const report = drain?.state === 'exited' ? await this.api.resumeReport() : null;
      return { drain, report, away: false };
    } catch {
      // Away while it restarts. Any other failure leaves the plain card.
      const leaving = this.last !== null && ACTIVE.has(this.last.state);
      return { drain: this.last, report: null, away: leaving };
    }
  }

  protected readonly lastWords = computed(() => {
    const d = this.view().drain;
    if (!d) return '';
    const when = formatDateTime(d.ended_at ?? d.started_at);
    const why = (d.blockers ?? []).map((b) => b.label).join('. ');
    switch (d.state) {
      case 'expired':
        return why
          ? t('The last restart was put off ({when}): {why}. Nothing was stopped.', { when, why })
          : t('The last restart was put off ({when}). Nothing was stopped.', { when });
      case 'refused':
        return t('The last restart was refused ({when}): {why}.', { when, why });
      case 'cancelled':
        return t('The last restart was cancelled ({when}).', { when });
      default:
        return t('Last restart: {when}.', { when });
    }
  });

  protected readonly lastTone = computed(() => {
    const state = this.view().drain?.state;
    return state === 'expired' || state === 'refused' ? 'warn' : null;
  });

  protected activeWords(d: DrainStatus): string {
    if (d.state === 'exiting') return t('Restarting now.');
    if (d.force) return t('Forced: Stonks restarts within a minute.');
    if (d.state === 'drained') return t('Everything is safe. Restarting.');
    return t('Preparing to restart: "{reason}". Put off if not ready by {when}.', {
      reason: d.reason,
      when: formatDateTime(d.deadline_at),
    });
  }

  protected itemWords(i: DrainItem): string {
    return t(ITEM_WORDS[i.state]);
  }

  protected itemDetail(i: DrainItem): string {
    const parts = [
      i.owner ?? '',
      i.since ? t('since {when}', { when: formatDateTime(i.since) }) : '',
      i.eta ? t('done about {when}', { when: formatDateTime(i.eta) }) : '',
    ];
    return parts.filter(Boolean).join(', ');
  }

  protected outcomeWords(outcome: string): string {
    return t(OUTCOME_WORDS[outcome] ?? outcome);
  }

  protected async restart(): Promise<void> {
    const reason = await this.confirm.confirmWithReason(
      withLiveImpact(
        {
          title: t('Restart Stonks?'),
          message: t(
            'New work waits, running work finishes or pauses, then Stonks restarts and continues it. You can cancel until it leaves.',
          ),
          confirmLabel: t('Restart'),
        },
        this.brokerInfo(),
      ),
    );
    if (reason === null) return;
    await this.run(() => this.api.restart(reason), t('Preparing to restart.'));
  }

  protected async cancel(): Promise<void> {
    await this.run(() => this.api.cancelRestart(), t('Restart cancelled. Work continues.'));
  }

  protected async force(): Promise<void> {
    const reason = await this.confirm.confirmWithReason(
      withLiveImpact(
        {
          title: t('Force the restart?'),
          message: t(
            'Long jobs are asked to stop at their next safe point, and Stonks restarts within a minute. Work that cannot pause is stopped and has to be started again.',
          ),
          confirmLabel: t('Force the restart'),
          tone: 'danger',
          typedConfirmation: FORCE_PHRASE,
          // This route keeps shorter reasons than the others.
          reason: { max: 300 },
        },
        this.brokerInfo(),
      ),
    );
    if (reason === null) return;
    await this.run(() => this.api.forceRestart(reason, FORCE_PHRASE), t('Restart forced.'));
  }

  private async run(call: () => Promise<unknown>, done: string): Promise<void> {
    this.sending.set(true);
    try {
      await call();
      this.toasts.success(done);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.sending.set(false);
      this.data.reload();
    }
  }
}
