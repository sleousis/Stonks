import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { DeputyPracticeService } from '../../api/deputy-practice.service';
import type { DeputyPracticeState } from '../../api/models';
import { formatMs } from '../../core/format/format';
import { toApiError } from '../../core/http/api-error';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/** The page to print, on GitHub. The deputy works from the paper copy. */
const RUNBOOK_URL = 'https://github.com/sleousis/Stonks/blob/main/docs/runbooks/owner-away.md';

/**
 * The deputy's yearly practice stop (REQ-OPS-ABS-6), under the real stop
 * button. It shows only while an admin asked for one. Its own button stops
 * one paper portfolio, and the words keep it apart from the real one above.
 */
@Component({
  selector: 'app-deputy-practice',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (step(); as s) {
      <section class="practice" aria-labelledby="practice-title">
        <h2 id="practice-title">{{ 'Practice stop' | t }}</h2>
        <div aria-live="polite">
          @switch (s) {
            @case ('arranged') {
              <p>
                {{
                  'An admin asks you to practise once. Only one paper portfolio stops, and no real money is involved.'
                    | t
                }}
              </p>
              <p>
                {{ 'Have the printed page ready. Stonks measures the time from Start.' | t }}
                <a [href]="runbookUrl" target="_blank" rel="noopener">{{
                  'Open the page to print' | t
                }}</a>
              </p>
            }
            @case ('started') {
              <p>
                {{
                  'The clock is running. Follow the printed page. Where it says to stop trading, press the button below. The red button above stops everyone for real.'
                    | t
                }}
              </p>
            }
            @case ('stopped') {
              <p>
                {{ 'The paper portfolio is stopped. It took you {time}.' | t: { time: took() } }}
              </p>
            }
            @case ('done') {
              <p>{{ 'Thank you. The practice is finished and an admin can read it.' | t }}</p>
            }
          }
        </div>
        @if (s === 'stopped') {
          <div class="field">
            <label for="practice-unclear">{{ 'What was unclear?' | t }}</label>
            <textarea
              id="practice-unclear"
              class="input"
              rows="4"
              maxlength="2000"
              aria-describedby="practice-hint"
              [value]="unclear()"
              (input)="unclear.set($any($event.target).value)"
            ></textarea>
            <p id="practice-hint" class="hint">{{ 'Leave it empty if nothing was.' | t }}</p>
          </div>
        }
        @if (failure(); as why) {
          <p class="callout" data-tone="error" role="alert">{{ why }}</p>
        }
        @if (s !== 'done') {
          <button
            type="button"
            class="btn wide"
            [disabled]="busy()"
            [attr.aria-busy]="busy()"
            (click)="next(s)"
          >
            @switch (s) {
              @case ('arranged') {
                {{ 'Start the practice' | t }}
              }
              @case ('started') {
                {{ 'Stop the paper portfolio' | t }}
              }
              @default {
                {{ 'Finish the practice' | t }}
              }
            }
          </button>
        }
      </section>
    }
  `,
  styles: `
    .practice {
      display: grid;
      gap: var(--space-3);
      margin-top: var(--space-6);
      padding-top: var(--space-5);
      border-top: 1px solid var(--rule);
    }
    h2,
    p {
      margin: 0;
    }
    h2 {
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
    [aria-live] {
      display: grid;
      gap: var(--space-2);
    }
    textarea {
      width: 100%;
      resize: vertical;
    }
  `,
})
export class DeputyPractice {
  private readonly api = inject(DeputyPracticeService);

  protected readonly runbookUrl = RUNBOOK_URL;
  /** A failed read shows nothing: the real stop above never waits for it. */
  private readonly read = resource({ loader: () => this.api.current() });
  private readonly moved = signal<DeputyPracticeState | null>(null);
  private readonly now = computed(
    () => this.moved() ?? (this.read.hasValue() ? this.read.value() : null),
  );
  protected readonly step = computed(() => this.now()?.status ?? null);
  protected readonly took = computed(() => formatMs((this.now()?.seconds ?? 0) * 1000));
  protected readonly unclear = signal('');
  protected readonly busy = signal(false);
  protected readonly failure = signal<string | null>(null);

  protected async next(step: string): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.failure.set(null);
    try {
      if (step === 'arranged') this.moved.set(await this.api.start());
      else if (step === 'started') this.moved.set(await this.api.stop());
      else this.moved.set(await this.api.finish(this.unclear().trim()));
    } catch (err) {
      this.failure.set(toApiError(err).message);
    } finally {
      this.busy.set(false);
    }
  }
}
