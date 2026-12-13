import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { DeployCommand, DeploysView, HistoryRecord } from '../../api/models';
import { type DeployAction, DeploysService } from '../../api/deploys.service';
import { SystemService } from '../../api/system.service';
import { type ConfirmOptions, ConfirmService } from '../../core/confirm/confirm.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { formatDateTime, formatPercent } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { UpdatedAgo, autoRefresh } from '../../shared/auto-refresh';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatTile } from '../../shared/ui/stat-tile';
import { StatusPill } from '../../shared/ui/status-pill';
import {
  BUSY_PHASES,
  COMMAND_WORDS,
  KIND_WORDS,
  liveImpactLine,
  phaseTone,
  phaseWords,
  releaseText,
  resultTone,
  restartTouchesLive,
  resultWords,
  secondsText,
} from './deploy-labels';

/** The docs section on automatic deploys (docs/deploy.md). */
export const DEPLOY_DOCS =
  'https://github.com/sleousis/Stonks/blob/main/docs/deploy.md#automatic-deploys-on-the-home-pc';
/** The Deploys view refreshes this often: a deploy moves in minutes. */
export const DEPLOYS_REFRESH_MS = 15_000;
const MIN_REASON = 3;

/**
 * Operations > Deploys (REQ-OPS-CD-26): automatic updates of the app on the
 * home PC, for admins. The running release, what the deployer does or waits
 * for, the last 50 deploys with the DORA figures for 30 days (CD-38), and
 * Pause, Resume, Deploy now and Roll back. Each button takes a reason (kept
 * in the audit log) and drops a command the deployer picks up within a
 * minute. Roll back asks for a fresh code, and is offered only when no
 * database change ran since the previous version (CD-27).
 */
