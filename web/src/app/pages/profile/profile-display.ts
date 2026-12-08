import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { type ThemeMode, ThemeService } from '../../core/theme/theme.service';
import { DisplayPrefs } from '../../shared/ui/display-prefs';
import { Segmented } from '../../shared/ui/segmented';
import { LANGUAGES, type Language } from '../../core/i18n/language';
import { LanguageService } from '../../core/i18n/language.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Display on Profile (F24): the theme, the console language
 * (REQ-QUAL-I18N-9), numbers and dates, and the keyboard
 * shortcuts. They are a person's own choices, so they sit with the account
 * rather than in a Settings page shared with the server. The shortcuts hide
 * on touch screens, where there is no keyboard to press them on (F133).
 */
@Component({
  selector: 'app-profile-display',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DisplayPrefs, Segmented],
  template: `
    <section id="display" class="page-section" aria-labelledby="profile-display-title">
      <div class="section-head">
        <h2 id="profile-display-title">{{ 'Display' | t }}</h2>
        <span class="muted">{{ now() }}</span>
      </div>
      <div class="setting-row theme-row">
        <div class="setting-text">
          <h3 id="language-title">{{ 'Language' | t }}</h3>
          <p class="muted">{{ 'Words on every page. Numbers keep your region format.' | t }}</p>
        </div>
        <app-segmented
          [label]="'Language' | t"
          [options]="languages"
          [translate]="false"
          [value]="language.language()"
          (valueChange)="language.set($any($event))"
        />
      </div>
      <div class="setting-row theme-row">
        <div class="setting-text">
          <h3 id="theme-title">{{ 'Theme' | t }}</h3>
          <p class="muted">{{ 'The top bar stays dark in both themes.' | t }}</p>
        </div>
        <app-segmented
          [label]="'Theme' | t"
          [options]="themes"
          [value]="theme.mode()"
          (valueChange)="theme.setMode($any($event))"
        />
      </div>
      <app-display-prefs />
      <div class="keys" aria-labelledby="keys-title" role="group">
        <h3 id="keys-title">{{ 'Keyboard' | t }}</h3>
        <dl class="fact-list">
          <div>
            <dt>{{ 'Search pages, strategies, tickers and jobs, or run a command' | t }}</dt>
            <dd>
              <kbd>Ctrl</kbd> <kbd>K</kbd> <span class="muted">{{ 'or' | t }}</span> <kbd>⌘</kbd>
              <kbd>K</kbd>
            </dd>
          </div>
          <div>
            <dt>{{ 'Every shortcut' | t }}</dt>
            <dd><kbd>?</kbd></dd>
          </div>
          <div>
            <dt>{{ 'Jump to a page' | t }}</dt>
            <dd>
              <kbd>g</kbd> <span class="muted">{{ 'then a letter' | t }}</span>
            </dd>
          </div>
        </dl>
      </div>
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    .theme-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3) var(--space-6);
      padding-block: var(--space-4);
      border-bottom: 1px solid var(--rule);
    }
    .theme-row h3,
    .keys h3 {
      margin: 0;
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .theme-row p {
      margin: var(--space-1) 0 0;
    }
    .keys {
      display: grid;
      gap: var(--space-3);
      margin-top: var(--space-6);
    }
    .keys dt {
      color: var(--ink-2);
    }
    .keys dd {
      display: inline-flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: flex-end;
      gap: var(--space-1);
      font-family: var(--font-sans);
      font-size: var(--text-sm);
    }
    /* No keyboard to press them on (F133). */
    @include bp.coarse {
      .keys {
        display: none;
      }
    }
  `,
})
export class ProfileDisplay {
  protected readonly theme = inject(ThemeService);
  protected readonly language = inject(LanguageService);
  /** Each language named in its own words, so anyone can find theirs. */
  protected readonly languages: readonly { value: Language; label: string }[] = LANGUAGES;
  protected readonly now = computed(() =>
    t('Now {mode}', { mode: t(this.theme.resolved() === 'dark' ? msg('dark') : msg('light')) }),
  );
  protected readonly themes: readonly { value: ThemeMode; label: string }[] = [
    { value: 'system', label: msg('System') },
    { value: 'light', label: msg('Light') },
    { value: 'dark', label: msg('Dark') },
  ];
}
