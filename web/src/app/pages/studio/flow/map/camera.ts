import { Injectable, computed, signal } from '@angular/core';

import type { Rect } from './layout';

/** The sizes the zoom buttons step through, smallest first. */
export const ZOOMS = [0.25, 0.35, 0.5, 0.65, 0.8, 1] as const;
export const MIN_ZOOM = 0.2;
export const MAX_ZOOM = 1;
/** Going to a block never leaves it smaller than this, so its words can be read. */
export const READ_ZOOM = 0.8;
/** Room left around the map when it is fitted to the screen. */
const FIT_PAD = 8;
/** The crisp drawing comes back this long after the last zoom step. */
const SETTLE_MS = 160;
/** The figure and the overview follow a running zoom this often: drawing them costs a frame. */
const TELL_MS = 400;

export function clampZoom(zoom: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom));
}

/** The next button size after `zoom`, up or down. */
export function nextZoom(zoom: number, step: 1 | -1): number {
  if (step > 0) return ZOOMS.find((z) => z > zoom + 0.001) ?? MAX_ZOOM;
  return ZOOMS.filter((z) => z < zoom - 0.001).at(-1) ?? ZOOMS[0];
}

/** The largest size at which the whole map fits, never larger than life. */
export function fitZoom(map: { w: number; h: number }, frame: { w: number; h: number }): number {
  if (!map.w || !map.h || !frame.w || !frame.h) return 1;
  return clampZoom(Math.min((frame.w - FIT_PAD) / map.w, (frame.h - FIT_PAD) / map.h, 1));
}

/**
 * Where the map is looked at from: its size on the screen and the part in
 * view. The frame scrolls natively, so a wheel, a finger, the scroll bars and
 * a screen reader all move it as they move any page. While a wheel or two
 * fingers change the size, one transform a frame moves the finished picture,
 * and the scroll place and the crisp drawing follow when the hand rests, so a map of 100 blocks stays
 * smooth (REQ-FLOW-SPEED-4). Only the small parts that show the zoom or the
 * view read these signals.
 */
@Injectable()
export class MapCamera {
  private readonly size = signal({ w: 0, h: 0 });
  /** The size, for whoever shows it. A running zoom tells it now and then. */
  readonly zoom = signal(1);
  /** The size right now, also in the middle of a zoom. */
  private z = 1;
  private told = 0;
  /** The part in view, in the map's own measure. */
  readonly view = signal<Rect>({ x: 0, y: 0, w: 0, h: 0 });
  /** Some of the map is out of view. */
  readonly clipped = computed(() => {
    const { w, h } = this.view();
    const size = this.size();
    return w > 0 && (size.w > w + 1 || size.h > h + 1);
  });
  readonly canZoomOut = computed(() => this.zoom() > ZOOMS[0] + 0.001);
  readonly canZoomIn = computed(() => this.zoom() < MAX_ZOOM - 0.001);

  private frame: HTMLElement | null = null;
  private box: HTMLElement | null = null;
  private stage: HTMLElement | null = null;
  private settling: ReturnType<typeof setTimeout> | undefined;
  /** Where a running zoom has the frame, before the scroll bars follow. */
  private glide: { left: number; top: number; fromLeft: number; fromTop: number } | null = null;
  private asked: { zoom: number; at: { x: number; y: number } } | null = null;
  private frameAsked = 0;

  attach(frame: HTMLElement, box: HTMLElement, stage: HTMLElement): void {
    this.frame = frame;
    this.box = box;
    this.stage = stage;
    this.draw();
  }

  /** The map was laid out again. */
  resize(w: number, h: number): void {
    this.rest();
    this.size.set({ w, h });
    this.draw();
  }

  /** The frame scrolled or changed its size. */
  look(): void {
    const f = this.frame;
    if (!f) return;
    const z = this.z;
    this.view.set({
      x: (this.glide?.left ?? f.scrollLeft) / z,
      y: (this.glide?.top ?? f.scrollTop) / z,
      w: f.clientWidth / z,
      h: f.clientHeight / z,
    });
  }

  /** A point of the screen on the map. */
  toMap(clientX: number, clientY: number): { x: number; y: number } {
    this.rest();
    const f = this.frame;
    if (!f) return { x: clientX, y: clientY };
    const box = f.getBoundingClientRect();
    const z = this.z;
    return {
      x: (clientX - box.left - f.clientLeft + f.scrollLeft) / z,
      y: (clientY - box.top - f.clientTop + f.scrollTop) / z,
    };
  }

  /** The size a wheel or two fingers have asked for so far. */
  wanted(): number {
    return this.asked?.zoom ?? this.z;
  }

  /** The size under a wheel or two fingers: many asks a frame, drawn once. */
  glideTo(zoom: number, at: { x: number; y: number }): void {
    this.asked = { zoom: clampZoom(zoom), at };
    this.frameAsked ||= requestAnimationFrame(() => {
      this.frameAsked = 0;
      this.glideNow();
    });
  }

