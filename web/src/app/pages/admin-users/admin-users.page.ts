import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import type { Role, UserView } from '../../api/models';
import { UsersService } from '../../api/users.service';
import { PASSWORD_MAX, PASSWORD_MIN, generatePassword } from '../../core/auth/passwords';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatAgoFull, formatDate } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type ToastAction, ToastService } from '../../core/notify/toast.service';
import { CopyButton } from '../../shared/ui/copy-button';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { type DetailGroup, DetailGroups, RowDetail } from '../../shared/ui/data-table/row-detail';
import { PageHeader } from '../../shared/ui/page-header';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { Sheet } from '../../shared/ui/sheet';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { PendingSignups } from '../../shell/pending-signups';
import { SignupsView } from './signups-view';

/** The roles, each with its line from docs/design/vocabulary.md (Roles). */
export const ROLES: readonly { value: Role; label: string; help: string }[] = [
  {
    value: 'viewer',
    label: msg('Viewer'),
    help: msg('Sees everything and runs paper portfolios. No real money.'),
  },
  {
    value: 'trader',
    label: msg('Trader'),
    help: msg('Follows strategies and approves orders on their own portfolios.'),
  },
  { value: 'admin', label: msg('Admin'), help: msg('Everything, including people and settings.') },
];

/** "2 traders" for the standfirst, one and many per role. */
const ROLE_COUNTS: Readonly<Record<Role, readonly [string, string]>> = {
  viewer: [msg('1 viewer'), msg('{n} viewers')],
  trader: [msg('1 trader'), msg('{n} traders')],
  admin: [msg('1 admin'), msg('{n} admins')],
};

/** The role-change question, per role. */
const MAKE_ROLE: Readonly<Record<Role, string>> = {
  viewer: msg('Make {name} a viewer?'),
  trader: msg('Make {name} a trader?'),
  admin: msg('Make {name} an admin?'),
};

/** The shortest reason the audit log keeps for a real-money grant. */
export const MIN_GRANT_REASON = 5;

/** "sees everything, changes nothing.": the help as it reads after "Viewer: ". */
export function roleLine(help: string): string {
  return help.charAt(0).toLowerCase() + help.slice(1);
}

/**
 * Admins: the people with an account. Identity, role and status only, never
 * holdings. Every change asks for a fresh code (the API says when). Guards
 * follow the blast radius (F92): making someone an admin is red and asks for
 * the code first, disabling says what pauses, a password reset needs no
 * typed email. A role change or a disable can be undone from its toast.
 */
