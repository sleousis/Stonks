import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterLinkActive } from '@angular/router';
import { filter, map } from 'rxjs';

import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

export interface LabSection {
  path: string;
  label: string;
  exact: boolean;
  /** Research tools most traders never need sit under "More tools". */
  more?: boolean;
  /** One line on what a more tool does. */
  what?: string;
}

/** The Lab's screens, as links so each has its own address. */
export const LAB_SECTIONS: readonly LabSection[] = [
  { path: '/lab', label: msg('Test a strategy'), exact: true },
  { path: '/lab/ledger', label: msg('Lab history'), exact: false },
  {
    path: '/lab/sweeps',
    label: msg('Sweep'),
    exact: false,
    more: true,
    what: msg('Try one strategy over many settings at once.'),
  },
  {
    path: '/lab/signal-ic',
    label: msg('Signal check'),
    exact: false,
    more: true,
    what: msg('Does a signal say anything about the days after it?'),
  },
  {
    path: '/lab/verify',
    label: msg('Check again'),
    exact: false,
    more: true,
    what: msg("Rerun a saved result on today's data and see whether it gives the same score."),
  },
  {
    path: '/lab/factors',
    label: msg('Factors'),
    exact: false,
    more: true,
    what: msg('Measures that rank stocks, and how well each ranked them.'),
  },
  {
    path: '/lab/rankings',
    label: msg('Rankings'),
    exact: false,
    more: true,
    what: msg('Weigh factors into one score and trade the best names.'),
  },
  {
    path: '/lab/forecasters',
    label: msg('Forecasting models'),
    exact: false,
    more: true,
    what: msg('The models a forecasting strategy can use, and which run here.'),
  },
  {
    path: '/lab/research',
    label: msg('Research sessions'),
    exact: false,
    more: true,
    what: msg('Let the assistant propose and test ideas within a budget.'),
  },
];

/**
 * The Lab's screens (F58): two everyday tabs, then a "More tools" button
 * that opens the advanced tools as a row of links under the tabs (no
 * overlay, so nothing is clipped and phones get a wrapped row). On a more
 * tool's own page that tool shows as the current tab, and the button lists
 * the others.
 */
@Component({
  selector: 'app-lab-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, RouterLinkActive, TranslatePipe],
  template: `
    <nav class="lab-nav" [attr.aria-label]="'Lab screens' | t">
      <div class="row">
        <ul>
          @for (s of tabs(); track s.path) {
            <li>
              <a
                [routerLink]="s.path"
                routerLinkActive="active"
                ariaCurrentWhenActive="page"
                [routerLinkActiveOptions]="{ exact: s.exact }"
                >{{ s.label | t }}</a
              >
            </li>
          }
        </ul>
        <button
          type="button"
          class="more-btn"
          aria-controls="lab-more-tools"
          [attr.aria-expanded]="open()"
          (click)="open.set(!open())"
        >
          {{ 'More tools' | t }}
          <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
            <path
              d="M3 4.5 6 7.5l3-3"
              fill="none"
              stroke="currentColor"
              stroke-width="1.5"
              stroke-linecap="round"
              stroke-linejoin="round"
            />
          </svg>
        </button>
      </div>
      <ul id="lab-more-tools" class="more" [hidden]="!open()" [attr.aria-label]="'More tools' | t">
        @for (s of menu(); track s.path) {
          <li>
            <a [routerLink]="s.path" (click)="open.set(false)">{{ s.label | t }}</a>
            <span class="what">{{ s.what | t }}</span>
          </li>
        }
      </ul>
    </nav>
  `,
  styles: `
    @use 'breakpoints' as bp;
    // A grid or flex item that never widens the page: the row scrolls instead.
    :host {
      display: block;
      min-width: 0;
      max-width: 100%;
    }
    .lab-nav {
      margin-bottom: var(--space-7);
    }
    .row {
      display: flex;
      align-items: stretch;
      gap: var(--space-5);
      border-bottom: 1px solid var(--rule);
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row ul {
      display: flex;
      gap: 0 var(--space-5);
      min-width: 0;
      overflow-x: auto;
      white-space: nowrap;
      scrollbar-width: none;
    }
    .row ul::-webkit-scrollbar {
      display: none;
    }
    li {
      display: flex;
      flex: none;
    }
    .row a,
    .more-btn {
      display: inline-flex;
      align-items: center;
      gap: var(--space-1);
      min-height: var(--touch-min);
      padding: 0 2px;
      border: 0;
      border-bottom: 2px solid transparent;
      margin-bottom: -1px;
      background: none;
      color: var(--muted);
      font: inherit;
      font-size: var(--text-md);
      font-weight: var(--weight-label);
      text-decoration: none;
      white-space: nowrap;
      cursor: pointer;
      transition: color var(--dur-fast) var(--ease-out);
    }
    .row a:hover,
    .more-btn:hover,
    .more-btn[aria-expanded='true'] {
      color: var(--ink);
    }
    .row a.active {
      color: var(--ink);
      border-bottom-color: var(--ink);
    }
    .more-btn {
      flex: none;
      margin-left: auto;
    }
    /* Phones: the tabs wrap instead of clipping a tab at the edge (F58). */
    @include bp.phone {
      .row {
        flex-wrap: wrap;
        column-gap: var(--space-4);
      }
      .row ul {
        flex-wrap: wrap;
        overflow: visible;
        column-gap: var(--space-4);
      }
    }
    .more-btn svg {
      transition: transform var(--dur-fast) var(--ease-out);
    }
    .more-btn[aria-expanded='true'] svg {
      transform: rotate(180deg);
    }
    a:focus-visible,
    .more-btn:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: -2px;
    }
    /* The tools: a quiet row of links with one line each, wrapping on phones. */
    .more {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(14rem, 1fr));
      gap: var(--space-1) var(--space-5);
      padding: var(--space-3) 0;
      border-bottom: 1px solid var(--rule);
    }
    .more[hidden] {
      display: none;
    }
    .more li {
      display: grid;
      gap: 2px;
      align-content: start;
    }
    .more a {
      display: inline-flex;
      align-items: center;
      min-height: 32px;
      color: var(--ink);
      font-weight: var(--weight-semibold);
      font-size: var(--text-md);
      @include bp.coarse {
        min-height: var(--touch-min);
      }
    }
    .what {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    @media (prefers-reduced-motion: reduce) {
      .row a,
      .more-btn,
      .more-btn svg {
        transition: none;
      }
    }
  `,
})
export class LabNav {
  private readonly router = inject(Router);
  private readonly url = toSignal(
    this.router.events.pipe(
      filter((e) => e instanceof NavigationEnd),
      map(() => this.router.url),
    ),
    { initialValue: this.router.url },
  );

  protected readonly open = signal(false);
  /** The more tool this page belongs to, if any. */
  private readonly current = computed(() => {
    const path = this.url().split(/[?#]/)[0];
    return LAB_SECTIONS.find((s) => s.more && (path === s.path || path.startsWith(s.path + '/')));
  });
  /** The everyday tabs, plus the current more tool so you see where you are. */
  protected readonly tabs = computed(() => [
    ...LAB_SECTIONS.filter((s) => !s.more),
    ...(this.current() ? [this.current()!] : []),
  ]);
  protected readonly menu = computed(() =>
    LAB_SECTIONS.filter((s) => s.more && s !== this.current()),
  );
}
