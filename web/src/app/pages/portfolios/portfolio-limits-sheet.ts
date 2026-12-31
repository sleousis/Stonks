import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import type { PortfolioLimitsView } from '../../api/models';
import { type PortfolioRef, PortfoliosService } from '../../api/portfolios.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import {
  LIMIT_FIELDS,
  type LimitDraft,
  type LimitField,
  type LimitKey,
  draftOf,
  limitsOf,
  shown,
} from '../../shared/ui/risk-limits-panel';
import { Sheet } from '../../shared/ui/sheet';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { reasonLongEnough } from '../../core/confirm/reason';

/**
 * One portfolio's own risk limits (REQ-ACCT-PF-6): the same four limits as
 * My limits on Going live, for this portfolio only. They can only make the
 * system's limits and yours stricter. A limit that is looser changes nothing,
 * and the sheet says so instead of closing. The page hosts one and calls
 * `open(portfolio)`.
 */
@Component({
  selector: 'app-portfolio-limits-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, Sheet, ErrorState, LoadingState],
  template: `
    <app-sheet
      [open]="!!book()"
      [wide]="true"
      labelledBy="book-limits-title"
      describedBy="book-limits-message"
      (dismiss)="close()"
    >
      @if (book(); as p) {
        <form class="sheet-form" novalidate (submit)="$event.preventDefault(); save()">
          <h2 id="book-limits-title">{{ 'Limits of {name}' | t: { name: p.name } }}</h2>
          <p id="book-limits-message" class="sheet-message">
            {{
              'For this portfolio only. They can be stricter than the system limits and your own, never looser. Leave a field blank to follow those.'
                | t
            }}
          </p>
          @if (failed(); as err) {
            <app-error-state
              [title]="'Could not load these limits' | t"
              [error]="err"
              (retry)="open(p)"
            />
          } @else if (!view()) {
            <app-loading-state [label]="'Loading the limits' | t" [rows]="4" />
          } @else {
            @let v = view()!;
            <div class="fields">
              @for (f of fields; track f.key) {
                <div class="field">
                  <label [for]="'book-limit-' + f.key">{{ f.label | t }}</label>
                  <input
                    class="input num"
                    inputmode="decimal"
                    autocomplete="off"
                    [id]="'book-limit-' + f.key"
                    [attr.aria-invalid]="wrong()?.key === f.key ? true : null"
                    [attr.aria-describedby]="
                      'book-limit-' + f.key + (wrong()?.key === f.key ? '-error' : '-hint')
                    "
                    [value]="draft()[f.key]"
                    (input)="patch(f.key, $any($event.target).value)"
                  />
                  @if (wrong()?.key === f.key) {
                    <span class="error" role="alert" [id]="'book-limit-' + f.key + '-error'">{{
                      wrong()?.error
                    }}</span>
                  } @else {
                    <span class="hint" [id]="'book-limit-' + f.key + '-hint'">
                      {{ f.hint | t }} {{ 'It follows' | t }}
                      <span [class.num]="isSet(v, f)">{{ follows(v, f, p) }}</span>.
                    </span>
                  }
                </div>
              }
            </div>
            @if (ignored(); as text) {
              <p class="callout" data-tone="warn" role="status">{{ text }}</p>
            }
            <div class="field">
              <label for="book-limits-reason">{{ 'Reason' | t }}</label>
              <input
                id="book-limits-reason"
                class="input"
                autocomplete="off"
                maxlength="500"
                aria-describedby="book-limits-reason-hint"
                [attr.aria-invalid]="tried() && noReason() ? true : null"
                [value]="reason()"
                (input)="reason.set($any($event.target).value)"
              />
              @if (tried() && noReason()) {
                <span id="book-limits-reason-hint" class="error" role="alert">{{
                  'Say why, in a few words.' | t
                }}</span>
              } @else {
                <span id="book-limits-reason-hint" class="hint">{{
                  'Kept in the audit log.' | t
                }}</span>
              }
            </div>
          }
          <div class="sheet-actions">
            <button type="button" class="btn" (click)="close()">
              {{ (ignored() ? 'Close' : 'Cancel') | t }}
            </button>
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="!view() || busy()"
              [attr.aria-busy]="busy()"
            >
              {{ 'Save' | t }}
            </button>
          </div>
        </form>
      }
    </app-sheet>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .fields {
      display: grid;
      gap: var(--space-4);
      grid-template-columns: minmax(0, 1fr);

      @include bp.from-tablet {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    .field {
      align-content: start;
    }
  `,
})
export class PortfolioLimitsSheet {
  private readonly api = inject(PortfoliosService);
  private readonly toasts = inject(ToastService);

