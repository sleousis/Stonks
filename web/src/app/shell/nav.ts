import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  Injectable,
  computed,
  effect,
  inject,
  output,
  signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink } from '@angular/router';
import { filter } from 'rxjs';

import { SessionService } from '../core/auth/session.service';
import { FeatureFlagsService } from '../core/features/feature-flags.service';
import { TicketCountService } from '../core/tickets/ticket-count.service';
import { StopTradingVisibility } from './stop-visibility';
import { WorkspaceIcon } from './workspace-icon';
import {
  NAV_ITEMS,
  type NavItem,
  type TabWorkspace,
  WORKSPACES,
  type Workspace,
  itemForUrl,
  navItemVisible,
  navViewer,
  workspacesForUrl,
} from './nav-items';

/** The item whose badge counts the tickets that wait (Approvals is an Orders tab, F1). */
const ORDERS = '/orders';

/** A workspace with the pages this person may see in it. */
export interface WorkspaceView {
  name: TabWorkspace;
  blurb: string;
  items: readonly NavItem[];
}

/**
 * The navigation's state, shared by the workspace switcher, the tabs, the
 * phone bottom nav and the More sheet: which pages this person sees, the
 * page on screen and its workspace. The active workspace is the one that
 * holds the current route. Account pages (Profile, Notifications, Help)
 * live in the avatar menu only: they show no tab row, the switcher reads
 * "Account" and the last workspace stays for its grid.
 */
@Injectable({ providedIn: 'root' })
export class NavState {
  private readonly router = inject(Router);
  private readonly session = inject(SessionService);
  private readonly viewer = navViewer(
    this.session,
    inject(FeatureFlagsService),
    inject(StopTradingVisibility),
  );
  private readonly tickets = inject(TicketCountService);

  /** The address on screen, without query or fragment. */
  readonly url = signal(this.router.url);
  private readonly lastTab = signal<TabWorkspace>('Trade');
  /** Phones: whether the More sheet is open. The workspace button opens it too (F25). */
  readonly moreOpen = signal(false);

  /** The pages this person may see, in nav order. */
  readonly visible = computed(() => NAV_ITEMS.filter((i) => navItemVisible(i, this.viewer)));

  /** The workspaces with at least one visible page, in switcher order. */
  readonly workspaces = computed<WorkspaceView[]>(() =>
    WORKSPACES.map((ws) => ({
      ...ws,
      items: this.visible().filter((i) => i.workspace === ws.name),
    })).filter((ws) => ws.items.length > 0),
  );

  /** The account pages (the avatar menu), in menu order. */
  readonly accountItems = computed(() => this.visible().filter((i) => i.workspace === 'Account'));

  /** The nav item for the page on screen (the longest matching path), or null. */
  readonly activeItem = computed(() => itemForUrl(this.url(), this.visible()));

  /** The workspace of the page on screen, or the last one for account and entry pages. */
  readonly current = computed<TabWorkspace>(() => {
    const names = this.workspaces().map((w) => w.name);
    const found = workspacesForUrl(this.url(), this.visible()).find(
      (w): w is TabWorkspace => w !== 'Account' && names.includes(w as TabWorkspace),
    );
    if (found) return found;
    const last = this.lastTab();
    return names.includes(last) ? last : (names[0] ?? 'Trade');
  });

  /** The current workspace with its pages. */
  readonly currentView = computed(
    () => this.workspaces().find((w) => w.name === this.current()) ?? null,
  );

  /** Is the page on screen an account page (Profile, Notifications, Help)? */
  readonly onAccount = computed(() => this.activeItem()?.workspace === 'Account');

  /** The switcher's label: the workspace on screen, or Account. */
  readonly label = computed<Workspace>(() => (this.onAccount() ? 'Account' : this.current()));

  /** The tabs in the chrome bar: the current workspace's pages, or none on an account page. */
  readonly tabView = computed<WorkspaceView | null>(() =>
    this.onAccount() ? null : this.currentView(),
  );

  /** May this person approve tickets? Only then does Orders count them. */
  private readonly approves = computed(() => this.viewer.can('portfolio.trade'));

  constructor() {
    this.router.events
      .pipe(
        filter((e) => e instanceof NavigationEnd),
        takeUntilDestroyed(),
      )
      .subscribe((e) => this.url.set((e as NavigationEnd).urlAfterRedirects));
    effect(() => {
      // Only a page in a workspace moves the switcher's memory.
      if (this.activeItem() && !this.onAccount()) this.lastTab.set(this.current());
    });
    const destroyRef = inject(DestroyRef);
    let watching = false;
    effect(() => {
      if (watching || !this.approves()) return;
      watching = true;
      this.tickets.watch(destroyRef);
    });
  }

  /** Is `item` the page on screen? */
  isActive(item: NavItem): boolean {
    const active = this.activeItem();
    return !!active && active.path === item.path && active.workspace === item.workspace;
  }

  /** The count shown on an item, or 0 for none. */
  badge(item: NavItem): number {
    return item.path === ORDERS && this.approves() ? this.tickets.waiting() : 0;
  }

