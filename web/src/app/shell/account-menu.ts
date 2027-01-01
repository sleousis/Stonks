import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  output,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import { HealthService } from '../api/health.service';
import type { Role } from '../api/models';
import { SessionService } from '../core/auth/session.service';
import { PrivacyService } from '../core/privacy/privacy.service';
import { type ThemeMode, ThemeService } from '../core/theme/theme.service';
import { NavState } from './nav';
import { NAV_ITEMS, type NavItem, navItemVisible, navViewer } from './nav-items';
import { LANGUAGES } from '../core/i18n/language';
import { LanguageService } from '../core/i18n/language.service';
import { msg, t } from '../core/i18n/translate';
import { TranslatePipe } from '../core/i18n/translate.pipe';

const ROLE_LABEL: Readonly<Record<Role, string>> = {
  viewer: msg('Viewer'),
  trader: msg('Trader'),
  admin: msg('Admin'),
  deputy: msg('Deputy'),
};

/**
 * A viewer reads what the role means, so a hidden action is never a
 * surprise (REQ-UX-ROLE-7, docs/design/vocabulary.md Roles).
 */
const VIEWER_LINE = msg('Viewer: sees everything, changes nothing.');

/**
 * The account menu's pages, in order. Account has no tab row: this menu is
 * its only home (and the More sheet on a phone).
 */
const MENU_PATHS = [
  '/profile',
  '/notifications',
  '/notifications/price-alerts',
  '/whats-new',
  '/welcome',
  '/help/glossary',
];

const THEMES: readonly { value: ThemeMode; label: string }[] = [
  { value: 'system', label: msg('System') },
  { value: 'light', label: msg('Light') },
  { value: 'dark', label: msg('Dark') },
];

/** "AA" from "Ada Admin", "A" from "Ann". */
export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const letters =
    parts.length > 1 ? parts[0][0] + parts[parts.length - 1][0] : (parts[0] ?? '?')[0];
  return letters.toUpperCase();
}

/**
 * The avatar at the right of the chrome bar and its 280px sheet (UX-10):
 * the name and role, Profile, Notifications, What's new, Get set up, Help, the theme
 * (System, Light, Dark), the language (English, Ελληνικά: one press switches
 * the console in place), Hide money amounts and Sign out.
 * Escape and a click outside close it.
 */
