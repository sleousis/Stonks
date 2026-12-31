import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';

import type { LegalKind } from '../../api/account.service';
import { AuthService } from '../../api/auth.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { PublicSheet } from '../signup/public-sheet';
import { LEGAL_TITLES } from './legal-links';
import { LegalNav } from './legal-nav';
import { LegalTextView } from './legal-text';

const KINDS: readonly LegalKind[] = ['terms', 'privacy', 'risk'];

/** `/legal/terms`, `/legal/privacy`, `/legal/risk`: readable signed in or not. */
@Component({
  selector: 'app-legal-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, LegalTextView, LegalNav, LoadingState, ErrorState, TranslatePipe],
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
        <!-- As tall as the screen, and the links wait for the text: nothing
             moves when it comes (REQ-UX-PAGE-8). -->
        <app-loading-state class="ps-hold" [label]="'Loading the text' | t" [rows]="8" />
      } @else if (doc.error(); as err) {
        <app-error-state
          [title]="'Could not load the text' | t"
          [error]="err"
          (retry)="doc.reload()"
        />
      } @else if (doc.hasValue()) {
        <app-legal-text [markdown]="doc.value().text" />
      }
      @if (!doc.isLoading()) {
        <app-legal-nav [current]="kind()" />
      }
    </app-public-sheet>
  `,
})
export class LegalPage {
  private readonly auth = inject(AuthService);

  /** The route's `:kind`. */
  readonly kind = input<string>('terms');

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
    // An empty line holds the place, so the text does not move down when it comes.
    return d
      ? t('Version {version}', { version: d.version })
      : this.doc.isLoading()
        ? '\u00a0'
        : '';
  });
}
