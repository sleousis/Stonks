import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { SymbolChangeView } from '../../api/models';
import { UniversesService } from '../../api/universes.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ToastService } from '../../core/notify/toast.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BusyButton } from '../../shared/ui/busy-button';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';

const TICKER = /^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Symbol change rows (REQ-UNIV-IDX-9), admins only: where a renamed
 * company's price history sits now. Each add and remove takes a reason
 * and is kept in the audit log. Bundled rows live in code and are read only.
 */
@Component({
  selector: 'app-symbol-changes',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, LoadingState, EmptyState, ErrorState],
  templateUrl: './symbol-changes.html',
  styleUrl: './symbol-changes.scss',
})
export class SymbolChanges {
  private readonly api = inject(UniversesService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  protected readonly rows = resource({ loader: () => this.api.symbolChanges() });
  protected readonly stored = computed(() =>
    (this.rows.hasValue() ? this.rows.value() : []).filter((r) => r.removable),
  );
  protected readonly bundled = computed(() =>
    (this.rows.hasValue() ? this.rows.value() : []).filter((r) => !r.removable),
  );

  protected readonly oldSymbol = signal('');
  protected readonly newSymbol = signal('');
  protected readonly validFrom = signal('');
  protected readonly validTo = signal('');
  protected readonly reason = signal('');
  protected readonly submitted = signal(false);
  protected readonly saving = signal(false);

  protected readonly errors = computed(() => {
    const out: Partial<Record<'old' | 'new' | 'from' | 'to' | 'reason', string>> = {};
    const old = this.oldSymbol().trim();
    const now = this.newSymbol().trim();
    if (!TICKER.test(old)) out.old = t('Enter the old ticker, like FB.US.');
    if (!TICKER.test(now)) out.new = t('Enter the new ticker, like META.US.');
    else if (old && old.toUpperCase() === now.toUpperCase())
      out.new = t('The new ticker must differ from the old one.');
    if (!DAY.test(this.validTo())) out.to = t('Pick the day of the change.');
    const from = this.validFrom();
    if (from && !DAY.test(from)) out.from = t('Pick a day or leave it empty.');
    else if (from && DAY.test(this.validTo()) && from > this.validTo())
      out.from = t('The first day must be on or before the change.');
    if (this.reason().trim().length < 3) out.reason = t('Say why in a few words.');
    return out;
  });

  protected readonly key = (r: SymbolChangeView) => `${r.old_symbol}|${r.valid_to}|${r.source}`;

  async add(): Promise<void> {
    this.submitted.set(true);
    if (Object.keys(this.errors()).length || this.saving()) return;
    this.saving.set(true);
    try {
      const row = await this.api.addSymbolChange({
        old_symbol: this.oldSymbol().trim(),
        new_symbol: this.newSymbol().trim(),
        valid_from: this.validFrom() || null,
        valid_to: this.validTo(),
        reason: this.reason().trim(),
      });
      this.toasts.success(
        t('Added {old} to {new}. Refresh the index universes that name it.', {
          old: row.old_symbol,
          new: row.new_symbol,
        }),
      );
      for (const field of [this.oldSymbol, this.newSymbol, this.validFrom, this.validTo]) {
        field.set('');
      }
      this.reason.set('');
      this.submitted.set(false);
      this.rows.reload();
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.saving.set(false);
    }
  }

  async remove(row: SymbolChangeView): Promise<void> {
    const reason = await this.confirm.confirmWithReason({
      title: t('Remove {old} to {new}?', { old: row.old_symbol, new: row.new_symbol }),
      message: t(
        'Index universes that name {old} read its history from {old} again after their next refresh.',
        {
          old: row.old_symbol,
        },
      ),
      confirmLabel: t('Remove'),
      tone: 'danger',
    });
    if (reason === null) return;
    try {
      await this.api.removeSymbolChange({
        old_symbol: row.old_symbol,
        valid_to: row.valid_to,
        source: row.source,
        reason,
      });
      this.toasts.success(
        t('Removed {old} to {new}.', { old: row.old_symbol, new: row.new_symbol }),
      );
      this.rows.reload();
    } catch {
      // The error interceptor already showed the API's message.
    }
  }
}
