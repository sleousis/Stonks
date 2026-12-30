import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import { MapCamera } from './camera';
import type { MapLayout } from './layout';

const H = 40;
const MAX_W = 168;

/**
 * The whole strategy in small, with a frame around the part in view. Press or
 * drag to look somewhere else. It stands in the row above the map, so it never
 * covers a block, and shows only while some of the map is out of view. Find,
 * the arrow keys and the scroll bars do the same without it, so a screen
 * reader skips it.
 */
@Component({
  selector: 'app-map-overview',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.idle]': '!camera.clipped()', 'aria-hidden': 'true' },
  template: `
    <svg
      [attr.width]="size().w"
      [attr.height]="size().h"
      [attr.viewBox]="'0 0 ' + map().width + ' ' + map().height"
      preserveAspectRatio="none"
      (pointerdown)="press($event)"
      (pointermove)="drag($event)"
    >
      @for (l of map().lanes; track l.lane) {
        @if (!$first) {
          <line class="rule" [attr.x1]="l.x" [attr.x2]="l.x" y1="0" [attr.y2]="map().height" />
        }
      }
      @for (n of map().nodes; track n.id) {
        <rect
          class="spot"
          [class.selected]="n.id === selected()"
          [attr.x]="n.x"
          [attr.y]="n.y"
          [attr.width]="n.w"
          [attr.height]="n.h"
        />
      }
      <rect
        class="view"
        [attr.x]="view().x"
        [attr.y]="view().y"
        [attr.width]="view().w"
        [attr.height]="view().h"
      />
    </svg>
  `,
  styles: `
    :host {
      display: block;
      line-height: 0;
    }
    /* Keeps its place while the whole map is in view, so the row never jumps. */
    :host(.idle) {
      visibility: hidden;
    }
    svg {
      border: 1px solid var(--rule);
      border-radius: var(--radius-sm);
      background: var(--sunk);
      cursor: pointer;
      touch-action: none;
    }
    .rule {
      stroke: var(--rule);
      vector-effect: non-scaling-stroke;
    }
    .spot {
      fill: var(--rule-control);
    }
    .spot.selected {
      fill: var(--accent);
    }
    .view {
      fill: var(--accent);
      fill-opacity: 0.08;
      stroke: var(--accent);
      stroke-width: 1.5;
      vector-effect: non-scaling-stroke;
    }
  `,
})
export class MapOverview {
  protected readonly camera = inject(MapCamera);
  readonly map = input.required<MapLayout>();
  readonly selected = input<string | null>(null);

  protected readonly size = computed(() => {
    const { width, height } = this.map();
    if (!width || !height) return { w: 0, h: H };
    const w = Math.min(MAX_W, (H * width) / height);
    return { w: Math.round(w), h: H };
  });
  /** The part in view, kept inside the drawing. */
  protected readonly view = computed(() => {
    const v = this.camera.view();
    const { width, height } = this.map();
    return {
      x: Math.max(0, v.x),
      y: Math.max(0, v.y),
      w: Math.min(v.w, width - Math.max(0, v.x)),
      h: Math.min(v.h, height - Math.max(0, v.y)),
    };
  });

  protected press(event: PointerEvent): void {
    if (event.button !== 0) return;
    event.preventDefault();
    (event.currentTarget as Element).setPointerCapture?.(event.pointerId);
    this.look(event);
  }

  protected drag(event: PointerEvent): void {
    if (event.buttons & 1) this.look(event);
  }

  private look(event: PointerEvent): void {
    const box = (event.currentTarget as Element).getBoundingClientRect();
    if (!box.width || !box.height) return;
    const { width, height } = this.map();
    this.camera.centre(
      ((event.clientX - box.left) / box.width) * width,
      ((event.clientY - box.top) / box.height) * height,
    );
  }
}