  private glideNow(): void {
    const f = this.frame;
    const asked = this.asked;
    this.asked = null;
    if (!f || !this.stage || !asked || asked.zoom === this.z) return;
    const box = f.getBoundingClientRect();
    const from = this.glide ?? {
      left: f.scrollLeft,
      top: f.scrollTop,
      fromLeft: f.scrollLeft,
      fromTop: f.scrollTop,
    };
    const px = asked.at.x - box.left;
    const py = asked.at.y - box.top;
    const scale = asked.zoom / this.z;
    const { w, h } = this.size();
    const within = (v: number, most: number): number => Math.min(Math.max(0, v), Math.max(0, most));
    this.glide = {
      ...from,
      left: within((from.left + px) * scale - px, w * asked.zoom - f.clientWidth),
      top: within((from.top + py) * scale - py, h * asked.zoom - f.clientHeight),
    };
    const now = performance.now();
    if (!this.stage.classList.contains('moving')) {
      this.hold(w, h);
      this.told = now;
    }
    this.z = asked.zoom;
    const { left, top, fromLeft, fromTop } = this.glide;
    this.stage.style.transform = `translate(${fromLeft - left}px, ${fromTop - top}px) scale(${asked.zoom})`;
    clearTimeout(this.settling);
    this.settling = setTimeout(() => this.rest(), SETTLE_MS);
    if (now - this.told < TELL_MS) return;
    this.told = now;
    this.tell();
  }

  /**
   * A zoom begins: the box takes the size of the largest map it can become,
   * so no step of the zoom changes what the frame can scroll. Working that out
   * again each frame costs more than the drawing.
   */
  private hold(w: number, h: number): void {
    this.stage?.classList.add('moving');
    if (!this.box) return;
    this.box.style.width = `${w * MAX_ZOOM}px`;
    this.box.style.height = `${h * MAX_ZOOM}px`;
  }

  private tell(): void {
    this.zoom.set(this.z);
    this.look();
  }

  /** The hand rests: the scroll place and the crisp drawing follow the picture. */
  rest(): void {
    if (this.frameAsked) {
      cancelAnimationFrame(this.frameAsked);
      this.frameAsked = 0;
      this.glideNow();
    }
    const g = this.glide;
    clearTimeout(this.settling);
    if (!g || !this.frame) return;
    this.glide = null;
    // Out and back in ends a hair under full size, which only makes the words soft.
    if (this.z > MAX_ZOOM - 0.01) this.z = MAX_ZOOM;
    this.stage?.classList.remove('moving');
    this.draw();
    this.frame.scrollLeft = g.left;
    this.frame.scrollTop = g.top;
    this.tell();
  }

  /** Changes the size and keeps the point under `at` (or the middle) where it is. */
  zoomTo(zoom: number, at?: { x: number; y: number }): void {
    this.rest();
    const f = this.frame;
    const next = clampZoom(zoom);
    if (!f || next === this.z) return;
    const box = f.getBoundingClientRect();
    const px = at ? at.x - box.left : f.clientWidth / 2;
    const py = at ? at.y - box.top : f.clientHeight / 2;
    const scale = next / this.z;
    const left = (f.scrollLeft + px) * scale - px;
    const top = (f.scrollTop + py) * scale - py;
    this.z = next;
    this.zoom.set(next);
    this.draw();
    f.scrollLeft = left;
    f.scrollTop = top;
    this.look();
  }

  step(way: 1 | -1): void {
    this.zoomTo(nextZoom(this.wanted(), way));
  }

  /** The whole strategy in one look. */
  fit(): void {
    const f = this.frame;
    if (!f) return;
    this.zoomTo(fitZoom(this.size(), { w: f.clientWidth, h: f.clientHeight }));
    f.scrollLeft = 0;
    f.scrollTop = 0;
    this.look();
  }

  /** Puts a point of the map in the middle of the frame. */
  centre(x: number, y: number): void {
    this.rest();
    const f = this.frame;
    if (!f) return;
    const z = this.z;
    f.scrollLeft = x * z - f.clientWidth / 2;
    f.scrollTop = y * z - f.clientHeight / 2;
    this.look();
  }

  /** Goes to a block, large enough to read. */
  goTo(at: Rect): void {
    if (this.wanted() < READ_ZOOM) this.zoomTo(READ_ZOOM);
    this.centre(at.x + at.w / 2, at.y + at.h / 2);
  }

  scrollBy(dx: number, dy: number): void {
    this.rest();
    if (!this.frame) return;
    this.frame.scrollLeft += dx;
    this.frame.scrollTop += dy;
  }

  release(): void {
    clearTimeout(this.settling);
    cancelAnimationFrame(this.frameAsked);
    this.frameAsked = 0;
    this.glide = this.asked = null;
    this.frame = this.box = this.stage = null;
  }

  private draw(): void {
    if (!this.box || !this.stage) return;
    const z = this.z;
    const { w, h } = this.size();
    this.box.style.width = `${w * z}px`;
    this.box.style.height = `${h * z}px`;
    this.stage.style.transform = z === 1 ? '' : `scale(${z})`;
  }
}
