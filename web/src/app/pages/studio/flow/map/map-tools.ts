import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { MapCamera } from './camera';
import { MapConnect } from './connecting';
import type { MapLayout } from './layout';
import { MapOverview } from './map-overview';

/** A block as Find knows it. */
export interface Found {
  id: string;
  name: string;
  sentence: string;
  lane: string;
}

/** Find lists at most this many blocks, the best first. */
const MOST = 8;

/** Lower case with no accents, so "μεση" finds "Μέση". */
function plain(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
}

/** The blocks that match: names that start with it, then names, then sentences. */
export function findBlocks(all: readonly Found[], query: string): Found[] {
  const q = plain(query.trim());
  if (!q) return [];
  const rank = (b: Found): number => {
    const name = plain(b.name);
    if (name.startsWith(q)) return 0;
    if (name.includes(q)) return 1;
    return plain(b.sentence).includes(q) || plain(b.lane).includes(q) ? 2 : 3;
  };
  return all
    .map((b) => ({ b, r: rank(b) }))
    .filter((x) => x.r < 3)
    .sort((x, y) => x.r - y.r)
    .slice(0, MOST)
    .map((x) => x.b);
}

/**
 * The row above the map: find a block, the list of all blocks, a small
 * overview, the size, and fit (REQ-FLOW-MAP-5). While a connection is made it
 * says what to do instead and offers Cancel, at the same height, so the map
 * under it never moves. It reads the zoom and the view itself, so neither
 * draws the map again.
 */
@Component({
  selector: 'app-map-tools',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, MapOverview],
  host: { '(keydown.escape)': 'onEscape($event)' },
  template: `
    @if (connect.job(); as job) {
      <p class="making" data-tone="accent">{{ connect.hint() }}</p>
      <button type="button" class="btn btn-compact" (click)="cancelled.emit()">
        {{ 'Cancel' | t }} <kbd aria-hidden="true">Esc</kbd>
      </button>
    } @else {
      <div class="find" (focusout)="onLeave($event)">
        <svg class="glass" viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="7" cy="7" r="4.25" />
          <path d="m10.2 10.2 3.3 3.3" />
        </svg>
        <input
          #find
          type="search"
          class="input"
          role="combobox"
          autocomplete="off"
          spellcheck="false"
          aria-autocomplete="list"
          aria-controls="map-found"
          [attr.aria-label]="'Find a block' | t"
          [attr.aria-expanded]="!!query().trim()"
          [attr.aria-activedescendant]="matches().length ? 'map-found-' + active() : null"
          [placeholder]="'Find a block' | t"
          [value]="query()"
          (input)="type($any($event.target).value)"
          (keydown)="onFindKey($event)"
        />
        <ul
          id="map-found"
          class="matches"
          role="listbox"
          [hidden]="!query().trim()"
          [attr.aria-label]="'Blocks found' | t"
        >
          @for (b of matches(); track b.id) {
            <!-- Picked with the keyboard from the field (aria-activedescendant). -->
            <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
            <li
              class="match"
              role="option"
              [id]="'map-found-' + $index"
              [class.active]="$index === active()"
              [attr.aria-selected]="$index === active()"
              (pointerdown)="$event.preventDefault()"
              (click)="go(b.id)"
            >
              <span class="match-name">{{ b.name }}</span>
              <span class="match-lane">{{ b.lane }}</span>
              <span class="match-sentence">{{ b.sentence }}</span>
            </li>
          }
        </ul>
        @if (query().trim() && !matches().length) {
          <p class="matches none">{{ 'No block matches. Try another word.' | t }}</p>
        }
      </div>
      @if (editable()) {
        <button
          type="button"
          class="btn btn-compact blocks-btn"
          [attr.aria-expanded]="browsing()"
          (click)="browse.emit()"
        >
          {{ 'All blocks' | t }}
        </button>
      }
      <app-map-overview class="overview" [map]="map()" [selected]="selected()" />
      <div class="sizes" role="group" [attr.aria-label]="'Map size' | t">
        <button
          type="button"
          class="btn btn-ghost btn-compact tool"
          [disabled]="!camera.canZoomOut()"
          [attr.aria-label]="'Zoom out' | t"
          [title]="'Zoom out' | t"
          (click)="camera.step(-1)"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8h9" /></svg>
        </button>
        <span class="zoom-figure" aria-live="polite">{{ percent() }}</span>
        <button
          type="button"
          class="btn btn-ghost btn-compact tool"
          [disabled]="!camera.canZoomIn()"
          [attr.aria-label]="'Zoom in' | t"
          [title]="'Zoom in' | t"
          (click)="camera.step(1)"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8h9M8 3.5v9" /></svg>
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-compact tool"
          [attr.aria-label]="'Fit the map to the screen' | t"
          [title]="'Fit the map to the screen' | t"
          (click)="camera.fit()"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M6 2.75H2.75V6M10 2.75h3.25V6M6 13.25H2.75V10M10 13.25h3.25V10" />
          </svg>
        </button>
      </div>
    }
  `,
  styleUrl: './map-tools.scss',
})
export class MapTools {
  protected readonly camera = inject(MapCamera);
  protected readonly connect = inject(MapConnect);

  readonly map = input.required<MapLayout>();
  readonly blocks = input.required<readonly Found[]>();
  readonly selected = input<string | null>(null);
  readonly editable = input(false);
  readonly browsing = input(false);
  /** Go to a block. */
  readonly found = output<string>();
  readonly browse = output<void>();
  /** Stop connecting. */
  readonly cancelled = output<void>();

  private readonly field = viewChild<ElementRef<HTMLInputElement>>('find');
  protected readonly query = signal('');
  protected readonly active = signal(0);
  protected readonly matches = computed(() => findBlocks(this.blocks(), this.query()));
  protected readonly percent = computed(() => `${Math.round(this.camera.zoom() * 100)}%`);

  /** Focus the search, for the "/" key on the map. */
  focusFind(): void {
    this.field()?.nativeElement.focus();
  }

  protected type(value: string): void {
    this.query.set(value);
    this.active.set(0);
  }

  protected go(id: string): void {
    this.query.set('');
    this.found.emit(id);
  }

  protected onFindKey(event: KeyboardEvent): void {
    const n = this.matches().length;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      if (n) this.active.update((i) => (i + (event.key === 'ArrowDown' ? 1 : -1) + n) % n);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const hit = this.matches()[this.active()];
      if (hit) this.go(hit.id);
    }
  }

  protected onEscape(event: Event): void {
    if (this.connect.job()) {
      event.preventDefault();
      this.cancelled.emit();
    } else if (this.query()) {
      event.preventDefault();
      this.query.set('');
    }
  }

  protected onLeave(event: FocusEvent): void {
    const next = event.relatedTarget as Node | null;
    if (!next || !(event.currentTarget as HTMLElement).contains(next)) this.query.set('');
  }
}
