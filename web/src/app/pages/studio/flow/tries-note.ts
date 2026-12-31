import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { FlowEditor } from './flow-editor';
import { allTries } from './ranges';

/**
 * Before a lab run: the numbers it will try, or that it tries none
 * (REQ-STRAT-STUDIO-20). Ranges are set on the blocks, in Build.
 */
@Component({
  selector: 'app-tries-note',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (known()) {
      @if (tries().length) {
        <p>{{ 'This run tries:' | t }}</p>
        <ul>
          @for (x of tries(); track x.id + x.what) {
            <li>
              {{ x.name }}, {{ x.what }}: <span class="range">{{ x.range }}</span>
            </li>
          }
        </ul>
      } @else {
        <p>
          {{
            'This run tests the strategy as it is. To let it try other values, open a step in Build and choose Try a range.'
              | t
          }}
        </p>
      }
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    p,
    ul {
      max-width: var(--measure);
      margin: 0;
    }
    ul {
      padding-left: var(--space-4);
    }
    .range {
      font-weight: var(--weight-semibold);
      font-variant-numeric: tabular-nums;
    }
  `,
})
export class TriesNote {
  private readonly editor = inject(FlowEditor, { optional: true });
  protected readonly known = computed(() => !!this.editor?.document() && !!this.editor.catalogue());
  protected readonly tries = computed(() =>
    allTries(
      this.editor?.document() ?? null,
      this.editor?.catalogue() ?? null,
      this.editor?.check()?.unused ?? [],
    ),
  );
}
