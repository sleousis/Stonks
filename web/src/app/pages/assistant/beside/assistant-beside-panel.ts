import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { AssistantBeside } from '../../../core/assistant/assistant-beside.service';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { AssistantPage } from '../assistant.page';
import { BesideChatPlace, CHAT_PLACE } from '../shell/chat-place';

/**
 * The assistant beside a page (CHAT-CONV-13, CHAT-PHONE-16): a column at the
 * right from 768 px, under the pinned header. The page moves over and stays
 * usable, so this is not a dialog: nothing dims, no focus is trapped, and the
 * chat's keys work only while the focus is in here. The shell gives it its
 * room (shell.scss) and loads it on the first opening.
 */
@Component({
  selector: 'app-assistant-beside-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [AssistantPage, TranslatePipe],
  providers: [BesideChatPlace, { provide: CHAT_PLACE, useExisting: BesideChatPlace }],
  host: { id: 'assistant-beside', role: 'complementary', 'aria-labelledby': 'assistant-beside-h' },
  template: `
    <header class="head">
      <h2 id="assistant-beside-h">{{ 'Assistant' | t }}</h2>
      <button type="button" class="btn btn-ghost btn-compact" (click)="panel.openPage()">
        {{ 'Open full page' | t }}
      </button>
      <button type="button" class="btn btn-ghost btn-compact" (click)="panel.close()">
        {{ 'Close' | t }}
      </button>
    </header>
    <app-assistant-page />
  `,
  styles: `
    :host {
      position: fixed;
      z-index: var(--z-raised);
      inset: var(--header-h, 0) 0 0 auto;
      display: grid;
      grid-template: auto minmax(0, 1fr) / minmax(0, 1fr);
      width: var(--beside-w);
      padding-bottom: env(safe-area-inset-bottom);
      padding-right: env(safe-area-inset-right);
      border-left: 1px solid var(--rule);
      background: var(--bg);
      animation: beside-in var(--dur-menu) var(--ease-out);
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1);
      padding: var(--space-2) var(--space-2) var(--space-2) var(--space-4);
      border-bottom: 1px solid var(--rule);
    }
    h2 {
      flex: 1;
      min-width: 0;
      font-size: var(--text-section);
      font-weight: var(--weight-bold);
      letter-spacing: var(--tracking-section);
    }
    app-assistant-page {
      min-height: 0;
      padding: var(--space-3) var(--space-3) 0;
      overflow: auto;
    }
    @media (pointer: coarse) {
      .btn {
        min-height: var(--touch-min);
      }
    }
    @keyframes beside-in {
      from {
        opacity: 0;
        transform: translateX(12px);
      }
    }
    @media (prefers-reduced-motion: reduce) {
      :host {
        animation: none;
      }
    }
  `,
})
export class AssistantBesidePanel {
  protected readonly panel = inject(AssistantBeside);
}