@Component({
  selector: 'app-deploys-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    GuardedSection,
    PageHeader,
    UpdatedAgo,
    StatTile,
    StatusPill,
    DataTable,
    TableCell,
    LoadingState,
    EmptyState,
    ErrorState,
    TranslatePipe,
  ],
  template: `
    <app-page-header [title]="'Deploys' | t" [description]="standfirst()">
      <app-updated-ago [at]="auto.updatedAt()" />
    </app-page-header>

    @if (view.error(); as err) {
      <app-error-state
        [title]="'Could not load deploys' | t"
        [error]="err"
        (retry)="view.reload()"
      />
    } @else if (!view.hasValue()) {
      <app-loading-state [label]="'Loading deploys' | t" [rows]="4" />
    } @else {
      @let v = view.value();
      @if (!v.enabled) {
        <app-empty-state [title]="'Automatic updates are off' | t" [message]="v.note">
          <a class="btn" [href]="docs" target="_blank" rel="noopener">{{
            'How to turn them on' | t
          }}</a>
        </app-empty-state>
      } @else {
        <div class="bands">
          @if (v.state?.phase === 'failed_down') {
            <div class="callout" data-tone="error" role="alert">
              <p class="callout-title">{{ 'Stonks is stopped after a failed update.' | t }}</p>
              <p>
                {{
                  'Nothing trades until this is fixed. Merge a fix (it installs by itself), or restore the backup taken before the update on the PC.'
                    | t
                }}
              </p>
            </div>
          }
          @if (v.deployer_stale) {
            <p class="callout" data-tone="warn" role="status">
              {{ staleWords() }}
            </p>
          }
          @if (v.state?.paused; as p) {
            <p class="callout" role="status">
              {{ pausedWords(p) }}
            </p>
          }
          @if (v.state?.github_problem; as g) {
            <p class="callout" data-tone="warn" role="status">{{ g }}</p>
          }
          @if (v.state?.deployer?.warning; as w) {
            <p class="callout" data-tone="warn" role="status" data-testid="deployer-lag">{{ w }}</p>
          }
          @if (v.state?.installer_update_waiting) {
            <p class="callout" role="status">
              {{
                'This version changes the installer. Run {script} once on the PC to finish.'
                  | t: { script: 'install.ps1' }
              }}
            </p>
          }
        </div>

        <section *appSection class="page-section" aria-labelledby="now-title">
          <div class="section-head">
            <h2 id="now-title">{{ 'Now' | t }}</h2>
          </div>
          <div class="summary-strip">
            <app-stat-tile
              [label]="'Running' | t"
              [value]="release(v.running)"
              [detail]="
                v.running?.since ? ('since {when}' | t: { when: when(v.running.since) }) : null
              "
            />
            <div class="phase-tile">
              <span class="label">{{ 'Deployer' | t }}</span>
              <app-status-pill
                [status]="v.state?.phase ?? 'unknown'"
                [tone]="tone(v.state?.phase)"
                [label]="phase(v.state?.phase)"
              />
            </div>
            <app-stat-tile [label]="'Next version' | t" [value]="release(v.state?.target)" />
          </div>
          @let blockers = v.state?.blockers ?? [];
          @if (blockers.length) {
            <ul class="blockers" [attr.aria-label]="'What the update waits for' | t">
              @for (b of blockers; track b.kind + b.label) {
                <li>{{ blockerWords(b) }}</li>
              }
            </ul>
          }
        </section>

        <section *appSection class="page-section" aria-labelledby="control-title">
          <div class="section-head">
            <h2 id="control-title">{{ 'Control' | t }}</h2>
          </div>
          <div class="control">
            <div class="field">
              <label for="deploy-reason">{{ 'Reason' | t }}</label>
              <input
                id="deploy-reason"
                class="input"
                maxlength="500"
                autocomplete="off"
                [placeholder]="'Why, for the audit log' | t"
                [value]="reason()"
                (input)="reason.set($any($event.target).value)"
              />
              <p class="hint">{{ 'Every button needs a reason of at least 3 characters.' | t }}</p>
            </div>
            <div class="actions">
              @if (v.state?.paused) {
                <button type="button" class="btn" [disabled]="!canSend()" (click)="send('resume')">
                  {{ 'Resume updates' | t }}
                </button>
              } @else {
                <button type="button" class="btn" [disabled]="!canSend()" (click)="send('pause')">
                  {{ 'Pause updates' | t }}
                </button>
              }
              <button
                type="button"
                class="btn btn-primary"
                [disabled]="!canSend() || busy(v)"
                (click)="send('deploy_now')"
              >
                {{ 'Deploy now' | t }}
              </button>
              <button
                type="button"
                class="btn btn-danger"
                [disabled]="!canSend() || !v.rollback.available"
                [attr.aria-describedby]="v.rollback.available ? null : 'rollback-why'"
                (click)="rollback(v)"
              >
                {{ 'Roll back' | t }}
              </button>
            </div>
            @if (!v.rollback.available && v.rollback.reason) {
              <p id="rollback-why" class="hint">{{ v.rollback.reason }}</p>
            } @else if (v.rollback.target) {
              <p class="hint">
                {{ 'Roll back returns to {version}.' | t: { version: release(v.rollback.target) } }}
              </p>
            }
          </div>
          @if (v.commands.length) {
            <ul class="commands" [attr.aria-label]="'Recent commands' | t">
              @for (c of v.commands; track c.id) {
                <li>
                  <app-status-pill
                    [status]="c.outcome"
                    [tone]="commandTone(c)"
                    [label]="commandOutcome(c)"
                  />
                  <span
                    ><strong>{{ commandWord(c.action) }}</strong>
                    {{
                      'by {actor}, {when}: "{reason}"'
                        | t: { actor: c.actor, when: when(c.at), reason: c.reason }
                    }}</span
                  >
                  @if (c.detail) {
                    <span class="muted">{{ c.detail }}</span>
                  }
                </li>
              }
            </ul>
          }
        </section>

        <section *appSection class="page-section" aria-labelledby="dora-title">
          <div class="section-head">
            <h2 id="dora-title">{{ 'Last {n} days' | t: { n: v.dora.window_days } }}</h2>
          </div>
          <div class="summary-strip">
            <app-stat-tile
              [label]="'Deploys' | t"
              [value]="'' + v.dora.deploys"
              [detail]="'{n} a week' | t: { n: v.dora.deploys_per_week }"
              [help]="false"
            />
            <app-stat-tile
              [label]="'Merge to running' | t"
              [value]="seconds(v.dora.lead_time_median_s)"
              [detail]="'median' | t"
              [help]="false"
            />
            <app-stat-tile
              [label]="'Failed changes' | t"
              [value]="pct(v.dora.change_failure_rate)"
              [detail]="'rolled back or stopped' | t"
              [help]="false"
            />
            <app-stat-tile
              [label]="'Time to restore' | t"
              [value]="seconds(v.dora.time_to_restore_median_s)"
              [detail]="'median' | t"
              [help]="false"
            />
          </div>
        </section>

        <section *appSection class="page-section" aria-labelledby="history-title">
          <div class="section-head">
            <h2 id="history-title">
              {{ 'History' | t }} <span class="count num">{{ v.history.length }}</span>
            </h2>
          </div>
          @if (v.history.length === 0) {
            <app-empty-state
              compact
              [title]="'No updates yet' | t"
              [message]="
                'Automatic updates are on. The first update installs after the next green change on main.'
                  | t
              "
            />
          } @else {
            <app-data-table
              [caption]="'The last 50 deploys, newest first' | t"
              [rows]="v.history"
              [columns]="columns"
              [rowKey]="recordKey"
            >
              <ng-template appCell="result" [appCellOf]="v.history" let-r>
                <app-status-pill
                  [status]="r.result"
                  [tone]="resultToneOf(r)"
                  [label]="resultOf(r)"
                />
              </ng-template>
            </app-data-table>
          }
        </section>
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    .bands {
      display: grid;
      gap: var(--space-3);
      &:empty {
        display: none;
      }
    }
    .phase-tile {
      display: grid;
      gap: var(--space-1);
      align-content: start;
      padding: var(--space-3) var(--space-4);
      .label {
        color: var(--muted);
        font-size: var(--text-sm);
      }
    }
    .blockers,
    .commands {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-3) 0 0;
      padding: 0;
      list-style: none;
    }
    .commands li {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      align-items: center;
    }
    .muted {
      color: var(--muted);
    }
    .control {
      display: grid;
      gap: var(--space-3);
      padding: var(--space-4) 0;
      max-width: 48rem;
    }
    .hint {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      @include bp.phone {
        .btn {
          flex: 1 1 100%;
          min-height: var(--touch-min);
        }
      }
    }
  `,
})
export class DeploysPage {
  private readonly api = inject(DeploysService);
  private readonly confirm = inject(ConfirmService);
  private readonly system = inject(SystemService);
  /** Whether a restart touches real money, named in each confirmation (OPS-XC-7). */
  private readonly broker = resource({ loader: () => this.system.broker() });
  private readonly toasts = inject(ToastService);

