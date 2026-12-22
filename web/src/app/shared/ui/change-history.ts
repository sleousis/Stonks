import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
} from '@angular/core';

import { AuditService } from '../../api/audit.service';
import type { AuditEntryView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { actorWords } from '../actor-name';
import { DateTimePipe } from '../format.pipes';
import { changeDetails, changeLabel, changeReason, changeWhat } from './change-words';
import { GuardedSection } from './guarded-section';
import { EmptyState, ErrorState, LoadingState } from './states';

export const CHANGES_PAGE = 20;

/**
 * What changed on a portfolio, newest first: what, who, when and why
 * (REQ-UX-AUDIT-1). The rows come from the append-only audit log, so
 * nothing here can be edited. Only the owner can read them.
 */
@Component({
  selector: 'app-change-history',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DateTimePipe, EmptyState, ErrorState, GuardedSection, LoadingState, TranslatePipe],
  template: `
    <section *appSection class="page-section" aria-labelledby="changes-title">
      <header class="section-head">
        <h2 id="changes-title">{{ 'Change history' | t }}</h2>
        <span class="head-note">{{ 'Newest first' | t }}</span>
      </header>
      @if (history.error(); as err) {
        <app-error-state
          [title]="'Could not load the change history' | t"
          [error]="err"
          (retry)="history.reload()"
        />
      } @else if (!history.hasValue()) {
        <app-loading-state [label]="'Loading the change history' | t" [rows]="3" />
      } @else if (rows().length === 0) {
        <app-empty-state
          compact
          [title]="'No changes yet' | t"
          [message]="'Every change to this portfolio is kept here, with who made it and why.' | t"
        />
      } @else {
        <ol class="changes" [attr.aria-label]="'Changes, newest first' | t">
          @for (r of rows(); track r.id) {
            <li>
              <time class="when num" [attr.datetime]="r.when">{{ r.when | dateTime }}</time>
              <div class="entry">
                <p class="what">
                  <strong>{{ r.label }}</strong>
                  @if (r.what) {
                    <span>{{ r.what }}</span>
                  }
                </p>
                <p class="why">{{ r.reason || ('No reason given.' | t) }}</p>
                <p class="who">{{ 'By {actor}' | t: { actor: r.who } }}</p>
              </div>
            </li>
          }
        </ol>
        @if (offset() > 0 || hasOlder()) {
          <div class="pager">
            <button
              type="button"
              class="btn btn-compact"
              [disabled]="offset() === 0"
              (click)="newer()"
            >
              {{ 'Newer' | t }}
            </button>
            <button
              type="button"
              class="btn btn-compact"
              [disabled]="!hasOlder()"
              (click)="older()"
            >
              {{ 'Older' | t }}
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
    .head-note {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .changes {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      grid-template-columns: 11rem minmax(0, 1fr);
      gap: var(--space-1) var(--space-4);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);

      @include bp.phone {
        grid-template-columns: minmax(0, 1fr);
      }
    }
    p {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .entry {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .what {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-2);
    }
    .when,
    .who {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .why {
      color: var(--ink-2);
    }
    .pager {
      display: flex;
      gap: var(--space-2);
      margin-top: var(--space-3);
    }
  `,
})
export class ChangeHistory {
  private readonly api = inject(AuditService);
  private readonly session = inject(SessionService);

  readonly portfolioId = input.required<string>();

  /** Another portfolio starts at its newest change again. */
  protected readonly offset = linkedSignal({ source: this.portfolioId, computation: () => 0 });
  protected readonly history = resource({
    params: () => ({ id: this.portfolioId(), offset: this.offset() }),
    loader: ({ params }) => this.api.portfolio(params.id, CHANGES_PAGE, params.offset),
  });
  protected readonly rows = computed(() =>
    (this.history.hasValue() ? this.history.value().items : []).map((e) => this.row(e)),
  );
  protected readonly hasOlder = computed(
    () => this.history.hasValue() && this.offset() + CHANGES_PAGE < this.history.value().total,
  );

  private row(e: AuditEntryView) {
    const details = changeDetails(e);
    const what = changeWhat(details);
    // The followed strategy's name; the portfolio's own is the page's title.
    const target = e.target_kind === 'portfolio' ? null : e.target_name;
    return {
      id: e.id,
      when: e.created_at,
      label: changeLabel(e.action),
      what: [target, what].filter(Boolean).join(': '),
      reason: changeReason(details),
      who: actorWords(e.actor, e.actor_name, this.session.me()?.user_id),
    };
  }

  protected newer(): void {
    this.offset.update((o) => Math.max(0, o - CHANGES_PAGE));
  }

  protected older(): void {
    this.offset.update((o) => o + CHANGES_PAGE);
  }
}
