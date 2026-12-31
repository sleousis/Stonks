import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { OnboardingStepView } from '../../api/models';
import { OnboardingService } from '../../api/onboarding.service';
import { SessionService } from '../../core/auth/session.service';
import { flagCodec, readStored, writeStored } from '../../core/storage/stored';
import { STEP_COPY, currentStep, progressText, showSetup } from '../welcome/welcome-steps';
import { HomeStore } from './home-store';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** Setup has gone far enough to fold to one line: a portfolio and a follow (flow 1). */
export function setupFolded(steps: readonly OnboardingStepView[]): boolean {
  const done = (id: OnboardingStepView['id']) =>
    steps.some((s) => s.id === id && s.state === 'done');
  return done('portfolio') && done('follow');
}

/** "2 of 3 done": the steps that matter, done. */
export function foldedProgress(steps: readonly OnboardingStepView[]): string {
  const counted = steps.filter((s) => !s.optional);
  return t('{done} of {total} done', {
    done: counted.filter((s) => s.state === 'done').length,
    total: counted.length,
  });
}

/**
 * "Get set up" on Today, until every first-run step that matters is done
 * or skipped (the portfolio and watchlist steps are optional), or the
 * trader closes the guide. Two places share one read of the guide: `top`
 * shows the full card while setup has just begun; once the person has a
 * portfolio and follows a strategy it folds to one `line` under the
 * portfolio, "Get set up: 2 of 3 done", linking to the guide. Viewers see
 * neither. Silent: when the guide cannot load, Today simply does not show it.
 */
@Component({
  selector: 'app-setup-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink],
  template: `
    @if (place() === 'line') {
      @if (folded(); as v) {
        <p class="setup-line">
          <a routerLink="/welcome" class="text-link"
            >{{ 'Get set up: {progress}' | t: { progress: foldedText() }
            }}<span class="chev" aria-hidden="true"></span
          ></a>
        </p>
      }
    } @else if (reserve()) {
      <!-- While the guide loads, hold its place so Today does not jump. -->
      <div class="setup band reserve" aria-hidden="true">
        <div class="text">
          <span class="title">&nbsp;</span>
          <span class="line">&nbsp;</span>
        </div>
        <ol class="ticks">
          <li></li>
        </ol>
        <!-- The same three buttons, so a phone's two rows are held too. -->
        <div class="actions">
          <span class="btn btn-primary">{{ 'Continue setup' | t }}</span>
          <span class="btn">{{ 'See a demo' | t }}</span>
          <span class="btn">{{ 'Hide' | t }}</span>
        </div>
      </div>
    } @else if (view(); as v) {
      <section class="setup band" aria-labelledby="setup-title">
        <div class="text">
          <div class="title-row">
            <h2 id="setup-title" class="title">{{ 'Get set up' | t }}</h2>
            <span class="progress">{{ progress() }}</span>
          </div>
          <p class="line">{{ 'Next: {step}.' | t: { step: next() } }}</p>
        </div>
        <ol class="ticks" aria-hidden="true">
          @for (s of counted(); track s.id) {
            <li [attr.data-state]="s.state"></li>
          }
        </ol>
        <div class="actions">
          <a routerLink="/welcome" class="btn btn-primary">{{ 'Continue setup' | t }}</a>
          <a routerLink="/demo" [queryParams]="{ open: 1 }" class="btn">{{ 'See a demo' | t }}</a>
          <button type="button" class="btn btn-ghost" [disabled]="hiding()" (click)="hide()">
            {{ 'Hide' | t }}
          </button>
        </div>
      </section>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    /* The setup band: text, a progress line and the actions in one row. */
    .setup {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-3) var(--space-6);
    }
    .text {
      display: grid;
      gap: 2px;
      min-width: 0;
      flex: 1 1 16rem;
    }
    .title-row {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: var(--space-2);
    }
    .title {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .progress {
      color: var(--muted);
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
    }
    .line {
      color: var(--ink-2);
      font-size: var(--text-md);
    }
    .ticks {
      display: flex;
      gap: var(--space-1);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .ticks li {
      width: 28px;
      height: 4px;
      border-radius: 2px;
      background: var(--accent-line);
    }
    .ticks li[data-state='done'] {
      background: var(--accent);
    }
    .ticks li[data-state='skipped'] {
      background: var(--rule-control);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    /* Phones: stacked, Continue setup across the row, the other two share the next. */
    @include bp.phone {
      .setup {
        display: grid;
        gap: var(--space-3);
      }
      .actions {
        display: grid;
        grid-template-columns: 1fr 1fr;
        width: 100%;
      }
      .actions .btn-primary {
        grid-column: 1 / -1;
      }
    }
    .setup-line a {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      font-size: var(--text-md);
      font-variant-numeric: tabular-nums;
    }
    /* A drawn chevron: the line opens the guide. */
    .chev {
      width: 7px;
      height: 7px;
      border-top: 1.5px solid currentColor;
      border-right: 1.5px solid currentColor;
      transform: rotate(45deg);
    }
    .reserve {
      visibility: hidden;
    }
    .reserve .title,
    .reserve .line {
      display: block;
    }
  `,
})
export class SetupCard {
  private readonly api = inject(OnboardingService);
  private readonly session = inject(SessionService);
  private readonly store = inject(HomeStore);
  /** `top`: the full card while setup has just begun. `line`: the folded line. */
  readonly place = input<'top' | 'line'>('top');
  /** Setup is for everyone who may follow on Paper: only the deputy may not (U-02). */
  private readonly forMe = computed(() => this.session.can('paper.manage'));
  private readonly guide = this.store.guide;
  protected readonly hiding = signal(false);
  /** The full card showed last time on this device (per person), so hold its place. */
  private readonly lastShown = computed(() =>
    this.forMe() ? readShown(this.session.me()?.user_id) : false,
  );
  protected readonly reserve = computed(
    () => this.guide.isLoading() && !this.guide.hasValue() && this.lastShown(),
  );

