import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  untracked,
} from '@angular/core';

import { AssistantBeside, type PageItem } from '../../core/assistant/assistant-beside.service';
import { FeatureFlagsService } from '../../core/features/feature-flags.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Ask the assistant about this page (CHAT-CONV-13). It opens the assistant
 * beside the page with the item as a removable reference, and sends nothing.
 * While it is on screen the open panel knows what the page is about. Hidden
 * when the server has no model to talk to. On a phone it goes to the
 * assistant's own page, so it does not call itself a button that expands.
 *
 *   <app-ask-assistant actions kind="ticker" [itemId]="symbol()" />
 */
@Component({
  selector: 'app-ask-assistant',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    @if (flags.on('assistant')) {
      <button
        #button
        type="button"
        class="btn btn-ghost"
        [attr.aria-expanded]="panel.wide() ? here() : null"
        [attr.aria-controls]="here() ? 'assistant-beside' : null"
        (click)="here() ? panel.close() : panel.ask(item(), button)"
      >
        {{ 'Ask the assistant' | t }}
      </button>
    }
  `,
  styles: `
    :host {
      display: contents;
    }
  `,
})
export class AskAssistant {
  readonly kind = input.required<PageItem['kind']>();
  readonly itemId = input.required<string>();
  /** The words on the reference; the id when there is no better name. */
  readonly label = input<string | null>(null);

  protected readonly flags = inject(FeatureFlagsService);
  protected readonly panel = inject(AssistantBeside);
  protected readonly here = this.panel.shown;
  protected readonly item = computed<PageItem>(() => ({
    kind: this.kind(),
    id: this.itemId(),
    label: this.label() || this.itemId(),
  }));

  constructor() {
    effect((onCleanup) => {
      const item = this.item();
      onCleanup(untracked(() => this.panel.offer(item)));
    });
  }
}
