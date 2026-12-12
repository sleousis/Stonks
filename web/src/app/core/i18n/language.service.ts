import { DOCUMENT, Injectable, effect, inject, signal, untracked } from '@angular/core';

import { AuthService } from '../../api/auth.service';
import { SessionService } from '../auth/session.service';
import { type Codec, readStored, writeStored } from '../storage/stored';
import { type Language, activeLanguage, browserLanguage, isLanguage } from './language';
import { loadGreek } from './translate';

export const LANGUAGE_STORAGE_KEY = 'stonks.language';

/**
 * The console language (REQ-QUAL-I18N-9), switched from the account menu,
 * the command palette, Profile, or the EN / ΕΛ switch on signed-out pages.
 *
 * - The switch is instant: `activeLanguage` is a signal that every t() and
 *   `| t` reads, so pages re-render in place. Nothing reloads, so open
 *   forms, chat drafts and running streams stay as they are.
 * - The choice is kept in localStorage (signed-out pages, and before `me`
 *   is known) and, when signed in through a browser session, on the
 *   account (`PUT /api/auth/me/language`), so it follows the person.
 * - After sign-in the account's language wins over this browser's. With no
 *   choice anywhere the browser's first language decides.
 * - Sets `<html lang>` so screen readers and hyphenation follow it.
 *
 * Instantiated at startup (app.config) so the choice applies before the
 * first page renders; `ready()` is the Greek catalogue's load, which the
 * startup waits for so a Greek page never paints in English first.
 */
@Injectable({ providedIn: 'root' })
export class LanguageService {
  private readonly document = inject(DOCUMENT);
  private readonly session = inject(SessionService);
  private readonly auth = inject(AuthService);
  private readonly chosen = signal<Language | null>(readChoice());
  /** `user_id:language` of the last account value applied, so a refresh of `me` never undoes a switch. */
  private seenAccount: string | null = null;
  /** The language the account holds as far as we know (null: none, or not signed in). */
  private accountLanguage: Language | null = null;

  /** The person's own choice, or null for the browser's. */
  readonly choice = this.chosen.asReadonly();
  readonly language = activeLanguage.asReadonly();

  constructor() {
    this.apply(this.chosen() ?? browserLanguage());
    effect(() => {
      const me = this.session.me();
      untracked(() => this.adoptAccount(me?.user_id ?? null, me?.language));
    });
  }

  /**
   * Applies the signed-in account's language now and resolves once its text
   * is loaded. The auth guard waits for it, so a page that reads its text
   * once when it is built (the chat composer) is never built in English
   * for a Greek account on a new device.
   */
  followAccount(): Promise<void> {
    const me = this.session.me();
    this.adoptAccount(me?.user_id ?? null, me?.language);
    return this.ready();
  }

  /** Resolves once the active language's text is loaded (at once for English). */
  ready(): Promise<void> {
    return activeLanguage() === 'el' ? loadGreek().catch(() => undefined) : Promise.resolve();
  }

  set(language: Language): void {
    if (!isLanguage(language)) return;
    this.remember(language);
    this.saveToAccount(language);
  }

  /** English to Greek and back (the palette's switch). */
  toggle(): void {
    this.set(this.language() === 'el' ? 'en' : 'el');
  }

  private remember(language: Language): void {
    this.chosen.set(language);
    this.apply(language);
    // Storage blocked: the choice still applies for this page view.
    writeStored(LANGUAGE_STORAGE_KEY, language, CODEC);
  }

  private adoptAccount(userId: string | null, language: unknown): void {
    if (!userId) {
      this.seenAccount = null;
      this.accountLanguage = null;
      return;
    }
    const account = isLanguage(language) ? language : null;
    const key = `${userId}:${account ?? ''}`;
    if (key === this.seenAccount) return;
    this.seenAccount = key;
    this.accountLanguage = account;
    if (account && account !== this.language()) this.remember(account);
  }

  /** Only a browser session may write it; a token or open reads keep it here. */
  private saveToAccount(language: Language): void {
    const me = this.session.me();
    if (!me || me.via !== 'session' || this.accountLanguage === language) return;
    this.accountLanguage = language;
    try {
      this.auth.setLanguage(language).catch(() => {
        // Offline or refused: this browser still has it; the next switch tries again.
        this.accountLanguage = null;
      });
    } catch {
      this.accountLanguage = null;
    }
  }

  private apply(language: Language): void {
    // A failed load leaves the English text in place; the next switch retries.
    if (language === 'el') void loadGreek().catch(() => undefined);
    activeLanguage.set(language);
    this.document.documentElement.lang = language;
  }
}

const CODEC: Codec<Language> = {
  decode: (raw) => (isLanguage(raw) ? raw : undefined),
  encode: (language) => language,
};

function readChoice(): Language | null {
  return readStored(LANGUAGE_STORAGE_KEY, CODEC, null);
}
