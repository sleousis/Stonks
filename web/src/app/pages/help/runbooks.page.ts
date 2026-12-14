import { ChangeDetectionStrategy, Component } from '@angular/core';
import { RouterLink } from '@angular/router';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { RUNBOOKS } from './runbooks';

/**
 * Help > When something stops: what Stonks did, what to do and where, one
 * section per kind of alert. Urgent trading alerts open their own section
 * (REQ-EXEC-OPS-6). It reads nothing, so it works while the broker is away.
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
      @for (r of runbooks; track r.id) {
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
          <a class="btn" [routerLink]="r.link">{{ r.action | t }}</a>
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
      max-width: 68ch;
      color: var(--ink-2);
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
  protected readonly runbooks = RUNBOOKS;
}
