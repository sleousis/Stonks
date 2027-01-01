import { DOCUMENT } from '@angular/common';
import {
  ApplicationRef,
  ChangeDetectorRef,
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  Injector,
  afterNextRender,
  afterRenderEffect,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  type ActivatedRouteSnapshot,
  ActivationEnd,
  GuardsCheckEnd,
  NavigationEnd,
  Router,
  RouterLink,
  RouterOutlet,
  type UrlTree,
} from '@angular/router';
import { filter, skip } from 'rxjs';

import { AuthTokenService } from '../core/auth/auth-token.service';
import { IdleService } from '../core/auth/idle.service';
import { SessionPulseService } from '../core/auth/session-pulse.service';
import { SessionService } from '../core/auth/session.service';
import { StepUpDialog } from '../core/auth/step-up-dialog';
import { StepUpService } from '../core/auth/step-up.service';
import { ShortcutsService } from '../core/commands/shortcuts.service';
import { HaltStateService } from '../core/halts/halt-state.service';
import { ActionFeedbackService } from '../core/feedback/action-feedback.service';
import { FormFocusService } from '../core/forms/form-focus.service';
import { FormKeeperService } from '../core/forms/form-keeper.service';
import { isEditing } from '../core/pwa/app-update.service';
import { ConnectivityService } from '../core/pwa/connectivity.service';
import { OutagesService } from '../core/status/outages.service';
import { UpdateBannerService } from '../core/status/update-banner.service';
import { BrandLockup, BrandMark } from '../shared/ui/brand-mark';
import { NotificationBell } from '../shared/ui/notification-bell';
import { CommandPalette } from '../shared/ui/command-palette/command-palette';
import { ConfirmDialog } from '../shared/ui/confirm-dialog';
import { Disclaimer } from '../shared/ui/disclaimer';
import { KeptPage } from '../shared/ui/kept-page';
import { OfflinePage } from '../shared/ui/offline-page';
import { SectionError } from '../shared/ui/section-error';
import { SessionStrip } from '../shared/ui/session-strip';
import { ShortcutHelp } from '../shared/ui/shortcut-help';
import { ToastOutlet } from '../shared/ui/toast-outlet';
import { LiveRegionOutlet } from '../shared/live-region/live-region';
import { VersionStamp } from '../shared/ui/version-stamp';
import { ZoneNote } from '../shared/ui/zone-note';
import { DataCredit } from '../shared/ui/data-credit';
import { AccountMenu } from './account-menu';
import { BottomNav } from './bottom-nav';
import { IdleWarning } from './idle-warning';
import { RunningJobs } from './running-jobs';
import { registerShellCommands } from './shell-commands';
import { PushRevoked } from './push-revoked';
import { OpenedNotice } from './opened-notice-strip';
import { ShellNotices } from './shell-notices';
import { WorkingLine } from './working-line';
import { WorkspaceMenu } from './workspace-menu';
import { WorkspaceTabs } from './workspace-tabs';
import { TranslatePipe } from '../core/i18n/translate.pipe';
import { LEGAL_LINKS } from '../pages/legal/legal-links';

/**
 * App frame: an ink chrome bar across the top (the brand, the workspace
 * switcher, the workspace's page tabs, search, the running jobs (hidden
 * while nothing runs), the bell and the account
 * menu, which holds the theme, F99), the session rail under it, and on
 * phones a bottom nav with a More sheet. Also hosts the confirm dialog, toasts, the command palette
 * (Ctrl+K) and the shortcut cheat sheet (?), forwards key presses to
 * ShortcutsService, and moves focus to the page heading after each
 * navigation. The palette, the cheat sheet and the step-up prompt load on
 * first use (`@defer`), so the first screen ships less code. The rail turns
 * red while a kill switch is on.
 */
@Component({
  selector: 'app-shell',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    TranslatePipe,
    RouterOutlet,
    RouterLink,
    BrandMark,
    BrandLockup,
    WorkspaceMenu,
    WorkspaceTabs,
    BottomNav,
    AccountMenu,
    ConfirmDialog,
    ToastOutlet,
    LiveRegionOutlet,
    CommandPalette,
    ShortcutHelp,
    KeptPage,
    OfflinePage,
    SectionError,
    PushRevoked,
    OpenedNotice,
    ShellNotices,
    WorkingLine,
    StepUpDialog,
    IdleWarning,
    // ops
    SessionStrip,
    NotificationBell,
    RunningJobs,
    VersionStamp,
    ZoneNote,
    DataCredit,
    Disclaimer,
  ],
  templateUrl: './shell.html',
  styleUrl: './shell.scss',
  host: {
    '(document:keydown)': 'onKeydown($event)',
    '[class.has-bottom-nav]': '!bare()',
  },
})
export class Shell {
  protected readonly auth = inject(AuthTokenService);
  protected readonly session = inject(SessionService);
  /** The halt state: the rail turns red while a kill switch is on (UX-51). */
  protected readonly halts = inject(HaltStateService);
  /** The step-up prompt's requests: the dialog loads on the first one (UX-44). */
  protected readonly stepUp = inject(StepUpService);
  protected readonly shortcuts = inject(ShortcutsService);
  protected readonly connectivity = inject(ConnectivityService);
  private readonly router = inject(Router);
  private readonly injector = inject(Injector);
  private readonly main = viewChild<ElementRef<HTMLElement>>('main');
  private readonly chrome = viewChild<ElementRef<HTMLElement>>('chrome');
  private readonly chromeBar = viewChild<ElementRef<HTMLElement>>('bar');
  private readonly page = viewChild(KeptPage);

