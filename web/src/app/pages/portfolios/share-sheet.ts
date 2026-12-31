import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import type { PortfolioShareView } from '../../api/models';
import { type PortfolioRef, PortfoliosService } from '../../api/portfolios.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { Sheet } from '../../shared/ui/sheet';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/**
 * Who else may read a portfolio's orders waiting for approval and what
 * became of them (REQ-EXEC-TKT-18). A person is named by the email they sign
 * in with. They never approve or reject. The page hosts one and calls
 * `open(portfolio)`.
 */
@Component({
  selector: 'app-share-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, Sheet, ErrorState, LoadingState],
  template: `
    <app-sheet
      [open]="!!book()"
      labelledBy="share-title"
      describedBy="share-message"
      (dismiss)="close()"
    >
      @if (book(); as p) {
        <form class="sheet-form" novalidate (submit)="$event.preventDefault(); add()">
          <h2 id="share-title">{{ 'Share approvals of {name}' | t: { name: p.name } }}</h2>
          <p id="share-message" class="sheet-message">
            {{
              'These people see the orders that wait for you and what became of them. They cannot approve, reject or see anything else.'
                | t
            }}
          </p>
          @if (failed(); as err) {
            <app-error-state
              [title]="'Could not load who you share with' | t"
              [error]="err"
              (retry)="open(p)"
            />
          } @else if (people(); as list) {
            @if (list.length) {
              <ul class="people" [attr.aria-label]="'Shared with' | t">
                @for (s of list; track s.id) {
                  <li>
                    <span class="email">{{ s.email }}</span>
                    <button
                      type="button"
                      class="btn btn-ghost btn-compact"
                      [appBusy]="busy()"
                      [attr.aria-label]="'Stop sharing with {email}' | t: { email: s.email }"
                      (click)="remove(s)"
                    >
                      {{ 'Stop sharing' | t }}
                    </button>
                  </li>
                }
              </ul>
            } @else {
              <p class="muted">{{ 'You share it with nobody.' | t }}</p>
            }
            <div class="field">
              <label for="share-email">{{ 'Email of the person' | t }}</label>
              <input
                id="share-email"
                class="input"
                type="email"
                autocomplete="off"
                maxlength="254"
                aria-describedby="share-email-hint"
                [attr.aria-invalid]="tried() && badEmail() ? true : null"
                [value]="email()"
                (input)="email.set($any($event.target).value)"
              />
              @if (tried() && badEmail()) {
                <span id="share-email-hint" class="error" role="alert">{{
                  'Enter an email address like name@example.com.' | t
                }}</span>
              } @else {
                <span id="share-email-hint" class="hint">{{
                  'The one they sign in with here. If they have no account yet, it works once they do.'
                    | t
                }}</span>
              }
            </div>
          } @else {
            <app-loading-state [label]="'Loading who you share with' | t" [rows]="2" />
          }
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="close()">{{ 'Close' | t }}</button>
            <button type="submit" class="btn btn-primary" [disabled]="!people()" [appBusy]="busy()">
              {{ 'Share' | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    .people {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .people li {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      border-bottom: 1px solid var(--rule);
    }
    .people .btn {
      min-height: var(--touch-min);
    }
    .email {
      overflow-wrap: anywhere;
    }
  `,
})
export class ShareSheet {
  private readonly api = inject(PortfoliosService);
  private readonly toasts = inject(ToastService);

  protected readonly book = signal<PortfolioRef | null>(null);
  protected readonly people = signal<readonly PortfolioShareView[] | null>(null);
  protected readonly failed = signal<unknown>(null);
  protected readonly email = signal('');
  protected readonly tried = signal(false);
  protected readonly busy = signal(false);
  protected readonly badEmail = computed(() => !/^[^@\s]+@[^@\s]+$/.test(this.email().trim()));

  async open(p: PortfolioRef): Promise<void> {
    this.people.set(null);
    this.failed.set(null);
    this.email.set('');
    this.tried.set(false);
    this.book.set(p);
    try {
      const list = await this.api.shares(p.id);
      if (this.book() === p) this.people.set(list);
    } catch (err) {
      if (this.book() === p) this.failed.set(err);
    }
  }

  protected close(): void {
    this.book.set(null);
  }

  protected async add(): Promise<void> {
    const p = this.book();
    this.tried.set(true);
    if (!p || this.busy() || this.badEmail()) return;
    this.busy.set(true);
    try {
      const made = await this.api.share(p.id, this.email().trim());
      this.people.update((list) => [...(list ?? []).filter((s) => s.id !== made.id), made]);
      this.email.set('');
      this.tried.set(false);
      this.toasts.success(
        t('Shared the approvals of {name} with {email}.', { name: p.name, email: made.email }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  protected async remove(share: PortfolioShareView): Promise<void> {
    const p = this.book();
    if (!p || this.busy()) return;
    this.busy.set(true);
    try {
      await this.api.unshare(p.id, share.id);
      this.people.update((list) => (list ?? []).filter((s) => s.id !== share.id));
      this.toasts.success(
        t('Stopped sharing {name} with {email}.', { name: p.name, email: share.email }),
      );
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
