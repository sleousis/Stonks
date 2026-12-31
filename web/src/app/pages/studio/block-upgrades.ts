import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';

import { BusyButton } from '../../shared/ui/busy-button';
import type { BlockUpgrade } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { FlowEditor } from './flow/flow-editor';
import { say } from './flow/flow-model';

/** Signals shown before "and more". */
const EXAMPLES = 6;

/**
 * Blocks whose maths has a newer version (REQ-FLOW-VER-4). The strategy
 * keeps the one it was built on. A person sees which signals would change
 * before they move a block, and each move is one step of undo.
 */
@Component({
  selector: 'app-block-upgrades',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe],
  template: `
    <section class="callout" aria-labelledby="upgrades-title">
      <h2 class="callout-title" id="upgrades-title">
        {{ 'Some blocks have newer maths' | t }}
      </h2>
      <p>
        {{
          'This strategy keeps the maths it was built on until you change it. See first which signals would differ.'
            | t
        }}
      </p>
      @if (found(); as list) {
        <ul>
          @for (u of list; track u.block) {
            <li>
              <h3>
                {{
                  '{name}, version {from} to {to}'
                    | t: { name: say(u.name), from: u.version, to: u.newest }
                }}
              </h3>
              @if (u.changed) {
                <p>{{ say(u.changed) }}</p>
              }
              <p>{{ say(u.message) }}</p>
              @if (u.examples.length) {
                <ul class="days">
                  @for (e of u.examples.slice(0, most); track e.ticker + e.day) {
                    <li>
                      <span class="num">{{ e.day }} {{ e.ticker }}</span>
                      {{ e.added ? ('new buy signal' | t) : ('no buy signal any more' | t) }}
                    </li>
                  }
                </ul>
              }
              <button
                type="button"
                class="btn btn-compact"
                [disabled]="readonly()"
                [appBusy]="busy()"
                (click)="use(u)"
              >
                {{ 'Use version {n}' | t: { n: u.newest } }}
              </button>
            </li>
          }
        </ul>
      } @else {
        <button type="button" class="btn btn-compact" [appBusy]="busy()" (click)="look()">
          {{ busy() ? ('Comparing…' | t) : ('See what would change' | t) }}
        </button>
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
      margin-bottom: var(--space-6);
    }
    ul {
      display: grid;
      gap: var(--space-4);
      margin: var(--space-3) 0 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: grid;
      gap: var(--space-2);
      justify-items: start;
    }
    h3 {
      font-size: var(--text-md);
    }
    .days {
      gap: var(--space-1);
      margin: 0;
      font-size: var(--text-sm);
      li {
        display: block;
      }
    }
    .num {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }
  `,
})
export class BlockUpgrades {
  private readonly studio = inject(StudioService);
  private readonly editor = inject(FlowEditor);

  readonly draftId = input.required<string>();
  readonly readonly = input(false);

  protected readonly say = say;
  protected readonly most = EXAMPLES;
  protected readonly busy = signal(false);
  protected readonly found = signal<BlockUpgrade[] | null>(null);

  protected async look(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      await this.editor.settled();
      this.found.set(await this.studio.upgrades(this.draftId()));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected async use(u: BlockUpgrade): Promise<void> {
    if (this.busy() || this.readonly()) return;
    this.busy.set(true);
    try {
      const saved = await this.editor.apply([{ op: 'upgrade_block', id: u.block }], {
        label: t('newer maths of {name}', { name: say(u.name) }),
      });
      if (saved) this.found.update((list) => (list ?? []).filter((x) => x.block !== u.block));
    } finally {
      this.busy.set(false);
    }
  }
}
