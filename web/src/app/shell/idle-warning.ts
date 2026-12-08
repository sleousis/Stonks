import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  Injector,
  afterNextRender,
  computed,
  effect,
  inject,
  untracked,
  viewChild,
} from '@angular/core';

import { IdleService } from '../core/auth/idle.service';
import { SessionService } from '../core/auth/session.service';
import { TranslatePipe } from '../core/i18n/translate.pipe';
import { Sheet } from '../shared/ui/sheet';

/** "1:59", "0:05". */
export function minutesSeconds(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/**
 * "Still there?": the warning 2 minutes before the idle sign-out
 * (REQ-UX-A11Y-9). Stay signed in keeps the session and the page as it is,
 * typed input included. The countdown is hidden from screen readers, which
 * hear the sentence once when the sheet opens. Mounted once, in the shell.
 */
@Component({
  selector: 'app-idle-warning',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, TranslatePipe],
  template: `
    <app-sheet
      [open]="idle.warning()"
      labelledBy="idle-title"
      describedBy="idle-message"
      (dismiss)="stay()"
    >
      @if (idle.warning()) {
        <form class="sheet-form" (submit)="$event.preventDefault(); stay()">
          <h2 id="idle-title">{{ 'Still there?' | t }}</h2>
          <p id="idle-message" class="sheet-message">
            {{
              'You have been away a while, so Stonks signs you out in 2 minutes to keep your account safe.'
                | t
            }}
          </p>
          <p class="left" aria-hidden="true">
            {{ 'Signing out in' | t }} <span class="num">{{ left() }}</span>
          </p>
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="signOut()">{{ 'Sign out' | t }}</button>
            <button #stayButton type="submit" class="btn btn-primary">
              {{ 'Stay signed in' | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    .left {
      margin: 0;
      color: var(--muted);
      font-size: var(--text-md);
    }
    .left .num {
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
  `,
})
export class IdleWarning {
  protected readonly idle = inject(IdleService);
  private readonly session = inject(SessionService);
  private readonly injector = inject(Injector);
  private readonly stayButton = viewChild<ElementRef<HTMLButtonElement>>('stayButton');
  protected readonly left = computed(() => minutesSeconds(this.idle.secondsLeft()));

  constructor() {
    // The one action the person needs gets the focus (WCAG 2.2.1).
    effect(() => {
      if (!this.idle.warning()) return;
      untracked(() =>
        afterNextRender(() => this.stayButton()?.nativeElement.focus(), {
          injector: this.injector,
        }),
      );
    });
  }

  protected stay(): void {
    void this.idle.stay();
  }

  protected signOut(): void {
    void this.session.logout();
  }
}