  /** The route says `data: { bare: true }` (sign-in). */
  private readonly bareRoute = signal(false);
  /**
   * Without the app frame: bare pages, and everything for a deputy. The frame
   * reads portfolios, jobs and the rest, which a deputy may not (REQ-OPS-ABS-2).
   */
  protected readonly bare = computed(
    () => this.bareRoute() || this.session.me()?.role === 'deputy',
  );
  private readonly cdr = inject(ChangeDetectorRef);
  private readonly app = inject(ApplicationRef);
  /**
   * Pages with `data: { worksOffline: true }` (the assistant) stay in sight
   * offline and show their own offline state. Every other page waits, hidden,
   * behind the offline notice, since its reads would only fail.
   */
  private readonly worksOffline = signal(false);
  protected readonly offline = computed(() => !this.connectivity.online() && !this.worksOffline());
  /**
   * The not-advice line under the page (REQ-QUAL-COMP-1). On unless the route
   * says `data: { disclaimer: false }`, so a new page has it without asking.
   */
  protected readonly disclaimer = signal(true);
  /** The notices and the contact page, in the footer of every page (REQ-OPS-DEP-25). */
  protected readonly legalLinks = LEGAL_LINKS;
  /** The page is being built anew, so every figure on it is read again. */
  protected readonly remounting = signal(false);
  /** Stonks came back, but the page was left as it is: someone worked on it. */
  protected readonly staleFigures = signal(false);
  protected readonly modKey = /Mac|iPhone|iPad/.test(globalThis.navigator?.platform ?? '')
    ? '⌘'
    : 'Ctrl';

  constructor() {
    registerShellCommands();
    this.publishHeaderHeight();
    // ops: keep the halt state in the session rail current
    this.halts.watch(inject(DestroyRef));
    // The idle sign-out, with its warning 2 minutes ahead (REQ-UX-A11Y-9).
    inject(IdleService).watch(inject(DestroyRef));
    // A session ended elsewhere (signed out, disabled) ends this tab within 30 s (REQ-UX-SEC-7).
    inject(SessionPulseService).watch(inject(DestroyRef));
    // Keeps a half-filled form over the end of the session (REQ-ACCT-SESS-13).
    inject(FormKeeperService).watch(inject(DestroyRef));
    // A failed save moves focus to the first failing field (REQ-UX-PAGE-11).
    inject(FormFocusService).watch(inject(DestroyRef));
    // Every action shows that it runs (REQ-UX-PERF-4).
    inject(ActionFeedbackService).watch(inject(DestroyRef));
    // Says within 10 s that Stonks is gone (REQ-QUAL-RES-12), and what is
    // down behind it (REQ-UX-RESIL-8).
    this.connectivity.watch(inject(DestroyRef), () => !this.bare());
    inject(OutagesService).watch(inject(DestroyRef));
    // "Stonks is updating" about a minute before an update (REQ-OPS-CD-30).
    inject(UpdateBannerService).watch(inject(DestroyRef));
    this.refreshAfterLoss();
    // The deepest route's data decides, before its component is created:
    // set once the guards pass (the component chunk still loads after), so
    // a bare page is not built in the framed outlet first and then again.
    this.router.events
      .pipe(
        filter((e): e is GuardsCheckEnd => e instanceof GuardsCheckEnd && e.shouldActivate),
        takeUntilDestroyed(),
      )
      .subscribe((e) => {
        let leaf = e.state.root;
        while (leaf.firstChild) leaf = leaf.firstChild;
        // Only into a bare page: leaving one waits for activation as before,
        // so a page that is still finishing (sign-in) is not cut off early.
        if (this.bare() || !isBare(leaf)) return;
        // Only while no page is mounted (opening the app on /landing). With a
        // framed page up, a new outlet would build that page again before the
        // route changes, and it would read data after sign-out.
        if (this.router.routerState.snapshot.root.firstChild) return;
        this.bareRoute.set(true);
        // Swap the outlet now: the component may load in the same task.
        this.cdr.detectChanges();
      });
    this.router.events
      .pipe(
        filter((e) => e instanceof ActivationEnd && !e.snapshot.firstChild),
        takeUntilDestroyed(),
      )
      .subscribe((e) => {
        const snapshot = (e as ActivationEnd).snapshot;
        this.bareRoute.set(isBare(snapshot));
        this.staleFigures.set(false);
        this.worksOffline.set(snapshot.pathFromRoot.some((r) => r.data['worksOffline'] === true));
        this.disclaimer.set(!snapshot.pathFromRoot.some((r) => r.data['disclaimer'] === false));
      });
    this.router.events
      .pipe(
        filter((e) => e instanceof NavigationEnd),
        skip(1),
        filter(() => !this.inPlace()),
        takeUntilDestroyed(),
      )
      .subscribe(() => {
        afterNextRender(() => this.focusPage(), { injector: this.injector });
      });
  }

