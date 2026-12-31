import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { NewerVersion as Offer } from '../../api/models';
import { type SubscriptionView, SubscriptionsService } from '../../api/subscriptions.service';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { modeLabel } from '../../shared/governance-labels';
import { say } from '../studio/flow/flow-model';

interface Row {
  sub: SubscriptionView;
  offer: Offer;
  /** The portfolio, said only when more than one follow could move. */
  where: string;
  what: string;
  /** The button's words, or null when there is nothing to do from here. */
  action: string | null;
}

/**
 * A newer version of a strategy you follow (REQ-LEAD-LIB-7): what changed,
 * in the server's sentences, then what moving does to each of your follows
 * and one button for it. Nothing moves by itself, and every move is
 * confirmed. A follow with real money never moves: the newer version starts
 * beside it on Paper.
 */
@Component({
  selector: 'app-newer-version',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (offer(); as o) {
      <div class="callout" role="group" aria-labelledby="newer-version-title">
        <h3 class="callout-title" id="newer-version-title">
          {{ 'It has a newer version' | t }}:
          <a class="text-link" [routerLink]="['/strategies', o.strategy_id]">{{
            o.strategy_name
          }}</a>
        </h3>
        @if (o.changes === null) {
          <p>
            {{ 'What changed could not be read. Open the newer version to see its rules.' | t }}
          </p>
        } @else if (!o.changes.length) {
          <p>{{ 'Both versions have the same rules.' | t }}</p>
        } @else {
          <ul class="changes" [attr.aria-label]="'What changed' | t">
            @for (c of o.changes; track $index) {
              <li>{{ say(c.text) }}</li>
            }
          </ul>
          @if (o.n_changes > o.changes.length) {
            <p>
              {{ 'More changes not listed here: {n}.' | t: { n: o.n_changes - o.changes.length } }}
            </p>
          }
        }
        @for (r of rows(); track r.sub.id) {
          <div class="move">
            <p>
              @if (r.where) {
                <strong>{{ r.where }}</strong>
              }
              {{ r.what }}
            </p>
            @if (r.action) {
              <button
                type="button"
                class="btn"
                [disabled]="busy() !== null || !canMove()"
                [attr.aria-busy]="busy() === r.sub.id"
                (click)="move(r)"
              >
                {{ busy() === r.sub.id ? ('Working…' | t) : r.action }}
              </button>
            }
          </div>
        }
      </div>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    :host:empty {
      display: none;
    }
    h3 {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .changes {
      display: grid;
      gap: var(--space-1);
      margin: var(--space-2) 0 0;
      padding-left: var(--space-5);
      color: var(--ink);
    }
    .changes li {
      overflow-wrap: anywhere;
    }
    .move {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2) var(--space-4);
      max-width: none;
      margin-top: var(--space-3);
      padding-top: var(--space-3);
      border-top: 1px solid var(--rule);
    }
    .move p {
      flex: 1 1 18rem;
      margin: 0;
      max-width: 60ch;
    }
    .move strong {
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
  `,
})
export class NewerVersion {
  /** Your follows of one strategy. */
  readonly follows = input.required<readonly SubscriptionView[]>();
  /** The name of the strategy you follow. */
  readonly strategyName = input.required<string>();
  /** The portfolios' names by id. */
  readonly portfolioName = input.required<(id: string) => string>();
  /** A follow moved: read them again. */
  readonly moved = output();

  private readonly api = inject(SubscriptionsService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  protected readonly say = say;
  protected readonly busy = signal<string | null>(null);
  protected readonly canMove = computed(() => this.session.can('paper.manage'));
  private readonly offered = computed(() => this.follows().filter((s) => s.newer_version));
  /** The same for every follow of the strategy, but for what moving does. */
  protected readonly offer = computed(() => this.offered()[0]?.newer_version ?? null);
  protected readonly rows = computed<Row[]>(() => {
    const several = this.follows().length > 1;
    return this.offered().map((sub) => {
      const offer = sub.newer_version!;
      const where = !several
        ? ''
        : sub.portfolio_id
          ? t('In {name}:', { name: this.portfolioName()(sub.portfolio_id) })
          : t('No portfolio') + ':';
      return { sub, offer, where, what: whatItDoes(sub, offer), action: actionWords(offer) };
    });
  });

  protected async move(row: Row): Promise<void> {
    if (this.busy() !== null) return;
    const name = row.offer.strategy_name;
    const sure = await this.confirm.confirm({
      title:
        row.offer.move === 'finish'
          ? t('Stop following {name}?', { name: this.strategyName() })
          : row.offer.move === 'beside'
            ? t('Follow {name} too?', { name })
            : t('Move to {name}?', { name }),
      message: row.what,
      points: points(row.sub, row.offer),
      confirmLabel: row.action!,
    });
    if (!sure) return;
    this.busy.set(row.sub.id);
    try {
      const done = await this.api.move(row.sub.id, row.offer.strategy_id);
      this.toasts.success(
        t('You follow {name} on {mode}.', { name, mode: modeLabel(done.now.mode) }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
      this.moved.emit();
    }
  }
}

function actionWords(offer: Offer): string | null {
  switch (offer.move) {
    case 'switch':
      return t('Move to it');
    case 'beside':
      return t('Start it on Paper');
    case 'finish':
      return t('End the old follow');
    default:
      return null;
  }
}

function whatItDoes(sub: SubscriptionView, offer: Offer): string {
  switch (offer.move) {
    case 'switch':
      return sub.mode === 'notify'
        ? t('You then get the signals of the newer one, not of this one.')
        : t('The newer one then trades this portfolio on Paper, and this one stops.');
    case 'beside':
      return t('This follow stays as it is. The newer one starts beside it, with pretend money.');
    case 'finish':
      return t('You already follow the newer one here.');
    default:
      return t(
        'You already follow the newer one here. Turn this one off yourself when you no longer need it.',
      );
  }
}

/** What else to know before a move, in the confirmation. */
function points(sub: SubscriptionView, offer: Offer): string[] {
  if (offer.move === 'finish') return [];
  if (sub.mode === 'notify') return [];
  return [
    t('Its paper days start at 0. The days of the old one do not count for it.'),
    ...(offer.move === 'switch' ? [t('It keeps the same portfolio, weight and limits.')] : []),
  ];
}
