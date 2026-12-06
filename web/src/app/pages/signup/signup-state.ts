import { Injectable, signal } from '@angular/core';

/**
 * What the sign-up form hands to the next screen, in memory only: the
 * address the person typed (for "We sent a link to ...") and the name, so
 * "Use a different email" comes back with the fields kept. Never the
 * password. A reload forgets it, and the pages fall back to their generic
 * words (D2a).
 */
@Injectable({ providedIn: 'root' })
export class SignupState {
  readonly email = signal<string | null>(null);
  readonly name = signal<string | null>(null);
  /** Whether the server can send email (from the sign-up config), when known. */
  readonly emailAvailable = signal<boolean | null>(null);

  remember(email: string, name: string): void {
    this.email.set(email);
    this.name.set(name);
  }
}
