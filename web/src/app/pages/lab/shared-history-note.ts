import { ChangeDetectionStrategy, Component } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Says, before someone writes why a lab run should work, that the words go
 * to the Lab history every trader reads (REQ-LAB-ROLE-9, REQ-QUAL-OPEN-18).
 * The history is shared on purpose, because every look counts as a trial.
 */
@Component({
  selector: 'app-shared-history-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <p>
      {{
        'Every trader here can read this run in the Lab history: your reasons, the dates, how many tickers, the settings it tried and the scores. Your name is not shown.'
          | t
      }}
    </p>
  `,
  styles: `
    p {
      margin: 0;
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class SharedHistoryNote {}
