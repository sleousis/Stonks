import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { type ThemeMode, ThemeService } from '../../core/theme/theme.service';
import { DisplayPrefs } from '../../shared/ui/display-prefs';
import { Segmented } from '../../shared/ui/segmented';

/**
 * Display on Profile (F24): the theme, numbers and dates, and the keyboard
 * shortcuts. They are a person's own choices, so they sit with the account
 * rather than in a Settings page shared with the server. The shortcuts hide
 * on touch screens, where there is no keyboard to press them on (F133).
 */
@Component({
  selector: 'app-profile-display',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DisplayPrefs, Segmented],
  template: `
    <section id="display" class="page-section" aria-labelledby="profile-display-title">
      <div class="section-head">
        <h2 id="profile-display-title">Display</h2>
        <span class="muted">Now {{ theme.resolved() }}</span>
      </div>
      <div class="setting-row theme-row">
        <div class="setting-text">
          <h3 id="theme-title">Theme</h3>
          <p class="muted">The top bar stays dark in both themes.</p>
        </div>
        <app-segmented
          label="Theme"
          [options]="themes"
          [value]="theme.mode()"
          (valueChange)="theme.setMode($any($event))"
        />
      </div>
      <app-display-prefs />
      <div class="keys" aria-labelledby="keys-title" role="group">
        <h3 id="keys-title">Keyboard</h3>
        <dl class="fact-list">
          <div>
            <dt>Search pages, strategies, tickers and jobs, or run a command</dt>
            <dd>
              <kbd>Ctrl</kbd> <kbd>K</kbd> <span class="muted">or</span> <kbd>⌘</kbd> <kbd>K</kbd>
            </dd>
          </div>
          <div>
            <dt>Every shortcut</dt>
            <dd><kbd>?</kbd></dd>
          </div>
          <div>
            <dt>Jump to a page</dt>
            <dd><kbd>g</kbd> <span class="muted">then a letter</span></dd>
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
  protected readonly themes: readonly { value: ThemeMode; label: string }[] = [
    { value: 'system', label: 'System' },
    { value: 'light', label: 'Light' },
    { value: 'dark', label: 'Dark' },
  ];
}
