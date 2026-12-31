import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  effect,
  inject,
  resource,
  signal,
} from '@angular/core';

import type { SystemSettingView } from '../../api/generated/types.gen';
import { SystemService } from '../../api/system.service';
import { AuthService } from '../../api/auth.service';
import { StepUpService } from '../../core/auth/step-up.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { ApiError } from '../../core/http/api-error';
import { formatAgo, formatDateTime } from '../../core/format/format';
import { ToastService } from '../../core/notify/toast.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { jobLabel } from '../../core/schedule/job-labels';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';
import { SettingsDraft } from './settings-draft';
import { warnBeforeUnload } from '../../core/router/unsaved-changes';

/** A field's value as the input holds it: text for numbers and lists, a flag for switches. */
type Raw = string | boolean;

/** How a setting is edited, read from its key, value, default and choices. */
export type SettingKind =
  'bool' | 'number' | 'percent' | 'choice' | 'multi' | 'list' | 'pairs' | 'json' | 'text';

/** The shortest reason the audit log accepts. */
export const MIN_REASON = 5;

/**
 * The groups in the order the form shows them, with their headings. When a
 * change applies is said once per group (F135), not under every field. The
 * system policy is named apart from each person's own stricter limits (F88).
 */
export const GROUPS: readonly { id: SystemSettingView['group']; label: string; help: string }[] = [
  {
    id: 'risk',
    label: msg('System risk policy'),
    help: msg(
      'The limits every portfolio starts from. Each person can set stricter ones under My limits on Going live. Changes apply from the next trading run.',
    ),
  },
  {
    id: 'trading',
    label: msg('Trading run'),
    help: msg(
      'What the daily trading run trades and with what. Changes apply from the next trading run.',
    ),
  },
  { id: 'notifications', label: msg('System alerts'), help: msg('Where operator alerts go.') },
  { id: 'schedule', label: msg('Schedule'), help: msg('Which jobs run and when.') },
  {
    // The generated union catches up when the client is regenerated.
    id: 'accounts' as SystemSettingView['group'],
    label: msg('Sign-up and quotas'),
    help: msg(
      'Who can create an account. There are no per-person limits unless you set one here. Admins have no limits.',
    ),
  },
  {
    id: 'assistant',
    label: msg('Assistant'),
    help: msg(
      'The local AI model the chat uses by default and whether it thinks first. Each person can switch both in the chat. Changes apply to the next message.',
    ),
  },
  {
    id: 'intraday',
    label: msg('Intraday and options'),
    help: msg(
      'Price streams, the intraday engine and real-money options. All start off. Each change asks for a reason and is logged. A restart applies the first two.',
    ),
  },
  {
    id: 'data',
    label: msg('Data plan and disk'),
    help: msg(
      'When your market data plan ends, what kind of plan it is, and how much of the disk stays free. Admins get a reminder 30, 7 and 1 days before the plan ends. Changes apply at once.',
    ),
  },
  {
    id: 'studio',
    label: msg('Strategy Studio'),
    help: msg(
      'Python strategies for traders and the assistant. Off by default. The code runs in a locked-down sandbox. Each change asks for a reason and is logged, and applies at once.',
    ),
  },
];

/** The sign-up mode setting, watched for the email warning. */
export const SIGNUP_MODE_KEY = 'accounts.signup.mode';

/** The sign-up modes in words, for the mode-in-force note. */
const MODE_WORDS: Readonly<Record<string, string>> = {
  open: msg('Open'),
  approval: msg('Approval'),
  closed: msg('Closed'),
};

/** The switch that turns every risk check on or off: its own guarded row (F7). */
export const MASTER_KEY = 'production.risk.enabled';
/** What an admin types to loosen a circuit breaker (ACCT8); the server checks it. */
export const LOOSEN_PHRASE = 'LOOSEN THE BREAKER';
const BREAKER_PREFIX = 'production.risk.rules.circuit_breaker.';

/**
 * A circuit breaker value that lets more through: a loss limit raised or
 * turned off (empty), or the cooldown dropped. The server applies the same
 * rule and refuses the change without the typed words.
 */
export function loosensBreaker(key: string, before: unknown, after: unknown): boolean {
  if (!key.startsWith(BREAKER_PREFIX) || before === after) return false;
  if (typeof before === 'string' || typeof after === 'string') return after === 'none';
  if (before === null || before === undefined) return false;
  return after === null || after === undefined || Number(after) > Number(before);
}

/** Settings edited as rows of two percents ("After a drop of 10%, buy at 50% size"), F81. */
export const PAIR_KEYS: ReadonlySet<string> = new Set([
  'production.risk.rules.drawdown_scaling.schedule',
]);

/** The option a choice setting shows when its value is not one of the choices. */
export const KEEP_CURRENT = '__current__';

const RULES = 'production.risk.rules.';

/** Settings stored as fractions and typed as percents (25 means 0.25). */
export const PERCENT_KEYS: ReadonlySet<string> = new Set([
  'production.risk.max_weight_per_ticker',
  'production.risk.cash_buffer_fraction',
  `${RULES}circuit_breaker.max_day_loss`,
  `${RULES}circuit_breaker.max_month_loss`,
  `${RULES}circuit_breaker.max_week_loss`,
  `${RULES}circuit_breaker.max_drawdown_halt`,
  `${RULES}sector_cap.max_weight_per_sector`,
]);

