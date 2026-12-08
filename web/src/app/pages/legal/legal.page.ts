import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { LegalKind } from '../../api/account.service';
import { AuthService } from '../../api/auth.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PublicSheet } from '../signup/public-sheet';
import { formMessage } from '../signup/signup-copy';
import { LEGAL_TITLES } from './legal-sheet';
import { LegalTextView } from './legal-text';

const KINDS: readonly LegalKind[] = ['terms', 'privacy', 'risk'];

/** `/legal/terms`, `/legal/privacy`, `/legal/risk`: readable signed in or not. */
@Component({
  selector: 'app-legal-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, LegalTextView, RouterLink, TranslatePipe],
  template: `
    <app-public-sheet
      [heading]="title()"
      [subtitle]="subtitle()"
      [stamp]="'Notice' | t"
      [wide]="true"
    >
      @if (!known()) {
        <p class="lead">
          {{
            'There is no such document. Stonks has Terms, a Privacy notice and a Risk notice.' | t
          }}
        </p>
      } @else if (doc.isLoading()) {
        <p class="quiet-line" role="status">{{ 'Loading…' | t }}</p>
      } @else if (doc.error(); as err) {
        <p class="callout" data-tone="error" role="alert">{{ message(err) }}</p>
      } @else if (doc.hasValue()) {
        <app-legal-text [markdown]="doc.value().text" />
      }
      <nav class="links" [attr.aria-label]="'Other notices' | t">
        @for (k of kinds; track k) {
          @if (k !== kind()) {
            <a class="text-link" [routerLink]="['/legal', k]">{{ titles[k] | t }}</a>
          }
        }
        <a class="text-link quiet" routerLink="/landing">{{ 'Back to Stonks' | t }}</a>
      </nav>
    </app-public-sheet>
  `,
})
export class LegalPage {
  private readonly auth = inject(AuthService);

  /** The route's `:kind`. */
  readonly kind = input<string>('terms');

  protected readonly kinds = KINDS;
  protected readonly titles = LEGAL_TITLES;
  protected readonly known = computed(() => KINDS.includes(this.kind() as LegalKind));
  protected readonly doc = resource({
    params: () => (this.known() ? (this.kind() as LegalKind) : undefined),
    loader: ({ params }) => this.auth.legal(params),
  });
  protected readonly title = computed(() =>
    this.known()
      ? ((this.doc.hasValue() ? this.doc.value() : null)?.title ??
        LEGAL_TITLES[this.kind() as LegalKind])
      : msg('Not found'),
  );
  protected readonly subtitle = computed(() => {
    const d = this.doc.hasValue() ? this.doc.value() : null;
    return d ? t('Version {version}', { version: d.version }) : '';
  });

  protected message(err: unknown): string {
    return formMessage(err);
  }
}