  protected readonly docs = DEPLOY_DOCS;
  protected readonly view = resource({ loader: () => this.api.overview() });
  protected readonly auto = autoRefresh(() => [this.view], { everyMs: DEPLOYS_REFRESH_MS });
  protected readonly reason = signal('');
  protected readonly sending = signal(false);
  protected readonly canSend = computed(
    () => !this.sending() && this.reason().trim().length >= MIN_REASON,
  );

  protected readonly standfirst = computed(() => {
    if (!this.view.hasValue()) return t('Automatic updates of Stonks on the home PC.');
    const v = this.view.value();
    if (!v.enabled) return t('Automatic updates of Stonks on the home PC are off.');
    const lead = t('New versions on main install by themselves after their checks pass.');
    return v.running
      ? `${lead} ${t('Running {version}.', { version: releaseText(v.running) })}`
      : lead;
  });

  protected readonly staleWords = computed(() => {
    const age = this.view.hasValue() ? this.view.value().deployer_age_s : null;
    return age == null
      ? t('The deployer has not reported yet. Updates are not being installed.')
      : t('The deployer has not reported for {age}. Updates are not being installed.', {
          age: secondsText(age),
        });
  });

  protected readonly columns: TableColumn<HistoryRecord>[] = [
    { key: 'ended_at', label: msg('When'), format: 'datetime', mobile: 'inline' },
    {
      key: 'sha',
      label: msg('Version'),
      value: (r) => {
        const kind = KIND_WORDS[r.kind ?? 'deploy'];
        return kind ? `${t(kind)}: ${releaseText(r)}` : releaseText(r);
      },
      mobile: 'title',
    },
    { key: 'result', label: msg('Result') },
    {
      key: 'trigger',
      label: msg('Started by'),
      value: (r) => (r.trigger === 'manual' ? r.actor || t('An admin') : t('Automatic')),
    },
    {
      key: 'duration_s',
      label: msg('Took'),
      value: (r) => secondsText(r.duration_s),
      mobile: 'hide',
    },
    {
      key: 'downtime_s',
      label: msg('Down for'),
      value: (r) => secondsText(r.downtime_s),
      mobile: 'hide',
    },
    { key: 'reason', label: msg('Why'), value: (r) => r.reason ?? '', sortable: false, wrap: true },
  ];

