import { ChangeDetectionStrategy, Component, input, model } from '@angular/core';

import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ACTS, type PlanActs } from './plan-text';

/**
 * The three ways a plan acts (REQ-LEAD-PLAN-3), as rows: Remind me, Ask me
 * first, Automatic. Each row says in one sentence what happens on a date,
 * so the choice is made on what it does and not on its name.
 */
@Component({
  selector: 'app-plan-acts',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <div class="acts" role="radiogroup" [attr.aria-label]="'What happens on a date' | t">
      @for (a of acts; track a.value) {
        <label class="act" [class.picked]="value() === a.value">
          <input
            type="radio"
            [name]="name()"
            [value]="a.value"
            [checked]="value() === a.value"
            (change)="value.set(a.value)"
          />
          <span class="words">
            <strong>{{ a.label | t }}</strong>
            <span>{{ a.help | t }}</span>
          </span>
        </label>
      }
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .acts {
      border-top: 2px solid var(--rule-strong);
    }
    .act {
      display: flex;
      align-items: flex-start;
      gap: var(--space-3);
      min-height: var(--touch-min);
      padding: var(--space-3);
      border-bottom: 1px solid var(--rule);
      box-shadow: inset 0 0 0 1px transparent;
      cursor: pointer;
      transition:
        background-color var(--dur-fast) var(--ease-out),
        box-shadow var(--dur-fast) var(--ease-out);
    }
    .act:hover {
      background: var(--sunk);
    }
    .act.picked {
      background: var(--accent-soft);
      box-shadow: inset 0 0 0 1px var(--accent-line);
    }
    input {
      flex: none;
      width: 18px;
      height: 18px;
      margin: 1px 0 0;
      accent-color: var(--accent);
    }
    .words {
      display: grid;
      gap: 2px;
      min-width: 0;
      font-size: var(--text-sm);
    }
    .words strong {
      font-weight: var(--weight-semibold);
    }
    .words span {
      color: var(--ink-2);
    }
  `,
})
export class PlanActsPicker {
  readonly value = model.required<PlanActs>();
  /** The radio group's name, unique on the page. */
  readonly name = input('plan-acts');
  protected readonly acts = ACTS;
}
