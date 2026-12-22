import { ChangeDetectionStrategy, Component, inject, resource } from '@angular/core';

import { AuthService } from '../../api/auth.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PublicSheet } from '../signup/public-sheet';
import { formMessage } from '../signup/signup-copy';
import { LegalNav } from './legal-nav';

/**
 * `/legal/contact`: who to write to about Stonks or your personal data,
 * readable signed in or not (REQ-QUAL-COMP-7). The address is a system
 * setting an admin fills in (REQ-QUAL-PRIV-1), never part of the app.
 */
@Component({
  selector: 'app-contact-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PublicSheet, LegalNav, TranslatePipe],
  template: `
    <app-public-sheet [heading]="'Contact' | t" [stamp]="'Notice' | t" [wide]="true">
      @if (contact.isLoading()) {
        <p class="quiet-line" role="status">{{ 'Loading…' | t }}</p>
      } @else if (contact.error(); as err) {
        <p class="callout" data-tone="error" role="alert">{{ message(err) }}</p>
      } @else if (contact.hasValue()) {
        @if (contact.value().email; as email) {
          <p class="lead">
            {{ 'Write to us about your account, your personal data or these notices.' | t }}
          </p>
          <p>
            <a class="text-link address" [href]="'mailto:' + email">{{ email }}</a>
          </p>
        } @else {
          <p class="lead">
            {{
              'No contact address is set yet. Ask the person who runs this Stonks, or the one who told you about it.'
                | t
            }}
          </p>
        }
      }
      <app-legal-nav current="contact" />
    </app-public-sheet>
  `,
  styles: `
    p {
      margin: 0;
    }
    .address {
      display: inline-flex;
      align-items: center;
      min-height: var(--touch-min);
      overflow-wrap: anywhere;
    }
  `,
})
export class ContactPage {
  private readonly auth = inject(AuthService);
  protected readonly contact = resource({ loader: () => this.auth.contact() });

  protected message(err: unknown): string {
    return formMessage(err);
  }
}