  constructor() {
    this.store.need('guide');
    effect(() => {
      if (this.place() !== 'top') return;
      const id = this.session.me()?.user_id;
      if (!id || !this.guide.hasValue()) return;
      writeShown(id, !!this.view());
    });
  }

  /** The guide while it should show at all. */
  private readonly open = computed(() => {
    if (!this.forMe()) return null;
    const v = this.guide.hasValue() ? this.guide.value() : null;
    return v && showSetup(v) ? v : null;
  });
  /** The full card: setup has just begun. */
  protected readonly view = computed(() => {
    const v = this.open();
    return v && !setupFolded(v.steps) ? v : null;
  });
  /** The one line: a portfolio and a follow, something that matters still left. */
  protected readonly folded = computed(() => {
    const v = this.open();
    return v && setupFolded(v.steps) ? v : null;
  });
  protected readonly foldedText = computed(() => {
    const v = this.folded();
    return v ? foldedProgress(v.steps) : '';
  });
  /** The steps that matter: the ticks count the same ones as the text. */
  protected readonly counted = computed(() => this.view()?.steps.filter((s) => !s.optional) ?? []);
  protected readonly progress = computed(() => {
    const v = this.view();
    return v ? progressText(v.steps) : '';
  });
  protected readonly next = computed(() => {
    const v = this.view();
    const step = v ? currentStep(v) : null;
    return step ? t(STEP_COPY[step].title).toLowerCase() : '';
  });

  protected async hide(): Promise<void> {
    this.hiding.set(true);
    try {
      this.guide.set(await this.api.setDismissed(true));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.hiding.set(false);
    }
  }
}

const SHOWN_KEY = 'stonks.setupShown.';
const SHOWN = flagCodec('1', '0');

/** Unknown counts as shown: a new trader sees the guide. */
function readShown(userId: string | undefined): boolean {
  if (!userId) return false;
  return readStored(SHOWN_KEY + userId, SHOWN, true);
}

/** Storage blocked: Today may shift once when the guide loads. */
function writeShown(userId: string, shown: boolean): void {
  writeStored(SHOWN_KEY + userId, shown, SHOWN);
}
