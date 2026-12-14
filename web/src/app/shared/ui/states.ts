import { HttpErrorResponse } from '@angular/common/http';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  booleanAttribute,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { ApiError, LOAD_TIMEOUT_CODE, errorMessage, toApiError } from '../../core/http/api-error';
import { LOAD_FAIL_MS, LOAD_SLOW_MS, LoadRetryService } from '../../core/http/load-watch';
import { BrandMark } from './brand-mark';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { msg } from '../../core/i18n/translate';

/**
 * Nothing to show yet: blank board rows waiting for the first print, led by
 * the Ticket's rising line, then what would fill this space and one clear
 * action in the content slot (a button or a link). Never an icon. Pass
 * `compact` when the empty state is a panel's only content: one board row
 * and a lower floor. `tone="good"` is for all-clear states ("Nothing is
 * halted"): the line turns gain green.
 *
 *   <app-empty-state title="No fills yet" message="Fills print here once an order fills." />
 */
@Component({
  selector: 'app-empty-state',
  imports: [TranslatePipe, BrandMark],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.compact]': 'compact()', '[class.good]': "tone() === 'good'" },
  template: `
    <div class="empty">
      <div class="board" aria-hidden="true">
        <div class="row">
          <app-brand-mark class="line" mode="line" [size]="36" />
          @for (c of cells; track $index) {
            <span class="cell" [class.gap]="c"></span>
          }
        </div>
        @if (!compact()) {
          <div class="row faint">
            <span class="slot"></span>
            @for (c of cells; track $index) {
              <span class="cell" [class.gap]="c"></span>
            }
          </div>
        }
      </div>
      <div class="body">
        <p class="title">{{ title() | t }}</p>
        @if (message()) {
          <p class="message">{{ message() | t }}</p>
        }
        <div class="action"><ng-content /></div>
      </div>
    </div>
  `,
  styles: `
    .empty {
      display: grid;
      align-content: start;
      justify-items: start;
      gap: var(--space-3);
      /* Same floor as the loading and error states. */
      min-height: 9.5rem;
      padding: var(--space-6) 0;
    }
    :host(.compact) .empty {
      min-height: 7rem;
      padding: var(--space-4) 0;
    }
    /* Blank split-flap cells: two halves and the hairline where they meet,
       nothing printed yet. The second row fades, like a board further off. */
    .board {
      display: grid;
      gap: 3px;
    }
    .row {
      display: flex;
      align-items: center;
      gap: 3px;
    }
    .row.faint {
      opacity: 0.5;
    }
    .line,
    .slot {
      width: 36px;
      height: 22px;
      margin-right: var(--space-1);
      overflow: visible;
    }
    .line {
      display: grid;
      place-items: center;
    }
    .cell {
      position: relative;
      width: 15px;
      height: 22px;
      border-radius: 2px;
      background: linear-gradient(var(--raise) 50%, var(--sunk) 50%);
      box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--rule-control) 45%, var(--rule));
    }
    /* The board's faint dash in the hair colour: a cell waiting for its
       first print, not an empty box. */
    .cell::before {
      content: '-';
      position: absolute;
      inset: 0;
      display: grid;
      place-items: center;
      /* The hair colour, a step firmer so the dash reads over the split. */
      color: color-mix(in srgb, var(--rule-control) 50%, var(--rule));
      font-family: var(--font-figure);
      font-size: 18px;
      font-weight: var(--weight-figure);
      line-height: 1;
    }
    .cell::after {
      content: '';
      position: absolute;
      inset: calc(50% - 0.5px) 1px auto;
      height: 1px;
      background: color-mix(in srgb, var(--ink) 16%, transparent);
    }
    /* The space between a ticker and its figure. */
    .cell.gap {
      margin-left: var(--space-2);
    }
    /* Good news (nothing halted, no failures) reads apart from missing data. */
    :host(.good) .line {
      color: var(--up);
    }
    .body {
      display: grid;
      justify-items: start;
      gap: var(--space-1);
      min-width: 0;
    }
    /* The board's headline: Archivo Expanded 800, as the sheet sets it. */
    .title {
      font-family: var(--font-display);
      font-size: var(--text-section);
      font-stretch: var(--stretch-display);
      font-weight: var(--weight-display);
      font-synthesis: none;
      letter-spacing: -0.01em;
      line-height: 1.1;
      text-wrap: balance;
    }
    .message {
      color: var(--ink-2);
      max-width: 68ch;
    }
    .action {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      margin-top: var(--space-2);
    }
    .action:empty {
      display: none;
    }
  `,
})
export class EmptyState {
  readonly title = input.required<string>();
  readonly message = input<string | null>(null);
  /** The panel's only content: one board row and a 7rem floor instead of 9.5rem. */
  readonly compact = input(false, { transform: booleanAttribute });
  /** `good` for all-clear states ("Trading is not halted"): the line in --up. */
  readonly tone = input<'default' | 'good'>('default');
  /** Ten blank cells: four for a ticker, then six for its figure. */
  protected readonly cells = [false, false, false, false, true, false, false, false, false, false];
}

/**
 * A failed load: the error band with the API's plain message and a retry.
 *
 *   @if (res.error(); as err) { <app-error-state [error]="err" (retry)="res.reload()" /> }
 */
