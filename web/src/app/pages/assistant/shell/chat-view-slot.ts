import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

/**
 * A stand-in for CONSOLE-CORE's chat view (`stk-chat-view`) in the page's
 * specs: the same inputs, outputs and content slots, and a plain composer
 * textarea, so the page, its sheets, states and keys are tested without the
 * event stream. The chat view has its own specs under chat/.
 *
 * check-i18n: skip file (a spec stand-in, never shown to people).
 */
@Component({
  // eslint-disable-next-line @angular-eslint/component-selector -- stands in for stk-chat-view
  selector: 'stk-chat-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="transcript" data-region="transcript">
      @if (!conversationId()) {
        <ng-content select="[stkEmptyState]" />
      } @else {
        <p class="muted" role="status">Chat {{ conversationId() }}</p>
      }
    </div>
    <div class="composer" data-region="composer">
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
  readonly focusQuery = input<string | null>(null);
  readonly temporary = input(false);
  readonly conversationCreated = output<string>();
  readonly conversationStored = output<string>();
  readonly titleChanged = output<string>();
  readonly settingsChanged = output<{ thinking?: boolean; model?: string | null }>();
}