@Component({
  selector: 'app-admin-users-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    ReactiveFormsModule,
    RouterLink,
    PageHeader,
    StatusPill,
    LoadingState,
    EmptyState,
    ErrorState,
    Sheet,
    CopyButton,
    PageTabs,
    SignupsView,
    DataTable,
    TableCell,
    RowDetail,
    DetailGroups,
    TranslatePipe,
  ],
  templateUrl: './admin-users.page.html',
  styleUrl: './admin-users.page.scss',
})
export class AdminUsersPage {
  private readonly api = inject(UsersService);
  private readonly session = inject(SessionService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly fb = inject(NonNullableFormBuilder);
  private readonly stepUp = inject(StepUpService);

  /** `?add=1` (Add person in the command palette) opens the form. */
  readonly add = input<string | undefined>();
  /** `?view=signups` opens New sign-ups (the nav count and the palette link there). */
  readonly view = input<string | undefined>();

  private readonly router = inject(Router);
  private readonly pending = inject(PendingSignups);
  /** Everyone, or the self-service accounts with those waiting on top (open sign-up, 5.12). */
  protected readonly tab = linkedSignal<string>(() =>
    this.view() === 'signups' ? 'signups' : 'everyone',
  );
  protected readonly tabs = computed<PageTab[]>(() => [
    { id: 'everyone', label: msg('Everyone') },
    { id: 'signups', label: msg('New sign-ups'), badge: this.pending.count() },
  ]);

  /** Keep the address in step, so a reload or a shared link opens the same view. */
  protected pick(id: string | null): void {
    if (!id) return;
    this.tab.set(id);
    void this.router.navigate([], {
      queryParams: { view: id === 'signups' ? 'signups' : null },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }

  protected readonly roles = ROLES;
  protected readonly passwordMin = PASSWORD_MIN;
  protected readonly users = resource({ loader: () => this.api.list() });
  protected readonly sorted = computed(() =>
    this.users.hasValue()
      ? [...this.users.value()].sort((a, b) => a.display_name.localeCompare(b.display_name))
      : [],
  );
  protected readonly myId = computed(() => this.session.me()?.user_id ?? null);

  /** One sentence from the list: how many people, by role, and who has no authenticator. */
  protected readonly standfirst = computed(() => {
    const list = this.sorted();
    if (!list.length) return t('People with an account, their role and sign-in status.');
    const count = (role: Role) => list.filter((u) => u.role === role).length;
    const parts = ROLES.map((r) => [count(r.value), ROLE_COUNTS[r.value]] as const)
      .filter(([n]) => n > 0)
      .map(([n, [one, many]]) => (n === 1 ? t(one) : t(many, { n })));
    const people = list.length === 1 ? t('1 person') : t('{n} people', { n: list.length });
    const unguarded = list.filter((u) => !u.mfa_enrolled).length;
    const guard =
      unguarded === 0
        ? t('Everyone has an authenticator app.')
        : t('{n} without an authenticator app.', { n: unguarded });
    return `${people}: ${parts.join(', ')}. ${guard}`;
  });

  protected readonly key = (u: UserView) => u.id;

  /**
   * Who, their role and whether their sign-in needs a look, then when they
   * were last seen. Role and Status filter the list; the row's detail holds
   * the account facts and every change.
   */
  protected readonly columns: TableColumn<UserView>[] = [
    {
      key: 'person',
      label: msg('Person'),
      value: (u) => u.display_name,
      mobile: 'title',
      priority: 1,
      hoist: 'never',
      searchable: true,
      help: false,
    },
    {
      key: 'email',
      label: msg('Email'),
      value: (u) => u.email,
      priority: 3,
      group: msg('Account'),
      searchable: true,
      help: false,
    },
    {
      key: 'role',
      label: msg('Role'),
      value: (u) => this.roleLabel(u.role),
      facet: true,
      mobile: 'inline',
      help: false,
    },
    {
      key: 'status',
      label: msg('Status'),
      value: (u) => statusWord(u),
      facet: true,
      mobile: 'inline',
      help: false,
    },
    {
      key: 'last_seen',
      label: msg('Last seen'),
      value: (u) => u.last_login_at,
      format: 'ago',
      help: false,
    },
  ];

  /**
   * The account facts the row's detail adds, in one untitled group.
   */
  protected detailGroups(u: UserView): DetailGroup[] {
    return [
      {
        title: msg('More'),
        items: [
          { label: msg('Joined'), text: formatDate(u.created_at), figure: true },
          { label: msg('Made by'), text: u.origin === 'self' ? t('Signed up') : t('An admin') },
          {
            label: msg('Last sign-in'),
            text: u.last_login_at ? formatAgoFull(u.last_login_at).full : t('Never'),
            figure: !!u.last_login_at,
          },
          {
            label: msg('Newest token use'),
            text: u.last_token_used_at ? formatAgoFull(u.last_token_used_at).full : t('Never'),
            figure: !!u.last_token_used_at,
          },
          {
            label: msg('Authenticator app'),
            text: u.mfa_enrolled ? t('Set up') : t('Not set up'),
          },
          ...(u.dormant
            ? [{ label: msg('Dormant'), text: t('No sign-in and no token use for 90 days') }]
            : []),
          ...(u.role === 'trader'
            ? [
                {
                  label: msg('Real money'),
                  text: u.real_money_granted ? t('Allowed') : t('Paper only'),
                },
              ]
            : []),
        ],
      },
    ];
  }

  protected seen(user: UserView) {
    return user.last_login_at ? formatAgoFull(user.last_login_at) : null;
  }

  protected initials(user: UserView): string {
    const parts = user.display_name.trim().split(/\s+/).filter(Boolean);
    const letters =
      parts.length > 1 ? parts[0][0] + parts.at(-1)![0] : user.display_name.slice(0, 2);
    return letters.toUpperCase() || '?';
  }

  protected readonly showForm = linkedSignal(() => this.add() === '1');
  protected readonly creating = signal(false);
  protected readonly busy = signal<string | null>(null);
  protected readonly form = this.fb.group({
    display_name: ['', [Validators.required, Validators.maxLength(100)]],
    email: ['', [Validators.required, Validators.email, Validators.maxLength(320)]],
    role: ['trader' as Role, [Validators.required]],
    password: [
      '',
      [Validators.required, Validators.minLength(PASSWORD_MIN), Validators.maxLength(PASSWORD_MAX)],
    ],
  });
  /** Each role's line in the role choice (AO-13): what it may do, in its own words. */
  protected readonly roleLine = roleLine;

  protected readonly showNewPassword = signal(false);

  protected newPasswordInvalid(): boolean {
    const c = this.form.controls.password;
    return c.touched && c.invalid;
  }

  /** Fill in a strong password and show it, ready to copy (UX-40). */
  protected generateNewPassword(): void {
    this.form.controls.password.setValue(generatePassword());
    this.form.controls.password.markAsTouched();
    this.showNewPassword.set(true);
  }

  protected async create(): Promise<void> {
    if (this.form.invalid) {
      this.form.markAllAsTouched();
      return;
    }
    const v = this.form.getRawValue();
    this.creating.set(true);
    try {
      const user = await this.api.create({ ...v, email: v.email.trim() });
      this.form.reset();
      this.showNewPassword.set(false);
      this.showForm.set(false);
      this.users.reload();
      this.toasts.success(
        t('Added {name}. Share the password privately. They set up their app at first sign-in.', {
          name: user.display_name,
        }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.creating.set(false);
    }
  }

  protected async changeRole(user: UserView, event: Event): Promise<void> {
    const select = event.target as HTMLSelectElement;
    const role = select.value as Role;
    if (role === user.role) return;
    const label = this.roleLabel(role);
    const promote = role === 'admin';
    const help = ROLES.find((r) => r.value === role)?.help;
    const ok = await this.confirm.confirm({
      title: t(MAKE_ROLE[role] ?? 'Make {name} {role}?', { name: user.display_name, role: label }),
      message: promote
        ? t(
            'Admins run the system and manage people: they can stop trading for everyone, change system settings and add other admins. Your authenticator code is asked for next.',
          )
        : help
          ? t(help)
          : '',
      confirmLabel: promote ? t('Make admin') : t('Change role'),
      tone: promote ? 'danger' : 'default',
    });
    // The widest change asks for a fresh code before it is sent (F92).
    const allowed = ok && (!promote || (await this.stepUp.ensure(t('Make someone an admin'))));
    const previous = user.role;
    const done =
      allowed &&
      (await this.apply(
        user,
        { role },
        t('{name} is now {role}.', { name: user.display_name, role: label }),
        {
          label: t('Undo'),
          run: () =>
            this.apply(
              user,
              { role: previous },
              t('{name} is {role} again.', {
                name: user.display_name,
                role: this.roleLabel(previous),
              }),
            ),
        },
      ));
    if (!done) select.value = user.role;
  }

  protected async toggleStatus(user: UserView): Promise<void> {
    const disable = user.status === 'active';
    const ok = await this.confirm.confirm(
      disable
        ? {
            title: t('Disable {name}?', { name: user.display_name }),
            message: t(
              'They are signed out everywhere and their API tokens stop working. Any portfolio of theirs that trades on its own (auto) pauses and stays paused until they resume it.',
            ),
            confirmLabel: t('Disable'),
            tone: 'danger',
          }
        : {
            title: t('Enable {name}?', { name: user.display_name }),
            message: t('They can sign in again.'),
            confirmLabel: t('Enable'),
          },
    );
    if (!ok) return;
    await this.apply(
      user,
      { status: disable ? 'disabled' : 'active' },
      disable
        ? t('{name} is disabled.', { name: user.display_name })
        : t('{name} is enabled.', { name: user.display_name }),
      disable
        ? {
            label: t('Undo'),
            run: () =>
              this.apply(
                user,
                { status: 'active' },
                t('{name} is enabled again.', { name: user.display_name }),
              ),
          }
        : undefined,
    );
  }

  protected async resetMfa(user: UserView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Reset the authenticator app for {name}?', { name: user.display_name }),
      message: t(
        'Use this when they lost their phone. They set up a new app at their next sign-in.',
      ),
      confirmLabel: t('Reset authenticator app'),
      tone: 'danger',
    });
    if (!ok) return;
    this.busy.set(user.id);
    try {
      await this.api.resetMfa(user.id);
      this.users.reload();
      this.toasts.success(
        t('{name} sets up a new app at next sign-in.', { name: user.display_name }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(null);
    }
  }

  /** The person whose password is being reset (the sheet is open). */
  protected readonly resetting = signal<UserView | null>(null);
  protected readonly newPassword = signal('');
  protected readonly resetBusy = signal(false);
  protected readonly showResetPassword = signal(false);

  protected generateResetPassword(): void {
    this.newPassword.set(generatePassword());
    this.showResetPassword.set(true);
  }
  /** A reset is undone by another reset: no typed email (F92). */
  protected readonly canReset = computed(
    () =>
      !this.resetBusy() &&
      this.newPassword().length >= PASSWORD_MIN &&
      this.newPassword().length <= PASSWORD_MAX,
  );

  protected openReset(user: UserView): void {
    this.newPassword.set('');
    this.showResetPassword.set(false);
    this.resetting.set(user);
  }

  protected closeReset(): void {
    this.resetting.set(null);
    this.newPassword.set('');
    this.showResetPassword.set(false);
  }

  protected async resetPassword(): Promise<void> {
    const user = this.resetting();
    if (!user || !this.canReset()) return;
    this.resetBusy.set(true);
    try {
      await this.api.resetPassword(user.id, this.newPassword());
      this.closeReset();
      this.toasts.success(
        t('Reset the password for {name}. Share it privately. They were signed out.', {
          name: user.display_name,
        }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.resetBusy.set(false);
    }
  }

  /** The person whose sign-in email is being changed (the sheet is open, REQ-ACCT-ID-10). */
  protected readonly emailing = signal<UserView | null>(null);
  protected readonly newEmail = signal('');
  protected readonly emailBusy = signal(false);
  protected readonly canChangeEmail = computed(() => {
    const v = this.newEmail().trim();
    return !this.emailBusy() && v.length >= 3 && /^[^@\s]+@[^@\s]+$/.test(v);
  });

  protected openEmail(user: UserView): void {
    this.newEmail.set(user.email ?? '');
    this.emailing.set(user);
  }

  protected closeEmail(): void {
    this.emailing.set(null);
    this.newEmail.set('');
  }

  /** A fresh code first (the API asks for it), then the change; the person is told. */
  protected async changeEmail(): Promise<void> {
    const user = this.emailing();
    if (!user || !this.canChangeEmail()) return;
    this.emailBusy.set(true);
    try {
      await this.api.changeEmail(user.id, this.newEmail().trim());
      this.closeEmail();
      this.users.reload();
      this.toasts.success(
        t('Changed the sign-in email for {name}. They were told in their alerts.', {
          name: user.display_name,
        }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.emailBusy.set(false);
    }
  }

  /** The person whose real money is being allowed or taken back (the sheet is open). */
  protected readonly granting = signal<UserView | null>(null);
  protected readonly grantReason = signal('');
  protected readonly grantBusy = signal(false);
  protected readonly minReason = MIN_GRANT_REASON;
  protected readonly canGrant = computed(
    () => !this.grantBusy() && this.grantReason().trim().length >= MIN_GRANT_REASON,
  );

  /** A trader without real money yet: "Paper only" next to the role. */
  protected paperOnly(user: UserView): boolean {
    return user.role === 'trader' && !user.real_money_granted;
  }

  protected openGrant(user: UserView): void {
    this.grantReason.set('');
    this.granting.set(user);
  }

  protected closeGrant(): void {
    this.granting.set(null);
    this.grantReason.set('');
  }

  /** Allow or take back real money (REQ-ACCT-REG-20): a reason, then a fresh code. */
  protected async saveGrant(): Promise<void> {
    const user = this.granting();
    if (!user || !this.canGrant()) return;
    const allow = !user.real_money_granted;
    if (!(await this.stepUp.ensure(allow ? t('Allow real money') : t('Take back real money'))))
      return;
    this.grantBusy.set(true);
    try {
      await this.api.setRealMoney(user.id, allow, this.grantReason().trim());
      this.closeGrant();
      this.users.reload();
      this.toasts.success(
        allow
          ? t('Real money allowed for {name}.', { name: user.display_name })
          : t('Took back real money for {name}. Their approve and automatic follows paused.', {
              name: user.display_name,
            }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.grantBusy.set(false);
    }
  }

  protected roleLabel(role: Role): string {
    const label = ROLES.find((r) => r.value === role)?.label;
    return label ? t(label) : role;
  }

  private async apply(
    user: UserView,
    body: { role?: Role; status?: 'active' | 'disabled' },
    done: string,
    undo?: ToastAction,
  ): Promise<boolean> {
    this.busy.set(user.id);
    try {
      await this.api.update(user.id, body);
      this.users.reload();
      this.toasts.success(done, undefined, undo);
      return true;
    } catch {
      // The error interceptor already showed the API's message.
      return false;
    } finally {
      this.busy.set(null);
    }
  }
}

/** The Status column's word: what needs a look, else Active. */
export function statusWord(u: Pick<UserView, 'status' | 'mfa_enrolled' | 'dormant'>): string {
  if (u.status !== 'active') return t('Disabled');
  if (!u.mfa_enrolled) return t('No authenticator');
  // No sign-in and no token use for 90 days (REQ-ACCT-ID-13): worth a look.
  return u.dormant ? t('Dormant') : t('Active');
}
