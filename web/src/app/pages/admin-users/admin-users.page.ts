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
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { anyEmail } from '../../core/auth/email';

import type { AttentionView, Role, UserView } from '../../api/models';
import { PeopleService } from '../../api/people.service';
import { UsersService } from '../../api/users.service';
import { PASSWORD_MAX, PASSWORD_MIN, generatePassword } from '../../core/auth/passwords';
import { SessionService } from '../../core/auth/session.service';
import { formatAgoFull, formatDate } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { CopyButton } from '../../shared/ui/copy-button';
import { DataTable, TableCell, type TableColumn } from '../../shared/ui/data-table/data-table';
import { type DetailGroup, DetailGroups, RowDetail } from '../../shared/ui/data-table/row-detail';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { PendingSignups } from '../../shell/pending-signups';
import { ChangeEmailSheet } from './change-email-sheet';
import { InviteLinkSheet } from './invite-link-sheet';
import { PersonActions } from './person-actions';
import { ResetPasswordSheet } from './reset-password-sheet';
import { ROLES, roleLabel } from './roles';
import { SignupsView } from './signups-view';
import { AccessRequests } from './access-requests';

/** "2 traders" for the standfirst, one and many per role. */
const ROLE_COUNTS: Readonly<Record<Role, readonly [string, string]>> = {
  viewer: [msg('1 viewer'), msg('{n} viewers')],
  trader: [msg('1 trader'), msg('{n} traders')],
  admin: [msg('1 admin'), msg('{n} admins')],
  deputy: [msg('1 deputy'), msg('{n} deputies')],
};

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
    BusyButton,
    AccessRequests,
    GuardedSection,
    ReactiveFormsModule,
    RouterLink,
    PageHeader,
    StatusPill,
    LoadingState,
    EmptyState,
    ErrorState,
    CopyButton,
    PageTabs,
    SignupsView,
    ResetPasswordSheet,
    ChangeEmailSheet,
    InviteLinkSheet,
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
  private readonly people = inject(PeopleService);
  protected readonly actions = inject(PersonActions);
  private readonly toasts = inject(ToastService);
  private readonly fb = inject(NonNullableFormBuilder);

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
  /** Who has something to fix (REQ-ACCT-PPL-1). The list stands without it. */
  protected readonly attention = resource({ loader: () => this.people.attention() });
  private readonly needing = computed(
    () =>
      new Map(this.attention.hasValue() ? this.attention.value().map((a) => [a.user_id, a]) : []),
  );
  protected readonly reload = () => {
    this.users.reload();
    this.attention.reload();
  };

  protected needs(user: UserView): AttentionView | null {
    return this.needing().get(user.id) ?? null;
  }

  protected readonly needsWords = needsWords;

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
      key: 'attention',
      label: msg('Needs attention'),
      value: (u) =>
        this.attention.hasValue()
          ? this.needs(u)
            ? t('Needs attention')
            : t('Nothing to fix')
          : null,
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
            text: u.mfa_locked
              ? t('Off after too many wrong codes. Reset it to let them sign in.')
              : u.mfa_enrolled
                ? t('Set up')
                : t('Not set up'),
          },
          ...(u.dormant
            ? [{ label: msg('Dormant'), text: t('No sign-in and no token use for 90 days') }]
            : []),
          ...(u.stale_tokens
            ? [
                {
                  label: msg('Tokens unused for 90 days'),
                  text: String(u.stale_tokens),
                  figure: true,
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
  protected readonly busy = this.actions.busy.asReadonly();
  protected readonly form = this.fb.group({
    display_name: ['', [Validators.required, Validators.maxLength(100)]],
    email: ['', [Validators.required, anyEmail, Validators.maxLength(320)]],
    role: ['trader' as Role, [Validators.required]],
    /** How they get in: a one-time link, or a password the admin shares. */
    way: ['invite' as 'invite' | 'password'],
    password: [
      { value: '', disabled: true },
      [Validators.required, Validators.minLength(PASSWORD_MIN), Validators.maxLength(PASSWORD_MAX)],
    ],
  });
  protected readonly way = toSignal(this.form.controls.way.valueChanges, {
    initialValue: this.form.controls.way.value,
  });

  constructor() {
    // Only a password the admin sets is asked for and checked.
    this.form.controls.way.valueChanges.pipe(takeUntilDestroyed()).subscribe((way) => {
      const password = this.form.controls.password;
      if (way === 'password') password.enable();
      else password.disable();
    });
  }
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
      const who = { display_name: v.display_name, email: v.email.trim(), role: v.role };
      const done =
        v.way === 'invite'
          ? this.actions.invited(await this.api.invite(who))
          : t('Added {name}. Share the password privately. They replace it at first sign-in.', {
              name: (await this.api.create({ ...who, password: v.password })).display_name,
            });
      this.form.reset();
      this.showNewPassword.set(false);
      this.showForm.set(false);
      this.reload();
      this.toasts.success(done);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.creating.set(false);
    }
  }

  protected async changeRole(user: UserView, event: Event): Promise<void> {
    const select = event.target as HTMLSelectElement;
    const done = await this.actions.changeRole(user, select.value as Role, this.reload);
    if (!done) select.value = user.role;
  }

  protected toggleStatus(user: UserView): void {
    void this.actions.toggleStatus(user, this.reload);
  }

  protected reinvite(user: UserView): void {
    void this.actions.reinvite(user, this.reload);
  }

  protected resetMfa(user: UserView): void {
    void this.actions.resetMfa(user, this.reload);
  }

  /** The person whose password is being reset (the sheet is open). */
  protected readonly resetting = signal<UserView | null>(null);

  /** The person whose sign-in email is being changed (the sheet is open, REQ-ACCT-ID-10). */
  protected readonly emailing = signal<UserView | null>(null);

  protected readonly roleLabel = roleLabel;
}

/** The Status column's word: what needs a look, else Active. */
export function statusWord(
  u: Pick<
    UserView,
    'status' | 'mfa_enrolled' | 'mfa_locked' | 'dormant' | 'stale_tokens' | 'invited'
  >,
): string {
  if (u.status !== 'active') return t('Disabled');
  if (u.invited) return t('Invited');
  if (u.mfa_locked) return t('Codes off');
  if (!u.mfa_enrolled) return t('No authenticator');
  // No sign-in and no token use for 90 days (REQ-ACCT-ID-13): worth a look.
  if (u.dormant) return t('Dormant');
  return u.stale_tokens ? t('Unused token') : t('Active');
}

/** "Cannot sign in", "1 thing to fix", "3 things to fix". */
export function needsWords(a: Pick<AttentionView, 'problems' | 'blocked'>): string {
  if (a.blocked) return t('Cannot sign in');
  return a.problems === 1 ? t('1 thing to fix') : t('{n} things to fix', { n: a.problems });
}
