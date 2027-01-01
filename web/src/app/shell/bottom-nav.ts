import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  computed,
  effect,
  inject,
  viewChild,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { SessionService } from '../core/auth/session.service';
import { PrivacyService } from '../core/privacy/privacy.service';
import { type ThemeMode, ThemeService } from '../core/theme/theme.service';
import { Nav, NavState, ticketWords } from './nav';
import type { TabWorkspace } from './nav-items';
import { msg } from '../core/i18n/translate';
import { TranslatePipe } from '../core/i18n/translate.pipe';

interface Tab {
  path: string;
  label: string;
  icon: string;
  /** Marked for every page of this workspace, not only its own address. */
  workspace?: TabWorkspace;
}

/**
 * The four places a trader opens most on a phone, plus More: Today, Orders
 * (with the tickets that wait, F1), Strategies and Portfolio.
 */
export const BOTTOM_TABS: readonly Tab[] = [
  { path: '/', label: msg('Today'), icon: 'M3 4h14v13H3zM3 8h14M7 2.5v3M13 2.5v3' },
  { path: '/orders', label: msg('Orders'), icon: 'M4 5h12M4 10h12M4 15h7' },
  {
    path: '/strategies',
    label: msg('Strategies'),
    icon: 'M3 14.5 7.5 10l3 3L17 6.5',
    workspace: 'Strategies',
  },
  {
    path: '/insights',
    label: msg('Portfolio'),
    icon: 'M2.5 5h15v11h-15zM2.5 8.5h15M13 12h1.5',
    workspace: 'Portfolio',
  },
];

const THEMES: readonly { value: ThemeMode; label: string }[] = [
  { value: 'system', label: msg('System') },
  { value: 'light', label: msg('Light') },
  { value: 'dark', label: msg('Dark') },
];

/**
 * Phones only: the bottom nav (Today, Orders, Strategies, Portfolio, More)
 * and the More sheet, the one site map on a phone (F25): every workspace as
 * an open group with all its pages, then the account pages, the theme, Hide
 * money amounts and Sign out. Orders opens Approvals while orders wait. 64px plus the safe area, 44px targets, the current
 * place in accent with a 2px top bar. Orders carries the tickets that wait.
 * Entry pages (No access, Not found) mark no tab (F84).
 */
