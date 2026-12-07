import { Injectable, signal } from '@angular/core';

import type { SkillPort } from '../contracts';

/**
 * SKILL_PORT for the chat view: "/" at the start of an empty message box
 * opens the skill menu filtered by what follows (CHAT-SKILL-8). The page
 * renders the menu from these signals.
 */
@Injectable()
export class SkillMenuState implements SkillPort {
  readonly open = signal(false);
  readonly query = signal('');
  readonly conversationId = signal<string | null>(null);

  openMenu(conversationId: string | null, query: string): void {
    this.conversationId.set(conversationId);
    this.query.set(query);
    this.open.set(true);
  }

  close(): void {
    this.open.set(false);
    this.query.set('');
  }
}
