import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import type { TaxSettingsView } from '../../api/models';
import { formatDateTime } from '../../core/format/format';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PermissionNote } from '../../shared/ui/permission-note';

const PLACES: Record<TaxSettingsView['jurisdiction'], string> = {
  us: msg('United States'),
  eu: msg('European Union'),
  uk: msg('United Kingdom'),
  cy: msg('Cyprus'),
};

/**
 * The tax settings as text, for someone who may read the portfolio but not
 * change it (REQ-BOOKS-ROLE-2): the choices that apply, and no control.
 */
@Component({
  selector: 'app-tax-settings-view',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PermissionNote, TranslatePipe],
  template: `
    <dl class="facts">
      @for (r of rows(); track r.label) {
        <div>
          <dt>{{ r.label }}</dt>
          <dd>{{ r.value }}</dd>
        </div>
      }
    </dl>
    @if (settings().coverage; as coverage) {
      <p class="hint">{{ coverage }}</p>
    }
    @if (settings().updated_at; as at) {
      <p class="hint">{{ 'Last changed {when}' | t: { when: when(at) } }}</p>
    }
    <app-permission-note permission="portfolio.manage" />
  `,
  styles: `
    :host {
      display: block;
    }
    .facts {
      margin: 0 0 var(--space-3);
    }
    .facts > div {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-1) var(--space-4);
      padding: 11px 0;
      border-bottom: 1px solid var(--rule);
    }
    dt {
      color: var(--ink-2);
    }
    dd {
      margin: 0;
      font-weight: var(--weight-semibold);
      text-align: right;
    }
    .hint {
      max-width: var(--measure);
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class TaxSettingsReadOnly {
  readonly settings = input.required<TaxSettingsView>();

  protected readonly when = (at: string) => formatDateTime(at);
  protected readonly rows = computed(() => {
    const s = this.settings();
    const rows = [
      { label: t('Base currency'), value: s.base_currency },
      { label: t('Where you file'), value: t(PLACES[s.jurisdiction]) },
    ];
    if (s.jurisdiction === 'cy') {
      rows.push({
        label: t('Cyprus domicile'),
        value: s.domicile === 'domiciled' ? t('Domiciled') : t('Non-domiciled'),
      });
    }
    // UK share matching decides the order, so there is no lot method to show.
    if (s.jurisdiction !== 'uk') {
      rows.push({
        label: t('Lots a sale closes'),
        value: s.lot_method === 'fifo' ? t('Oldest first (FIFO)') : t('Specific lots'),
      });
    }
    if (s.jurisdiction === 'us') {
      rows.push({ label: t('Wash sale adjustment'), value: s.wash_sales ? t('On') : t('Off') });
    }
    return rows;
  });
}
