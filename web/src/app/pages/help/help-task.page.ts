import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { GLOSSARY } from '../../core/help/glossary';
import {
  HELP_GUIDE_IDS,
  HELP_GUIDES,
  type HelpGuide,
  type HelpGuideId,
  helpTaskPath,
} from '../../core/help/tasks';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';

/**
 * One Help task page (REQ-UX-HELP-4), at /help/tasks/<id>: the task in one
 * or two sentences, its steps in the console's own words, the page that
 * does it, and beside the steps the words they use, each from the glossary
 * with a link to its entry. The other tasks close the page, so Help reads
 * as a small set of pages and not one long list. Built from
 * `core/help/tasks.ts`.
 */
@Component({
  selector: 'app-help-task-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [GuardedSection, PageHeader, RouterLink, TranslatePipe],
  template: `
    @if (guide(); as g) {
      <app-page-header
        [title]="g.title | t"
        [description]="g.summary | t"
        backPath="/help/glossary"
        [backLabel]="'Help' | t"
      />
      <div class="task-layout">
        <section *appSection class="page-section" aria-labelledby="steps-title">
          <div class="section-head">
            <h2 id="steps-title">{{ 'Steps' | t }}</h2>
          </div>
          <ol class="task-steps">
            @for (step of g.steps; track $index) {
              <li>{{ step | t }}</li>
            }
          </ol>
          <a
            class="btn btn-primary task-action"
            [routerLink]="g.link"
            [queryParams]="g.query ?? null"
            >{{ g.action | t }}</a
          >
        </section>
        <section *appSection class="page-section task-words" aria-labelledby="words-title">
          <div class="section-head">
            <h2 id="words-title">{{ 'Words in these steps' | t }}</h2>
          </div>
          <dl>
            @for (w of words(); track w.key) {
              <div class="word" [attr.data-term]="w.key">
                <dt>
                  <a class="text-link" routerLink="/help/glossary" [fragment]="w.key">{{
                    w.term | t
                  }}</a>
                </dt>
                <dd>{{ w.short | t }}</dd>
              </div>
            }
          </dl>
        </section>
      </div>
    } @else {
      <app-page-header
        [title]="'Help' | t"
        [description]="'There is no help page with that name.' | t"
        backPath="/help/glossary"
        [backLabel]="'Help' | t"
      />
    }

    <nav class="page-section other-tasks" aria-labelledby="others-title">
      <div class="section-head">
        <h2 id="others-title">{{ (guide() ? 'Other tasks' : 'Help with a task') | t }}</h2>
      </div>
      <ul>
        @for (o of others(); track o.id) {
          <li>
            <a class="text-link" [routerLink]="o.path">{{ o.title | t }}</a>
          </li>
        }
        <li>
          <a class="text-link" routerLink="/help/glossary">{{ 'All words and figures' | t }}</a>
        </li>
      </ul>
    </nav>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    /* Steps on the left, the words they use on the right from desktop;
       stacked on phones and tablets, steps first. */
    .task-layout {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--section-gap) var(--column-gap);
      margin-bottom: var(--section-gap);
      @include bp.from-desktop {
        /* The steps keep a reading measure; the words take the rest. */
        grid-template-columns: minmax(0, 44rem) minmax(0, 1fr);
        align-items: start;
      }
    }
    /* The order matters here, so each step carries its number, in mono on
       a hairline, like the five steps on the Help page. */
    .task-steps {
      display: grid;
      margin: 0 0 var(--space-6);
      padding: 0;
      list-style: none;
      counter-reset: step;
    }
    .task-steps li {
      display: grid;
      grid-template-columns: 2.25rem minmax(0, 1fr);
      padding: var(--space-4) 0;
      border-top: 1px solid var(--rule);
      color: var(--ink);
      font-size: var(--text-body);
      line-height: var(--leading-body);
      counter-increment: step;
    }
    .task-steps li:first-child {
      border-top: 0;
    }
    .task-steps li::before {
      content: counter(step);
      padding-top: 0.2em;
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-sm);
      font-variant-numeric: tabular-nums;
      font-weight: var(--weight-semibold);
    }
    .task-action {
      min-height: var(--touch-min);
    }
    .task-words dl {
      display: grid;
      gap: var(--space-4);
      margin: 0;
    }
    .word dt {
      margin: 0 0 var(--space-1);
      font-weight: var(--weight-semibold);
    }
    .word dd {
      max-width: var(--measure);
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-md);
      line-height: var(--leading-body);
    }
    .other-tasks ul {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-6);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .other-tasks a {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
    }
  `,
})
export class HelpTaskPage {
  /** The task's id, from the route (`/help/tasks/:id`). */
  readonly id = input.required<string>();

  protected readonly guide = computed<HelpGuide | null>(() => {
    const id = this.id();
    return (HELP_GUIDE_IDS as readonly string[]).includes(id)
      ? HELP_GUIDES[id as HelpGuideId]
      : null;
  });

  protected readonly words = computed(() =>
    (this.guide()?.terms ?? []).map((key) => ({
      key,
      term: GLOSSARY[key].term,
      short: GLOSSARY[key].short,
    })),
  );

  protected readonly others = computed(() =>
    HELP_GUIDE_IDS.filter((id) => id !== this.id()).map((id) => ({
      id,
      title: HELP_GUIDES[id].title,
      path: helpTaskPath(id),
    })),
  );
}
