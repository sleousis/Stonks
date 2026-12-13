import { ChangeDetectionStrategy, Component, inject, input, resource } from '@angular/core';

import { AuthService } from '../../api/auth.service';
import { formatDateTime } from '../../core/format/format';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/**
 * The last 20 uses of one API token (REQ-API-AUTH-20): when, from which
 * address and for which part of the API. An address or a part you do not
 * know means the token leaked. Opened from the token's row on Profile.
 */
@Component({
  selector: 'app-token-uses',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ErrorState, LoadingState, TranslatePipe],
  template: `
    @if (uses.error(); as err) {
      <app-error-state
        [title]="'Could not load the uses' | t"
        [error]="err"
        (retry)="uses.reload()"
      />
    } @else if (!uses.hasValue()) {
      <app-loading-state [label]="'Loading the uses' | t" [rows]="2" />
    } @else if (uses.value().length === 0) {
      <p class="muted">{{ 'No uses noted yet.' | t }}</p>
    } @else {
      <p class="muted">
        {{ 'The last 20 uses. Revoke the token if you do not know an address.' | t }}
      </p>
      <ul [attr.aria-label]="'Last uses of {name}' | t: { name: name() }">
        @for (use of uses.value(); track $index) {
          <li>
            <time class="num" [attr.datetime]="use.used_at">{{ formatDateTime(use.used_at) }}</time>
            <span>{{ use.place }}{{ use.ip ? ' · ' + use.ip : '' }}</span>
            <span class="muted">{{ use.route_group }}</span>
          </li>
        }
      </ul>
    }
  `,
  styles: `
    :host {
      display: block;
      font-size: var(--text-sm);
      font-weight: var(--weight-regular);
    }
    p {
      margin: 0 0 var(--space-2);
    }
    ul {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    li {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--space-4);
      padding: var(--space-1) 0;
      overflow-wrap: anywhere;
    }
  `,
})
export class TokenUses {
  private readonly api = inject(AuthService);

  readonly tokenId = input.required<string>();
  readonly name = input.required<string>();

  protected readonly formatDateTime = formatDateTime;
  protected readonly uses = resource({
    params: () => this.tokenId(),
    loader: ({ params }) => this.api.tokenUses(params),
  });
}