/** Words for the values of choice settings. A value with no words shows as it is. */
export const CHOICE_LABELS: Readonly<Record<string, Readonly<Record<string, string>>>> = {
  [`${RULES}circuit_breaker.cooldown`]: {
    rest_of_month: msg('Until the month ends'),
    none: msg('Until the loss is recovered'),
  },
  'production.model_books': {
    all: msg('Every strategy'),
    shadow: msg('Only strategies On trial'),
  },
  'notify.min_level': { info: msg('Info'), warning: msg('Warning'), error: msg('Error') },
  [SIGNUP_MODE_KEY]: {
    open: msg('Open: anyone can create an account'),
    approval: msg('Approval: an admin approves each account'),
    closed: msg('Closed: only admins add people'),
  },
  'accounts.signup.default_role': { viewer: msg('Viewer'), trader: msg('Trader') },
  'sources.eodhd.licence': {
    personal: msg('Personal: your family only'),
    commercial: msg('Commercial: may serve other people'),
  },
  'assistant.thinking_default': { off: msg('Off: answer at once'), on: msg('On: think first') },
  'accounts.signup.disposable_email': { allow: msg('Allow'), block: msg('Refuse') },
  'accounts.signup.captcha': {
    none: msg('None'),
    turnstile: 'Cloudflare Turnstile',
  },
  'accounts.signup.notify_admins': {
    approval_only: msg('Only accounts waiting for approval'),
    every_account: msg('Every new account'),
  },
};

/** Settings that pick any of a few values, shown as checkboxes. */
export const MULTI_CHOICES: Readonly<Record<string, readonly (readonly [string, string])[]>> = {
  'notify.backends': [
    ['log', msg('The server log')],
    ['store', msg('The Health page')],
    ['outbox', msg('Admin devices')],
    ['webhook', msg('The alert webhook')],
  ],
};

const isNum = (v: unknown): v is number => typeof v === 'number';
const isStrList = (v: unknown) => Array.isArray(v) && v.every((x) => typeof x === 'string');
/** Clears float noise: 0.07 * 100 is 7, not 7.000000000000001. */
const tidy = (n: number) => Number(n.toPrecision(12));

/** How to edit a setting. The API sends plain values, so the kind is read from them. */
export function kindOf(item: SystemSettingView): SettingKind {
  if (item.choices?.length) return 'choice';
  if (PAIR_KEYS.has(item.key)) return 'pairs';
  if (MULTI_CHOICES[item.key]) return 'multi';
  if (PERCENT_KEYS.has(item.key)) return 'percent';
  const { value, default: base } = item;
  if (typeof value === 'boolean' || typeof base === 'boolean') return 'bool';
  if ((isNum(value) || value === null) && (isNum(base) || base === null)) {
    // Both empty: an optional limit ("Empty means no limit") is still a number.
    if (isNum(value) || isNum(base) || /\bEmpty\b/.test(item.help)) return 'number';
  }
  if (isStrList(value) || isStrList(base)) {
    const nested = [value, base].some((v) => Array.isArray(v) && v.some(Array.isArray));
    return nested ? 'json' : 'list';
  }
  if ((value !== null && typeof value === 'object') || (base !== null && typeof base === 'object'))
    return 'json';
  return 'text';
}

/** A number setting that may be empty (no limit). */
export function optional(item: SystemSettingView): boolean {
  return item.value === null || item.default === null || /\bEmpty\b/.test(item.help);
}

/**
 * A setting's label for people, in the console language (the server's
 * English is the catalogue key). Schedule entries come as "<job id>: <what>"
 * and get the job's own words: "Trading run: on".
 */
export function settingLabel(item: Pick<SystemSettingView, 'key' | 'label'>): string {
  const job = /^scheduler\.jobs\.([^.]+)\./.exec(item.key)?.[1];
  const prefix = `${job}: `;
  if (!job || !item.label.startsWith(prefix)) return t(item.label);
  return `${jobLabel({ name: job, action: job })}: ${t(item.label.slice(prefix.length))}`;
}

/** Words for one value of a choice setting. */
export function choiceText(item: Pick<SystemSettingView, 'key'>, value: string): string {
  const words = CHOICE_LABELS[item.key]?.[value];
  return words ? t(words) : value;
}

/** What the input shows for a stored value. */
export function toRaw(item: SystemSettingView, value: unknown): Raw {
  const kind = kindOf(item);
  if (kind === 'bool') return value === true;
  if (value == null) return '';
  if (kind === 'percent' && isNum(value)) return String(tidy(value * 100));
  if (kind === 'choice') {
    return typeof value === 'string' && (item.choices ?? []).includes(value) ? value : KEEP_CURRENT;
  }
  if ((kind === 'list' || kind === 'multi') && Array.isArray(value)) return value.join(', ');
  if (kind === 'pairs') return JSON.stringify(pairsToText(value));
  if (kind === 'json') return JSON.stringify(value);
  return String(value);
}

/** Pairs of fractions as rows of percent text: [[0.1, 0.5]] is [["10", "50"]]. */
export function pairsToText(value: unknown): string[][] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((p): p is unknown[] => Array.isArray(p))
    .map((p) => p.slice(0, 2).map((x) => (isNum(x) ? String(tidy(x * 100)) : '')));
}

/** The rows a pairs field holds now, as percent text. */
export function pairRows(raw: Raw): string[][] {
  try {
    const rows = JSON.parse(String(raw || '[]'));
    return Array.isArray(rows) ? rows.map((r) => [String(r?.[0] ?? ''), String(r?.[1] ?? '')]) : [];
  } catch {
    return [];
  }
}

