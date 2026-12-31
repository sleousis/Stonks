import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type Signal,
  ViewEncapsulation,
  afterNextRender,
  computed,
  effect,
  Injector,
  inject,
  input,
  signal,
  untracked,
} from '@angular/core';

import { LoadingState } from './ui/states';

/** One slow read never hides the rest of a page for longer than this. */
export const FIRST_VIEW_MS = 5_000;

/** The part of a resource the first view looks at. */
export interface FirstRead {
  readonly status: Signal<string>;
}

/** Still waiting for its first answer. A reload keeps what it shows. */
const waiting = (read: FirstRead): boolean => read.status() === 'loading';

/**
 * Draws the first view of a page in one go (REQ-UX-PAGE-8). Until the reads
 * that shape it have answered, one skeleton as tall as the screen stands in
 * its place. A block that comes late would push down what a person already
 * reads, and a skeleton of another height does the same.
 *
 *   <app-page-header [title]="..." [description]="first.ready() ? standfirst() : null" />
 *   <app-first-view #first [label]="'Loading the schedule' | t" [reads]="[schedule, backups]">
 *     ...the page...
 *   </app-first-view>
 *
 * The content is built at once, so every read starts at once. A section that
 * reads for itself joins in with `inject(FirstView, { optional: true })?.wait(read)`.
 * A read that failed counts as answered: its section says so. After
 * `FIRST_VIEW_MS` the page shows what it has, and once shown it stays.
 */
@Component({
  selector: 'app-first-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [LoadingState],
  // It also sets the height of the page around it, which a scoped style cannot reach.
  encapsulation: ViewEncapsulation.None,
  template: `
    @if (!ready()) {
      <app-loading-state class="hold" [label]="label()" [rows]="rows()" />
    }
    <div class="content" [hidden]="!ready()"><ng-content /></div>
  `,
  styles: `
    /* The content lays itself out as a child of the page, as without this. */
    app-first-view,
    app-first-view > .content {
      display: contents;
    }
    app-first-view > .content[hidden] {
      display: none;
    }
    app-first-view > .hold {
      display: block;
      min-height: 100dvh;
    }
    /* A short page keeps a window's height too. Without it the footer slides
       up into view when the skeleton goes. */
    :has(> app-first-view) {
      min-height: calc(100dvh - var(--chrome-h) - var(--rail-h) - 1px - 28px);
      align-content: start;
    }
  `,
})
export class FirstView {
  /** The reads that decide what stands on the first screen and how tall it is. */
  readonly reads = input<readonly FirstRead[]>([]);
  /** True while it is not yet known what to read (the picked portfolio, the trading day). */
  readonly pending = input(false);
  readonly label = input.required<string>();
  readonly rows = input(6);

  private readonly joined = signal<readonly FirstRead[]>([]);
  private readonly late = signal(false);
  private readonly answered = computed(
    () => this.late() || (!this.pending() && ![...this.reads(), ...this.joined()].some(waiting)),
  );
  private readonly shown = signal(false);
  /** The first view stands. It never goes back to the skeleton. */
  readonly ready = this.shown.asReadonly();

  constructor() {
    const timer = setTimeout(() => this.late.set(true), FIRST_VIEW_MS);
    inject(DestroyRef).onDestroy(() => clearTimeout(timer));

    // Open after the render that follows the last answer, and only if nothing
    // waits by then. `answered()` alone is true too early twice: when a header
    // above asks before the inputs are set, and when an answer is about to
    // build a section that has a read of its own.
    const injector = inject(Injector);
    effect((onCleanup) => {
      if (this.shown() || !this.answered()) return;
      const open = afterNextRender(
        () => {
          if (untracked(this.answered)) this.shown.set(true);
        },
        { injector },
      );
      onCleanup(() => open.destroy());
    });
  }

  /** Hold the first view for these reads too. Call from a section's constructor. */
  wait(...reads: FirstRead[]): void {
    this.joined.update((all) => [...all, ...reads]);
  }
}
