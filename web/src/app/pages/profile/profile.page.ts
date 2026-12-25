import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { AuthService } from '../../api/auth.service';
import type { ApiScope, Role, TokenView, ToolsetView } from '../../api/models';
import { TelegramService } from '../../api/telegram.service';
import { PASSWORD_MAX, PASSWORD_MIN, sameAs } from '../../core/auth/passwords';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDate } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { OneTimeSecret } from '../../shared/ui/one-time-secret';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { ProfileAccess } from './profile-access';
import { ProfileDisplay } from './profile-display';
import { ProfileMfaRecovery } from './profile-mfa-recovery';
import { ProfilePasskeys } from './profile-passkeys';
import { ProfileSecurityHistory } from './profile-security-history';
import { ProfileSessions } from './profile-sessions';
import { TokenUses } from './token-uses';
import { YourData } from './your-data';

/** What a token may hold. `stop` belongs to a deputy's browser session only. */
type TokenScope = Exclude<ApiScope, 'stop'>;

interface ScopeOption {
  value: TokenScope;
  label: string;
  help: string;
  /** The roles that may hold it (the server's `ROLE_SCOPES`). */
  roles: readonly Role[];
}

const TRADERS: readonly Role[] = ['trader', 'admin'];
const ADMINS: readonly Role[] = ['admin'];

const SCOPES: readonly ScopeOption[] = [
  {
    value: 'read',
    label: msg('Read'),
    help: msg('See your portfolio, strategies and data.'),
    roles: ['viewer', 'trader', 'admin'],
  },
  {
    value: 'paper',
    label: msg('Paper'),
    help: msg('Open paper portfolios and follow strategies on paper. No money moves.'),
    roles: ['viewer', 'trader', 'admin'],
  },
  {
    value: 'trade',
    label: msg('Trade'),
    help: msg('Change modes and place orders. Asks for a code.'),
    roles: TRADERS,
  },
  { value: 'lab', label: msg('Lab'), help: msg('Run backtests and lab jobs.'), roles: TRADERS },
  {
    value: 'admin',
    label: msg('Admin'),
    help: msg('Admin actions. Asks for a code.'),
    roles: ADMINS,
  },
  {
    value: 'lab_worker',
    label: msg('Lab worker'),
    help: msg('For a lab worker on another machine, alone. Asks for a code.'),
    roles: ADMINS,
  },
  {
    value: 'deploy_agent',
    label: msg('Deployer'),
    help: msg('For the deployer on the home PC, alone: update notices. Asks for a code.'),
    roles: ADMINS,
  },
  {
    value: 'status_probe',
    label: msg('Status page'),
    help: msg('For the public status page, alone. Reads health only.'),
    roles: ADMINS,
  },
];

/** The scopes shown up front; the rest fold under More permissions (F44). */
const MAIN_SCOPES: readonly TokenScope[] = ['read', 'paper', 'trade'];

/** Every token ends within a year (REQ-API-AUTH-9): a year by default, never "Never". */
const EXPIRY: readonly { days: number; label: string }[] = [
  { days: 30, label: msg('30 days') },
  { days: 90, label: msg('90 days') },
  { days: 365, label: msg('1 year') },
];

const ROLE_LABELS: Record<string, string> = {
  viewer: msg('Viewer'),
  trader: msg('Trader'),
  admin: msg('Admin'),
  deputy: msg('Deputy'),
};

/**
 * Your account: password, recovery codes and API tokens. Sensitive changes
 * ask for a fresh code (the session interceptor opens the prompt when the
 * API asks for it). New secrets are shown once.
 */
@Component({
  selector: 'app-profile-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    ProfileMfaRecovery,
    GuardedSection,
    ProfilePasskeys,
    RouterLink,
    ReactiveFormsModule,
    PageHeader,
    OneTimeSecret,
    StatusPill,
    LoadingState,
    EmptyState,
    ErrorState,
    ProfileAccess,
    ProfileDisplay,
    ProfileSessions,
    ProfileSecurityHistory,
    TokenUses,
    YourData,
    TranslatePipe,
  ],
  templateUrl: './profile.page.html',
  styleUrl: './profile.page.scss',
})
export class ProfilePage {
  private readonly authApi = inject(AuthService);
  private readonly telegram = inject(TelegramService);
  protected readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly fb = inject(NonNullableFormBuilder);

