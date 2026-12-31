import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { PersonProblemView, PersonView, Role } from '../../api/models';
import { PeopleService } from '../../api/people.service';
import { SessionService } from '../../core/auth/session.service';
import { formatAgo, formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { channelLabel } from '../../shared/channel-labels';
import { jobKindLabel } from '../../shared/progress-words';
import { BusyButton } from '../../shared/ui/busy-button';
import { GuardedSection } from '../../shared/ui/guarded-section';
import { PageHeader } from '../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { InviteLinkSheet } from './invite-link-sheet';
import { PersonActions } from './person-actions';
import {
  CONNECTION,
  FIX_LABEL,
  type FixAction,
  LEVEL,
  personLine,
  targetsText,
} from './person-words';
import { ResetPasswordSheet } from './reset-password-sheet';
import { ROLES } from './roles';

/**
 * One person, for an admin who helps them (REQ-ACCT-PPL): what keeps
 * Stonks from working for them with the fix next to it, then their
 * sign-ins, failed jobs, notifications and broker connections, then the
 * account itself. Never holdings, amounts or chats, and opening the page
 * is written to the audit log.
 */
@Component({
  selector: 'app-person-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BusyButton,
    GuardedSection,
    RouterLink,
    PageHeader,
    EmptyState,
    ErrorState,
    LoadingState,
    StatusPill,
    ResetPasswordSheet,
    InviteLinkSheet,
    TranslatePipe,
  ],
  templateUrl: './person.page.html',
  styleUrl: './person.page.scss',
})
export class PersonPage {
  readonly id = input.required<string>();

  private readonly api = inject(PeopleService);
  private readonly session = inject(SessionService);
  protected readonly actions = inject(PersonActions);

  protected readonly person = resource({
    params: () => ({ id: this.id() }),
    loader: ({ params }) => this.api.open(params.id),
  });
  protected readonly reload = () => {
    this.person.reload();
  };

  protected readonly name = computed(() =>
    this.person.hasValue() ? this.person.value().display_name : t('Person'),
  );
  protected readonly line = computed(() =>
    this.person.hasValue() ? personLine(this.person.value()) : null,
  );
  /** Your own page: your sign-in is changed in Profile. */
  protected readonly isMe = computed(() => this.session.me()?.user_id === this.id());
  protected readonly locked = computed(() => this.actions.busy() !== null || this.isMe());
  /** Problems to fix; notes do not count. */
  protected readonly toFix = computed(() =>
    this.person.hasValue()
      ? this.person.value().problems.filter((p) => p.level !== 'note').length
      : 0,
  );

  protected readonly resetting = signal<PersonView | null>(null);

  protected readonly roles = ROLES;
  protected readonly level = LEVEL;
  protected readonly connection = CONNECTION;
  protected readonly fixLabel = FIX_LABEL;
  protected readonly formatAgo = formatAgo;
  protected readonly formatDateTime = formatDateTime;
  protected readonly jobKindLabel = jobKindLabel;
  protected readonly channelLabel = channelLabel;
  protected readonly targetsText = targetsText;

  /** A problem's sentences come from the API with named values; the Greek is in the catalogue. */
  protected sentence(text: string, p: PersonProblemView): string {
    return t(text, p.values);
  }

  protected fix(action: FixAction, p: PersonView): void {
    const run: Record<FixAction, () => Promise<boolean>> = {
      enable: () => this.actions.toggleStatus(p, this.reload),
      approve: () => this.actions.approve(p, this.reload),
      resend_confirmation: () => this.actions.resendConfirmation(p, this.reload),
      resend_invite: () => this.actions.reinvite(p, this.reload),
      unlock: () => this.actions.unlock(p, this.reload),
      send_test: () => this.actions.sendTest(p, this.reload),
    };
    void run[action]();
  }

  protected async changeRole(p: PersonView, event: Event): Promise<void> {
    const select = event.target as HTMLSelectElement;
    const done = await this.actions.changeRole(p, select.value as Role, this.reload);
    if (!done) select.value = p.role;
  }

  protected toggleStatus(p: PersonView): void {
    void this.actions.toggleStatus(p, this.reload);
  }

  protected resetMfa(p: PersonView): void {
    void this.actions.resetMfa(p, this.reload);
  }

  protected signOut(p: PersonView): void {
    void this.actions.signOut(p, this.reload);
  }

  protected sendTest(p: PersonView): void {
    void this.actions.sendTest(p, this.reload);
  }
}