@Component({
  selector: 'app-bottom-nav',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, RouterLink, Nav],
  template: `
    <nav class="bottom-nav" [attr.aria-label]="'Main' | t">
      @for (t of tabs; track t.path) {
        <a
          class="tab"
          [routerLink]="target(t)"
          [attr.aria-current]="activePath() === t.path ? 'page' : null"
        >
          <span class="glyph">
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
              <path [attr.d]="t.icon" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
            @if (t.path === '/orders' && state.waiting(); as n) {
              <b class="tab-badge" aria-hidden="true">{{ n }}</b>
            }
          </span>
          {{ t.label | t }}
          @if (t.path === '/orders' && state.waiting(); as n) {
            <!-- spoken after the label, so the name starts with the visible text -->
            <span class="visually-hidden">, {{ waitingWords(n) }}</span>
          }
        </a>
      }
      <button
        type="button"
        class="tab"
        data-open-nav
        aria-haspopup="dialog"
        aria-controls="more-sheet"
        [attr.aria-expanded]="open()"
        [class.current]="moreCurrent()"
        (click)="show()"
      >
        <span class="glyph">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
            <rect x="3" y="3" width="5.5" height="5.5" rx="1.2" />
            <rect x="11.5" y="3" width="5.5" height="5.5" rx="1.2" />
            <rect x="3" y="11.5" width="5.5" height="5.5" rx="1.2" />
            <rect x="11.5" y="11.5" width="5.5" height="5.5" rx="1.2" />
          </svg>
          @if (state.unread()) {
            <span class="unseen-dot on-more" aria-hidden="true"></span>
          }
        </span>
        {{ 'More' | t }}
        @if (state.unread()) {
          <span class="visually-hidden">{{ '(new updates to read)' | t }}</span>
        }
      </button>
    </nav>

    <!-- Backdrop click closes; Escape (native dialog) and the close button cover keyboards. -->
    <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
    <dialog
      #sheet
      id="more-sheet"
      class="more"
      aria-labelledby="more-title"
      (close)="open.set(false)"
      (click)="onBackdrop($event)"
    >
      <div class="more-head">
        <h2 id="more-title">{{ 'All pages' | t }}</h2>
        <button type="button" class="btn btn-ghost btn-icon" (click)="hide()">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6">
            <path d="M4 4l8 8M12 4l-8 8" />
          </svg>
          <span class="visually-hidden">{{ 'Close' | t }}</span>
        </button>
      </div>
      <div class="more-body">
        <app-nav (navigate)="hide()" />
        @if (session.me()) {
          <section class="account" aria-labelledby="more-account">
            <h3 id="more-account" class="group-title">{{ 'Account' | t }}</h3>
            <ul>
              @for (item of state.accountItems(); track item.path) {
                <li>
                  <a
                    [routerLink]="item.path"
                    [attr.aria-current]="state.isActive(item) ? 'page' : null"
                    (click)="hide()"
                  >
                    <span
                      >{{ item.label | t }}
                      @if (state.dot(item)) {
                        <span class="unseen-dot" aria-hidden="true"></span>
                        <span class="visually-hidden">{{ '(new updates to read)' | t }}</span>
                      }
                    </span>
                  </a>
                </li>
              }
            </ul>
            <div class="theme" role="radiogroup" [attr.aria-label]="'Theme' | t">
              @for (t of themes; track t.value) {
                <button
                  type="button"
                  role="radio"
                  [attr.aria-checked]="theme.mode() === t.value"
                  (click)="theme.setMode(t.value)"
                >
                  {{ t.label | t }}
                </button>
              }
            </div>
            <button
              type="button"
              class="row-button"
              [attr.aria-pressed]="privacy.hidden()"
              (click)="privacy.toggle()"
            >
              {{ 'Hide money amounts' | t }}
              <span class="muted">{{ privacy.hidden() ? ('On' | t) : ('Off' | t) }}</span>
            </button>
            <button type="button" class="row-button" (click)="signOut()">
              {{ 'Sign out' | t }}
            </button>
          </section>
        }
      </div>
    </dialog>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: contents;
    }
    /* While you type in the assistant's composer the keyboard needs the room
       (spec 9.8). The page sets the attribute only on its own route and
       clears it when it leaves (keyboard-viewport.ts). */
    :host-context(html[data-assistant-typing]) .bottom-nav {
      display: none;
    }
    .tab {
      position: relative;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 3px;
      min-height: var(--touch-min);
      padding: 0;
      border: 0;
      background: none;
      color: var(--muted);
      font: inherit;
      font-size: var(--text-2xs);
      font-weight: var(--weight-label);
      text-decoration: none;
      cursor: pointer;
    }
    .glyph {
      position: relative;
      display: grid;
      place-items: center;
    }
    .tab svg {
      width: 22px;
      height: 22px;
    }
    /* A low window: smaller marks, the same words and the full 44px. */
    @include bp.short {
      .tab {
        gap: 1px;
      }
      .tab svg {
        width: 18px;
        height: 18px;
      }
    }
    .tab-badge {
      position: absolute;
      top: -5px;
      left: 14px;
      min-width: 18px;
      padding: 0 5px;
      border: 2px solid var(--raise);
      border-radius: var(--r-pill);
      background: var(--accent);
      color: var(--on-accent);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-weight: var(--weight-semibold);
      font-variant-numeric: tabular-nums;
      line-height: 14px;
      text-align: center;
    }
    .on-more {
      position: absolute;
      top: -2px;
      right: -4px;
      box-shadow: 0 0 0 2px var(--raise);
    }
    .account .unseen-dot {
      margin-left: var(--space-1);
    }
    .tab[aria-current='page'],
    .tab.current {
      color: var(--accent);
    }
    .tab[aria-current='page']::before,
    .tab.current::before {
      content: '';
      position: absolute;
      top: -1px;
      left: 25%;
      right: 25%;
      height: 2px;
      border-radius: 0 0 2px 2px;
      background: var(--accent);
    }
    .more {
      width: 100vw;
      max-width: 100vw;
      height: 100dvh;
      max-height: 100dvh;
      margin: 0;
      padding: 0;
      border: 0;
      background: var(--bg);
      color: var(--ink);
    }
    .more[open] {
      display: flex;
      flex-direction: column;
      animation: page-enter var(--dur-page) var(--ease-out);
    }
    .more::backdrop {
      background: var(--scrim);
    }
    .more-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: calc(var(--space-2) + env(safe-area-inset-top)) var(--space-2) var(--space-2)
        var(--space-4);
      border-bottom: 1px solid var(--rule);
    }
    .more-head h2 {
      font-size: var(--text-section);
    }
    .more-body {
      flex: 1;
      display: grid;
      align-content: start;
      gap: var(--space-6);
      padding: var(--space-5) var(--space-4) calc(var(--space-6) + env(safe-area-inset-bottom));
      overflow-y: auto;
      overscroll-behavior: contain;
    }
    .group-title {
      margin: 0;
      padding: 0 0 var(--space-2);
      border-bottom: 2px solid var(--rule-strong);
      font-size: var(--text-lead);
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li + li {
      border-top: 1px solid var(--rule);
    }
    .account a,
    .row-button {
      display: flex;
      align-items: center;
      justify-content: space-between;
      width: 100%;
      min-height: var(--touch-min);
      padding: 0;
      border: 0;
      background: none;
      color: var(--ink-2);
      font: inherit;
      font-weight: var(--weight-medium);
      text-align: start;
      text-decoration: none;
      cursor: pointer;
    }
    .row-button {
      border-top: 1px solid var(--rule);
    }
    .account a[aria-current='page'] {
      color: var(--accent);
    }
    .theme {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      margin: var(--space-3) 0;
      padding: 3px;
      border-radius: var(--r-ctl);
      background: var(--sunk);
    }
    .theme button {
      min-height: var(--touch-min);
      border: 1px solid transparent;
      border-radius: var(--r-tag);
      background: none;
      color: var(--ink-2);
      font-weight: var(--weight-label);
    }
    .theme button[aria-checked='true'] {
      border-color: var(--accent-line);
      background: var(--raise);
      color: var(--accent);
    }
    @include bp.from-tablet {
      .more {
        display: none;
      }
    }
  `,
})
export class BottomNav {
  protected readonly state = inject(NavState);
  protected readonly session = inject(SessionService);
  protected readonly theme = inject(ThemeService);
  protected readonly privacy = inject(PrivacyService);
  private readonly sheet = viewChild.required<ElementRef<HTMLDialogElement>>('sheet');
  protected readonly tabs = BOTTOM_TABS;
  protected readonly themes = THEMES;
  /** Shared with the workspace button, which opens this sheet on a phone (F25). */
  protected readonly open = this.state.moreOpen;

