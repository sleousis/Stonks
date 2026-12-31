import { DOCUMENT } from '@angular/common';
import { DestroyRef, Injectable, inject } from '@angular/core';

import { warnBeforeUnload } from '../router/unsaved-changes';

/** Being edited: a dirty Angular form control, or the focus in a field. */
const EDITING = '.ng-dirty, [data-unsaved]';
const FIELD = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

/**
 * What a reload would lose, in one place. A page or a store says when it
 * holds something typed and not saved or sent (`holdUnsavedWork`). The
 * browser then asks before a reload or close, and the console's own reload
 * for a new version waits. An open dialog and a field in use hold that
 * reload too.
 */
@Injectable({ providedIn: 'root' })
export class UnsavedWorkService {
  private readonly doc = inject(DOCUMENT);
  private readonly holders = new Set<() => boolean>();

  constructor() {
    const win = this.doc.defaultView;
    const ask = (event: BeforeUnloadEvent) => warnBeforeUnload(event, this.unsaved());
    win?.addEventListener('beforeunload', ask);
    inject(DestroyRef).onDestroy(() => win?.removeEventListener('beforeunload', ask));
  }

  /** Counts `unsaved` until the returned function is called. */
  hold(unsaved: () => boolean): () => void {
    this.holders.add(unsaved);
    return () => this.holders.delete(unsaved);
  }

  /** Someone is in the middle of something here: do not reload or rebuild the page. */
  inUse(): boolean {
    const active = this.doc.activeElement;
    return (
      this.unsaved() ||
      !!this.doc.querySelector(`${EDITING}, dialog[open]`) ||
      (active instanceof Element && active.matches(FIELD))
    );
  }

  private unsaved(): boolean {
    return [...this.holders].some((unsaved) => unsaved());
  }
}

/**
 * Protects what this page, part or store holds for as long as it lives. Call
 * it where `inject()` works.
 */
export function holdUnsavedWork(unsaved: () => boolean): void {
  inject(DestroyRef).onDestroy(inject(UnsavedWorkService).hold(unsaved));
}
