import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

/**
 * Where CONSOLE-CORE's chat view goes (contracts.ts, CHAT_VIEW_SELECTOR).
 * Same inputs, outputs and content slots as `stk-chat-view`, so swapping
 * this for the real view at integration is a one-line import change in
 * assistant.page.ts. Until then it shows the empty chat and the composer
 * slots, so the page, its sheets and its states can be built and tested.
 */
@Component({
  selector: 'app-chat-view-slot',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="transcript">
      @if (!conversationId()) {
        <ng-content select="[stkEmptyState]" />
      } @else {
        <p class="muted" role="status">Chat {{ conversationId() }}</p>
      }
    </div>
    <div class="composer">
      <ng-content select="[stkComposerTray]" />
      <div class="row">
        <ng-content select="[stkComposerTools]" />
        <label class="visually-hidden" for="composer-input">Message</label>
        <textarea
          id="composer-input"
          class="input"
          rows="1"
          placeholder="Ask about your desk"
        ></textarea>
      </div>
    </div>
  `,
  styles: `
    :host {
      display: grid;
      grid-template-rows: 1fr auto;
      min-height: 0;
    }
    .transcript {
      overflow: auto;
      min-height: 0;
    }
    .composer {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-2) 0;
    }
    .row {
      display: flex;
      align-items: end;
      gap: var(--space-2);
    }
    textarea {
      flex: 1;
      resize: none;
    }
    .muted {
      color: var(--muted);
    }
  `,
})
export class ChatViewSlot {
  readonly conversationId = input<string | null>(null);
  readonly draftKey = input('new');
  readonly focusMessageId = input<number | null>(null);
  readonly conversationCreated = output<string>();
  readonly titleChanged = output<string>();
}
