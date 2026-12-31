import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { DeputyPracticeService } from '../../api/deputy-practice.service';
import type { DeputyPracticeView, DeputyPracticesView } from '../../api/models';
import { PortfoliosService } from '../../api/portfolios.service';
import { SessionService } from '../../core/auth/session.service';
import { formatDate, formatMs } from '../../core/format/format';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';

const OPEN: Partial<Record<DeputyPracticeView['status'], string>> = {
  arranged: msg('The deputy has not started yet. They see it on their page.'),
  started: msg('The deputy has started. The clock is running.'),
  stopped: msg('The deputy stopped the portfolio and still has to say what was unclear.'),
};

/**
 * The deputy's yearly practice stop (REQ-OPS-ABS-6), for admins: ask for one
 * on a paper portfolio, and read how long the last ones took and what the
 * deputy found unclear.
 */
@Component({
  selector: 'app-deputy-practice-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [LoadingState, ErrorState, PermissionNote, TranslatePipe],
  template: `
    <section class="page-section" aria-labelledby="practice-title">
      <div class="section-head">
        <h2 id="practice-title">{{ 'Practice stop' | t }}</h2>
      </div>
      <p class="intro">
        {{
          'Once a year the deputy stops one of your paper portfolios with the printed page alone. Stonks keeps the day, the time it took and what was unclear. The portfolio stays stopped until you resume it.'
            | t
        }}
      </p>
      @if (history.error(); as err) {
        <app-error-state
          [title]="'Could not load the practice stops' | t"
          [error]="err"
          (retry)="history.reload()"
        />
      } @else if (!history.hasValue()) {
        <app-loading-state [label]="'Loading the practice stops' | t" [rows]="2" />
      } @else {
        @if (waiting(); as w) {
          <p class="waiting" role="status">
            <strong>{{ w.portfolio_name }}.</strong> {{ openText[w.status]! | t }}
          </p>
          <button
            type="button"
            class="btn"
            [disabled]="busy() || !session.can('operations.run')"
            [attr.aria-busy]="busy()"
            (click)="callOff()"
          >
            {{ 'Call it off' | t }}
          </button>
        } @else if (books.hasValue() && !paper().length) {
          <p class="muted">
            {{ 'You need a paper portfolio first. A practice never touches real money.' | t }}
          </p>
        } @else {
          <form class="ask" (submit)="$event.preventDefault(); arrange()">
            <div class="field">
              <label for="practice-book">{{ 'Paper portfolio to stop' | t }}</label>
              <select
                id="practice-book"
                class="input"
                (change)="book.set($any($event.target).value)"
              >
                @for (p of paper(); track p.id) {
                  <option [value]="p.id" [selected]="p.id === book()">{{ p.name }}</option>
                }
              </select>
            </div>
            <button
              type="submit"
              class="btn"
              [disabled]="busy() || !book() || !session.can('operations.run')"
              [attr.aria-busy]="busy()"
            >
              {{ 'Ask the deputy to practise' | t }}
            </button>
            <app-permission-note permission="operations.run" />
          </form>
        }
        @if (done().length) {
          <ul class="past">
            @for (p of done(); track p.id) {
              <li>
                <p class="when">
                  <span class="num">{{ day(p) }}</span>
                  <span>{{ 'Time to stop: {time}' | t: { time: took(p) } }}</span>
                </p>
                <p class="note">
                  {{ p.unclear ? p.unclear : ('Nothing was unclear.' | t) }}
                </p>
              </li>
            }
          </ul>
        } @else {
          <p class="muted">{{ 'No practice has been finished yet.' | t }}</p>
        }
      }
    </section>
  `,
  styles: `
    .intro {
      margin: var(--space-3) 0;
      max-width: 68ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .waiting {
      margin: 0 0 var(--space-3);
    }
    .btn {
      min-height: var(--touch-min);
    }
    .ask {
      display: flex;
      flex-wrap: wrap;
      align-items: end;
      gap: var(--space-3);
      margin-top: var(--space-3);
    }
    .ask .field {
      flex: 0 1 20rem;
      min-width: min(100%, 14rem);
    }
    .past {
      display: grid;
      max-width: 48rem;
      margin: var(--space-4) 0 0;
      padding: 0;
      list-style: none;
    }
    .past li {
      padding: var(--space-3) 0;
      border-top: 1px solid var(--rule);
    }
    .past p {
      margin: 0;
    }
    .when {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-3);
    }
    .note {
      max-width: 68ch;
      color: var(--ink-2);
      overflow-wrap: anywhere;
      white-space: pre-line;
    }
  `,
})
export class DeputyPracticeCard {
  private readonly api = inject(DeputyPracticeService);
  private readonly portfolios = inject(PortfoliosService);
  protected readonly session = inject(SessionService);

  protected readonly openText = OPEN;
  protected readonly history = resource({ loader: () => this.api.history() });
  protected readonly books = resource({ loader: () => this.portfolios.list() });
  private readonly items = computed(() =>
    this.history.hasValue() ? this.history.value().items : [],
  );
  protected readonly waiting = computed(() => this.items().find((p) => p.status in OPEN) ?? null);
  protected readonly done = computed(() => this.items().filter((p) => p.status === 'done'));
  /** Paper portfolios only. The server refuses real money as well. */
  protected readonly paper = computed(() =>
    (this.books.hasValue() ? this.books.value() : []).filter(
      (p) => p.trading !== 'live' && p.status === 'active',
    ),
  );
  protected readonly book = linkedSignal(() => this.paper()[0]?.id ?? '');
  protected readonly busy = signal(false);

  protected day(p: DeputyPracticeView): string {
    return formatDate(p.stopped_at);
  }

  protected took(p: DeputyPracticeView): string {
    return formatMs((p.seconds ?? 0) * 1000);
  }

  protected arrange(): Promise<void> {
    return this.run(() => this.api.arrange(this.book()));
  }

  protected callOff(): Promise<void> {
    return this.run(() => this.api.callOff());
  }

  private async run(step: () => Promise<DeputyPracticesView>): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      this.history.set(await step());
    } catch {
      // The error interceptor already showed the reason. Someone may have moved it on.
      this.history.reload();
    } finally {
      this.busy.set(false);
    }
  }
}
