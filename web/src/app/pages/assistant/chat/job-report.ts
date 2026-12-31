import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Notice } from '../../../api/assistant-events';
import { formatNumber } from '../../../core/format/format';
import { msg, t } from '../../../core/i18n/translate';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { jobKindLabel } from '../../../shared/progress-words';
import { jobLink } from '../../../shell/running-jobs';
import { WIDGET_STYLES } from './widgets/widget-styles';

const str = (v: unknown): string => (typeof v === 'string' ? v : '');
const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0);

/** What a finished job found, in words. The server sends the code and the counts. */
function verdict(d: Notice['data']): string {
  const values = { n: formatNumber(num(d['count'])), total: formatNumber(num(d['total'])) };
  switch (d['outcome']) {
    case 'survived':
      return t('The strategy survived the robustness tests.');
    case 'not_survived':
      return t('The strategy did not survive the robustness tests.');
    case 'unjudged':
      return t('It made too few trades to judge the strategy.');
    case 'untested':
      return t('A backtest alone does not show that a strategy holds up.');
    case 'sweep':
      return t('Strategies that survived the robustness tests: {n} of {total}.', values);
    case 'moved':
      return t('Results that moved since they were first scored: {n} of {total}.', values);
    case 'held':
      return t('Every result still holds.');
    case 'partial':
      return t('Tickers that could not be updated: {n} of {total}.', values);
    case 'incomplete':
      return t('Not all of it worked. Open it to see what went wrong.');
    default:
      return t('The result is ready.');
  }
}

export interface JobReportWords {
  /** "Lab run, Momentum" */
  name: string;
  /** "Finished" or "Failed" */
  state: string;
  body: string;
  failed: boolean;
}

/** The words for a job of this chat that ended (CHAT-FAIL-37). */
export function jobReportWords(n: Notice): JobReportWords {
  const d = n.data ?? {};
  const kind = jobKindLabel(str(d['jobKind']));
  const subject = str(d['subject']);
  const failed = d['status'] !== 'succeeded';
  const state =
    d['status'] === 'interrupted' ? msg('Interrupted') : failed ? msg('Failed') : msg('Finished');
  return {
    name: subject ? `${kind}, ${subject}` : kind,
    state: t(state),
    body: failed ? str(d['error']) || t('It stopped before the end.') : verdict(d),
    failed,
  };
}

/** One sentence for the status region: "Lab run, Momentum. Finished. ..." */
export function jobReportLine(n: Notice): string {
  const w = jobReportWords(n);
  return `${w.name}. ${w.state}. ${w.body}`;
}

/**
 * How a job this chat started ended (CHAT-FAIL-37): its verdict or the
 * reason it failed, and a link to the result. It comes by itself, under the
 * last answer, and no model writes it.
 */
@Component({
  selector: 'app-job-report',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @let w = words();
    <section class="report" data-job-report [class.failed]="w.failed" [attr.aria-label]="w.name">
      <p class="head">
        <span class="name">{{ w.name }}</span>
        <span class="state">{{ w.state }}</span>
      </p>
      <p class="body">{{ w.body }}</p>
      @if (link(); as l) {
        <a class="ghost" [routerLink]="l.path" [queryParams]="l.query">{{
          (w.failed ? 'Open the job' : 'Open the result') | t
        }}</a>
      }
    </section>
  `,
  styles: [
    WIDGET_STYLES,
    `
      .report {
        margin: var(--space-3) 0;
        padding: var(--space-3) var(--space-4);
        border: 1px solid var(--rule);
        border-radius: var(--r-sheet);
        background: var(--raise);
        color: var(--ink);
        font-size: var(--text-sm);
      }
      .report.failed {
        border-color: color-mix(in srgb, var(--warn) 45%, transparent);
        background: var(--warn-soft);
      }
      p {
        margin: 0;
        overflow-wrap: anywhere;
      }
      .head {
        display: flex;
        flex-wrap: wrap;
        justify-content: space-between;
        gap: var(--space-1) var(--space-3);
      }
      .name {
        min-width: 0;
        font-weight: var(--weight-title);
      }
      .state {
        color: var(--ink-2);
        font-size: var(--text-xs);
      }
      .body {
        margin-top: var(--space-1);
        max-width: var(--measure);
      }
      a.ghost {
        display: inline-flex;
        align-items: center;
        margin: var(--space-1) 0 0 calc(-1 * var(--space-3));
        text-decoration: none;
      }
    `,
  ],
})
export class JobReport {
  readonly notice = input.required<Notice>();
  protected readonly words = computed(() => jobReportWords(this.notice()));
  protected readonly link = computed(() => {
    const d = this.notice().data ?? {};
    const id = str(d['jobId']);
    return id ? jobLink({ id, kind: str(d['jobKind']) }) : null;
  });
}
