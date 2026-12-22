import { ChangeDetectionStrategy, Component, computed, input, model } from '@angular/core';

import { parseLabels } from './journal-format';

/**
 * Labels to tap on or off, beside the text field they share their value with
 * (REQ-BOOKS-PERF-2): on a phone a tag is one tap, and the field stays for a
 * new one. `value` is the field's text, labels with commas between them.
 */
@Component({
  selector: 'app-label-picks',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="picks" role="group" [attr.aria-label]="label()">
      @for (o of options(); track o) {
        <button
          type="button"
          class="filter-pill"
          [attr.aria-pressed]="picked().has(o)"
          (click)="toggle(o)"
        >
          {{ o }}
        </button>
      }
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;

    :host {
      display: block;
    }
    .picks {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    .filter-pill {
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      @include bp.phone {
        min-height: var(--touch-min);
      }
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class LabelPicks {
  readonly options = input.required<readonly string[]>();
  readonly label = input.required<string>();
  readonly value = model.required<string>();

  protected readonly picked = computed(() => new Set(parseLabels(this.value())));

  protected toggle(label: string): void {
    const now = parseLabels(this.value());
    const next = now.includes(label) ? now.filter((l) => l !== label) : [...now, label];
    this.value.set(next.join(', '));
  }
}