/** The value to send for what the input holds, or an error in words. */
export function parseRaw(item: SystemSettingView, raw: Raw): { value?: unknown; error?: string } {
  const kind = kindOf(item);
  switch (kind) {
    case 'bool':
      return { value: raw === true };
    case 'number':
    case 'percent': {
      const ask = kind === 'percent' ? t('Enter a percent from 0 to 100.') : t('Enter a number.');
      const text = String(raw).trim();
      if (text === '') return optional(item) ? { value: null } : { error: ask };
      const n = Number(text);
      if (!Number.isFinite(n)) return { error: ask };
      if (kind === 'number') return { value: n };
      // Checked here, so a typo never costs an authenticator code.
      if (n < 0 || n > 100) return { error: ask };
      return { value: tidy(n / 100) };
    }
    case 'choice':
      if (raw === KEEP_CURRENT) return { value: item.value };
      return (item.choices ?? []).includes(String(raw))
        ? { value: String(raw) }
        : { error: t('Pick one of the options.') };
    case 'list':
    case 'multi':
      return {
        value: String(raw)
          .split(/[\s,]+/)
          .map((s) => s.trim())
          .filter(Boolean),
      };
    case 'pairs': {
      const rows = pairRows(raw);
      const out: number[][] = [];
      for (const [drop, size] of rows) {
        const d = Number(drop.trim());
        const z = Number(size.trim());
        if (
          drop.trim() === '' ||
          size.trim() === '' ||
          !Number.isFinite(d) ||
          !Number.isFinite(z)
        ) {
          return { error: t('Fill in both percents on every step, or remove the step.') };
        }
        if (d <= 0 || d > 100 || z < 0 || z > 100) {
          return { error: t('A drop is above 0 and at most 100%. A size is from 0 to 100%.') };
        }
        out.push([tidy(d / 100), tidy(z / 100)]);
      }
      return { value: out.sort((a, b) => a[0] - b[0]) };
    }
    case 'json': {
      const text = String(raw).trim();
      if (text === '') return { value: null };
      try {
        return { value: JSON.parse(text) };
      } catch {
        return { error: t('Write it like the default, for example [[0.1, 0.5]].') };
      }
    }
    default:
      return { value: String(raw) };
  }
}

