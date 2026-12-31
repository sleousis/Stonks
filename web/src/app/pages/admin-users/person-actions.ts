import { Injectable, inject, signal } from '@angular/core';

import type { InviteView, PersonView, Role } from '../../api/models';
import { PeopleService } from '../../api/people.service';
import { UsersService } from '../../api/users.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { msg, t } from '../../core/i18n/translate';
import { type ToastAction, ToastService } from '../../core/notify/toast.service';
import type { InviteToShare } from './invite-link-sheet';
import { ROLES, roleLabel } from './roles';

/** What an action needs to know about a person (the list's row or their page). */
export type ActionPerson = Pick<
  PersonView,
  'id' | 'display_name' | 'role' | 'status' | 'mfa_enrolled'
>;

/** The role-change question, per role. */
const MAKE_ROLE: Readonly<Record<Role, string>> = {
  viewer: msg('Make {name} a viewer?'),
  trader: msg('Make {name} a trader?'),
  admin: msg('Make {name} an admin?'),
  deputy: msg('Make {name} a deputy?'),
};

/**
 * Everything an admin can do to one person, each with its question, its
 * request and its toast, so the People list and a person's page act and
 * read the same. `changed` runs after every change that went through, an
 * Undo included, so the page can read the person again. Each resolves to
 * whether the change went through.
 *
 * Guards follow the blast radius (F92): making someone an admin is red and
 * asks for the code first, disabling says what pauses. The API asks for a
 * fresh code on the rest and the session interceptor shows the prompt.
 */