  protected readonly passwordMin = PASSWORD_MIN;
  protected readonly expiry = EXPIRY;
  protected readonly me = this.session.me;
  protected readonly viaSession = this.session.viaSession;
  protected readonly roleLabel = computed(() => t(ROLE_LABELS[this.me()?.role ?? ''] ?? 'Unknown'));
  /** Two letters for the avatar squircle. */
  protected readonly initials = computed(() => {
    const name = this.me()?.display_name?.trim() ?? '';
    const parts = name.split(/\s+/).filter(Boolean);
    const letters = parts.length > 1 ? parts[0][0] + parts.at(-1)![0] : name.slice(0, 2);
    return letters.toUpperCase() || '?';
  });
  /** One sentence from the account: who, and how well the sign-in is guarded. */
  protected readonly standfirst = computed(() => {
    const m = this.me();
    if (!m) return t('Your account, security, display and API tokens.');
    const guard = m.mfa_enrolled ? t('Authenticator set up') : t('Authenticator not set up');
    if (!this.tokens.hasValue())
      return `${m.display_name}, ${this.roleLabel().toLowerCase()}. ${guard}.`;
    const n = this.activeTokens().length;
    const tokens =
      n === 0 ? t('no API tokens') : n === 1 ? t('1 API token') : t('{n} API tokens', { n });
    return `${m.display_name}, ${this.roleLabel().toLowerCase()}. ${guard}, ${tokens}.`;
  });

  // Section list ----------------------------------------------------------------
  /** A viewer, or someone who asked to trade (REQ-UX-ROLE-10). */
  protected readonly showAccess = computed(() => {
    const me = this.me();
    return !!me && (me.role === 'viewer' || !!me.access_request);
  });
  protected readonly sections = computed(() => [
    { id: 'account', label: msg('Account') },
    ...(this.showAccess() ? [{ id: 'access', label: msg('Trader access') }] : []),
    ...(this.me() ? [{ id: 'security', label: msg('Security') }] : []),
    // Browser sessions only: a token cannot list or end them (REQ-UX-SEC-3).
    ...(this.me() && this.viaSession() ? [{ id: 'sessions', label: msg('Devices') }] : []),
    { id: 'display', label: msg('Display') },
    { id: 'tokens', label: msg('API tokens') },
    // Export and deletion are browser-session actions with a fresh code (open sign-up, 5.11).
    ...(this.me() && this.viaSession() ? [{ id: 'data', label: msg('Your data') }] : []),
  ]);
  /** The section in view, marked in the list. */
  protected readonly active = signal('account');
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  constructor() {
    const destroyRef = inject(DestroyRef);
    afterNextRender(() => {
      if (typeof IntersectionObserver === 'undefined') return;
      // The section whose top crossed the upper third of the screen is the one in view.
      const observer = new IntersectionObserver(
        (entries) => {
          const seen = entries.filter((e) => e.isIntersecting).map((e) => e.target.id);
          if (seen.length) this.active.set(seen[0]);
        },
        { rootMargin: '-20% 0px -70% 0px' },
      );
      for (const s of this.sections()) {
        const el = this.host.nativeElement.querySelector(`#${s.id}`);
        if (el) observer.observe(el);
      }
      destroyRef.onDestroy(() => observer.disconnect());
    });
  }

  /** Scroll to a section and move focus to its heading. */
  protected jump(event: Event, id: string): void {
    event.preventDefault();
    const target = this.host.nativeElement.querySelector<HTMLElement>(`#${id}`);
    if (!target) return;
    this.active.set(id);
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    target.scrollIntoView({ behavior: still ? 'auto' : 'smooth', block: 'start' });
    const heading = target.querySelector<HTMLElement>('h2');
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  }
  /** Only the scopes the server lets this role put on a token. */
  protected readonly scopes = computed(() => {
    const role = this.session.role();
    return SCOPES.filter((s) => role !== null && s.roles.includes(role));
  });
  /** Read, Paper and Trade, shown up front (F44). */
  protected readonly mainScopes = computed(() =>
    this.scopes().filter((s) => MAIN_SCOPES.includes(s.value)),
  );
  /** Lab, and for admins Admin and Lab worker, under More permissions (F44). */
  protected readonly moreScopes = computed(() =>
    this.scopes().filter((s) => !MAIN_SCOPES.includes(s.value)),
  );

  /** The password and token forms open from a secondary button (F48). */
  protected readonly passwordOpen = signal(false);
  protected readonly tokenOpen = signal(false);

  protected closePassword(): void {
    this.passwordForm.reset();
    this.passwordOpen.set(false);
  }

  // Name (REQ-ACCT-ID-10) -------------------------------------------------------
  protected readonly nameOpen = signal(false);
  protected readonly savingName = signal(false);
  protected readonly nameForm = this.fb.group({
    name: ['', [Validators.required, Validators.maxLength(100), Validators.pattern(/\S/)]],
  });

  protected openName(): void {
    this.nameForm.reset({ name: this.me()?.display_name ?? '' });
    this.nameOpen.set(true);
  }

