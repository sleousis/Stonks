import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { LabRunPartial, LabStageView } from '../../api/models';
import { formatNumber } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ResearchOnly } from '../ui/research-only';
import { StatTile } from '../ui/stat-tile';
import { jobErrorText } from './job-error';
import { TRIED_WORDS } from './trial-settings';
import { TrialsTable } from './trials-table';

/** The words for a run that ended with no verdict, the same on every page. */
export const STOPPED_TITLE = msg('Stopped before the verdict');

const STAGE_WORDS: Readonly<Record<LabStageView['state'], string>> = {
  done: msg('Finished'),
  stopped: msg('Stopped here'),
  not_reached: msg('Not reached'),
};

/** The server's stages by key, so they read in the console language. */
const STAGE_LABELS: Readonly<Record<string, string>> = {
  ensure: msg('Fetching missing data'),
  data: msg('Loading data'),
  preflight: msg('Checking data'),
  tuning: msg('Tuning'),
  fit: msg('Fitting the best settings'),
  heatmap: msg('Parameter heatmap'),
  survival: msg('Robustness tests'),
  verdict: msg('Deciding the verdict'),
  benchmark: msg('Comparing with the benchmark'),
  register: msg('Putting it on trial'),
};

/**
 * What a stopped lab run left behind (REQ-LAB-STATE-2): why it ended, the
 * stages that finished and the settings it tried, with their counts. It
 * never shows a verdict.
 *
 *   <app-lab-partial-result [partial]="p" />
 */
@Component({
  selector: 'app-lab-partial-result',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ResearchOnly, RouterLink, StatTile, TranslatePipe, TrialsTable],
  template: `
    @let p = partial();
    <app-research-only kind="hypothetical" />
    <section class="callout stopped" aria-labelledby="lab-partial-title">
      <h3 id="lab-partial-title">{{ title | t }}</h3>
      <p>{{ reason() }}</p>
    </section>

    <div class="tile-grid">
      <app-stat-tile
        bare
        [label]="'Settings tried' | t"
        [value]="count(p.n_trials_run)"
        [detail]="'This run' | t"
      />
      <app-stat-tile
        bare
        [label]="'Settings tried in all runs' | t"
        [value]="count(p.n_trials_class)"
        [detail]="'Of this strategy' | t"
      />
    </div>

    @if (stages().length) {
      <section aria-labelledby="lab-partial-stages">
        <h3 id="lab-partial-stages">{{ 'How far it got' | t }}</h3>
        <ol class="stages">
          @for (s of stages(); track s.key) {
            <li [attr.data-state]="s.state">
              <span class="stage">{{ s.name }}</span>
              <span class="state">{{ s.words }}</span>
            </li>
          }
        </ol>
      </section>
    }

    <section aria-labelledby="lab-partial-trials">
      <h3 id="lab-partial-trials">{{ 'Settings tried before it stopped' | t }}</h3>
      @if (trials(); as data) {
        <app-trials-table
          [caption]="'Settings tried before it stopped, best first' | t"
          [data]="data"
          [words]="triedWords"
        />
      } @else {
        <p class="muted">{{ 'The run stopped before its first setting finished.' | t }}</p>
      }
    </section>

    @if (p.run_id) {
      <p class="ledger-link">
        <a [routerLink]="['/lab/ledger', p.run_id]">{{ 'Open it in Lab history' | t }}</a>
      </p>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    h3 {
      margin: 0 0 var(--space-2);
      color: var(--ink);
      font-size: var(--text-lead);
      font-weight: var(--weight-bold);
    }
    p {
      margin: 0;
      overflow-wrap: anywhere;
    }
    .stopped h3 {
      margin-bottom: var(--space-1);
    }
    .stages {
      list-style: none;
      margin: 0;
      padding: 0;
      border-top: 1px solid var(--rule);
    }
    .stages li {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: var(--space-1) var(--space-4);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
      font-size: var(--text-sm);
    }
    .state {
      color: var(--ink-2);
    }
    li[data-state='not_reached'] {
      color: var(--muted);
    }
    li[data-state='not_reached'] .state {
      color: var(--muted);
    }
    li[data-state='stopped'] .state {
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
    .ledger-link a {
      display: inline-flex;
      align-items: center;
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class LabPartialResult {
  readonly partial = input.required<LabRunPartial>();

  protected readonly title = STOPPED_TITLE;
  protected readonly triedWords = TRIED_WORDS;

  /** Why it ended, in plain words; a raw exception never shows. */
  protected readonly reason = computed(() => {
    const p = this.partial();
    const kept = t(
      'It has no verdict. What it finished is kept here, and every setting it tried stays counted.',
    );
    const why = p.reason ? jobErrorText(p.reason).text : t('It was cancelled.');
    return `${why} ${kept}`;
  });

  protected readonly stages = computed(() =>
    (this.partial().stages ?? []).map((s) => ({
      ...s,
      name: STAGE_LABELS[s.key] ? t(STAGE_LABELS[s.key]) : s.label,
      words: stageWords(s),
    })),
  );

  protected readonly trials = computed(() => {
    const view = this.partial().trials;
    const trials = view.trials ?? [];
    return trials.length ? { ...view, trials } : null;
  });

  protected count(n: number | undefined): string {
    return formatNumber(n ?? 0, { digits: 0 });
  }
}

/** "Finished", or "Stopped here, 7 of 20". */
function stageWords(s: LabStageView): string {
  const words = t(STAGE_WORDS[s.state]);
  return s.state === 'stopped' && s.total
    ? t('{state}, {n} of {total}', { state: words, n: s.done ?? 0, total: s.total })
    : words;
}
