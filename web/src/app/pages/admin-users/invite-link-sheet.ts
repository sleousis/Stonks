import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import { formatDateTime } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { OneTimeSecret } from '../../shared/ui/one-time-secret';
import { Sheet } from '../../shared/ui/sheet';

/** An invite link the admin hands over, because this server can't send email. */
export interface InviteToShare {
  name: string;
  /** The full address the person opens. */
  link: string;
  expiresAt: string;
}

/** Shows an invite link once (REQ-UX-HELP-8): open while `invite` is set. */
@Component({
  selector: 'app-invite-link-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, OneTimeSecret, TranslatePipe],
  template: `
    <app-sheet
      [open]="!!invite()"
      labelledBy="invite-title"
      describedBy="invite-message"
      (dismiss)="closed.emit()"
    >
      @if (invite(); as i) {
        <div class="sheet-form">
          <h2 id="invite-title">{{ 'Send this link to {name}' | t: { name: i.name } }}</h2>
          <p id="invite-message" class="sheet-message">
            {{
              "This server can't send email, so share it privately. They choose their own password with it. It works once, until {when}."
                | t: { when: until() }
            }}
          </p>
          <app-one-time-secret
            [values]="[i.link]"
            [label]="'Invite link' | t"
            [warning]="'Shown once. You cannot see it again, but you can send a new invite.' | t"
          />
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="closed.emit()">{{ 'Done' | t }}</button>
          </div>
        </div>
      }
    </app-sheet>
  `,
})
export class InviteLinkSheet {
  readonly invite = input.required<InviteToShare | null>();
  readonly closed = output<void>();

  protected readonly until = computed(() => formatDateTime(this.invite()?.expiresAt ?? null));
}
