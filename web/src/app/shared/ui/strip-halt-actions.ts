import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';

import { HaltsService } from '../../api/halts.service';
import type { HaltView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatDateTime } from '../../core/format/format';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { KillResumeService } from '../../core/halts/kill-resume.service';
import { killStopsText } from '../../core/halts/kill-ticket';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ResumeSheet } from './resume-sheet';
import { HALT_KIND_LABEL } from '../../pages/ops/halt-labels';

/**
 * The way out of a halt, right on the session strip, for every role (F11,
 * F85): the same ticket, typed words and code as Stop and resume. A trader
 * resumes their own kill switch or clears their own breaker; an admin may
 * also end a global one. A halt only an admin may end says so instead.
 */
@Component({
  selector: 'app-strip-halt-actions',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ResumeSheet, TranslatePipe],
  template: `
    @if (kills().length) {
      @if (resumable().length) {
        <button
          type="button"
          class="stop resume"
          [disabled]="busy()"
          [attr.aria-busy]="busy()"
          (click)="resume()"
        >
          <span class="stop-mark" aria-hidden="true"></span>
          {{ 'Resume' | t }}
        </button>
      } @else {
        <span class="note">{{ 'Only an admin can resume.' | t }}</span>
      }
    } @else if (breakers().length) {
      @if (clearable().length) {
        <button type="button" class="clear" [disabled]="busy()" (click)="clear()">
          {{ 'Clear halt' | t }}
        </button>
      } @else {
        <span class="note">{{ 'Only an admin can clear it.' | t }}</span>
      }
    }
    <app-resume-sheet [allHaltsLink]="true" />
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: inline-flex;
      align-items: center;
    }
    .note {
      font-size: var(--text-xs);
      font-weight: var(--weight-medium);
    }
    /* On the red halt band: white outlined buttons. */
    .stop,
    .clear {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: var(--space-2);
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 1px solid var(--on-halt);
      border-radius: var(--r-ctl);
      background: none;
      color: var(--on-halt);
      font: inherit;
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
      white-space: nowrap;
      cursor: pointer;
    }
    .stop:hover,
    .clear:hover {
      background: rgb(255 255 255 / 12%);
    }
    .stop-mark {
      flex: none;
      width: 0;
      height: 0;
      border-block: 5px solid transparent;
      border-left: 9px solid currentColor;
    }
    @include bp.coarse {
      .stop,
      .clear {
        min-height: var(--touch-min);
      }
    }
    @include bp.phone {
      :host {
        display: flex;
        width: 100%;
      }
      .stop,
      .clear {
        width: 100%;
        min-height: var(--touch-min);
      }
    }
  `,
})
export class StripHaltActions {
  private readonly state = inject(HaltStateService);
  private readonly api = inject(HaltsService);
  private readonly session = inject(SessionService);
  private readonly resumer = inject(KillResumeService);
  private readonly toasts = inject(ToastService);
  private readonly portfolios = inject(PortfolioContextService);
  private readonly sheet = viewChild.required(ResumeSheet);

  protected readonly busy = signal(false);

  protected readonly kills = this.state.kills;
  /** Breakers that cover the picked portfolio: the ones the red rail is about. */
  protected readonly breakers = computed(() =>
    this.state.covering().filter((h) => h.kind !== 'kill'),
  );
  /**
   * Kill switches this person may lift: their own, and a global one only
   * for an admin. One ticket for every role (F85).
   */
  protected readonly resumable = computed(() =>
    this.session.can('killswitch.resume')
      ? this.kills().filter((h) => h.scope !== 'global' || this.session.isAdmin())
      : [],
  );
  protected readonly clearable = computed(() =>
    this.session.can('risk.reset')
      ? this.breakers().filter((h) => h.scope !== 'global' || this.session.isAdmin())
      : [],
  );

  protected async resume(): Promise<void> {
    const halts = this.resumable();
    if (!halts.length || this.busy()) return;
    const names = this.state.scopeText();
    const sheet = this.sheet();
    const opened = sheet.open({
      live: halts.some((h) => this.isLive(h)),
      lines: [
        { label: t('Scope'), value: [...new Set(halts.map(names))].join(', ') },
        {
          label: t('Starts again'),
          value: killStopsText(halts.every((h) => h.halt === 'buys')),
        },
        { label: t('Stopped since'), value: formatDateTime(earliest(halts)) },
        { label: t('Why it stopped'), value: halts[0].reason || t('None given') },
      ],
    });
    // Roadmap 23.15: the resume checks show above the typed words. With
    // several switches the first one's checks show; the server checks each.
    this.api.resumeChecks(halts[0].id).then(
      (checks) => sheet.setChecks(checks),
      () => sheet.setChecks('error'),
    );
    const answer = await opened;
    if (answer === null) return;
    // The same path as the Halts page: the code first, then one request each.
    const scope = [...new Set(halts.map(names))].join(', ');
    await this.run(async () => {
      // Names what started again, for whom (REQ-UX-SAFE-11).
      if (await this.resumer.resume(halts, answer)) {
        this.toasts.success(
          t('Trading resumed. {scope}: orders go out again from the next trading run.', { scope }),
        );
      }
    });
  }

  protected async clear(): Promise<void> {
    const halts = this.clearable();
    if (!halts.length || this.busy()) return;
    // The same ticket as a resume (F8): LIVE stamp and brass when real money trades again.
    const names = this.state.scopeText();
    const body = await this.sheet().open({
      action: 'clear',
      count: halts.length,
      live: halts.some((h) => this.isLive(h)),
      lines: [
        { label: t('Scope'), value: [...new Set(halts.map(names))].join(', ') },
        {
          label: t('Halt'),
          value: [...new Set(halts.map((h) => t(HALT_KIND_LABEL[h.kind])))].join(', '),
        },
        { label: t('Stopped since'), value: formatDateTime(earliest(halts)) },
        { label: t('Why it stopped'), value: halts[0].reason || t('None given') },
      ],
    });
    if (!body) return;
    await this.run(async () => {
      for (const h of halts) await this.api.clear(h.id, { reason: body.reason });
      const scope = [...new Set(halts.map(names))].join(', ');
      this.toasts.success(
        halts.length === 1
          ? t('Halt cleared. {scope}: new orders go out again unless another halt still applies.', {
              scope,
            })
          : t(
              'Halts cleared. {scope}: new orders go out again unless another halt still applies.',
              {
                scope,
              },
            ),
      );
    });
  }

  private async run(work: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    try {
      await work();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
      await this.state.refresh();
    }
  }

  /** The server's answer first (`real_money`), then the portfolios this person sees. */
  private isLive(h: HaltView): boolean {
    if (h.real_money) return true;
    const options = this.portfolios.options();
    if (h.scope === 'portfolio') {
      return options.some((p) => p.id === h.portfolio_id && p.trading === 'live');
    }
    return options.some((p) => p.trading === 'live');
  }
}

function earliest(halts: readonly HaltView[]): string {
  return halts.map((h) => h.tripped_at).sort()[0];
}
