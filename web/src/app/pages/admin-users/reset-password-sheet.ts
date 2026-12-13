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

import type { PersonView } from '../../api/models';
import { UsersService } from '../../api/users.service';
import { PASSWORD_MAX, PASSWORD_MIN, generatePassword } from '../../core/auth/passwords';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { CopyButton } from '../../shared/ui/copy-button';
import { Sheet } from '../../shared/ui/sheet';

/**
 * An admin sets a new password for a person: open while `person` is set.
 * A reset is undone by another reset, so there is no typed email (F92).
 */
@Component({
  selector: 'app-reset-password-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, CopyButton, TranslatePipe],
  templateUrl: './reset-password-sheet.html',
  styleUrl: './reset-password-sheet.scss',
})
export class ResetPasswordSheet {
  readonly person = input.required<Pick<PersonView, 'id' | 'display_name'> | null>();
  /** Cancelled or done. */
  readonly closed = output<void>();
  readonly changed = output<void>();

  private readonly api = inject(UsersService);
  private readonly toasts = inject(ToastService);

  protected readonly passwordMin = PASSWORD_MIN;
  /** Empty and hidden again for each person. */
  protected readonly password = linkedSignal({ source: this.person, computation: () => '' });
  protected readonly shown = linkedSignal({ source: this.person, computation: () => false });
  protected readonly busy = signal(false);
  protected readonly ready = computed(
    () =>
      !this.busy() &&
      this.password().length >= PASSWORD_MIN &&
      this.password().length <= PASSWORD_MAX,
  );

  protected generate(): void {
    this.password.set(generatePassword());
    this.shown.set(true);
  }

  protected close(): void {
    this.closed.emit();
  }

  protected async submit(): Promise<void> {
    const user = this.person();
    if (!user || !this.ready()) return;
    this.busy.set(true);
    try {
      await this.api.resetPassword(user.id, this.password());
      this.closed.emit();
      this.changed.emit();
      this.toasts.success(
        t('Reset the password for {name}. Share it privately. They were signed out.', {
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
