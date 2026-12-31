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
import { WhatsNewDot } from '../core/whats-new/whats-new-dot';
import { PendingSignups } from './pending-signups';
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
import { t } from '../core/i18n/translate';
import { TranslatePipe } from '../core/i18n/translate.pipe';

/** The item whose badge counts the tickets that wait (Approvals is an Orders tab, F1). */
const ORDERS = '/orders';
/** The item whose badge counts accounts waiting for approval (open sign-up, 5.12). */
const PEOPLE = '/admin/users';
/** The item that carries a dot while it holds notes the person has not seen. */
const WHATS_NEW = '/whats-new';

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
  private readonly signups = inject(PendingSignups);
  private readonly news = inject(WhatsNewDot);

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
    // Each count waits until the API answers: not while a first password an
    // admin set waits to be replaced (REQ-ACCT-AUTH-12).
    let watching = false;
    effect(() => {
      if (watching || !this.approves() || !this.session.canRead()) return;
      watching = true;
      this.tickets.watch(destroyRef);
    });
    let watchingSignups = false;
    effect(() => {
      // Only a signed-in admin: open reads (dev) show People but have no one to approve.
      if (watchingSignups || !this.session.isAdmin() || !this.session.canRead()) return;
      watchingSignups = true;
      this.signups.watch(destroyRef);
    });
    let watchingNews = false;
    effect(() => {
      // Only a signed-in person has notes to have seen, and a deputy has no such page.
      const me = this.session.me();
      if (watchingNews || !me || me.role === 'deputy' || !this.session.canRead()) return;
      watchingNews = true;
      this.news.watch(destroyRef);
    });
  }

  /** Is `item` the page on screen? */
  isActive(item: NavItem): boolean {
    const active = this.activeItem();
    return !!active && active.path === item.path && active.workspace === item.workspace;
  }

  /** The count shown on an item, or 0 for none. */
  badge(item: NavItem): number {
    if (item.path === PEOPLE) return this.session.isAdmin() ? this.signups.count() : 0;
    return item.path === ORDERS && this.approves() ? this.tickets.waiting() : 0;
  }

  /** Does the item carry the dot for something new to read? */
  dot(item: NavItem): boolean {
    return item.path === WHATS_NEW && this.unread();
  }

  /** Something new to read: the dot on the avatar and on the phone's More. */
  unread(): boolean {
    return !!this.session.me() && this.news.show();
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
    if (item.path === PEOPLE) return spokenSignups(item.label, this.badge(item));
    return spokenCount(item.label, this.badge(item));
  }
}

/** "Orders, 3 tickets waiting", or null when nothing waits. */
export function spokenCount(label: string, n: number): string | null {
  return n > 0 ? `${t(label)}, ${ticketWords(n)}` : null;
}

/** "People, 2 accounts waiting for approval", or null when none wait. */
export function spokenSignups(label: string, n: number): string | null {
  if (n <= 0) return null;
  const name = t(label);
  return n === 1
    ? t('{name}, 1 account waiting for approval', { name })
    : t('{name}, {n} accounts waiting for approval', { name, n });
}

/** "1 ticket waiting", "3 tickets waiting". */
export function ticketWords(n: number): string {
  return n === 1 ? t('1 ticket waiting') : t('{n} tickets waiting', { n });
}

/**
 * Every workspace and its pages: the phone More sheet, the only site map on
 * a phone (F25). One scrolling list with every group open and every link
 * visible, so any page outside the bottom nav is 2 taps (docs/design/
 * ux-ease.md, Navigation). System comes first for admins, Markets first for
 * everyone else (Trade's Today and Orders sit in the bottom nav). The page
 * on screen carries aria-current. Orders carries a badge with the tickets
 * that wait (F1): the number is hidden from screen readers and the label
 * says it in words.
 */
@Component({
  selector: 'app-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe, WorkspaceIcon],
  template: `
    <nav class="nav" [attr.aria-label]="'All pages' | t">
      @for (ws of groups(); track ws.name) {
        <section class="group" [attr.aria-labelledby]="'nav-group-' + ws.name">
          <h3 class="head" [id]="'nav-group-' + ws.name">
            <span class="icon" aria-hidden="true"><app-workspace-icon [name]="ws.name" /></span>
            <span class="name">{{ ws.name | t }}</span>
          </h3>
          <ul>
            @for (item of ws.items; track item.path) {
              <li>
                <a
                  [routerLink]="item.path"
                  [class.active]="state.isActive(item)"
                  [attr.aria-current]="state.isActive(item) ? 'page' : null"
                  [attr.aria-label]="state.spoken(item)"
                  (click)="navigate.emit()"
                >
                  <span>{{ item.label | t }}</span>
                  @if (state.badge(item); as n) {
                    <b class="count-badge" aria-hidden="true">{{ n }}</b>
                  }
                </a>
              </li>
            }
          </ul>
        </section>
      }
    </nav>
  `,
  styles: `
    .nav {
      display: grid;
      gap: var(--space-5);
    }
    .head {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      margin: 0;
      padding: 0 0 var(--space-2);
      border-bottom: 2px solid var(--rule-strong);
      color: var(--ink);
      font-size: var(--text-lead);
      font-weight: var(--weight-semibold);
    }
    .icon {
      display: grid;
      place-items: center;
      flex: none;
      width: 28px;
      height: 28px;
      padding: 6px;
      border-radius: var(--r-ctl);
      background: var(--sunk);
      color: var(--accent);
    }
    ul {
      display: grid;
      margin: 0;
      padding: 0 0 0 36px;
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

  /** The groups in sheet order: System first for admins, Markets first for everyone else. */
  protected readonly groups = computed<WorkspaceView[]>(() => {
    const list = this.state.workspaces();
    const lead: TabWorkspace = list.some((w) => w.name === 'System') ? 'System' : 'Markets';
    return [...list.filter((w) => w.name === lead), ...list.filter((w) => w.name !== lead)];
  });
}
