import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { Notice } from '../../../api/assistant-events';
import { COPY } from './copy';
import { JobReport } from './job-report';
import { COPY as SHELL_COPY } from '../shell/copy';
import { t } from '../../../core/i18n/translate';

function str(v: unknown, fallback = ''): string {
  return typeof v === 'string' ? v : typeof v === 'number' ? String(v) : fallback;
}

/** The copy row for a server notice (spec 9.3, D16: the server sends kinds, the console the words). */
export function noticeText(n: Notice): string | null {
  const d = n.data ?? {};
  switch (n.kind) {
    case 'disclaimer':
      return COPY['C-NOTICE-3'];
    case 'portfolio_changed':
      return COPY['C-HEAD-7'](str(d['portfolio']), t(str(d['stamp'], 'PAPER')));
    case 'skill_deleted':
      return t('Skill deleted. This chat now runs without a skill.');
    case 'model_fallback':
      return COPY['C-ERR-7'](str(d['requested']), str(d['used']));
    case 'across_users':
      return COPY['C-ENV-7'](str(d['name']));
    case 'standing_changes':
      return COPY['C-TOOL-10'](Number(d['count'] ?? 0));
    case 'tools_trimmed':
      return COPY['C-TOOL-20'];
    case 'after_cutoff':
      return COPY['C-GRND-12'](str(d['date']));
    case 'context_dropped':
    case 'context_truncated':
      return COPY['C-MEM-2-plain'];
    case 'summarized':
      return COPY['C-MEM-2'];
    case 'memory_saved':
      return SHELL_COPY['C-MEM-5'];
    case 'order_claim':
      return COPY['C-NOTICE-4'];
    default:
      return null;
  }
}

@Component({
  selector: 'app-notice-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [JobReport],
  template: `@if (notice().kind === 'job_finished') {
      <app-job-report [notice]="notice()" />
    } @else if (text()) {
      <p class="notice" [class.claim]="notice().kind === 'order_claim'">{{ text() }}</p>
    }`,
  styles: `
    .notice {
      margin: var(--space-2) 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .notice.claim {
      padding: var(--space-2) var(--space-3);
      border: 1px solid color-mix(in srgb, var(--warn) 45%, transparent);
      border-radius: var(--r-sheet);
      background: var(--warn-soft);
      color: var(--ink);
    }
  `,
})
export class NoticeLine {
  readonly notice = input.required<Notice>();
  protected readonly text = computed(() => noticeText(this.notice()));
}
