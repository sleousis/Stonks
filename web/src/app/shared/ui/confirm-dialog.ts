import { ChangeDetectionStrategy, Component, computed, inject, linkedSignal } from '@angular/core';

import { ConfirmService } from '../../core/confirm/confirm.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ModeStamp } from './mode-stamp';
import { Sheet, TypedConfirm, typedMatches } from './sheet';
import { SideTag } from './side-tag';
import { REASON_MAX, REASON_MIN, reasonLongEnough } from '../../core/confirm/reason';

/**
 * Renders ConfirmService requests in a modal sheet. Mounted once, in the
 * shell. With a `ticket`, the request reads as an order ticket: side mark,
 * PAPER or LIVE, and the lines in tabular mono.
 */
@Component({
  selector: 'app-confirm-dialog',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, TypedConfirm, SideTag, ModeStamp, TranslatePipe],
  template: `
    <app-sheet
      [open]="!!request()"
      labelledBy="confirm-title"
      [describedBy]="
        request()?.points?.length ? 'confirm-message confirm-points' : 'confirm-message'
      "
      (dismiss)="answer(false)"
    >
      @if (request(); as req) {
        <form class="sheet-form" method="dialog" (submit)="$event.preventDefault(); answer(true)">
          <h2 id="confirm-title">{{ req.title | t }}</h2>
          @if (req.ticket; as t) {
            <div
              class="ticket"
              [class.live]="t.live"
              [attr.aria-label]="t.kind ?? 'Order ticket' | t"
              role="group"
            >
              <p class="ticket-head">
                <span class="ticket-kind">{{ t.kind ?? 'Order ticket' | t }}</span>
                @if (t.side) {
                  <app-side-tag [side]="t.side" />
                }
                <app-mode-stamp [live]="t.live" />
              </p>
              <dl class="ticket-lines">
                @for (line of t.lines; track line.label) {
                  <div>
                    <dt>{{ line.label | t }}</dt>
                    <dd
                      [class.num]="!line.text"
                      [class.ticket-text]="line.text"
                      [attr.title]="line.title ?? null"
                    >
                      {{ line.value }}
                    </dd>
                  </div>
                }
              </dl>
            </div>
          }
          <p id="confirm-message" class="sheet-message">{{ req.message | t }}</p>
          @if (req.points?.length) {
            <ul id="confirm-points" class="sheet-points">
              @for (point of req.points; track $index) {
                <li>{{ point | t }}</li>
              }
            </ul>
          }
          @if (req.link; as l) {
            <p class="sheet-link">
              <a class="text-link" [href]="l.href" target="_blank" rel="noopener">{{
                l.label | t
              }}</a>
            </p>
          }
          @if (req.reason; as r) {
            <div class="field">
              <label for="confirm-reason">{{ r.label ?? 'Reason' | t }}</label>
              <textarea
                id="confirm-reason"
                class="input"
                rows="2"
                [attr.maxlength]="r.max ?? reasonMax"
                aria-describedby="confirm-reason-hint"
                [value]="reason()"
                (input)="reason.set($any($event.target).value)"
              ></textarea>
              <p id="confirm-reason-hint" class="hint">
                @if (shortReason()) {
                  {{
                    'Say why in a few words (at least {min} characters).' | t: { min: reasonMin }
                  }}
                } @else {
                  {{ r.hint ?? 'Kept in the audit log.' | t }}
                }
              </p>
            </div>
          }
          @if (req.typedConfirmation) {
            <app-typed-confirm
              inputId="confirm-typed"
              [phrase]="req.typedConfirmation"
              [(value)]="typed"
            />
          }
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="answer(false)">
              {{ req.cancelLabel ?? 'Cancel' | t }}
            </button>
            <button
              type="submit"
              class="btn"
              [class.btn-live]="liveOrder()"
              [class.btn-danger]="!liveOrder() && req.tone === 'danger'"
              [class.btn-primary]="!liveOrder() && req.tone !== 'danger'"
              [disabled]="!canConfirm()"
            >
              {{ req.confirmLabel | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
})
export class ConfirmDialog {
  private readonly confirm = inject(ConfirmService);

  protected readonly request = this.confirm.request;
  protected readonly typed = linkedSignal({ source: this.request, computation: () => '' });
  protected readonly reason = linkedSignal({ source: this.request, computation: () => '' });
  protected readonly reasonMin = REASON_MIN;
  protected readonly reasonMax = REASON_MAX;
  /** Started, but shorter than the server takes: the hint says how much it needs. */
  protected readonly shortReason = computed(
    () => !!this.reason().trim() && !reasonLongEnough(this.reason()),
  );
  protected readonly canConfirm = computed(() => {
    const req = this.request();
    return (
      !!req &&
      typedMatches(req.typedConfirmation, this.typed()) &&
      (!req.reason || reasonLongEnough(this.reason()))
    );
  });

  /** A real-money order (a live ticket with a side, or a live run of orders): the brass confirm, never red. */
  protected readonly liveOrder = computed(() => {
    const t = this.request()?.ticket;
    return !!t && t.live && (!!t.side || !!t.orders);
  });

  protected answer(confirmed: boolean): void {
    const req = this.request();
    if (!req) return;
    if (confirmed && !this.canConfirm()) return;
    req.resolve(confirmed, req.reason ? this.reason().trim() : undefined);
  }
}