  /** The tickets that wait, for the bottom nav and the More sheet's group. */
  waiting(): number {
    return this.approves() ? this.tickets.waiting() : 0;
  }

  /** The go-to shortcut of an item, "g s", or null when it has none (old nav.ts:136). */
  hint(item: NavItem): string | null {
    return item.key ? `g ${item.key}` : null;
  }

  /** The link's accessible name when it carries a badge, else null (its text). */
  spoken(item: NavItem): string | null {
    return spokenCount(item.label, this.badge(item));
  }
}

/** "Orders, 3 tickets waiting", or null when nothing waits. */
export function spokenCount(label: string, n: number): string | null {
  return n > 0 ? `${label}, ${ticketWords(n)}` : null;
}

/** "1 ticket waiting", "3 tickets waiting". */
export function ticketWords(n: number): string {
  return `${n} ${n === 1 ? 'ticket' : 'tickets'} waiting`;
}

/**
 * Every workspace and its pages: the phone More sheet, the only site map on
 * a phone (F25). Each workspace is a group that opens on tap; the group of
 * the page on screen starts open, the rest start closed. The page on screen
 * carries aria-current. Orders carries a badge with the tickets that wait
 * (F1), and so does the closed Trade group: the number is hidden from
 * screen readers and the label says it in words.
 */
@Component({
  selector: 'app-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, WorkspaceIcon],
  template: `
    <nav class="nav" aria-label="All pages">
      @for (ws of state.workspaces(); track ws.name) {
        <details class="group" [open]="ws.name === state.current()">
          <summary [attr.aria-label]="groupSpoken(ws)">
            <span class="icon"><app-workspace-icon [name]="ws.name" /></span>
            <span class="words">
              <span class="name">{{ ws.name }}</span>
              <span class="blurb">{{ ws.blurb }}</span>
            </span>
            @if (groupBadge(ws); as n) {
              <b class="count-badge" aria-hidden="true">{{ n }}</b>
            }
            <svg
              class="caret"
              viewBox="0 0 12 12"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              aria-hidden="true"
            >
              <path d="m3 4.5 3 3 3-3" />
            </svg>
          </summary>
          <ul [attr.aria-label]="ws.name + ' pages'">
            @for (item of ws.items; track item.path) {
              <li>
                <a
                  [routerLink]="item.path"
                  [class.active]="state.isActive(item)"
                  [attr.aria-current]="state.isActive(item) ? 'page' : null"
                  [attr.aria-label]="state.spoken(item)"
                  (click)="navigate.emit()"
                >
                  <span>{{ item.label }}</span>
                  @if (state.badge(item); as n) {
                    <b class="count-badge" aria-hidden="true">{{ n }}</b>
                  }
                </a>
              </li>
            }
          </ul>
        </details>
      }
    </nav>
  `,
  styles: `
    .nav {
      display: grid;
    }
    .group {
      border-bottom: 1px solid var(--rule);
    }
    .group:first-child {
      border-top: 2px solid var(--rule-strong);
    }
    summary {
      display: flex;
      align-items: center;
      gap: var(--space-3);
      min-height: 56px;
      padding: var(--space-2) 0;
      color: var(--ink);
      cursor: pointer;
      list-style: none;
    }
    summary::-webkit-details-marker {
      display: none;
    }
    .icon {
      display: grid;
      place-items: center;
      flex: none;
      width: 32px;
      height: 32px;
      padding: 7px;
      border-radius: var(--r-ctl);
      background: var(--sunk);
      color: var(--accent);
    }
    .words {
      display: grid;
      flex: 1;
      min-width: 0;
      gap: 2px;
    }
    .name {
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
    }
    .blurb {
      overflow: hidden;
      color: var(--muted);
      font-size: var(--text-sm);
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .caret {
      flex: none;
      width: 16px;
      height: 16px;
      color: var(--muted);
      transition: transform var(--dur-menu) var(--ease-out);
    }
    .group[open] .caret {
      transform: rotate(180deg);
    }
    .group[open] > summary .count-badge {
      display: none;
    }
    ul {
      display: grid;
      margin: 0 0 var(--space-2);
      padding: 0 0 0 44px;
      list-style: none;
    }
    li + li {
      border-top: 1px solid var(--rule);
    }
    a {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      min-height: var(--touch-min);
      color: var(--ink-2);
      font-weight: var(--weight-medium);
      text-decoration: none;
    }
    a:hover {
      color: var(--ink);
    }
    a.active {
      color: var(--accent);
      font-weight: var(--weight-semibold);
    }
  `,
})
export class Nav {
  /** A link was followed (the sheet closes). */
  readonly navigate = output<void>();
  protected readonly state = inject(NavState);

  /** The tickets that wait inside a group, shown on its summary while it is closed. */
  protected groupBadge(ws: WorkspaceView): number {
    return ws.items.reduce((n, item) => n + this.state.badge(item), 0);
  }

  /** The summary's accessible name when the group carries a badge, else null (its text). */
  protected groupSpoken(ws: WorkspaceView): string | null {
    const n = this.groupBadge(ws);
    return n > 0 ? `${ws.name}, ${ticketWords(n)}` : null;
  }
}
