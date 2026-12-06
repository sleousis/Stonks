import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { AuthService } from '../../api/auth.service';
import type { PasskeyView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { PASSKEYS, passkeyErrorText } from '../../core/auth/webauthn';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';

/**
 * Passkeys on Profile, Security (REQ-ACCT-MFA-9, REQ-UX-PHONE-11): add the
 * phone's fingerprint or face (or a security key) as the second factor,
 * see the ones you added, and remove a lost one. The authenticator app and
 * the recovery codes stay the way back when a phone is lost.
 */
@Component({
  selector: 'app-profile-passkeys',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="setting-row" aria-labelledby="passkeys-title" role="group">
      <div class="setting-text">
        <h3 id="passkeys-title">Passkeys and fingerprint</h3>
        <p class="muted">
          Sign in and confirm changes with your phone's fingerprint or face, or a security key,
          instead of typing a code. Your app code and recovery codes keep working.
        </p>
      </div>
      <div class="setting-control passkeys">
        @if (list(); as keys) {
          @if (keys.length) {
            <ul class="keys" aria-label="Your passkeys">
              @for (key of keys; track key.id) {
                <li class="key">
                  <span class="key-text">
                    <span class="key-name">{{ key.name }}</span>
                    <span class="muted small">
                      Added {{ key.created_at.slice(0, 10) }}
                      @if (key.last_used_at) {
                        · used {{ key.last_used_at.slice(0, 10) }}
                      }
                      @if (key.backed_up) {
                        · synced
                      }
                    </span>
                  </span>
                  <button
                    type="button"
                    class="btn btn-ghost"
                    [attr.aria-label]="'Remove passkey ' + key.name"
                    [disabled]="busy()"
                    (click)="remove(key)"
                  >
                    Remove
                  </button>
                </li>
              }
            </ul>
          }
        }
        @if (supported) {
          <form class="add" (submit)="$event.preventDefault(); add()">
            <div class="field">
              <label for="passkey-name">Name for this device</label>
              <input
                id="passkey-name"
                class="input"
                maxlength="60"
                autocomplete="off"
                [value]="name()"
                (input)="name.set($any($event.target).value)"
              />
            </div>
            <button
              type="submit"
              class="btn"
              data-testid="add-passkey"
              [disabled]="busy() || !name().trim()"
              [attr.aria-busy]="busy()"
            >
              {{ busy() ? 'Waiting for your device…' : 'Add a passkey' }}
            </button>
          </form>
        } @else {
          <p class="muted small">
            This browser cannot use passkeys here. Open Stonks at its https address on your phone or
            a recent browser.
          </p>
        }
      </div>
    </div>
  `,
  styles: `
    .passkeys {
      display: grid;
      gap: var(--space-3);
    }
    .keys {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      gap: var(--space-2);
    }
    .key {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      min-height: 44px;
    }
    .key-text {
      display: grid;
      min-width: 0;
    }
    .key-name {
      overflow-wrap: anywhere;
    }
    .small {
      font-size: var(--text-sm);
    }
    .add {
      display: flex;
      flex-wrap: wrap;
      align-items: end;
      gap: var(--space-2);
    }
    .add .field {
      flex: 1 1 14rem;
    }
    .add .btn {
      min-height: 44px;
    }
  `,
})
export class ProfilePasskeys {
  private readonly api = inject(AuthService);
  private readonly session = inject(SessionService);
  private readonly stepUp = inject(StepUpService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);
  private readonly passkeys = inject(PASSKEYS);

  protected readonly supported = this.passkeys.supported();
  protected readonly busy = signal(false);
  protected readonly name = signal(defaultName());
  private readonly keys = resource({ loader: () => this.api.passkeys() });
  protected readonly list = computed<PasskeyView[] | null>(() =>
    this.keys.hasValue() ? this.keys.value() : null,
  );

  protected async add(): Promise<void> {
    const name = this.name().trim();
    if (!name || this.busy()) return;
    this.busy.set(true);
    try {
      if (!(await this.stepUp.ensure('Confirm it is you before adding a passkey.'))) return;
      const { options } = await this.api.startPasskeyRegistration();
      const credential = await this.passkeys.create(options);
      const added = await this.api.addPasskey(name, credential);
      this.toasts.success(`Passkey "${added.name}" added. Use it at your next sign-in.`);
      await this.refresh();
    } catch (err) {
      // An API refusal was already shown by the error interceptor.
      const plain = passkeyErrorText(err);
      if (plain) this.toasts.error(plain, 'Passkey not added');
    } finally {
      this.busy.set(false);
    }
  }

  protected async remove(key: PasskeyView): Promise<void> {
    const ok = await this.confirm.confirm({
      title: `Remove passkey "${key.name}"?`,
      message:
        'That device can no longer sign you in. Your app code and recovery codes still work.',
      confirmLabel: 'Remove passkey',
    });
    if (!ok) return;
    this.busy.set(true);
    try {
      await this.api.removePasskey(key.id);
      this.toasts.success(`Removed "${key.name}".`);
      await this.refresh();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  private async refresh(): Promise<void> {
    this.keys.reload();
    await this.session.load(true);
  }
}

/** A first guess at the device's name, which the person can change. */
function defaultName(): string {
  const ua = typeof navigator === 'undefined' ? '' : navigator.userAgent;
  if (/iPhone/.test(ua)) return 'iPhone';
  if (/iPad/.test(ua)) return 'iPad';
  if (/Android/.test(ua)) return 'Android phone';
  if (/Mac/.test(ua)) return 'Mac';
  if (/Windows/.test(ua)) return 'Windows PC';
  return 'This device';
}
