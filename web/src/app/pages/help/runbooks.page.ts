import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../../core/auth/session.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { RUNBOOKS, itemLink } from './runbooks';

/**
 * Help > When something stops: what Stonks did, what to do and where, one
 * section per kind of alert. Urgent trading alerts open their own section
 * (REQ-EXEC-OPS-6). It reads nothing, so it works while the broker is away.
 * An alert about one order, run, stop or portfolio names it (`?order=`,
 * `?tick=`, `?halt=`, `?portfolio=`), and its section then opens that item
 * first. A page only admins can open is offered to admins only.
 */
@Component({
  selector: 'app-runbooks-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [GuardedSection, PageHeader, RouterLink, TranslatePipe],
  template: `
    <app-page-header
      [title]="'When something stops' | t"
      [description]="'What Stonks already did, what to do now and where to do it.' | t"
      backPath="/help/glossary"
      [backLabel]="'Help' | t"
    />
    <div class="section-stack">
      @for (r of runbooks(); track r.id) {
        <section
          *appSection
          class="page-section"
          [id]="r.id"
          [attr.aria-labelledby]="r.id + '-title'"
        >
          <div class="section-head">
            <h2 [id]="r.id + '-title'">{{ r.title | t }}</h2>
          </div>
          <p class="already">{{ r.already | t }}</p>
          <ol>
            @for (s of r.steps; track s) {
              <li>{{ s | t }}</li>
            }
          </ol>
          <div class="actions">
            @if (item(); as i) {
              @if (i.section.includes(r.id)) {
                <a class="btn btn-primary" [routerLink]="i.path" [queryParams]="i.query">{{
                  i.label | t
                }}</a>
              }
            }
            <a class="btn" [routerLink]="r.link">{{ r.action | t }}</a>
          </div>
        </section>
      }
    </div>
  `,
  styles: `
    :host {
      display: block;
    }
    section {
      scroll-margin-top: calc(var(--header-h) + var(--space-4));
    }
    .already,
    ol {
      max-width: var(--measure);
      color: var(--ink-2);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    ol {
      display: grid;
      gap: var(--space-2);
      margin: var(--space-3) 0 var(--space-4);
      padding-left: var(--space-5);
    }
  `,
})
export class RunbooksPage {
  private readonly session = inject(SessionService);
  protected readonly runbooks = computed(() => {
    const admin = this.session.isAdmin();
    return RUNBOOKS.map((r) => (admin && r.admin ? { ...r, ...r.admin } : r));
  });
  /** `?order=`: the refused order an alert is about. */
  readonly order = input<string | undefined>();
  /** `?tick=`: the trading run whose orders were refused. */
  readonly tick = input<string | undefined>();
  /** `?halt=`: the stop an alert is about. */
  readonly halt = input<string | undefined>();
  /** `?portfolio=`: the portfolio whose broker an alert is about. */
  readonly portfolio = input<string | undefined>();
  protected readonly item = computed(() =>
    itemLink({
      order: this.order(),
      tick: this.tick(),
      halt: this.halt(),
      portfolio: this.portfolio(),
    }),
  );
}
