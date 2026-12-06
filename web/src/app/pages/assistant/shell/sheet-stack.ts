import { Injectable, computed, signal } from '@angular/core';

import type { SheetStackPort } from '../contracts';

export interface SheetEntry {
  /** Closes the sheet, menu or dialog (the owner hides it). */
  close: () => void;
  /** Gets focus back after the close (spec 9.7 focus rules). */
  trigger?: HTMLElement | null;
}

export interface SheetHandle {
  /** The owner closed it itself: drop it from the stack without calling close. */
  release(): void;
}

/**
 * Every sheet, menu and dialog the assistant page opens, top last
 * (SHEET_STACK, spec 9.7). Escape in the chat and the browser back button
 * close the top one first, so the queue and the running turn are only
 * reached once nothing is open (CHAT-QUEUE-16). Back never stops a turn.
 */
@Injectable()
export class SheetStack implements SheetStackPort {
  private readonly entries = signal<readonly SheetEntry[]>([]);
  readonly openCount = computed(() => this.entries().length);

  push(entry: SheetEntry): SheetHandle {
    this.entries.update((list) => [...list, entry]);
    return { release: () => this.entries.update((list) => list.filter((e) => e !== entry)) };
  }

  closeTop(): boolean {
    const list = this.entries();
    const top = list.at(-1);
    if (!top) return false;
    this.entries.set(list.slice(0, -1));
    try {
      top.close();
    } finally {
      if (top.trigger?.isConnected) top.trigger.focus();
    }
    return true;
  }

  /** Android back or browser back while a sheet is open. */
  onBack(): boolean {
    return this.closeTop();
  }
}
