import { Injectable } from '@angular/core';

import type { FlowEdit } from './flow-model';

/** An accepted suggestion, kept so the draft's own Undo takes it back. */
export interface UndoLater {
  draftId: string;
  /** The revision the change made. A newer one makes the undo void. */
  revision: string;
  edits: FlowEdit[];
  label: string;
}

/**
 * Carries the undo of a change accepted on the suggestion page over to the
 * draft page, where the editor puts it on its stack once (REQ-FLOW-AI-1).
 */
@Injectable({ providedIn: 'root' })
export class UndoHandover {
  private kept: UndoLater | null = null;

  leave(step: UndoLater): void {
    this.kept = step;
  }

  /** The step left for this very revision of the draft, given out once. */
  take(draftId: string, revision: string): UndoLater | null {
    const step = this.kept;
    if (step?.draftId !== draftId) return null;
    this.kept = null;
    return step.revision === revision ? step : null;
  }
}