/** A value in words, for the default and the current value of a choice. */
export function valueText(value: unknown, item?: SystemSettingView): string {
  const kind = item ? kindOf(item) : null;
  if (value == null || value === '' || (Array.isArray(value) && !value.length)) {
    return item && (kind === 'number' || kind === 'percent') && optional(item)
      ? t('no limit')
      : t('none');
  }
  if (value === true) return t('On');
  if (value === false) return t('Off');
  if (kind === 'percent' && isNum(value)) return `${tidy(value * 100)}%`;
  if (item && kind === 'choice' && typeof value === 'string') return choiceText(item, value);
  if (item && kind === 'multi' && Array.isArray(value)) {
    const words = new Map(MULTI_CHOICES[item.key]);
    return value
      .map((v) => {
        const word = words.get(String(v));
        return word ? t(word) : String(v);
      })
      .join(', ');
  }
  if (item && kind === 'pairs' && Array.isArray(value)) {
    return pairsToText(value)
      .map(([d, z]) => t('after a {drop}% drop, {size}% size', { drop: d, size: z }))
      .join(t(', then '));
  }
  if (Array.isArray(value)) return value.map((v) => (Array.isArray(v) ? `[${v}]` : v)).join(', ');
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** The message a 422 gives for one key: the server writes "<key>: <message>". */
export function keyError(err: unknown, key: string): string | null {
  if (!(err instanceof ApiError) || err.status !== 422) return null;
  const detail = String(err.problem['detail'] ?? err.message);
  const prefix = `${key}: `;
  return detail.startsWith(prefix) ? detail.slice(prefix.length) : detail;
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/**
 * Admin System settings (`/api/settings/system`): the safe, non-secret
 * settings an admin may change here, grouped as the server groups them,
 * stored as overrides on the TOML config with an audit row. Each changed
 * setting is one PUT with the shared reason, after a fresh second factor.
 * Keys, tokens and passwords never show.
 */
@Component({
  selector: 'app-system-settings',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ErrorState, LoadingState, NgTemplateOutlet, StatusPill, TranslatePipe],
  host: { '(window:beforeunload)': 'warnOnLeave($event)' },
  template: `
    <section class="page-section" aria-labelledby="ops-settings-title">
      <div class="section-head">
        <h3 id="ops-settings-title">{{ 'System settings' | t }}</h3>
        @if (lastSaved(); as s) {
          <span class="muted saved">
            {{
              s.updated_by
                ? ('Saved {ago} by {who}' | t: { ago: ago(s.updated_at!), who: s.updated_by })
                : ('Saved {ago}' | t: { ago: ago(s.updated_at!) })
            }}
          </span>
        }
      </div>
      @if (state.error(); as err) {
        <app-error-state
          [title]="'Could not load the system settings' | t"
          [error]="err"
          (retry)="state.reload()"
        />
      } @else if (state.isLoading() && !state.hasValue()) {
        <app-loading-state [label]="'Loading system settings' | t" [rows]="4" />
      } @else {
        <form class="section-body" novalidate (submit)="$event.preventDefault(); save()">
          <p class="intro">
            {{
              'The server checks each value and keeps it in the audit log with your reason. Your authenticator code is asked for before a save. Keys, tokens and passwords stay on the server.'
                | t
            }}
          </p>
          @if (items().length === 0) {
            <p class="muted">{{ 'The server offers no settings to change here.' | t }}</p>
          }
          <!-- The master switch: its own row, never a checkbox in the grid (F7). -->
          @if (master(); as m) {
            <div
              class="master"
              [attr.data-on]="m.value === true"
              role="group"
              aria-labelledby="master-title"
            >
              <div class="master-text">
                <p class="master-head">
                  <span id="master-title" class="master-title">{{ 'Risk limits' | t }}</span>
                  <app-status-pill
                    [status]="m.value === true ? 'pass' : 'fail'"
                    [tone]="m.value === true ? 'positive' : 'negative'"
                    [label]="m.value === true ? ('On' | t) : ('Off' | t)"
                  />
                </p>
                <p class="master-help">
                  @if (m.value === true) {
                    {{
                      'Every risk check below runs before each order, for every portfolio. Only the config file or the shell can turn them off, never this page.'
                        | t
                    }}
                  } @else {
                    {{ 'Off: no risk check runs, so orders go out without the limits below.' | t }}
                  }
                </p>
              </div>
              @if (m.value !== true) {
                <button type="button" class="btn" [disabled]="saving()" (click)="toggleMaster(m)">
                  {{ 'Turn risk limits on…' | t }}
                </button>
              }
            </div>
          }
          @for (g of groups(); track g.id) {
            <details class="group" [open]="g.id === 'risk' || needsLook().has(g.id)">
              <summary>
                <span class="group-title">{{ g.label | t }}</span>
                @if (changedIn(g.id); as n) {
                  <span class="group-count">{{
                    n === 1 ? ('1 change' | t) : ('{n} changes' | t: { n: n })
                  }}</span>
                }
                <span class="disclosure-chev" aria-hidden="true"></span>
              </summary>
              <div class="group-body">
                <p class="group-help">{{ g.help | t }}</p>
                @if (g.id === accountsGroup && modeNote(); as note) {
                  <p class="callout mode-note" role="note">{{ note }}</p>
                }
                @if ((g.id === accountsGroup || g.id === dataGroup) && licenceWarning(); as w) {
                  <p class="callout licence-warning" data-tone="warn" role="note">{{ w }}</p>
                }
                @if (g.id === accountsGroup && emailWarning()) {
                  <p class="callout email-warning" data-tone="warn" role="note">
                    {{
                      'This server cannot send email, so new accounts cannot confirm their address. Set up outgoing email on the server (see the operations guide), or set Sign-up to Closed.'
                        | t
                    }}
                  </p>
                }
                @for (f of g.main; track f.key) {
                  <ng-container *ngTemplateOutlet="field; context: { $implicit: f }"></ng-container>
                }
                @if (g.advanced.length) {
                  <details class="advanced" [open]="needsLook().has(g.id + ':advanced')">
                    <summary>
                      <span class="group-title">{{ 'Advanced' | t }}</span>
                      <span class="disclosure-chev" aria-hidden="true"></span>
                    </summary>
                    <div class="group-body">
                      @for (f of g.advanced; track f.key) {
                        <ng-container
                          *ngTemplateOutlet="field; context: { $implicit: f }"
                        ></ng-container>
                      }
                    </div>
                  </details>
                }
              </div>
            </details>
          }

          <ng-template #field let-f>
            @let id = 'set-' + f.key;
            @let err = shownError(f.key);
            @let kind = kindOf(f);
            @let described =
              id +
              '-hint' +
              (f.problem ? ' ' + id + '-problem' : '') +
              (err ? ' ' + id + '-error' : '');
            <div class="field">
              @if (kind === 'bool') {
                <label class="check">
                  <input
                    type="checkbox"
                    [id]="id"
                    [checked]="raw(f) === true"
                    [attr.aria-describedby]="id + '-hint'"
                    (change)="edit(f, $any($event.target).checked)"
                  />
                  {{ label(f) }}
                </label>
              } @else if (kind === 'pairs') {
                <fieldset class="pairs" [attr.aria-describedby]="described">
                  <legend>{{ label(f) }}</legend>
                  @for (row of pairRows(raw(f)); track $index) {
                    @let n = $index + 1;
                    <div class="pair">
                      <label class="pair-word" [for]="id + '-drop-' + $index">{{
                        'After a drop of' | t
                      }}</label>
                      <input
                        class="input short"
                        inputmode="decimal"
                        [id]="id + '-drop-' + $index"
                        [value]="row[0]"
                        [attr.aria-label]="'Step {n}: drop from the peak, in percent' | t: { n: n }"
                        (input)="setPair(f, $index, 0, $any($event.target).value)"
                      />
                      <label class="pair-word" [for]="id + '-size-' + $index">{{
                        '%, buy at' | t
                      }}</label>
                      <input
                        class="input short"
                        inputmode="decimal"
                        [id]="id + '-size-' + $index"
                        [value]="row[1]"
                        [attr.aria-label]="'Step {n}: size of new buys, in percent' | t: { n: n }"
                        (input)="setPair(f, $index, 1, $any($event.target).value)"
                      />
                      <span class="pair-word" aria-hidden="true">{{ '% size' | t }}</span>
                      <button
                        type="button"
                        class="btn btn-ghost btn-compact"
                        [attr.aria-label]="'Remove step {n}' | t: { n: n }"
                        (click)="removePair(f, $index)"
                      >
                        {{ 'Remove' | t }}
                      </button>
                    </div>
                  } @empty {
                    <p class="muted pair-none">
                      {{ 'No steps: new buys keep their full size in a drawdown.' | t }}
                    </p>
                  }
                  <button type="button" class="btn btn-compact add-pair" (click)="addPair(f)">
                    {{ 'Add a step' | t }}
                  </button>
                </fieldset>
              } @else if (kind === 'multi') {
                <fieldset class="multi" [attr.aria-describedby]="described">
                  <legend>{{ label(f) }}</legend>
                  @for (c of multiChoices(f); track c[0]) {
                    <label class="check">
                      <input
                        type="checkbox"
                        [id]="id + '-' + c[0]"
                        [checked]="picked(f, c[0])"
                        (change)="toggle(f, c[0], $any($event.target).checked)"
                      />
                      {{ c[1] | t }}
                    </label>
                  }
                </fieldset>
              } @else {
                <label [for]="id">{{ label(f) }}</label>
                <div class="control">
                  @if (kind === 'choice') {
                    <select
                      class="input"
                      [id]="id"
                      [value]="raw(f)"
                      [attr.aria-invalid]="err ? 'true' : null"
                      [attr.aria-describedby]="described"
                      (change)="edit(f, $any($event.target).value)"
                    >
                      @if (toRaw(f, f.value) === keep) {
                        <option [value]="keep" [selected]="raw(f) === keep">
                          {{ valueText(f.value, f) }}
                        </option>
                      }
                      @for (c of f.choices ?? []; track c) {
                        <option [value]="c" [selected]="c === raw(f)">
                          {{ choiceText(f, c) }}
                        </option>
                      }
                    </select>
                  } @else if (kind === 'list' || kind === 'json') {
                    <textarea
                      class="input"
                      rows="2"
                      [id]="id"
                      [value]="raw(f)"
                      spellcheck="false"
                      [attr.aria-invalid]="err ? 'true' : null"
                      [attr.aria-describedby]="described"
                      (input)="edit(f, $any($event.target).value)"
                    ></textarea>
                  } @else {
                    <input
                      class="input"
                      [class.short]="kind === 'number' || kind === 'percent'"
                      [id]="id"
                      type="text"
                      [attr.inputmode]="kind === 'number' || kind === 'percent' ? 'decimal' : null"
                      [value]="raw(f)"
                      [attr.aria-invalid]="err ? 'true' : null"
                      [attr.aria-describedby]="described"
                      (input)="edit(f, $any($event.target).value)"
                    />
                    @if (kind === 'percent') {
                      <span class="unit" aria-hidden="true">%</span>
                    }
                  }
                </div>
              }
              <span class="hint" [id]="id + '-hint'">{{ hint(f) }}</span>
              @if (f.overridden && f.updated_at) {
                <span class="changed">
                  {{ changedText(f) }}
                  <button
                    type="button"
                    class="btn btn-ghost"
                    [disabled]="saving()"
                    (click)="reset(f)"
                  >
                    {{ 'Use the default' | t }}
                  </button>
                </span>
              }
              @if (f.problem) {
                <span class="error" [id]="id + '-problem'">{{
                  'The saved value is not used: {problem}' | t: { problem: f.problem }
                }}</span>
              }
              @if (err) {
                <span class="error" [id]="id + '-error'">{{ err }}</span>
              }
            </div>
          </ng-template>

          @if (items().length) {
            <div class="save-bar" [class.active]="changedCount() > 0">
              <div class="field reason">
                <label for="ops-settings-reason">{{ 'Reason for the change' | t }}</label>
                <input
                  id="ops-settings-reason"
                  class="input"
                  [value]="reason()"
                  maxlength="500"
                  [attr.aria-invalid]="reasonError() ? 'true' : null"
                  [attr.aria-describedby]="
                    reasonError()
                      ? 'ops-settings-reason-hint ops-settings-reason-error'
                      : 'ops-settings-reason-hint'
                  "
                  (input)="reason.set($any($event.target).value)"
                />
                <span id="ops-settings-reason-hint" class="hint">
                  {{ 'Kept in the audit log with what changed.' | t }}
                </span>
                @if (reasonError(); as r) {
                  <span class="error" id="ops-settings-reason-error">{{ r }}</span>
                }
              </div>
              @if (formError(); as s) {
                <p class="form-error callout" data-tone="loss" role="alert">{{ s }}</p>
              }
              <div class="actions">
                <button
                  type="submit"
                  class="btn btn-primary"
                  [disabled]="saving() || changedCount() === 0"
                  [attr.aria-busy]="saving()"
                >
                  {{ saving() ? ('Saving…' | t) : saveLabel() }}
                </button>
                <button
                  type="button"
                  class="btn btn-ghost"
                  [disabled]="saving() || changedCount() === 0"
                  (click)="undo()"
                >
                  {{ 'Undo changes' | t }}
                </button>
              </div>
            </div>
          }
        </form>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    .section-body {
      display: grid;
      gap: var(--space-6);
    }
    .intro,
    .group-help {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      max-width: var(--measure);
    }
    .saved,
    .changed {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .changed {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-2);
    }
    /* A group: a 2px ink rule and a 15px title that folds its fields away. */
    .group {
      min-width: 0;
      border-top: 2px solid var(--rule-strong);
    }
    .group > summary,
    .advanced > summary {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      cursor: pointer;
      list-style: none;
    }
    .group > summary::-webkit-details-marker,
    .advanced > summary::-webkit-details-marker {
      display: none;
    }
    .group > summary {
      font-size: var(--text-lead);
      font-weight: var(--weight-bold);
    }
    .group > summary:hover .group-title,
    .advanced > summary:hover {
      color: var(--accent);
    }
    .group-title {
      flex: 1;
      transition: color var(--dur-fast) var(--ease-out);
    }
    .group-count {
      padding: 0 var(--space-2);
      border-radius: var(--r-pill);
      background: var(--accent-soft);
      color: var(--accent);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
      line-height: 22px;
    }
    .group-body {
      display: grid;
      gap: var(--space-5) var(--space-7);
      padding: var(--space-1) 0 var(--space-6);
      min-width: 0;
      align-items: start;
    }
    @media (min-width: 1024px) {
      .group-body {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      .group-help,
      .advanced {
        grid-column: 1 / -1;
      }
    }
    /* Advanced: a quiet callout that folds open. */
    .advanced {
      min-width: 0;
      padding: 0 var(--space-4);
      border-radius: var(--r-sheet);
      background: var(--sunk);
    }
    .advanced > summary {
      color: var(--ink-2);
      font-size: var(--text-md);
      font-weight: var(--weight-label);
    }
    .advanced .group-body {
      grid-template-columns: minmax(0, 1fr);
      padding: 0 0 var(--space-4);
    }
    /* The master switch (F7): a row of its own above the groups. */
    .master {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3) var(--space-6);
      padding: var(--space-4) 0;
      border-top: 2px solid var(--rule-strong);
      border-bottom: 1px solid var(--rule);
    }
    .master-text {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
    }
    .master-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      margin: 0;
    }
    .master-title {
      font-size: var(--text-lead);
      font-weight: var(--weight-bold);
    }
    .master-help {
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
      max-width: 60ch;
    }
    @include bp.phone {
      .master .btn {
        flex: 1 1 100%;
      }
    }
    /* Steps of a drawdown schedule, one row each (F81). */
    .pairs {
      display: grid;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      border: 0;
      min-width: 0;
    }
    .pairs legend {
      padding: 0;
      margin-bottom: var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-compact);
      font-weight: var(--weight-label);
    }
    .pair {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .pair .input.short {
      width: 5.5rem;
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }
    .pair-word {
      color: var(--ink-2);
      font-size: var(--text-sm);
      font-weight: var(--weight-regular);
    }
    .pair-none {
      margin: 0;
      font-size: var(--text-sm);
    }
    .add-pair {
      justify-self: start;
    }
    .multi {
      display: grid;
      gap: 0;
      margin: 0;
      padding: 0;
      border: 0;
      min-width: 0;
    }
    .multi legend {
      padding: 0;
      margin-bottom: var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-compact);
      font-weight: var(--weight-label);
    }
    .control {
      display: flex;
      align-items: center;
      gap: var(--space-2);
    }
    .control .input {
      max-width: 22rem;
    }
    .control .input.short {
      max-width: 8rem;
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
    }
    .control textarea.input {
      max-width: none;
      font-family: var(--font-mono);
      font-size: var(--text-sm);
    }
    .unit {
      color: var(--muted);
      font-family: var(--font-mono);
    }
    /* Save stays in reach at the foot of the screen while there are changes. */
    .save-bar {
      display: grid;
      gap: var(--space-3);
      padding-top: var(--space-5);
      border-top: 2px solid var(--rule-strong);
    }
    .save-bar.active {
      position: sticky;
      bottom: var(--space-4);
      z-index: var(--z-sticky);
      padding: var(--space-4) var(--space-5);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--raise);
      box-shadow: var(--shadow-overlay);
      animation: menu-in var(--dur-menu) var(--ease-out);
    }
    @include bp.phone {
      .save-bar.active {
        bottom: calc(var(--bottom-nav-h) + env(safe-area-inset-bottom) + var(--space-2));
        padding: var(--space-3) var(--space-4);
      }
    }
    .reason .input {
      max-width: 36rem;
    }
    .form-error {
      margin: 0;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
    @include bp.phone {
      .actions .btn {
        flex: 1;
      }
    }
  `,
})
export class SystemSettings {
  private readonly api = inject(SystemService);
  private readonly stepUp = inject(StepUpService);
  private readonly toasts = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  private readonly draft = inject(SettingsDraft);

  protected readonly keep = KEEP_CURRENT;
  protected readonly toRaw = toRaw;
  protected readonly valueText = valueText;
  protected readonly kindOf = kindOf;
  protected readonly choiceText = choiceText;
  protected readonly label = settingLabel;
  protected readonly pairRows = pairRows;

  protected readonly state = resource({ loader: () => this.api.settings() });
  protected readonly accountsGroup = 'accounts' as SystemSettingView['group'];
  protected readonly dataGroup: SystemSettingView['group'] = 'data';
  /**
   * Sign-up is not closed, people reach Stonks from the internet and a data
   * plan is recorded as personal (REQ-DATA-GOV-4, Owner S4).
   */
  protected readonly licenceWarning = computed(() => {
    const names = this.state.hasValue() ? (this.state.value().licence_warning ?? []) : [];
    if (!names.length) return null;
    return t(
      'Sign-up is open and people reach Stonks from the internet, but your {names} plan is a personal plan. A personal plan serves your family only. Set Sign-up to Closed, keep Stonks on your private network, or move to a commercial plan.',
      { names: names.join(', ') },
    );
  });
  private readonly auth = inject(AuthService);
  /** Whether the server can send email, asked only when the sign-up settings are shown. */
  private readonly signup = resource({
    params: () => (this.items().some((i) => i.key === SIGNUP_MODE_KEY) ? true : undefined),
    loader: () => this.auth.signupConfig(),
  });
  /** Open or approval sign-up with no email: nobody can confirm an address (8.4). */
  protected readonly emailWarning = computed(() => {
    const mode = this.items().find((i) => i.key === SIGNUP_MODE_KEY);
    if (!mode || !this.signup.hasValue() || this.signup.value().email_available) return false;
    return String(this.raw(mode)) !== 'closed';
  });
  /**
   * The sign-up mode in force when it differs from the setting (Owner S5):
   * unset is Open with HTTPS and email, Approval otherwise; Open without both
   * works as Approval.
   */
  protected readonly modeNote = computed(() => {
    const item = this.items().find((i) => i.key === SIGNUP_MODE_KEY);
    if (!item || !this.signup.hasValue()) return null;
    const now = this.signup.value().mode;
    if (item.value === now) return null;
    const words = MODE_WORDS[now] ? t(MODE_WORDS[now]) : now;
    return item.value == null
      ? t(
          'Sign-up is {mode} now. Left unset, it is Open when the console uses HTTPS and email works, and Approval otherwise.',
          { mode: words },
        )
      : t('Sign-up works as {mode} now: Open needs HTTPS and working email.', { mode: words });
  });
  /** Items the server sent back after a save, by key: newer than the list. */
  private readonly saved = signal<Record<string, SystemSettingView>>({});
  protected readonly items = computed<SystemSettingView[]>(() => {
    const list = this.state.hasValue() ? this.state.value().items : [];
    const saved = this.saved();
    return list.map((i) => saved[i.key] ?? i);
  });
  /** The master switch, shown apart (F7). */
  protected readonly master = computed(
    () => this.items().find((i) => i.key === MASTER_KEY) ?? null,
  );
  /** Each group's fields, with the raw JSON ones under Advanced. The master switch sits apart. */
  protected readonly groups = computed(() =>
    GROUPS.map((g) => {
      const items = this.items().filter((i) => i.group === g.id && i.key !== MASTER_KEY);
      return {
        ...g,
        main: items.filter((i) => kindOf(i) !== 'json'),
        advanced: items.filter((i) => kindOf(i) === 'json'),
      };
    }).filter((g) => g.main.length + g.advanced.length),
  );
  /** The most recent change of any setting. */
  protected readonly lastSaved = computed(() =>
    this.items()
      .filter((i) => i.overridden && i.updated_at)
      .sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''))
      .at(0),
  );

  private readonly edits = signal<Record<string, Raw>>({});
  protected readonly reason = signal('');
  protected readonly saving = signal(false);
  protected readonly submitted = signal(false);
  private readonly serverErrors = signal<Record<string, string>>({});
  protected readonly formError = signal<string | null>(null);

  protected raw(f: SystemSettingView): Raw {
    const edits = this.edits();
    return f.key in edits ? edits[f.key] : toRaw(f, f.value);
  }

  /** The changed settings with their parsed values, and errors found here. */
  private readonly changes = computed(() => {
    const values: Record<string, unknown> = {};
    const errors: Record<string, string> = {};
    const edits = this.edits();
    for (const f of this.items()) {
      if (!(f.key in edits)) continue;
      const parsed = parseRaw(f, edits[f.key]);
      if (parsed.error) errors[f.key] = parsed.error;
      else if (!same(parsed.value, f.value)) values[f.key] = parsed.value;
    }
    return { values, errors };
  });
  protected readonly changedCount = computed(
    () => Object.keys(this.changes().values).length + Object.keys(this.changes().errors).length,
  );
  protected readonly saveLabel = computed(() => {
    const n = this.changedCount();
    return n === 0
      ? t('Save changes')
      : n === 1
        ? t('Save 1 change')
        : t('Save {n} changes', { n });
  });
  protected readonly reasonError = computed(() => {
    if (!this.submitted()) return null;
    return this.reason().trim().length < MIN_REASON
      ? t('Say why in a few words (at least {min} characters).', { min: MIN_REASON })
      : null;
  });

  /** Folds to open: those holding a field with an error ("risk", "risk:advanced"). */
  protected readonly needsLook = computed(() => {
    const keys = new Set([
      ...Object.keys(this.changes().errors),
      ...Object.keys(this.serverErrors()),
    ]);
    const open = new Set<string>();
    for (const f of this.items()) {
      if (!keys.has(f.key)) continue;
      open.add(f.group);
      if (kindOf(f) === 'json') open.add(`${f.group}:advanced`);
    }
    return open;
  });

  /** How many fields of a group are changed, for its fold's summary. */
  protected changedIn(group: string): number {
    const { values, errors } = this.changes();
    return this.items().filter((f) => f.group === group && (f.key in values || f.key in errors))
      .length;
  }

  protected multiChoices(f: SystemSettingView): readonly (readonly [string, string])[] {
    return MULTI_CHOICES[f.key] ?? [];
  }

  protected picked(f: SystemSettingView, value: string): boolean {
    return String(this.raw(f))
      .split(/[\s,]+/)
      .includes(value);
  }

  protected toggle(f: SystemSettingView, value: string, on: boolean): void {
    const now = (MULTI_CHOICES[f.key] ?? [])
      .map(([v]) => v)
      .filter((v) => (v === value ? on : this.picked(f, v)));
    this.edit(f, now.join(', '));
  }

  protected shownError(key: string): string | null {
    return this.changes().errors[key] ?? this.serverErrors()[key] ?? null;
  }

  /** Help and default; the next-run note is said once in the group (F135). */
  protected hint(f: SystemSettingView): string {
    const help =
      kindOf(f) === 'pairs' ? t('Buy smaller while a portfolio is down from its peak.') : t(f.help);
    const parts = [help, t('Default: {value}.', { value: valueText(f.default, f) })];
    if (f.applies === 'restart') parts.push(t('Takes effect when the scheduler restarts.'));
    return parts.join(' ');
  }

  /** "Changed 2h ago (…) by ana: tighter limits." under an overridden field. */
  protected changedText(f: SystemSettingView): string {
    const ago = this.ago(f.updated_at ?? '');
    const when = f.updated_by
      ? t('Changed {ago} by {who}', { ago, who: f.updated_by })
      : t('Changed {ago}', { ago });
    return f.reason ? `${when}: ${f.reason}.` : `${when}.`;
  }

  protected setPair(f: SystemSettingView, row: number, col: 0 | 1, text: string): void {
    const rows = pairRows(this.raw(f));
    if (!rows[row]) return;
    rows[row][col] = text;
    this.edit(f, JSON.stringify(rows));
  }

  protected addPair(f: SystemSettingView): void {
    this.edit(f, JSON.stringify([...pairRows(this.raw(f)), ['', '']]));
  }

  protected removePair(f: SystemSettingView, row: number): void {
    this.edit(f, JSON.stringify(pairRows(this.raw(f)).filter((_, i) => i !== row)));
  }

  constructor() {
    // Unsaved edits hold the leave guard (F91); leaving the page clears it.
    effect(() => this.draft.dirty.set(this.changedCount() > 0));
    inject(DestroyRef).onDestroy(() => this.draft.dirty.set(false));
  }

  /** The browser asks before a reload or close drops unsaved edits (F91). */
  protected warnOnLeave(event: BeforeUnloadEvent): void {
    warnBeforeUnload(event, this.changedCount() > 0);
  }

  /**
   * The master switch (F7): this page only turns the risk limits back on.
   * Turning them off is for the config file or the shell (ACCT8); the server
   * refuses it from here. Turning on needs the reason and a fresh code.
   */
  async toggleMaster(m: SystemSettingView): Promise<void> {
    if (this.saving() || m.value === true) return;
    this.submitted.set(true);
    if (this.reasonError()) {
      this.formError.set(t('Say why in the reason field below, then try again.'));
      return;
    }
    const ok = await this.confirm.confirm({
      title: t('Turn the risk limits back on?'),
      message: t(
        'Every risk check runs again for every portfolio, from the next trading run. Your authenticator code is asked for next.',
      ),
      confirmLabel: t('Turn risk limits on'),
    });
    if (!ok) return;
    this.saving.set(true);
    if (!(await this.stepUp.ensure(t('Turn on risk limits')))) {
      this.saving.set(false);
      return;
    }
    this.formError.set(null);
    try {
      this.keepSaved(
        await this.api.changeSetting(m.key, { value: true, reason: this.reason().trim() }),
      );
      this.submitted.set(false);
      this.toasts.success(t('Risk limits are on again.'));
    } catch (err) {
      this.formError.set(
        keyError(err, m.key) ?? (err instanceof Error ? err.message : String(err)),
      );
    } finally {
      this.saving.set(false);
    }
  }

  /**
   * Loosening a circuit breaker asks for the typed words first (ACCT8). Every
   * admin gets an alert when it is saved. True when nothing loosens or the
   * words were typed.
   */
  private async confirmLoosening(labels: readonly string[]): Promise<boolean> {
    if (!labels.length) return true;
    return this.confirm.confirm({
      title: t('Loosen the circuit breaker?'),
      message: t(
        '{settings}: more loss is allowed before new buys stop, for every portfolio. Every admin gets an alert.',
        { settings: labels.join(', ') },
      ),
      confirmLabel: t('Loosen the breaker'),
      tone: 'danger',
      typedConfirmation: LOOSEN_PHRASE,
    });
  }

  protected readonly ago = (iso: string) => `${formatAgo(iso)} (${formatDateTime(iso)})`;

  protected edit(f: SystemSettingView, raw: Raw): void {
    this.edits.update((e) => ({ ...e, [f.key]: raw }));
    if (this.serverErrors()[f.key]) {
      this.serverErrors.update((errors) => {
        const rest = { ...errors };
        delete rest[f.key];
        return rest;
      });
    }
  }

  protected undo(): void {
    this.edits.set({});
    this.serverErrors.set({});
    this.formError.set(null);
    this.submitted.set(false);
  }

  private keepSaved(view: SystemSettingView): void {
    this.saved.update((s) => ({ ...s, [view.key]: view }));
    this.edits.update((e) => {
      const rest = { ...e };
      delete rest[view.key];
      return rest;
    });
  }

  /** One PUT per changed setting, with the shared reason, after the second factor. */
  async save(): Promise<void> {
    if (this.saving()) return;
    this.submitted.set(true);
    const { values, errors } = this.changes();
    if (Object.keys(errors).length || this.reasonError()) {
      this.formError.set(t('Fix the marked fields, then save again.'));
      return;
    }
    const keys = Object.keys(values);
    if (!keys.length) return;
    const current = new Map(this.items().map((i) => [i.key, i]));
    const looser = keys.filter((k) => loosensBreaker(k, current.get(k)?.value, values[k]));
    const labels = looser.map((k) => {
      const item = current.get(k);
      return item ? settingLabel(item) : k;
    });
    // Busy from here: a second Save during the checks sends nothing twice.
    this.saving.set(true);
    if (
      !(await this.confirmLoosening(labels)) ||
      !(await this.stepUp.ensure(t('Change system settings')))
    ) {
      this.saving.set(false);
      return;
    }
    this.formError.set(null);
    const reason = this.reason().trim();
    const failed: Record<string, string> = {};
    let done = 0;
    try {
      for (const key of keys) {
        try {
          const confirmation = looser.includes(key) ? { confirmation: LOOSEN_PHRASE } : {};
          this.keepSaved(
            await this.api.changeSetting(key, { value: values[key], reason, ...confirmation }),
          );
          done += 1;
        } catch (err) {
          const message = keyError(err, key);
          if (message === null) throw err;
          failed[key] = message;
        }
      }
    } catch (err) {
      this.formError.set(err instanceof Error ? err.message : String(err));
    } finally {
      this.saving.set(false);
    }
    this.serverErrors.set(failed);
    if (Object.keys(failed).length) {
      this.formError.set(t('The server did not accept some values. Fix the marked fields.'));
    } else if (!this.formError()) {
      this.reason.set('');
      this.submitted.set(false);
    }
    if (done) {
      this.toasts.success(
        done === 1 ? t('Saved 1 setting.') : t('Saved {n} settings.', { n: done }),
      );
    }
  }

  /** Drop the override, so the TOML value applies again. Needs the reason too. */
  async reset(f: SystemSettingView): Promise<void> {
    if (this.saving()) return;
    this.submitted.set(true);
    if (this.reasonError()) {
      this.formError.set(t('Say why in the reason field, then try again.'));
      return;
    }
    const looser = loosensBreaker(f.key, f.value, f.default);
    this.saving.set(true);
    if (
      !(await this.confirmLoosening(looser ? [settingLabel(f)] : [])) ||
      !(await this.stepUp.ensure(t('Change system settings')))
    ) {
      this.saving.set(false);
      return;
    }
    this.formError.set(null);
    try {
      this.keepSaved(
        await this.api.resetSetting(f.key, {
          reason: this.reason().trim(),
          ...(looser ? { confirmation: LOOSEN_PHRASE } : {}),
        }),
      );
      this.submitted.set(false);
      this.toasts.success(t('{setting} uses the default again.', { setting: settingLabel(f) }));
    } catch (err) {
      this.formError.set(err instanceof Error ? err.message : String(err));
    } finally {
      this.saving.set(false);
    }
  }
}