  /** The bottom tab that holds the page on screen, or null. */
  protected readonly activePath = computed(() => {
    const item = this.state.activeItem();
    if (!item) return null;
    const hit = BOTTOM_TABS.find((t) =>
      t.workspace ? item.workspace === t.workspace : item.path === t.path,
    );
    return hit?.path ?? null;
  });

  /** More is marked for a known page no tab holds (Markets, Journal, System, Account). */
  protected readonly moreCurrent = computed(() => !!this.state.activeItem() && !this.activePath());

  /**
   * Where a tab goes. Orders goes where its badge points: Approvals while
   * orders wait, the Orders list otherwise. Badge and target read the same
   * count, so the tab never opens an empty Approvals (ux-ease, Navigation).
   */
  protected target(t: Tab): string {
    return t.path === '/orders' && this.state.waiting() > 0 ? '/orders/approvals' : t.path;
  }

  /** "3 tickets waiting", read after "Orders" while tickets wait. */
  protected readonly waitingWords = ticketWords;

  constructor() {
    // The sheet is phone only: if the screen grows past it (a large phone
    // turned to landscape), close the modal so the page behind is not left
    // inert under an invisible dialog.
    const wide = globalThis.matchMedia?.('(min-width: 768px)');
    const onWide = (e: MediaQueryListEvent) => {
      if (e.matches) this.hide();
    };
    wide?.addEventListener?.('change', onWide);
    inject(DestroyRef).onDestroy(() => wide?.removeEventListener?.('change', onWide));
    // Open and close the dialog as the shared state says, whoever asked.
    effect(() => {
      const el = this.sheet().nativeElement;
      if (this.open()) {
        if (!el.open) el.showModal?.();
      } else if (el.open) {
        el.close();
      }
    });
  }

  show(): void {
    this.open.set(true);
  }

  hide(): void {
    this.open.set(false);
  }

  protected onBackdrop(event: MouseEvent): void {
    if (event.target === this.sheet().nativeElement) this.hide();
  }

  protected async signOut(): Promise<void> {
    this.hide();
    // logout() loads /login afresh, so no user's state outlives the session (UX-07).
    await this.session.logout();
  }
}