  /**
   * Stonks or the network is back after a loss: build the page anew, so no
   * figure from before stays on it. A page someone typed, picked or pressed
   * something on is left alone, wherever the focus is now, and says that its
   * figures may be old, until the next page. The assistant keeps its own state.
   */
  private refreshAfterLoss(): void {
    const doc = inject(DOCUMENT);
    let seen = this.connectivity.restored();
    effect(() => {
      const restored = this.connectivity.restored();
      if (restored === seen) return;
      seen = restored;
      untracked(() => {
        if (this.worksOffline() || this.bare()) return;
        if (this.page()?.hasWork() || isEditing(doc) || doc.querySelector('dialog[open]')) {
          this.staleFigures.set(true);
          return;
        }
        this.remounting.set(true);
        setTimeout(() => this.remounting.set(false));
      });
    });
  }

  protected onKeydown(event: KeyboardEvent): void {
    this.shortcuts.handle(event);
  }

  protected openPalette(): void {
    this.shortcuts.openPalette();
  }

  protected async signOut(): Promise<void> {
    // logout() loads /login afresh, so no user's state outlives the session (UX-07).
    await this.session.logout();
  }

  /**
   * Publishes the pinned header's real height as --header-h on the root, for
   * scroll-padding-top and every sticky top: the bar and rail on wider
   * screens, the bar alone on phones and in low windows (where the rail
   * scrolls away), and the
   * halt band too while it shows (WCAG 2.4.11).
   */
  private publishHeaderHeight(): void {
    const root = globalThis.document?.documentElement;
    if (!root || typeof ResizeObserver === 'undefined') return;
    // The bar alone is pinned on phones and in low windows (_chrome.scss).
    const phone = globalThis.matchMedia?.('(max-width: 767.98px), (max-height: 499.98px)');
    const publish = () => {
      const header = this.chrome()?.nativeElement;
      const bar = this.chromeBar()?.nativeElement;
      const pinned = phone?.matches ? bar : header;
      if (!pinned) {
        root.style.removeProperty('--header-h');
        return;
      }
      root.style.setProperty(
        '--header-h',
        `${Math.round(pinned.getBoundingClientRect().height)}px`,
      );
    };
    const resize = new ResizeObserver(publish);
    phone?.addEventListener?.('change', publish);
    let watched: HTMLElement[] = [];
    inject(DestroyRef).onDestroy(() => {
      resize.disconnect();
      phone?.removeEventListener?.('change', publish);
    });
    afterRenderEffect(() => {
      const next = [this.chrome()?.nativeElement, this.chromeBar()?.nativeElement].filter(
        (el): el is HTMLElement => !!el,
      );
      if (next.length === watched.length && next.every((el, i) => el === watched[i])) return;
      resize.disconnect();
      next.forEach((el) => resize.observe(el));
      watched = next;
      publish();
    });
  }

  /**
   * Fills a new page in before the browser paints it. The router builds the
   * page and leaves its text to the next change detection, which can come a
   * frame later when the router ran inside an animation frame. That frame
   * shows an empty heading, and everything under it then jumps down
   * (REQ-UX-PAGE-8). A microtask still runs before the paint.
   */
  protected renderPage(): void {
    this.page()?.opened();
    queueMicrotask(() => {
      if (!this.app.destroyed) this.app.tick();
    });
  }

  /**
   * True for a page that only wrote a choice into its own address (`queryState`):
   * the reader stays at the sort, the filter or the matches they are on.
   */
  private inPlace(): boolean {
    const now = this.router.currentNavigation();
    const before = now?.previousNavigation?.finalUrl;
    if (!now?.extras.replaceUrl || !now.finalUrl || !before) return false;
    const path = (url: UrlTree) => this.router.serializeUrl(url).split(/[?#]/)[0];
    return path(now.finalUrl) === path(before);
  }

  private focusPage(): void {
    if (this.bare()) return;
    const main = this.main()?.nativeElement;
    if (!main) return;
    const heading = main.querySelector<HTMLElement>('h1');
    (heading ?? main).focus({ preventScroll: false });
  }
}

/** True when the route or one of its parents has `data: { bare: true }`. */
function isBare(snapshot: ActivatedRouteSnapshot): boolean {
  return snapshot.pathFromRoot.some((r) => r.data['bare'] === true);
}