@Component({
  selector: 'app-error-state',
  imports: [RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="error" role="alert">
      <div class="body">
        @if (noAccess()) {
          <p class="title">{{ 'No access' | t }}</p>
          <p class="message">
            {{ 'This is not there any more, or it belongs to someone else.' | t }}
          </p>
          <a class="btn" routerLink="/">{{ 'Go to Today' | t }}</a>
        } @else {
          <p class="title">{{ title() | t }}</p>
          <p class="message">{{ message() | t }}</p>
          <button type="button" class="btn" (click)="retry.emit()">{{ 'Try again' | t }}</button>
        }
      </div>
    </div>
  `,
  styles: `
    /* The error band: --down-soft with a red hairline all round, like
       .callout[data-tone='error']. */
    .error {
      display: grid;
      align-items: start;
      min-height: calc(9.5rem - 2 * var(--space-3));
      margin: var(--space-3) 0;
      padding: var(--space-4);
      border: 1px solid color-mix(in srgb, var(--down) 45%, transparent);
      border-radius: var(--r-sheet);
      background: var(--down-soft);
    }
    .body {
      display: grid;
      justify-items: start;
      gap: var(--space-2);
      min-width: 0;
    }
    .title {
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
    .message {
      max-width: 68ch;
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
  `,
})
export class ErrorState {
  readonly error = input.required<unknown>();
  readonly title = input(msg('Could not load this'));
  /**
   * The read was for one item a link can name (a strategy, an order): a
   * refusal or "not found" says "No access" in the same words for both, so
   * nobody learns whether another person's item exists (REQ-UX-NAV-13).
   */
  readonly item = input(false, { transform: booleanAttribute });
  readonly retry = output<void>();
  protected readonly message = computed(() => errorMessage(this.error()));
  protected readonly noAccess = computed(() => {
    const err = this.error();
    return this.item() && err instanceof ApiError && (err.status === 403 || err.status === 404);
  });
}

/**
 * Loading: skeleton rows in the final shape, with a slow shimmer that stops
 * under reduced motion. The label is for screen readers. No spinner: those
 * live only inside a working button.
 *
 * Never endless (REQ-UX-PAGE-6, P49): after 15 s a "Still loading" line
 * with Try again shows under the rows, and after 60 s the error state takes
 * their place. Try again sends every waiting read again (LoadRetryService)
 * and emits `retry` for pages that load some other way.
 *
 *   @if (portfolio.isLoading()) { <app-loading-state label="Loading positions" [rows]="5" /> }
 */
@Component({
  selector: 'app-loading-state',
  imports: [TranslatePipe, ErrorState],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (phase() === 'failed') {
      <app-error-state [error]="timedOut()" (retry)="tryAgain()" />
    } @else {
      <div class="loading" role="status" [attr.aria-label]="label() | t">
        <span class="visually-hidden">{{ label() | t }}</span>
        @for (row of rowList(); track $index) {
          <div class="row" aria-hidden="true">
            <span class="bar" [style.width.%]="row"></span>
            <span class="bar short"></span>
          </div>
        }
      </div>
      @if (phase() === 'slow') {
        <p class="slow" role="status">
          <span>{{ 'Still loading' | t }}</span>
          <button type="button" class="btn btn-compact" (click)="tryAgain()">
            {{ 'Try again' | t }}
          </button>
        </p>
      }
    }
  `,
  styles: `
    /* Loading, empty and error all reserve 9.5rem, so swapping one for
       another does not push the page around. Skeleton rows in the final
       shape: a line and a short figure, a hairline between. */
    .loading {
      display: grid;
      align-content: start;
      min-height: 9.5rem;
    }
    .row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-6);
      height: var(--row-h);
      border-bottom: 1px solid var(--rule);
    }
    /* A slow, subtle shimmer: stops under reduced motion. */
    .bar {
      height: 10px;
      max-width: 60%;
      border-radius: var(--r-tag);
      background:
        linear-gradient(
            90deg,
            transparent 0%,
            var(--hover) 40%,
            var(--pressed) 50%,
            var(--hover) 60%,
            transparent 100%
          )
          0 0 / 200% 100% no-repeat,
        var(--sunk);
      animation: shimmer 2s var(--ease-out) infinite;
    }
    .bar.short {
      flex: none;
      width: 4.5rem;
    }
    @keyframes shimmer {
      from {
        background-position:
          150% 0,
          0 0;
      }
      to {
        background-position:
          -50% 0,
          0 0;
      }
    }
    @media (prefers-reduced-motion: reduce) {
      .bar {
        animation: none;
      }
    }
    .slow {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
      margin-top: var(--space-2);
      color: var(--ink-2);
    }
  `,
})
export class LoadingState {
  readonly label = input(msg('Loading'));
  readonly rows = input(3);
  /** Try again was pressed (the waiting reads are already sent again). */
  readonly retry = output<void>();
  protected readonly rowList = computed(() =>
    Array.from({ length: this.rows() }, (_, i) => [92, 76, 84, 64, 88][i % 5]),
  );

  private readonly loads = inject(LoadRetryService);
  /** `loading`, then `slow` at 15 s, then `failed` at 60 s; any Try again starts over. */
  protected readonly phase = signal<'loading' | 'slow' | 'failed'>('loading');
  protected readonly timedOut = computed(() =>
    toApiError(new HttpErrorResponse({ status: 0, error: { code: LOAD_TIMEOUT_CODE } })),
  );
  private timers: ReturnType<typeof setTimeout>[] = [];

  constructor() {
    effect(() => {
      this.loads.generation();
      untracked(() => this.startClock());
    });
    inject(DestroyRef).onDestroy(() => this.stopClock());
  }

  protected tryAgain(): void {
    this.retry.emit();
    this.loads.restart();
  }

  private startClock(): void {
    this.stopClock();
    this.phase.set('loading');
    this.timers = [
      setTimeout(() => this.phase.set('slow'), LOAD_SLOW_MS),
      setTimeout(() => this.phase.set('failed'), LOAD_FAIL_MS),
    ];
  }

  private stopClock(): void {
    for (const timer of this.timers) clearTimeout(timer);
    this.timers = [];
  }
}
