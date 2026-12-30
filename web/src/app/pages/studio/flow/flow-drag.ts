import { Directive, Injectable, inject, input, signal } from '@angular/core';

import type { CatalogueBlock } from '../../../api/models';
import type { RuleRole } from './flow-model';

/** How far a press moves before it is a drag and no longer a tap. */
export const DRAG_FROM = 6;

/** A block on its way from the list to the map. */
export interface CarriedBlock {
  kind: CatalogueBlock;
  /** What a new rule feeds: Buy when or Sell when. */
  role: RuleRole;
  pointerId: number;
  x: number;
  y: number;
}

/** After a drag the browser may still send a click to what is under it: drop that one. */
export function swallowClick(): void {
  const stop = (event: Event): void => {
    event.preventDefault();
    event.stopPropagation();
  };
  globalThis.addEventListener('click', stop, { capture: true, once: true });
  setTimeout(() => globalThis.removeEventListener('click', stop, { capture: true }), 0);
}

/**
 * Carries a block from the Add list to the map (REQ-FLOW-MAP-3). The list
 * and the map are two components and the map's code loads later, so they
 * meet here: the list hands over a block once a press has moved, and the map,
 * while it stands, takes it. A tap still adds the block, so nothing needs
 * the drag.
 */
@Injectable()
export class FlowDrag {
  /** The map can take a block. */
  readonly ready = signal(false);
  readonly carried = signal<CarriedBlock | null>(null);

  press(event: PointerEvent, kind: CatalogueBlock, role: RuleRole): void {
    if (!this.ready() || event.button !== 0 || !event.isPrimary) return;
    const { clientX, clientY, pointerId } = event;
    const move = (e: PointerEvent): void => {
      if (e.pointerId !== pointerId) return;
      if (Math.hypot(e.clientX - clientX, e.clientY - clientY) < DRAG_FROM) return;
      end();
      this.carried.set({ kind, role, pointerId, x: e.clientX, y: e.clientY });
    };
    const end = (): void => {
      globalThis.removeEventListener('pointermove', move);
      globalThis.removeEventListener('pointerup', end);
      globalThis.removeEventListener('pointercancel', end);
    };
    globalThis.addEventListener('pointermove', move);
    globalThis.addEventListener('pointerup', end);
    globalThis.addEventListener('pointercancel', end);
  }
}

/** A choice of the Add list that can also be dragged onto the map. */
@Directive({
  selector: '[appCarryBlock]',
  host: {
    '[class.can-carry]': 'can()',
    '(pointerdown)': 'press($event)',
  },
})
export class CarryBlock {
  private readonly drag = inject(FlowDrag, { optional: true });
  readonly appCarryBlock = input.required<CatalogueBlock | null>();
  readonly carryRole = input<RuleRole>(null);

  protected can(): boolean {
    return !!this.appCarryBlock() && !!this.drag?.ready();
  }

  protected press(event: PointerEvent): void {
    const kind = this.appCarryBlock();
    if (kind) this.drag?.press(event, kind, this.carryRole());
  }
}
