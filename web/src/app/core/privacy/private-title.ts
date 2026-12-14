import { DOCUMENT } from '@angular/common';
import { Injectable, effect, inject, signal } from '@angular/core';
import { Title } from '@angular/platform-browser';

import { privateText } from './amounts';

/**
 * The browser tab's title. Provided in place of Angular's `Title`, so every
 * page that names its tab goes through here: while Hide money amounts is on,
 * an amount in the title is masked, and it comes back when the switch goes
 * off.
 */
@Injectable({ providedIn: 'root' })
export class PrivateTitle extends Title {
  private readonly raw = signal<string | null>(null);

  constructor() {
    super(inject(DOCUMENT));
    effect(() => {
      const title = this.raw();
      if (title !== null) super.setTitle(privateText(title));
    });
  }

  override setTitle(title: string): void {
    this.raw.set(title);
    super.setTitle(privateText(title));
  }
}