@Component({
  selector: 'app-account-menu',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  host: {
    '(document:click)': 'onDocumentClick($event)',
    '(keydown.escape)': 'close(true)',
    '(focusout)': 'onFocusOut($event)',
  },
  template: `
    @if (session.me(); as me) {
      <button
        type="button"
        class="chrome-icon avatar-button"
        data-account-button
        aria-haspopup="dialog"
        aria-controls="account-menu"
        [attr.aria-expanded]="open()"
        (click)="toggle()"
      >
        <!-- The name is hidden text, not aria-label, so it never mismatches the
             visible initials (axe label-content-name-mismatch). -->
        <span class="avatar" aria-hidden="true">{{ letters() }}</span>
        @if (nav.unread()) {
          <span class="unseen-dot on-avatar" aria-hidden="true"></span>
        }
        <span class="visually-hidden"
          >{{ me.display_name }}, {{ role() }}. {{ 'Account menu' | t }}
          @if (nav.unread()) {
            {{ '(new updates to read)' | t }}
          }
        </span>
      </button>
      @if (open()) {
        <div
          id="account-menu"
          class="chrome-sheet account"
          role="dialog"
          [attr.aria-label]="'Account' | t"
        >
          <p class="who">
            <span class="who-name">{{ me.display_name }}</span>
            <span class="who-role">{{ roleLine() | t }}</span>
          </p>
          <ul [attr.aria-label]="'Account' | t">
            @for (item of items(); track item.path) {
              <li>
                <a [routerLink]="item.path" (click)="close(); navigate.emit()">
                  <span
                    >{{ item.label | t }}
                    @if (nav.dot(item)) {
                      <span class="unseen-dot" aria-hidden="true"></span>
                      <span class="visually-hidden">{{ '(new updates to read)' | t }}</span>
                    }
                  </span>
                  @if (item.key) {
                    <kbd aria-hidden="true">g {{ item.key }}</kbd>
                  }
                </a>
              </li>
            }
          </ul>
          @if (statusUrl(); as url) {
            <a
              class="row-button status-link"
              [href]="url"
              target="_blank"
              rel="noopener noreferrer"
            >
              {{ 'Platform status' | t }}
              <span class="state">{{ 'New tab' | t }}</span>
            </a>
          }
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
          <!-- Each language named in its own words and its own lang, so anyone
               finds theirs and a screen reader says it right. -->
          <div class="theme language" role="radiogroup" [attr.aria-label]="'Language' | t">
            @for (l of languages; track l.value) {
              <button
                type="button"
                role="radio"
                [attr.lang]="l.value"
                [attr.aria-checked]="language.language() === l.value"
                (click)="language.set(l.value)"
              >
                {{ l.label }}
              </button>
            }
          </div>
          <button
            type="button"
            class="row-button"
            aria-keyshortcuts="h Alt+Shift+H"
            [attr.aria-pressed]="privacy.hidden()"
            (click)="privacy.toggle()"
          >
            {{ 'Hide money amounts' | t }}
            <span class="state">{{ privacy.hidden() ? ('On' | t) : ('Off' | t) }}</span>
          </button>
          <button type="button" class="row-button sign-out" (click)="close(); signOut.emit()">
            {{ 'Sign out' | t }}
          </button>
        </div>
      }
    } @else {
      <a routerLink="/login" class="signed-out" (click)="navigate.emit()">{{
        'Read-only. Sign in' | t
      }}</a>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: contents;
    }
    .avatar-button {
      position: relative;
      margin-left: var(--space-1);
    }
    .on-avatar {
      position: absolute;
      top: 4px;
      right: 4px;
      box-shadow: 0 0 0 2px var(--chrome);
      background: var(--chrome-accent);
    }
    a .unseen-dot {
      margin-left: var(--space-1);
    }
    .account {
      right: calc(var(--gutter) - 8px);
      display: grid;
      gap: var(--space-1);
      width: 280px;
      max-width: calc(100vw - 16px);
      transform-origin: top right;
    }
    .who {
      display: grid;
      padding: var(--space-2) var(--space-2) var(--space-3);
      border-bottom: 1px solid var(--rule);
      line-height: var(--leading-tight);
    }
    .who-name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-weight: var(--weight-semibold);
    }
    .who-role {
      margin-top: 2px;
      color: var(--muted);
      font-size: var(--text-sm);
    }
    ul {
      display: grid;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    a,
    .row-button {
      display: flex;
      align-items: center;
      justify-content: space-between;
      width: 100%;
      min-height: 36px;
      padding: 0 var(--space-2);
      border: 0;
      border-radius: var(--r-ctl);
      background: none;
      color: var(--ink-2);
      font: inherit;
      font-size: var(--text-md);
      font-weight: var(--weight-medium);
      text-align: start;
      text-decoration: none;
      cursor: pointer;
    }
    a:hover,
    .status-link {
      text-decoration: none;
    }
    .row-button:hover {
      background: var(--sunk);
      color: var(--ink);
    }
    .state {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .sign-out {
      border-top: 1px solid var(--rule);
      border-radius: 0 0 var(--r-ctl) var(--r-ctl);
    }
    kbd {
      opacity: 0;
    }
    a:hover kbd,
    a:focus-visible kbd {
      opacity: 1;
    }
    .theme {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      margin: var(--space-1) 0;
      padding: 3px;
      border-radius: var(--r-ctl);
      background: var(--sunk);
    }
    .language {
      grid-template-columns: repeat(2, minmax(0, 1fr));
      margin-top: 0;
    }
    .theme button {
      min-height: 30px;
      border: 1px solid transparent;
      border-radius: var(--r-tag);
      background: none;
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-label);
      cursor: pointer;
    }
    .theme button[aria-checked='true'] {
      border-color: var(--accent-line);
      background: var(--raise);
      color: var(--accent);
    }
    .signed-out {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
      padding: 0 var(--space-2);
      color: var(--chrome-ink);
      font-size: var(--text-sm);
      white-space: nowrap;
    }
    @include bp.phone {
      .account {
        position: fixed;
        top: calc(var(--chrome-phone-h) + env(safe-area-inset-top));
        right: 8px;
      }
      a,
      .row-button,
      .theme button {
        min-height: var(--touch-min);
      }
      kbd {
        display: none;
      }
      .signed-out {
        max-width: 7rem;
        white-space: normal;
        line-height: 1.2;
      }
    }
    @include bp.coarse {
      a,
      .row-button,
      .theme button {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class AccountMenu {
  /** A link was followed. */
  readonly navigate = output<void>();
  readonly signOut = output<void>();

  protected readonly session = inject(SessionService);
  protected readonly theme = inject(ThemeService);
  protected readonly privacy = inject(PrivacyService);
  protected readonly language = inject(LanguageService);
  protected readonly languages = LANGUAGES;
  protected readonly nav = inject(NavState);
  private readonly viewer = navViewer(this.session);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly health = inject(HealthService);
  protected readonly themes = THEMES;
  protected readonly open = signal(false);
  /** The public status page (`[status_board] page_url`), read on first open. */
  protected readonly statusUrl = signal<string | null>(null);
  private statusAsked = false;

  protected readonly role = computed(() => {
    const me = this.session.me();
    if (!me) return '';
    const role = t(ROLE_LABEL[me.role]);
    return me.via === 'session' ? role : t('{role}, API token', { role });
  });

  /** The line under the name: a viewer reads what the role means. */
  protected readonly roleLine = computed(() =>
    this.session.me()?.role === 'viewer' && this.session.me()?.via === 'session'
      ? VIEWER_LINE
      : this.role(),
  );

  protected readonly letters = computed(() => initials(this.session.me()?.display_name ?? '?'));

  protected readonly items = computed(() =>
    MENU_PATHS.map((path) => NAV_ITEMS.find((i) => i.path === path)).filter(
      (i): i is NavItem => !!i && navItemVisible(i, this.viewer),
    ),
  );

  protected toggle(): void {
    if (this.open()) {
      this.close();
      return;
    }
    this.open.set(true);
    this.loadStatusUrl();
    afterNextRender(
      () => this.host.nativeElement.querySelector<HTMLElement>('.account a')?.focus(),
      { injector: this.injector },
    );
  }

  close(returnFocus = false): void {
    if (!this.open()) return;
    this.open.set(false);
    if (returnFocus) this.host.nativeElement.querySelector<HTMLElement>('.avatar-button')?.focus();
  }

  private loadStatusUrl(): void {
    if (this.statusAsked) return;
    this.statusAsked = true;
    this.health.statusPage().then(
      (page) => this.statusUrl.set(page.url ?? null),
      () => this.statusUrl.set(null), // no link is fine: the menu works without it
    );
  }

  /** Tab past the last item: an open sheet would cover what has the focus now. */
  protected onFocusOut(event: FocusEvent): void {
    const to = event.relatedTarget as Node | null;
    if (to && !this.host.nativeElement.contains(to)) this.close();
  }

  protected onDocumentClick(event: MouseEvent): void {
    if (this.open() && !this.host.nativeElement.contains(event.target as Node)) this.close();
  }
}
