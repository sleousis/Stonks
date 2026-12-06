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
import { PublicSheet } from '../signup/public-sheet';
import { formMessage } from '../signup/signup-copy';
import { LEGAL_TITLES } from './legal-sheet';
import { LegalTextView } from './legal-text';

const KINDS: readonly LegalKind[] = ['terms', 'privacy', 'risk'];

/** `/legal/terms`, `/legal/privacy`, `/legal/risk`: readable signed in or not. */
@Component({
  selector: 'app-legal-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, LegalTextView, RouterLink],
  template: `
    <app-public-sheet [heading]="title()" [subtitle]="subtitle()" stamp="Notice" [wide]="true">
      @if (!known()) {
        <p class="lead">
          There is no such document. Stonks has Terms, a Privacy notice and a Risk notice.
        </p>
      } @else if (doc.isLoading()) {
        <p class="quiet-line" role="status">Loading…</p>
      } @else if (doc.error(); as err) {
        <p class="callout" data-tone="error" role="alert">{{ message(err) }}</p>
      } @else if (doc.hasValue()) {
        <app-legal-text [markdown]="doc.value().text" />
      }
      <nav class="links" aria-label="Other notices">
        @for (k of kinds; track k) {
          @if (k !== kind()) {
            <a class="text-link" [routerLink]="['/legal', k]">{{ titles[k] }}</a>
          }
        }
        <a class="text-link quiet" routerLink="/landing">Back to Stonks</a>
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
      : 'Not found',
  );
  protected readonly subtitle = computed(() => {
    const d = this.doc.hasValue() ? this.doc.value() : null;
    return d ? `Version ${d.version}` : '';
  });

  protected message(err: unknown): string {
    return formMessage(err);
  }
}
