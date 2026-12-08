import { ChangeDetectionStrategy, Component, inject, input, output, resource } from '@angular/core';

import { AuthService } from '../../api/auth.service';
import type { LegalKind } from '../../api/account.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { Sheet } from '../../shared/ui/sheet';
import { formMessage } from '../signup/signup-copy';
import { LegalTextView } from './legal-text';

/** The documents' names as titles, before the server's text arrives. */
export const LEGAL_TITLES: Readonly<Record<LegalKind, string>> = {
  terms: msg('Terms'),
  privacy: msg('Privacy notice'),
  risk: msg('Risk notice'),
};

/**
 * A legal text read without leaving the form (sign-up, consent): a sheet
 * that is a centred card on larger screens and full screen on phones.
 */
@Component({
  selector: 'app-legal-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, LegalTextView, TranslatePipe],
  template: `
    <app-sheet
      [open]="!!kind()"
      [wide]="true"
      labelledBy="legal-sheet-title"
      (dismiss)="closed.emit()"
    >
      @if (kind(); as k) {
        <div class="sheet-form legal-sheet">
          <h2 id="legal-sheet-title">
            {{ (doc.hasValue() ? doc.value().title : null) ?? (titles[k] | t) }}
          </h2>
          <div class="legal-scroll" tabindex="0" [attr.aria-label]="titles[k] | t">
            @if (doc.isLoading()) {
              <p class="muted" role="status">{{ 'Loading…' | t }}</p>
            } @else if (doc.error(); as err) {
              <p class="callout" data-tone="error" role="alert">{{ message(err) }}</p>
            } @else if (doc.hasValue()) {
              @let d = doc.value();
              <p class="legal-version num">{{ 'Version {version}' | t: { version: d.version } }}</p>
              <app-legal-text [markdown]="d.text" />
            }
          </div>
          <div class="sheet-actions">
            <a class="btn" [href]="'/legal/' + k" target="_blank" rel="noopener">{{
              'Open in a new tab' | t
            }}</a>
            <button type="button" class="btn btn-primary" (click)="closed.emit()">
              {{ 'Close' | t }}
            </button>
          </div>
        </div>
      }
    </app-sheet>
  `,
  styles: `
    .legal-sheet {
      max-height: calc(100dvh - 32px);
      grid-template-rows: auto minmax(0, 1fr) auto;
    }
    .legal-scroll {
      overflow: auto;
      max-height: 60dvh;
      padding-right: var(--space-2);
      border-radius: var(--r-ctl);
    }
    .legal-version {
      margin: 0 0 var(--space-3);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .btn {
      min-height: var(--touch-min);
    }
    @media (max-width: 599.98px) {
      .legal-sheet {
        max-height: none;
      }
      .legal-scroll {
        max-height: none;
      }
    }
  `,
})
export class LegalSheet {
  private readonly auth = inject(AuthService);

  readonly kind = input<LegalKind | null>(null);
  readonly closed = output<void>();

  protected readonly titles = LEGAL_TITLES;
  protected readonly doc = resource({
    params: () => this.kind() ?? undefined,
    loader: ({ params }) => this.auth.legal(params),
  });

  protected message(err: unknown): string {
    return formMessage(err);
  }
}
