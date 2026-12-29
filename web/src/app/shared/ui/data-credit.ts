import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { IngestService } from '../../api/ingest.service';
import { SessionService } from '../../core/auth/session.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { sourceLabel } from '../../pages/data/data-labels';

/**
 * Names the provider the market data comes from, "Market data: EODHD", in
 * small muted type under every page of the shell (REQ-QUAL-COMP-4: the
 * vendor's licence, owner decision S4). The provider is the server's default
 * source when it is set up. Read once per page load; a failed read shows
 * nothing (the footer is never an error).
 */
@Component({
  selector: 'app-data-credit',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `@if (provider(); as name) {
    <span>{{ 'Market data: {provider}' | t: { provider: name } }}</span>
  }`,
  styles: `
    :host {
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class DataCredit {
  private readonly api = inject(IngestService);
  private readonly session = inject(SessionService);
  /** Read once someone who may read is signed in (no read, no request). */
  protected readonly sources = resource({
    params: () => (this.session.canRead() ? true : undefined),
    loader: () => this.api.sourcesQuietly(),
  });
  protected readonly provider = computed(() => {
    if (!this.sources.hasValue()) return '';
    const main = this.sources.value().find((s) => s.default && s.configured);
    return main ? sourceLabel(main.id) : '';
  });
}