  protected readonly recordKey = (r: HistoryRecord) => r.id;
  protected release = releaseText;
  protected phase = phaseWords;
  protected tone = phaseTone;
  protected seconds = secondsText;
  protected readonly resultOf = (r: HistoryRecord) => resultWords(r.result);
  protected readonly resultToneOf = (r: HistoryRecord) => resultTone(r.result);

  protected when(value: string | null | undefined): string {
    return formatDateTime(value);
  }

  protected pct(value: number | null | undefined): string {
    return value == null ? '–' : formatPercent(value, { digits: 0 });
  }

  protected busy(v: DeploysView): boolean {
    return BUSY_PHASES.has(v.state?.phase ?? '');
  }

  protected commandWord(action: string): string {
    const words = COMMAND_WORDS[action];
    return words ? t(words) : action;
  }

  protected commandOutcome(c: DeployCommand): string {
    if (c.outcome === 'pending') return t('Waiting for the deployer');
    if (c.outcome === 'done') return t('Done');
    return c.outcome === 'refused' ? t('Refused') : t('Failed');
  }

  protected pausedWords(p: { by?: string | null; reason?: string | null }): string {
    if (p.by && p.reason)
      return t('Automatic updates are paused by {by}: "{reason}".', { by: p.by, reason: p.reason });
    if (p.by) return t('Automatic updates are paused by {by}.', { by: p.by });
    if (p.reason) return t('Automatic updates are paused: "{reason}".', { reason: p.reason });
    return t('Automatic updates are paused.');
  }

  protected blockerWords(b: { label: string; since?: string | null }): string {
    return b.since
      ? t('Waiting: {what} (since {when})', { what: b.label, when: this.when(b.since) })
      : t('Waiting: {what}', { what: b.label });
  }

  protected commandTone(c: DeployCommand) {
    if (c.outcome === 'pending') return 'progress' as const;
    if (c.outcome === 'done') return 'positive' as const;
    return 'warn' as const;
  }

  protected async send(action: DeployAction): Promise<void> {
    const reason = this.reason().trim();
    const text = {
      pause: {
        title: t('Pause automatic updates?'),
        message: t('New versions wait until an admin resumes. The deployer keeps watching main.'),
        confirmLabel: t('Pause updates'),
      },
      resume: {
        title: t('Resume automatic updates?'),
        message: t('The newest green version installs at the next quiet moment.'),
        confirmLabel: t('Resume updates'),
      },
      deploy_now: {
        title: t('Deploy the newest version now?'),
        message: t(
          'It skips the wait for more merges, but still waits for lab runs and trading, and restarts only once running work is parked safely.',
        ),
        confirmLabel: t('Deploy now'),
      },
    }[action];
    // Pause never restarts anything; Resume and Deploy now lead to a restart.
    const options = action === 'pause' ? text : this.withLiveImpact(text);
    if (!(await this.confirm.confirm(options))) return;
    await this.run(
      () => this.api.command(action, reason),
      t('{command} sent.', { command: t(COMMAND_WORDS[action]) }),
    );
  }

  protected async rollback(v: DeploysView): Promise<void> {
    const target = releaseText(v.rollback.target);
    const ok = await this.confirm.confirm(
      this.withLiveImpact({
        title: t('Roll back to the previous version?'),
        message: t(
          'Stonks restarts on {target} once running work is parked safely. You will be asked for a code.',
          { target },
        ),
        confirmLabel: t('Roll back'),
        tone: 'danger',
      }),
    );
    if (!ok) return;
    await this.run(() => this.api.rollback(this.reason().trim()), t('Roll back sent.'));
  }

  /** Adds what the restart does to live orders, with the LIVE stamp when real money trades. */
  private withLiveImpact(options: ConfirmOptions): ConfirmOptions {
    const broker = this.broker.hasValue() ? this.broker.value() : null;
    const live = restartTouchesLive(broker);
    return {
      ...options,
      message: `${options.message} ${liveImpactLine(broker)}`,
      ...(live
        ? {
            ticket: {
              kind: t('Restart'),
              live: true,
              lines: [
                {
                  label: t('Real-money portfolios'),
                  value: String(broker?.real_money_books ?? 0),
                },
              ],
            },
          }
        : {}),
    };
  }

  private async run(call: () => Promise<unknown>, done: string): Promise<void> {
    this.sending.set(true);
    try {
      await call();
      this.toasts.success(`${done} ${t('The deployer picks it up within a minute.')}`);
      this.reason.set('');
      this.view.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.sending.set(false);
    }
  }
}
