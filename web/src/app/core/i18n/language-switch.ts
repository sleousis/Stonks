import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';

import { LANGUAGES, type Language } from './language';
import { LanguageService } from './language.service';
import { TranslatePipe } from './translate.pipe';

/** The short marks on the switch; the full name is read out with each. */
const SHORT: Readonly<Record<Language, string>> = { en: 'EN', el: 'ΕΛ' };

/**
 * The small EN / ΕΛ switch on signed-out pages (landing, sign-in), where
 * there is no account menu (REQ-QUAL-I18N-9). Each option carries its own
 * `lang`, so a screen reader says "Ελληνικά" in Greek. One press switches
 * the page in place; the choice is kept on this browser, and the account's
 * language wins after sign-in (LanguageService).
 *
 * `tone="chrome"` sits on the ink chrome bar (the landing strip).
 */
@Component({
  selector: 'app-language-switch',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  host: { '[attr.data-tone]': 'tone()' },
  template: `
    <div class="switch" role="group" [attr.aria-label]="'Language' | t">
      @for (l of languages; track l.value) {
        <button
          type="button"
          [attr.lang]="l.value"
          [attr.aria-pressed]="service.language() === l.value"
          (click)="service.set(l.value)"
        >
          <span aria-hidden="true">{{ short[l.value] }}</span>
          <span class="visually-hidden">{{ l.label }}</span>
        </button>
      }
    </div>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: inline-flex;
      --switch-ink: var(--ink-2);
      --switch-edge: var(--rule-strong);
      --switch-on-bg: var(--raise);
      --switch-on-ink: var(--accent);
      --switch-on-edge: var(--accent-line);
    }
    :host([data-tone='chrome']) {
      --switch-ink: var(--chrome-muted);
      --switch-edge: var(--chrome-rule);
      --switch-on-bg: transparent;
      --switch-on-ink: var(--chrome-ink);
      --switch-on-edge: var(--chrome-ink);
    }
    .switch {
      display: inline-flex;
      gap: 2px;
      padding: 2px;
      border: 1px solid var(--switch-edge);
      border-radius: var(--r-ctl);
    }
    button {
      min-width: 36px;
      min-height: 28px;
      padding: 0 var(--space-2);
      border: 1px solid transparent;
      border-radius: var(--r-tag);
      background: none;
      color: var(--switch-ink);
      font: inherit;
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
      letter-spacing: 0.04em;
      cursor: pointer;
    }
    button:hover {
      color: var(--switch-on-ink);
    }
    button[aria-pressed='true'] {
      border-color: var(--switch-on-edge);
      background: var(--switch-on-bg);
      color: var(--switch-on-ink);
    }
    @include bp.phone {
      button {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
    }
    @include bp.coarse {
      button {
        min-width: var(--touch-min);
        min-height: var(--touch-min);
      }
    }
  `,
})
export class LanguageSwitch {
  /** `page` on the page background, `chrome` on the ink chrome bar. */
  readonly tone = input<'page' | 'chrome'>('page');

  protected readonly service = inject(LanguageService);
  protected readonly languages = LANGUAGES;
  protected readonly short = SHORT;
}