  protected nameInvalid(): boolean {
    const c = this.nameForm.controls.name;
    return c.touched && c.invalid;
  }

  protected async saveName(): Promise<void> {
    if (this.nameForm.invalid) {
      this.nameForm.markAllAsTouched();
      return;
    }
    this.savingName.set(true);
    try {
      await this.authApi.updateMe(this.nameForm.getRawValue().name.trim());
      await this.session.load(true);
      this.nameOpen.set(false);
      this.toasts.success(t('Name saved.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.savingName.set(false);
    }
  }

  // Password ------------------------------------------------------------------
  protected readonly passwordForm = this.fb.group(
    {
      current: ['', [Validators.required]],
      next: [
        '',
        [
          Validators.required,
          Validators.minLength(PASSWORD_MIN),
          Validators.maxLength(PASSWORD_MAX),
        ],
      ],
      repeat: ['', [Validators.required]],
    },
    { validators: sameAs('next', 'repeat') },
  );

  // Which password field shows an error, for aria-invalid and aria-describedby (UX-61).
  protected currentInvalid(): boolean {
    const c = this.passwordForm.controls.current;
    return c.touched && c.invalid;
  }

  protected nextInvalid(): boolean {
    const c = this.passwordForm.controls.next;
    return c.touched && c.invalid;
  }

  protected repeatInvalid(): boolean {
    return this.passwordForm.controls.repeat.touched && this.passwordForm.hasError('mismatch');
  }

  protected readonly savingPassword = signal(false);

  // Recovery codes --------------------------------------------------------------
  protected readonly newCodes = signal<string[] | null>(null);
  protected readonly makingCodes = signal(false);

  // Tokens ------------------------------------------------------------------------
  /** Keyed on the user id, so a step-up (which refreshes `me`) does not reload. */
  private readonly userId = computed(() => this.me()?.user_id);
  protected readonly tokens = resource({
    params: () => this.userId(),
    loader: () => this.authApi.tokens(),
  });
  protected readonly activeTokens = computed(() =>
    this.tokens.hasValue() ? this.tokens.value().filter((t) => !t.revoked_at) : [],
  );
  protected readonly tokenForm = this.fb.group({
    name: ['', [Validators.required, Validators.maxLength(100)]],
    read: [true],
    paper: [false],
    trade: [false],
    lab: [false],
    admin: [false],
    lab_worker: [false],
    deploy_agent: [false],
    status_probe: [false],
    expires: ['365'],
  });
  /** MCP tool groups a token can be limited to (roadmap 23.8), read on first open. */
  protected readonly toolsetOptions = signal<ToolsetView[] | null>(null);
  protected readonly pickedToolsets = signal<string[]>([]);
  private loadingToolsets = false;
  protected readonly createdToken = signal<string | null>(null);
  protected readonly creatingToken = signal(false);
  /** The token whose last uses are open (REQ-API-AUTH-20). */
  protected readonly usesOf = signal<string | null>(null);
  protected readonly revoking = signal<string | null>(null);

  protected async changePassword(): Promise<void> {
    if (this.passwordForm.invalid) {
      this.passwordForm.markAllAsTouched();
      return;
    }
    const { current, next } = this.passwordForm.getRawValue();
    this.savingPassword.set(true);
    try {
      await this.authApi.changePassword({ current_password: current, new_password: next });
      this.passwordForm.reset();
      this.passwordOpen.set(false);
      this.toasts.success(t('Password changed. Your other devices are signed out.'));
    } catch {
      // The error interceptor already showed the API's message.
      return;
    } finally {
      this.savingPassword.set(false);
    }
    await this.offerToEndAccess();
  }

  /**
   * API tokens and a linked Telegram chat outlive a password change, so
   * offer to end them too (REQ-ACCT-AUTH-11). Says nothing without any.
   */
  private async offerToEndAccess(): Promise<void> {
    const [tokens, chat] = await Promise.all([
      this.authApi.tokens().catch(() => null),
      this.telegram.status().catch(() => null),
    ]);
    const now = Date.now();
    // A list that could not be read does not hide the offer.
    const working = tokens?.filter(
      (token) => !token.revoked_at && !(token.expires_at && Date.parse(token.expires_at) <= now),
    ).length;
    const telegram = chat?.linked === true;
    if (working === 0 && !telegram) return;
    const hasTokens = working !== 0;
    const ok = await this.confirm.confirm({
      title: t('End your other access too?'),
      message: t(
        'Some of it keeps working after a password change. End it if someone else may have used your account.',
      ),
      points: [
        ...(hasTokens
          ? [t('Every API token stops working. Scripts and apps that use one need a new one.')]
          : []),
        ...(telegram ? [t('Your Telegram chat is unlinked. You can link it again.')] : []),
      ],
      confirmLabel: t('End it'),
      cancelLabel: t('Keep it'),
      tone: 'danger',
    });
    if (!ok) return;
    try {
      await this.authApi.endOtherAccess({ api_tokens: hasTokens, telegram });
      this.tokens.reload();
      this.toasts.success(
        hasTokens && telegram
          ? t('Your API tokens stopped working and Telegram is unlinked.')
          : telegram
            ? t('Telegram is unlinked.')
            : t('Your API tokens stopped working.'),
      );
    } catch {
      // The error interceptor already showed the API's message.
    }
  }

  protected async makeRecoveryCodes(): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Make new recovery codes?'),
      message: t('Your old codes stop working. The new ones are shown once.'),
      confirmLabel: t('Make new codes'),
    });
    if (!ok) return;
    this.makingCodes.set(true);
    try {
      const { recovery_codes } = await this.authApi.regenerateRecoveryCodes();
      this.newCodes.set(recovery_codes);
      this.toasts.success(t('New recovery codes made. Save them now.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.makingCodes.set(false);
    }
  }

  protected async loadToolsets(open: boolean): Promise<void> {
    if (!open || this.toolsetOptions() !== null || this.loadingToolsets) return;
    this.loadingToolsets = true;
    try {
      this.toolsetOptions.set(await this.authApi.toolsets());
    } catch {
      this.toolsetOptions.set([]);
    } finally {
      this.loadingToolsets = false;
    }
  }

  /** The group's label: the API sends "Label: one plain sentence." (AO-02). */
  protected toolsetLabel(g: ToolsetView): string {
    const i = g.about.indexOf(': ');
    return i > 0 ? g.about.slice(0, i) : g.name;
  }

  protected toolsetSentence(g: ToolsetView): string {
    const i = g.about.indexOf(': ');
    return i > 0 ? g.about.slice(i + 2) : g.about;
  }

  protected pickToolset(name: string, checked: boolean): void {
    this.pickedToolsets.update((names) =>
      checked ? [...new Set([...names, name])] : names.filter((n) => n !== name),
    );
  }

  protected async createToken(): Promise<void> {
    const v = this.tokenForm.getRawValue();
    const scopes = this.scopes()
      .map((s) => s.value)
      .filter((s) => v[s]);
    if (this.tokenForm.invalid || scopes.length === 0) {
      this.tokenForm.markAllAsTouched();
      return;
    }
    this.creatingToken.set(true);
    try {
      const created = await this.authApi.createToken({
        name: v.name.trim(),
        scopes,
        expires_in_days: Number(v.expires),
        toolsets: this.pickedToolsets().length ? this.pickedToolsets() : null,
      });
      this.pickedToolsets.set([]);
      this.createdToken.set(created.token);
      this.tokenForm.reset();
      this.tokenOpen.set(false);
      this.tokens.reload();
      this.toasts.success(t('Token "{name}" created. Copy it now.', { name: created.info.name }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.creatingToken.set(false);
    }
  }

  protected async revoke(token: TokenView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Revoke "{name}"?', { name: token.name }),
      message: t('Scripts and tools using this token stop working at once.'),
      confirmLabel: t('Revoke token'),
      tone: 'danger',
    });
    if (!ok) return;
    this.revoking.set(token.id);
    try {
      await this.authApi.revokeToken(token.id);
      this.tokens.reload();
      this.toasts.success(t('Revoked "{name}".', { name: token.name }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.revoking.set(null);
    }
  }

  /** Signs out and reloads on the sign-in page (UX-07). */
  protected async signOut(): Promise<void> {
    await this.session.logout();
  }

  protected scopeLabel(token: TokenView): string {
    return token.scopes
      .map((s) => {
        const label = SCOPES.find((o) => o.value === s)?.label;
        return label ? t(label) : s;
      })
      .join(', ');
  }

  protected tokenDates(token: TokenView): string {
    const parts = [t('Made {date}', { date: formatDate(token.created_at) })];
    parts.push(
      token.last_used_at
        ? t('used {date}', { date: formatDate(token.last_used_at) })
        : t('never used'),
    );
    parts.push(
      token.expires_at
        ? t('ends {date}', { date: formatDate(token.expires_at) })
        : t('no end date'),
    );
    return parts.join(', ');
  }

  protected tokenError(): string | null {
    const f = this.tokenForm;
    if (!f.touched) return null;
    if (f.controls.name.invalid) return t('Give the token a name.');
    if (!this.scopes().some((s) => f.controls[s.value].value)) return t('Pick at least one scope.');
    return null;
  }
}