@Injectable({ providedIn: 'root' })
export class PersonActions {
  private readonly users = inject(UsersService);
  private readonly people = inject(PeopleService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly stepUp = inject(StepUpService);

  /** The person a request is under way for. */
  readonly busy = signal<string | null>(null);
  /** An invite link to hand over: the server could not mail it. */
  readonly toShare = signal<InviteToShare | null>(null);

  async changeRole(user: ActionPerson, role: Role, changed: () => void): Promise<boolean> {
    if (role === user.role) return false;
    const label = roleLabel(role);
    const promote = role === 'admin';
    const help = ROLES.find((r) => r.value === role)?.help;
    const ok = await this.confirm.confirm({
      title: t(MAKE_ROLE[role] ?? msg('Make {name} {role}?'), {
        name: user.display_name,
        role: label,
      }),
      message: promote
        ? t(
            'Admins run the system and manage people: they can stop trading for everyone, change system settings and add other admins. Your authenticator code is asked for next.',
          )
        : role === 'deputy'
          ? t(
              'A deputy only sees whether trading is stopped, and can stop it for everyone. They lose every other page, their own portfolios included, so pick someone who does not trade here.',
            )
          : help
            ? t(help)
            : '',
      confirmLabel: promote ? t('Make admin') : t('Change role'),
      tone: promote ? 'danger' : 'default',
    });
    // The widest change asks for a fresh code before it is sent (F92).
    if (!ok || (promote && !(await this.stepUp.ensure(t('Make someone an admin'))))) return false;
    const previous = user.role;
    const set = (to: Role, done: string, undo?: ToastAction) =>
      this.send(user, () => this.users.update(user.id, { role: to }), changed, done, undo);
    return set(role, t('{name} is now {role}.', { name: user.display_name, role: label }), {
      label: t('Undo'),
      run: () =>
        set(
          previous,
          t('{name} is {role} again.', { name: user.display_name, role: roleLabel(previous) }),
        ),
    });
  }

  /** Disable an active account, or enable a disabled one. */
  async toggleStatus(user: ActionPerson, changed: () => void): Promise<boolean> {
    const name = user.display_name;
    const disable = user.status === 'active';
    const ok = await this.confirm.confirm(
      disable
        ? {
            title: t('Disable {name}?', { name }),
            message: t(
              'They are signed out everywhere and their API tokens stop working. Any portfolio of theirs that trades on its own (auto) pauses and stays paused until they resume it.',
            ),
            confirmLabel: t('Disable'),
            tone: 'danger',
          }
        : {
            title: t('Enable {name}?', { name }),
            message: t('They can sign in again.'),
            confirmLabel: t('Enable'),
          },
    );
    if (!ok) return false;
    const set = (status: 'active' | 'disabled', done: string, undo?: ToastAction) =>
      this.send(user, () => this.users.update(user.id, { status }), changed, done, undo);
    if (!disable) return set('active', t('{name} is enabled.', { name }));
    return set('disabled', t('{name} is disabled.', { name }), {
      label: t('Undo'),
      run: () => set('active', t('{name} is enabled again.', { name })),
    });
  }

  async resetMfa(user: ActionPerson, changed: () => void): Promise<boolean> {
    const name = user.display_name;
    const ok = await this.confirm.confirm({
      title: t('Reset the authenticator app for {name}?', { name }),
      message: t(
        'Use this when they lost their phone. They set up a new app at their next sign-in.',
      ),
      confirmLabel: t('Reset authenticator app'),
      tone: 'danger',
    });
    if (!ok) return false;
    return this.send(
      user,
      () => this.users.resetMfa(user.id),
      changed,
      t('{name} sets up a new app at next sign-in.', { name }),
    );
  }

  /** Let an account that waits in (New sign-ups has the same button). */
  approve(user: ActionPerson, changed: () => void): Promise<boolean> {
    return this.send(
      user,
      () => this.users.approve(user.id),
      changed,
      t('{name} is approved.', { name: user.display_name }),
    );
  }

  async signOut(user: ActionPerson, changed: () => void): Promise<boolean> {
    const name = user.display_name;
    const ok = await this.confirm.confirm({
      title: t('Sign {name} out everywhere?', { name }),
      message: t(
        'Every browser must sign in again with the password and a code. Their API tokens go on. They get a notice that an admin did this.',
      ),
      confirmLabel: t('Sign out everywhere'),
      tone: 'danger',
    });
    if (!ok) return false;
    return this.send(
      user,
      () => this.people.signOut(user.id),
      changed,
      (done) =>
        done.signed_out === 0
          ? t('{name} was not signed in anywhere.', { name })
          : t('{name} is signed out everywhere.', { name }),
    );
  }

  async unlock(user: ActionPerson, changed: () => void): Promise<boolean> {
    const name = user.display_name;
    const ok = await this.confirm.confirm({
      title: t('Unlock the sign-in of {name}?', { name }),
      message: t(
        'Ask them first if the failed tries were theirs. They can try again at once and get a notice that an admin did this.',
      ),
      confirmLabel: t('Unlock'),
    });
    if (!ok) return false;
    return this.send(
      user,
      () => this.people.unlock(user.id),
      changed,
      (done) =>
        done.cleared === 0
          ? t('{name} was not locked out.', { name })
          : t('{name} can sign in again.', { name }),
    );
  }

  /** A new invite link for someone who has not used theirs (REQ-UX-HELP-8). */
  reinvite(user: ActionPerson, changed: () => void): Promise<boolean> {
    return this.send(
      user,
      () => this.users.inviteAgain(user.id),
      changed,
      (invite) => this.invited(invite),
    );
  }

  /** What to say after an invite. Without email it also opens the link to share. */
  invited(invite: InviteView): string {
    const name = invite.user.display_name;
    if (invite.link) {
      const link = new URL(invite.link, window.location.origin).href;
      this.toShare.set({ name, link, expiresAt: invite.expires_at });
      return t('The invite for {name} is ready to share.', { name });
    }
    return t('An invite is on its way to {name}.', { name });
  }

  resendConfirmation(user: ActionPerson, changed: () => void): Promise<boolean> {
    return this.send(
      user,
      () => this.people.resendConfirmation(user.id),
      changed,
      t('A new confirmation email is on its way to {name}.', { name: user.display_name }),
    );
  }

  sendTest(user: ActionPerson, changed: () => void): Promise<boolean> {
    const name = user.display_name;
    return this.send(
      user,
      () => this.people.sendTest(user.id),
      changed,
      (done) =>
        done.deliveries === 0
          ? t('{name} has the test only inside Stonks. No device or address is turned on.', {
              name,
            })
          : t('Sent {name} a test notification. Ask if it arrived.', { name }),
    );
  }

  private async send<T>(
    user: ActionPerson,
    request: () => Promise<T>,
    changed: () => void,
    done: string | ((answer: T) => string),
    undo?: ToastAction,
  ): Promise<boolean> {
    this.busy.set(user.id);
    try {
      const answer = await request();
      changed();
      this.toasts.success(typeof done === 'string' ? done : done(answer), undefined, undo);
      return true;
    } catch {
      // The error interceptor already showed the API's message.
      return false;
    } finally {
      this.busy.set(null);
    }
  }
}
