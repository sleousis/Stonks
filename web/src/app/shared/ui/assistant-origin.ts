import {
  ChangeDetectionStrategy,
  Component,
  type Signal,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { AssistantChatService } from '../../api/assistant-chat.service';
import type { CreatedObjectView } from '../../api/generated/types.gen';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export type CreatedKind = CreatedObjectView['kind'];

/**
 * Which of your objects of one kind a chat created, by object id
 * (CHAT-TOOL-10). Call it in a page's injection context. The line is extra
 * information, so a failed read just leaves every object without it. Pass
 * `reloadWith` (the page's own list) to read again whenever that list does.
 */
export function assistantOrigins(
  kind: CreatedKind,
  reloadWith: () => unknown = () => null,
): Signal<ReadonlyMap<string, CreatedObjectView>> {
  const api = inject(AssistantChatService);
  const origins = resource({
    params: () => ({ seen: reloadWith() }),
    loader: async () => {
      try {
        return await api.createdObjects(kind);
      } catch {
        return [];
      }
    },
  });
  // Keeps the last answer while a new read runs, so the line never flickers.
  return linkedSignal<CreatedObjectView[] | undefined, ReadonlyMap<string, CreatedObjectView>>({
    source: () => {
      const rows = origins.hasValue() ? origins.value() : undefined;
      return Array.isArray(rows) ? rows : undefined;
    },
    computation: (rows, previous) =>
      rows ? new Map(rows.map((r) => [r.objectId, r])) : (previous?.value ?? new Map()),
  });
}

/**
 * "Created by assistant" with a link back to the chat that made the object
 * (CHAT-TOOL-10). Draws nothing for an object a person made.
 */
@Component({
  selector: 'app-assistant-origin',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (origin(); as o) {
      <p class="origin">
        <span class="by">{{ 'Created by assistant' | t }}</span>
        <a class="chat" [routerLink]="['/assistant', o.conversationId]"
          >{{ 'Open the chat' | t }}<span class="visually-hidden">{{ chatName() }}</span></a
        >
      </p>
    }
  `,
  styles: `
    .origin {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      column-gap: var(--space-3);
      margin: 0;
      font-size: var(--text-sm);
      color: var(--muted);
    }
    .chat {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
    }
  `,
})
export class AssistantOrigin {
  readonly origin = input<CreatedObjectView | undefined>(undefined);

  protected readonly chatName = computed(() => {
    const title = this.origin()?.conversationTitle.trim();
    return title ? `: ${title}` : '';
  });
}
