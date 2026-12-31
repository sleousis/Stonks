import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';

import { formatDateTime, formatMoney, formatPercent } from '../../core/format/format';
import { type FormatPrefs, FormatService, LOCALE_OPTIONS } from '../../core/format/format.service';
import { TimeZoneService } from '../../core/format/time-zone.service';
import { PrivacyService } from '../../core/privacy/privacy.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { WholeFigures } from './whole-figures';

const SAMPLE_TIME = '2026-09-26T14:05:00Z';

/**
 * Settings panel: language and region for numbers, time zone for times, and
 * the date style. Shows a live sample so the effect is obvious.
 */
@Component({
  selector: 'app-display-prefs',
  imports: [TranslatePipe, WholeFigures],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="panel" aria-labelledby="display-title">
      <div class="panel-head">
        <h3 id="display-title">{{ 'Numbers and dates' | t }}</h3>
      </div>
      <div class="panel-body form-grid">
        <div class="field">
          <label for="pref-locale">{{ 'Region format' | t }}</label>
          <select
            id="pref-locale"
            class="input"
            aria-describedby="pref-sample"
            (change)="set('locale', $any($event.target).value)"
          >
            <option value="" [selected]="locale() === null">
              {{ 'Browser default ({value})' | t: { value: fmt.browser.locale } }}
            </option>
            @for (o of locales; track o.value) {
              <option [value]="o.value" [selected]="locale() === o.value">
                {{ o.label }}
              </option>
            }
          </select>
        </div>
        <div class="field">
          <label for="pref-zone">{{ 'Time zone' | t }}</label>
          <select
            id="pref-zone"
            class="input"
            aria-describedby="pref-zone-hint pref-sample"
            (change)="setZone($any($event.target).value)"
          >
            <option value="" [selected]="zone() === null">
              {{ 'Browser default ({value})' | t: { value: fmt.browser.timeZone } }}
            </option>
            @for (z of zones; track z) {
              <option [value]="z" [selected]="zone() === z">{{ z }}</option>
            }
          </select>
          <span id="pref-zone-hint" class="hint">{{
            'Every time you see, your quiet hours and your daily summary use it.' | t
          }}</span>
        </div>
        <fieldset class="styles">
          <legend>{{ 'Dates' | t }}</legend>
          <label class="check">
            <input
              type="radio"
              name="date-style"
              value="iso"
              [checked]="prefs().dateStyle === 'iso'"
              (change)="setDateStyle('iso')"
            />
            2026-09-26
          </label>
          <label class="check">
            <input
              type="radio"
              name="date-style"
              value="locale"
              [checked]="prefs().dateStyle === 'locale'"
              (change)="setDateStyle('locale')"
            />
            {{ 'Region format' | t }}
          </label>
        </fieldset>
        <label class="check">
          <input
            type="checkbox"
            aria-describedby="pref-privacy-hint"
            [checked]="privacy.hidden()"
            (change)="privacy.set($any($event.target).checked)"
          />
          {{ 'Hide money amounts on this device' | t }}
        </label>
        <p id="pref-privacy-hint" class="hint">
          {{ 'For sharing a screen. Percentages stay. Press h, or Alt+Shift+H, anywhere.' | t }}
        </p>
        <p id="pref-sample" class="sample" aria-live="polite">
          {{ 'Looks like' | t }} <app-whole-figures class="num" [text]="sample()" />
        </p>
      </div>
    </section>
  `,
  styles: `
    :host {
      display: block;
    }
    .form-grid {
      max-width: none;
    }
    /* A select of a few words never runs the full column width. */
    .field {
      max-width: 32rem;
    }
    .styles {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2) var(--space-5);
      margin: 0;
      padding: 0;
      border: 0;
    }
    legend {
      width: 100%;
      margin-bottom: var(--space-1);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .hint {
      margin: 0;
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .sample {
      font-size: var(--text-sm);
      color: var(--ink-2);
      overflow-wrap: anywhere;
    }
    .sample .num {
      color: var(--ink);
      font-weight: var(--weight-medium);
      white-space: normal;
    }
  `,
})
export class DisplayPrefs {
  protected readonly privacy = inject(PrivacyService);
  protected readonly fmt = inject(FormatService);
  protected readonly prefs = this.fmt.prefs;
  protected readonly locales = LOCALE_OPTIONS;
  protected readonly zones = this.fmt.timeZones();

  private readonly timeZone = inject(TimeZoneService);
  /** The zone on the account, else this device's choice; null is the browser's. */
  protected readonly zone = computed(() => this.fmt.accountZone() ?? this.prefs().timeZone);
  /** The region format on the account, else this device's choice; null is the browser's. */
  protected readonly locale = computed(() => this.fmt.accountLocale() ?? this.prefs().locale);

  protected readonly sample = computed(() => {
    this.fmt.active();
    return `${formatMoney(12345.678, { currency: 'EUR' })} · ${formatPercent(0.0425, { signed: true })} · ${formatDateTime(SAMPLE_TIME)}`;
  });

  protected set(key: 'locale', value: string): void {
    // Kept on the account when signed in (REQ-QUAL-I18N-4). A refusal shows
    // as a toast, and the select goes back to the old format.
    if (key === 'locale') this.timeZone.chooseLocale(value || null).catch(() => undefined);
  }

  protected setZone(value: string): void {
    // A refusal shows as a toast, and the select goes back to the old zone.
    this.timeZone.choose(value || null).catch(() => undefined);
  }

  protected setDateStyle(style: FormatPrefs['dateStyle']): void {
    this.fmt.update({ dateStyle: style });
  }
}
