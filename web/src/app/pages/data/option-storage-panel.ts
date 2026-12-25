import { ChangeDetectionStrategy, Component, computed, inject, resource } from '@angular/core';

import { OptionsService } from '../../api/options.service';
import { formatDate, formatNumber } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { keepLoaded, loadedAt } from '../../shared/ui/data-table/keep-latest';
import { RefreshNote } from '../../shared/ui/refresh-note';
import { ErrorState } from '../../shared/ui/states';

/** "12.3 MB": bytes in megabytes with one decimal. */
export function megabytes(bytes: number): string {
  return `${formatNumber(bytes / 1e6, { digits: 1, fixed: true })} MB`;
}

/**
 * Option quote rows and size per underlying (REQ-ADV-OPTDATA-16), so an
 * admin sees the lake grow. Size is an estimate before compression. The
 * panel stays hidden until a chain is stored. `[retention]
 * option_quote_days` bounds it (docs/retention.md).
 */
@Component({
  selector: 'app-option-storage-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, ErrorState, RefreshNote],
  template: `
    @if (rows().length ? null : list.error(); as err) {
      <app-error-state
        [title]="'Could not load the stored option chains' | t"
        [error]="err"
        (retry)="list.reload()"
      />
    } @else if (rows().length) {
      <section class="page-section" aria-labelledby="opt-store-title">
        <header class="section-head">
          <h2 id="opt-store-title">{{ 'Stored option chains' | t }}</h2>
        </header>
        @if (list.error()) {
          <app-refresh-note [at]="readAt()" (retry)="list.reload()" />
        }
        <div class="section-body">
          <div
            class="scroll"
            tabindex="0"
            role="region"
            [attr.aria-label]="'Stored option chains table' | t"
          >
            <table>
              <thead>
                <tr>
                  <th scope="col">{{ 'Underlying' | t }}</th>
                  <th scope="col">{{ 'From' | t }}</th>
                  <th scope="col">{{ 'To' | t }}</th>
                  <th scope="col" class="num">{{ 'Days' | t }}</th>
                  <th scope="col" class="num">{{ 'Rows' | t }}</th>
                  <th scope="col" class="num">{{ 'Size' | t }}</th>
                </tr>
              </thead>
              <tbody>
                @for (u of rows(); track u.underlying) {
                  <tr>
                    <th scope="row">{{ u.underlying }}</th>
                    <td>{{ date(u.first_day) }}</td>
                    <td>{{ date(u.last_day) }}</td>
                    <td class="num">{{ number(u.days) }}</td>
                    <td class="num">{{ number(u.rows ?? 0) }}</td>
                    <td class="num">{{ size(u.bytes ?? 0) }}</td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          <p class="note">
            {{
              'Sizes are estimates before compression. A retention setting can keep only the latest days.'
                | t
            }}
          </p>
        </div>
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      max-width: 100%;
      margin-top: 1.5rem;
    }
    .scroll {
      overflow-x: auto;
      max-width: 100%;
    }
    table {
      border-collapse: collapse;
      min-width: 100%;
    }
    th,
    td {
      padding: 0.4rem 0.6rem;
      border-bottom: 1px solid var(--rule);
      text-align: left;
      white-space: nowrap;
    }
    .num {
      text-align: right;
      font-variant-numeric: tabular-nums;
    }
    .note {
      margin: 0.5rem 0 0;
      font-size: var(--text-body);
    }
  `,
})
export class OptionStoragePanel {
  private readonly api = inject(OptionsService);
  protected readonly list = resource({ loader: () => this.api.underlyings() });
  private readonly last = keepLoaded(this.list);
  protected readonly readAt = loadedAt(this.list);
  protected readonly rows = computed(() => this.last() ?? []);

  protected date(d: string): string {
    return formatDate(d);
  }

  protected number(n: number): string {
    return formatNumber(n, { digits: 0 });
  }

  protected size(bytes: number): string {
    return megabytes(bytes);
  }
}