  protected readonly fields = LIMIT_FIELDS;
  protected readonly book = signal<PortfolioRef | null>(null);
  protected readonly view = signal<PortfolioLimitsView | null>(null);
  protected readonly failed = signal<unknown>(null);
  protected readonly draft = signal<LimitDraft>(draftOf({}));
  protected readonly reason = signal('');
  protected readonly tried = signal(false);
  protected readonly busy = signal(false);

  protected readonly noReason = computed(() => !reasonLongEnough(this.reason()));
  /** The first field to fix, once Save was tried. */
  protected readonly wrong = computed(() => {
    const parsed = this.tried() ? limitsOf(this.draft()) : null;
    return parsed?.error ? parsed : null;
  });
  /** The stored limits that change nothing, named, or null. */
  protected readonly ignored = computed(() => {
    const names = LIMIT_FIELDS.filter((f) => this.view()?.ignored.includes(f.key));
    return names.length
      ? t(
          'Looser than the limits this portfolio already follows, so it changes nothing: {names}.',
          { names: names.map((f) => t(f.label)).join(', ') },
        )
      : null;
  });

  async open(p: PortfolioRef): Promise<void> {
    this.view.set(null);
    this.failed.set(null);
    this.tried.set(false);
    this.reason.set('');
    this.book.set(p);
    try {
      const found = await this.api.limits(p.id);
      // Closed, or opened for another portfolio, while this one loaded.
      if (this.book() !== p) return;
      this.show(found);
    } catch (err) {
      if (this.book() === p) this.failed.set(err);
    }
  }

  protected close(): void {
    this.book.set(null);
  }

  protected patch(key: LimitKey, value: string): void {
    this.draft.update((d) => ({ ...d, [key]: value }));
  }

  /** Figures are mono, the words "No limit" stay in the text face. */
  protected isSet(v: PortfolioLimitsView, f: LimitField): boolean {
    return v.effective[f.key] !== null && v.effective[f.key] !== undefined;
  }

  protected follows(v: PortfolioLimitsView, f: LimitField, p: PortfolioRef): string {
    return shown(v.effective, f, p.base_currency);
  }

  protected async save(): Promise<void> {
    const p = this.book();
    const current = this.view();
    this.tried.set(true);
    const parsed = limitsOf(this.draft());
    if (!p || !current || this.busy() || parsed.limits === null || this.noReason()) return;
    // Limits set elsewhere that this form does not show stay as they are.
    const others = Object.fromEntries(
      Object.entries(current.mine).filter(([k]) => !LIMIT_FIELDS.some((f) => f.key === k)),
    );
    this.busy.set(true);
    try {
      const saved = await this.api.setLimits(
        p.id,
        { ...others, ...parsed.limits },
        this.reason().trim(),
      );
      this.toasts.success(t('Saved the limits of {name}.', { name: p.name }));
      if (this.book() !== p) return;
      if (saved.ignored.length) {
        this.tried.set(false);
        this.reason.set('');
        this.show(saved);
      } else {
        this.close();
      }
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }

  private show(v: PortfolioLimitsView): void {
    this.view.set(v);
    this.draft.set(draftOf(v.mine));
  }
}
