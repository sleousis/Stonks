import { DestroyRef, Injectable, computed, effect, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router } from '@angular/router';
import { filter, map } from 'rxjs';

import { BesideShown } from './beside-shown';

/** What a page is about, as the assistant's references name it (CHAT-CONV-11). */
export interface PageItem {
  kind: 'ticker' | 'portfolio' | 'strategy' | 'run';
  id: string;
  label: string;
}

/** From this width the assistant stands beside the page (CHAT-PHONE-16). */
export const BESIDE_QUERY = '(min-width: 768px)';

const same = (a: PageItem | null, b: PageItem | null) => a?.kind === b?.kind && a?.id === b?.id;

/**
 * The assistant beside a page (CHAT-CONV-13). A page says what it is about
 * while it is on screen, and Ask the assistant opens the chat next to it with
 * that item as a removable reference. The panel stays open from page to page
 * and the reference follows. On a phone there is no room beside anything, so
 * the same button opens the assistant's own page and Back returns.
 *
 * The shell reads only `BesideShown`, so neither this nor the chat is in the
 * first download.
 */
@Injectable({ providedIn: 'root' })
export class AssistantBeside {
  private readonly router = inject(Router);
  private readonly room = signal(true);
  /** There is room beside the page. Without it the assistant opens as its own page. */
  readonly wide = this.room.asReadonly();
  private readonly wanted = signal(false);
  private readonly items = signal<readonly PageItem[]>([]);
  private readonly url = toSignal(
    this.router.events.pipe(
      filter((e): e is NavigationEnd => e instanceof NavigationEnd),
      map((e) => e.urlAfterRedirects),
    ),
    { initialValue: this.router.url },
  );
  /** The item the last opening was for: asking about another one starts a new chat. */
  private last: PageItem | null = null;
  private opener: HTMLElement | null = null;

  /** The item of the page on screen, or null on a page about no one thing. */
  readonly item = computed(() => this.items().at(-1) ?? null, { equal: same });
  /** The chat open in the panel, or null for a new one. */
  readonly chatId = signal<string | null>(null);
  /** The item a phone takes along to the assistant's own page. */
  readonly carried = signal<PageItem | null>(null);
  /** On screen now: opened, with room beside the page, and not on the assistant's own page. */
  readonly shown = computed(
    () => this.wanted() && this.wide() && !/^\/assistant([/?#]|$)/.test(this.url()),
  );

  constructor() {
    const beside = inject(BesideShown);
    effect(() => beside.on.set(this.shown()));
    const media = globalThis.matchMedia?.(BESIDE_QUERY);
    if (!media) return;
    this.room.set(media.matches);
    const onChange = () => this.room.set(media.matches);
    media.addEventListener?.('change', onChange);
    inject(DestroyRef).onDestroy(() => media.removeEventListener?.('change', onChange));
  }

  /** A page is about this item until the returned function runs. */
  offer(item: PageItem): () => void {
    this.items.update((list) => [...list, item]);
    return () => this.items.update((list) => list.filter((i) => i !== item));
  }

  /** Open the assistant about `item`. `opener` gets the focus back on close. */
  ask(item: PageItem, opener: HTMLElement | null = null): void {
    if (!this.wide()) {
      this.carried.set(item);
      void this.router.navigate(['/assistant']);
      return;
    }
    if (!same(item, this.last)) this.chatId.set(null);
    this.last = item;
    this.opener = opener;
    this.wanted.set(true);
  }

  close(): void {
    this.wanted.set(false);
    const back = this.opener;
    this.opener = null;
    if (back?.isConnected) back.focus();
  }

  /** The same chat on the assistant's own page. */
  openPage(): void {
    const id = this.chatId();
    if (!id) this.carried.set(this.item());
    this.opener = null;
    this.wanted.set(false);
    void this.router.navigate(id ? ['/assistant', id] : ['/assistant']);
  }
}
