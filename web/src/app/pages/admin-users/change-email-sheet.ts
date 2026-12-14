import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';

import type { UserView } from '../../api/models';
import { UsersService } from '../../api/users.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { Sheet } from '../../shared/ui/sheet';

/**
 * An admin changes a person's sign-in email (REQ-ACCT-ID-10): open while
 * `person` is set. The API asks for a fresh code first and tells the person.
 */
@Component({
  selector: 'app-change-email-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, TranslatePipe],
  templateUrl: './change-email-sheet.html',
  styleUrl: './reset-password-sheet.scss',
})
export class ChangeEmailSheet {
  readonly person = input.required<Pick<UserView, 'id' | 'display_name' | 'email'> | null>();
  /** Cancelled or done. */
  readonly closed = output<void>();
  readonly changed = output<void>();

  private readonly api = inject(UsersService);
  private readonly toasts = inject(ToastService);

  /** The address they have now, again for each person. */
  protected readonly email = linkedSignal({
    source: this.person,
    computation: (person) => person?.email ?? '',
  });
  protected readonly busy = signal(false);
  protected readonly ready = computed(() => {
    const v = this.email().trim();
    return !this.busy() && v.length >= 3 && /^[^@\s]+@[^@\s]+$/.test(v);
  });

  protected close(): void {
    this.closed.emit();
  }

  protected async submit(): Promise<void> {
    const user = this.person();
    if (!user || !this.ready()) return;
    this.busy.set(true);
    try {
      await this.api.changeEmail(user.id, this.email().trim());
      this.closed.emit();
      this.changed.emit();
      this.toasts.success(
        t('Changed the sign-in email for {name}. They were told in their alerts.', {
          name: user.display_name,
        }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
