import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { PreferenceItem, PreferencesView } from '../../api/models';
import { NotificationsService } from '../../api/notifications.service';
import { TelegramService } from '../../api/telegram.service';
import { SessionService } from '../../core/auth/session.service';
import { FormFocusService } from '../../core/forms/form-focus.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { ApiError } from '../../core/http/api-error';
import { channelLabel } from '../channel-labels';
import { PermissionNote } from './permission-note';
import { ErrorState, LoadingState } from './states';

type Category = PreferenceItem['category'];

/** Every kind of alert in plain words, in display order. */
export const ALERT_CATEGORIES: readonly {
  value: Category;
  label: string;
  hint: string;
  admins?: true;
}[] = [
  { value: 'signal', label: msg('Signals'), hint: msg('What your strategies want to trade') },
  {
    value: 'price_alert',
    label: msg('Price alerts'),
    hint: msg('Your rules on daily closes, and on real-time prices when you have them'),
  },
  {
    value: 'event_alert',
    label: msg('Upcoming events'),
    hint: msg('Earnings, dividends, releases'),
  },
  {
    value: 'screen_alert',
    label: msg('Screen alerts'),
    hint: msg('Saved screens with new matches'),
  },
  {
    value: 'order',
    label: msg('Orders'),
    hint: msg('Rejected, waiting for you, not reconciled'),
  },
  { value: 'fill', label: msg('Fills'), hint: msg('Orders filled on a real-money portfolio') },
  { value: 'risk', label: msg('Risk alerts'), hint: msg('Limits, loss halts, stops') },
  {
    value: 'briefing',
    label: msg('Briefings'),
    hint: msg("The assistant's morning note and its answer-ready notices"),
  },
  { value: 'system', label: msg('System'), hint: msg('Data and server problems') },
  // Only admins get update notices (REQ-OPS-CD-29), so only they see the row.
  {
    value: 'deploy',
    label: msg('Updates'),
    hint: msg('Stonks installing a new version'),
    admins: true,
  },
];

/** The in-app feed always gets everything; it is not a switch. */
const ALWAYS_ON = 'inapp';
/** The server's own log: an operator channel, never a choice for people (M6). */
const HIDDEN = new Set([ALWAYS_ON, 'log']);

/** The panels this component can show, each its own titled section. */
export type PrefsPart = 'channels' | 'events' | 'quiet' | 'webhook';
const ALL_PARTS: readonly PrefsPart[] = ['channels', 'events', 'quiet', 'webhook'];

/**
 * Which alerts go where, upcoming event alerts, quiet hours and more
 * channels (your webhook, email), one panel each. The grid has a column
 * only for a channel that is set up (FR-16): push when the server offers
 * it, Telegram once your chat is linked, a webhook once you saved one, and
 * email once you add it. So it fits a phone, and Telegram never shows
 * ticked before it is linked. A switch with no saved choice shows the
 * server's channel default until the trader picks. `[only]` picks some of
 * the panels; by default all show.
 */
@Component({
  selector: 'app-notification-prefs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [LoadingState, ErrorState, PermissionNote, RouterLink, TranslatePipe],
  template: `
    @if (prefs.error(); as err) {
      <section class="panel" [attr.aria-label]="'Alert settings' | t">
        <app-error-state
          [title]="'Could not load alert settings' | t"
          [error]="err"
          (retry)="prefs.reload()"
        />
      </section>
    } @else if (!prefs.hasValue()) {
      <section class="panel" [attr.aria-label]="'Alert settings' | t">
        <app-loading-state [label]="'Loading alert settings' | t" [rows]="4" />
      </section>
    } @else {
      @if (show('channels')) {
        <section class="panel" aria-labelledby="prefs-title">
          <div class="panel-head">
            <h3 id="prefs-title">{{ 'Which alerts go where' | t }}</h3>
          </div>
          <div class="panel-body body">
            <p class="lead">
              {{ 'Everything always shows in the Inbox. These choose what else reaches you.' | t }}
            </p>
            <app-permission-note permission="notifications.manage" />
            <!-- REQ-NOTIF-PREF-14: say why the list is short, and what the admin sets. -->
            @if (inboxOnly(); as missing) {
              <div class="note" role="note" data-testid="inbox-only">
                <p>
                  {{
                    'Only the Inbox works on this server for now, plus a webhook if you add one. Push, email and Telegram are not set up, so alerts cannot reach your phone or mail yet.'
                      | t
                  }}
                </p>
                <p>{{ 'To turn them on, an admin sets these on the server:' | t }}</p>
                <ul class="needs">
                  @for (n of missing; track n.channel) {
                    <li>
                      {{ channelLabel(n.channel) }}: <code class="num">{{ n.needs }}</code>
                    </li>
                  }
                </ul>
              </div>
            }
            @if (offered().length === 0) {
              <p class="note">
                {{ 'This server has no push, email or webhook delivery set up yet.' | t }}
              </p>
            } @else if (channels().length === 0) {
              <p class="note">
                {{
                  'Turn on push on this device or link Telegram, and a column for it shows here.'
                    | t
                }}
              </p>
            } @else {
              <div class="grid-scroll">
                <table class="grid" data-testid="prefs-grid">
                  <caption class="visually-hidden">
                    {{
                      'Alert types by channel' | t
                    }}
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">{{ 'Alert' | t }}</th>
                      @for (c of channels(); track c) {
                        <th scope="col">{{ channelLabel(c) }}</th>
                      }
                    </tr>
                  </thead>
                  <tbody>
                    @for (cat of categories(); track cat.value) {
                      <tr>
                        <th scope="row">
                          {{ cat.label | t }}
                          <!-- Read once as each switch's description, not with every cell. -->
                          <span
                            class="row-hint"
                            aria-hidden="true"
                            [id]="'pref-hint-' + cat.value"
                            >{{ cat.hint | t }}</span
                          >
                        </th>
                        @for (c of channels(); track c) {
                          <td>
                            <label class="cell">
                              <!-- Shown only when the grid stacks on a narrow phone. -->
                              <span class="cell-channel" aria-hidden="true">{{
                                channelLabel(c)
                              }}</span>
                              <input
                                type="checkbox"
                                role="switch"
                                [attr.aria-describedby]="'pref-hint-' + cat.value"
                                [checked]="isOn(cat.value, c)"
                                [disabled]="locked()"
                                (change)="setPref(cat.value, c, $event)"
                              />
                              <span class="visually-hidden">{{
                                '{alert} by {channel}'
                                  | t: { alert: cat.label | t, channel: channelLabel(c) }
                              }}</span>
                            </label>
                          </td>
                        }
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
            <div class="test-row">
              <button
                type="button"
                class="btn"
                [disabled]="testing()"
                [attr.aria-busy]="testing()"
                (click)="sendTest()"
              >
                {{ testing() ? ('Sending…' | t) : ('Send a test notification' | t) }}
              </button>
              <span class="hint">{{
                'Check that alerts reach your phone and your other channels.' | t
              }}</span>
            </div>
          </div>
        </section>
      }

      @if (show('events') && (eventAlerts().length || economic())) {
        <section class="panel" aria-labelledby="events-title">
          <div class="panel-head">
            <h3 id="events-title">{{ 'Upcoming events' | t }}</h3>
          </div>
          <div class="panel-body body">
            @if (eventAlerts().length) {
              <fieldset class="quiet">
                <legend class="visually-hidden">{{ 'Upcoming events' | t }}</legend>
                <p class="hint">
                  {{
                    'Alerts before events on what you hold or watch. Turn a kind off and you get none of it, not even in the Inbox.'
                      | t
                  }}
                </p>
                <div class="kinds">
                  @for (e of eventAlerts(); track e.topic) {
                    <label class="kind">
                      <input
                        type="checkbox"
                        [checked]="e.enabled"
                        [disabled]="locked()"
                        (change)="setEventAlert(e.topic, $event)"
                      />
                      <span>{{ e.label | t }}</span>
                    </label>
                  }
                </div>
              </fieldset>
            }

            @if (economic(); as econ) {
              <fieldset class="quiet" aria-describedby="econ-hint">
                <legend>{{ 'Economic releases' | t }}</legend>
                <p id="econ-hint" class="hint">
                  {{
                    'An alert the day before each release, such as inflation, jobs or a rate decision.'
                      | t
                  }}
                  @if (econ.default_countries) {
                    {{
                      'The countries follow the currencies of your portfolios until you pick your own.'
                        | t
                    }}
                  }
                  @if (!economicOn()) {
                    {{ 'Turn on Economic releases coming up to get them.' | t }}
                  }
                </p>
                <div class="field">
                  <label for="econ-importance">{{ 'Importance' | t }}</label>
                  <select
                    id="econ-importance"
                    class="input"
                    [disabled]="locked()"
                    (change)="setImportance($event)"
                  >
                    @for (o of econ.importance_options ?? []; track o.value) {
                      <option [value]="o.value" [selected]="o.value === econ.min_importance">
                        {{ o.label | t }}
                      </option>
                    }
                  </select>
                </div>
                <details class="countries-fold">
                  <summary>
                    <span class="disclosure-chev" aria-hidden="true"></span
                    >{{ 'Countries ({count} picked)' | t: { count: chosenCount() } }}
                  </summary>
                  <fieldset class="quiet">
                    <legend class="visually-hidden">{{ 'Countries' | t }}</legend>
                    <div class="countries">
                      @for (c of countryChoices(); track c.value) {
                        <label class="kind">
                          <input
                            type="checkbox"
                            [checked]="c.chosen"
                            [disabled]="locked()"
                            (change)="setCountry(c.value, $event)"
                          />
                          <span>{{ c.label }}</span>
                        </label>
                      }
                    </div>
                  </fieldset>
                </details>
                @if (countryError(); as err) {
                  <p class="error" role="alert">{{ err }}</p>
                }
                @if (!econ.default_countries) {
                  <div class="actions">
                    <button
                      type="button"
                      class="btn btn-ghost"
                      [disabled]="locked()"
                      (click)="followPortfolios()"
                    >
                      {{ 'Follow my portfolio currencies' | t }}
                    </button>
                  </div>
                }
              </fieldset>
            }
          </div>
        </section>
      }

      @if (show('quiet')) {
        <section class="panel" aria-labelledby="quiet-title">
          <div class="panel-head">
            <h3 id="quiet-title">{{ 'Quiet hours' | t }}</h3>
          </div>
          <div class="panel-body body">
            <fieldset class="quiet">
              <legend class="visually-hidden">{{ 'Quiet hours' | t }}</legend>
              <p class="hint">
                {{
                  'Signals, fills, price alerts and upcoming events wait for a morning summary. Only halts, rejected orders, drift and failures on a real-money portfolio come through.'
                    | t
                }}
              </p>
              <div class="times">
                <div class="field">
                  <label for="quiet-start">{{ 'From ({zone})' | t: { zone: zone() } }}</label>
                  <input
                    id="quiet-start"
                    class="input"
                    type="time"
                    [disabled]="!canSelf()"
                    [value]="quietStart()"
                    (input)="quietStart.set($any($event.target).value)"
                  />
                </div>
                <div class="field">
                  <label for="quiet-end">{{ 'Until ({zone})' | t: { zone: zone() } }}</label>
                  <input
                    id="quiet-end"
                    class="input"
                    type="time"
                    [disabled]="!canSelf()"
                    [value]="quietEnd()"
                    (input)="quietEnd.set($any($event.target).value)"
                  />
                </div>
              </div>
              @if (quietError(); as err) {
                <p class="error" role="alert">{{ err }}</p>
              }
              <div class="actions">
                <button type="button" class="btn" [disabled]="selfLocked()" (click)="saveQuiet()">
                  {{ 'Save quiet hours' | t }}
                </button>
                @if (view()?.quiet_start) {
                  <button
                    type="button"
                    class="btn btn-ghost"
                    [disabled]="selfLocked()"
                    (click)="clearQuiet()"
                  >
                    {{ 'Turn off' | t }}
                  </button>
                }
              </div>
            </fieldset>
            <!-- Money stays out of what leaves Stonks (REQ-BOOKS-INT-5). -->
            <fieldset class="quiet">
              <legend class="visually-hidden">{{ 'Amounts in notifications' | t }}</legend>
              <label class="kind">
                <input
                  type="checkbox"
                  aria-describedby="hide-amounts-hint"
                  [checked]="view()?.hide_amounts ?? false"
                  [disabled]="selfLocked()"
                  (change)="setHideAmounts($event)"
                />
                <span>{{ 'Hide money amounts in Telegram answers too' | t }}</span>
              </label>
              <p id="hide-amounts-hint" class="hint">
                {{
                  'Notifications never state amounts from your portfolios. Turn this on to hide amounts in the answers to your Telegram commands too, and any number written like money. The Inbox here keeps them.'
                    | t
                }}
              </p>
            </fieldset>
          </div>
        </section>
      }

      @if (show('webhook') && (hasWebhook() || hasEmail())) {
        <section class="panel" aria-labelledby="webhook-title">
          <details class="more-fold" [open]="!!view()?.webhook">
            <summary class="panel-head">
              <h3 id="webhook-title">{{ 'More channels' | t }}</h3>
              <span class="chev" aria-hidden="true"></span>
            </summary>
            <div class="panel-body body">
              @if (hasEmail()) {
                <label class="kind">
                  <input
                    type="checkbox"
                    [checked]="emailShown()"
                    [disabled]="locked()"
                    (change)="emailAdded.set($any($event.target).checked)"
                  />
                  <span>{{ 'Email' | t }}</span>
                </label>
                <p class="hint">
                  {{
                    'Adds an Email column to Which alerts go where. Email arrives once your admin sets up sending.'
                      | t
                  }}
                </p>
                <fieldset class="quiet" data-testid="alert-email">
                  <legend>{{ 'Alert email address' | t }}</legend>
                  <p class="current muted">
                    {{
                      view()?.alert_email
                        ? ('Alerts go to {address}.' | t: { address: view()?.alert_email ?? '' })
                        : ('Alerts go to your account address.' | t)
                    }}
                  </p>
                  @if (view()?.alert_email_pending; as waiting) {
                    <p class="hint" role="status">
                      {{
                        'We sent a link to {address}. Nothing goes there until someone opens it.'
                          | t: { address: waiting }
                      }}
                    </p>
                  }
                  <div class="field">
                    <label for="alert-email">{{ 'Another address' | t }}</label>
                    <input
                      id="alert-email"
                      class="input"
                      type="email"
                      autocomplete="email"
                      autocapitalize="off"
                      spellcheck="false"
                      [value]="alertEmail()"
                      [attr.aria-invalid]="!!alertEmailError()"
                      [attr.aria-describedby]="alertEmailError() ? 'alert-email-error' : null"
                      (input)="alertEmail.set($any($event.target).value)"
                    />
                  </div>
                  @if (alertEmailError(); as err) {
                    <p id="alert-email-error" class="error">{{ err }}</p>
                  }
                  <div class="actions">
                    <button
                      type="button"
                      class="btn"
                      [disabled]="selfLocked()"
                      (click)="saveAlertEmail()"
                    >
                      {{ 'Send a confirmation link' | t }}
                    </button>
                    @if (view()?.alert_email || view()?.alert_email_pending) {
                      <button
                        type="button"
                        class="btn btn-ghost"
                        [disabled]="selfLocked()"
                        (click)="clearAlertEmail()"
                      >
                        {{ 'Use my account address' | t }}
                      </button>
                    }
                  </div>
                </fieldset>
              }
              @if (hasWebhook()) {
                <fieldset class="quiet">
                  <legend>{{ 'Your webhook' | t }}</legend>
                  <p class="hint">
                    {{ 'Alerts you send to Webhook in' | t }}
                    <a routerLink="/notifications/settings" fragment="prefs-title">{{
                      'Which alerts go where' | t
                    }}</a>
                    {{
                      'are posted to this address. It must start with https. For your safety the full address is never shown again after you save it.'
                        | t
                    }}
                  </p>
                  @if (view()?.webhook; as current) {
                    <p class="current">
                      {{ 'Sending to' | t }} <span class="num">{{ current }}</span>
                      @if (view()?.webhook_signed) {
                        <span class="muted">{{ ', signed' | t }}</span>
                      }
                    </p>
                  } @else {
                    <p class="current muted">{{ 'No webhook set.' | t }}</p>
                  }
                  <div class="field">
                    <label for="webhook-url">{{
                      view()?.webhook ? ('New address' | t) : ('Address' | t)
                    }}</label>
                    <input
                      id="webhook-url"
                      class="input"
                      type="url"
                      inputmode="url"
                      autocomplete="off"
                      spellcheck="false"
                      placeholder="https://"
                      [disabled]="!canManage()"
                      [value]="webhookUrl()"
                      (input)="webhookUrl.set($any($event.target).value)"
                    />
                  </div>
                  @if (webhookError(); as err) {
                    <p class="error" role="alert">{{ err }}</p>
                  }
                  @if (newSecret(); as secret) {
                    <div class="secret" role="status">
                      <p>
                        {{
                          'Your signing secret. Copy it now: it is not shown again. Each request carries {header}, the HMAC-SHA256 of the body keyed by this secret.'
                            | t: { header: 'X-Stonks-Signature-256' }
                        }}
                      </p>
                      <code class="num secret-value">{{ secret }}</code>
                      <button type="button" class="btn btn-ghost" (click)="copySecret(secret)">
                        {{ 'Copy secret' | t }}
                      </button>
                    </div>
                  }
                  <div class="actions">
                    <button type="button" class="btn" [disabled]="locked()" (click)="saveWebhook()">
                      {{ 'Save webhook' | t }}
                    </button>
                    @if (view()?.webhook) {
                      <button
                        type="button"
                        class="btn btn-ghost"
                        [disabled]="locked()"
                        (click)="rotateSecret()"
                      >
                        {{ 'New signing secret' | t }}
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost"
                        [disabled]="locked()"
                        (click)="removeWebhook()"
                      >
                        {{ 'Remove webhook' | t }}
                      </button>
                    }
                  </div>
                </fieldset>
              }
            </div>
          </details>
        </section>
      }
    }
  `,
  styles: `
    @use 'breakpoints' as bp;

    /* Each settings group is its own section: they sit a section gap apart. */
    :host {
      display: grid;
      gap: var(--section-gap);
      min-width: 0;
    }
    /* Phones keep the grid short: the Price alerts panel says the same. */
    @include bp.phone {
      .row-hint {
        display: none;
      }
    }
    .row-hint {
      display: block;
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-regular);
    }
    .countries-fold summary {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      list-style: none;
      min-height: var(--touch-min);
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
      cursor: pointer;
    }
    .body {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-4);
    }
    .test-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2) var(--space-3);
    }
    .lead {
      color: var(--ink-2);
    }
    .countries-fold summary::-webkit-details-marker {
      display: none;
    }
    .note {
      padding: var(--space-2) var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
      background: var(--sunk);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    /* Four or more channels are wider than a phone: the table scrolls in its own box. */
    .grid-scroll {
      position: relative; /* keeps the hidden cell labels inside the scroll box */
      max-width: 100%;
      overflow-x: auto;
    }
    .grid {
      width: 100%;
      border-collapse: collapse;
      font-size: var(--text-sm);
    }
    .grid th,
    .grid td {
      padding: var(--space-1) var(--space-2);
      border-bottom: 1px solid var(--rule);
      text-align: center;
    }
    .grid th[scope='row'],
    .grid thead th:first-child {
      text-align: left;
      font-weight: var(--weight-medium);
    }
    .grid thead th {
      color: var(--ink-2);
      font-weight: var(--weight-semibold);
    }
    .cell {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-width: var(--touch-min);
      min-height: var(--touch-min);
      cursor: pointer;
    }
    .cell input {
      width: 22px;
      height: 22px;
      accent-color: var(--accent);
    }
    .cell-channel {
      display: none;
    }
    .needs {
      margin: var(--space-1) 0 0;
      padding-left: var(--space-5);
    }
    /* The names are longer than a phone is wide. */
    .needs code {
      overflow-wrap: anywhere;
      white-space: normal;
    }
    /* REQ-NOTIF-PREF-15: at 320px the grid stacks to one column. Each alert
       is a block, each channel a row of its own with its name beside the switch. */
    @media (max-width: 30rem) {
      .grid,
      .grid tbody,
      .grid tr,
      .grid th,
      .grid td {
        display: block;
        width: 100%;
      }
      .grid thead {
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip-path: inset(50%);
        white-space: nowrap;
      }
      .grid tr {
        padding: var(--space-2) 0;
        border-bottom: 1px solid var(--rule);
      }
      .grid th,
      .grid td {
        padding: 0;
        border-bottom: 0;
        text-align: left;
      }
      .cell {
        display: flex;
        justify-content: space-between;
        width: 100%;
      }
      .cell-channel {
        display: inline;
        color: var(--ink-2);
      }
    }
    .more-fold > summary {
      cursor: pointer;
      list-style: none;
    }
    .more-fold > summary::-webkit-details-marker {
      display: none;
    }
    .more-fold > summary {
      min-height: var(--touch-min);
    }
    .chev {
      width: 0.5em;
      height: 0.5em;
      margin-right: 4px;
      border-right: 1.5px solid currentColor;
      border-bottom: 1.5px solid currentColor;
      color: var(--muted);
      transform: rotate(-45deg);
      transition: transform var(--dur-fast) var(--ease-out);
    }
    .more-fold[open] .chev {
      transform: rotate(45deg);
    }
    .quiet {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      border: 0;
    }
    .quiet legend {
      margin-bottom: var(--space-1);
      font-weight: var(--weight-semibold);
    }
    .hint {
      font-size: var(--text-xs);
      color: var(--muted);
    }
    .kinds {
      display: grid;
      gap: var(--space-1);
    }
    .quiet legend.sub {
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
    }
    .countries {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(min(100%, 11rem), 1fr));
      gap: 0 var(--space-3);
    }
    .field select {
      max-width: 20rem;
    }
    .kind {
      display: inline-flex;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      font-size: var(--text-sm);
      cursor: pointer;
    }
    .kind input {
      width: 18px;
      height: 18px;
      accent-color: var(--accent);
    }
    .times {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: var(--space-3);
      max-width: 22rem;
    }
    .error {
      font-size: var(--text-sm);
      color: var(--down);
    }
    .current {
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    .secret {
      display: grid;
      gap: var(--space-2);
      padding: var(--space-3);
      border-radius: var(--radius-sm);
      background: var(--sunk);
      font-size: var(--text-sm);
    }
    .secret-value {
      overflow-wrap: anywhere;
      user-select: all;
    }
    .secret .btn {
      justify-self: start;
      min-height: 44px;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
    }
  `,
})
export class NotificationPrefs {
  private readonly api = inject(NotificationsService);
  private readonly toasts = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  private readonly session = inject(SessionService);
  private readonly formFocus = inject(FormFocusService);
  private readonly telegram = inject(TelegramService);

  /** Which panels to show; all of them when not set. */
  readonly only = input<readonly PrefsPart[] | null>(null);
  protected show(part: PrefsPart): boolean {
    return (this.only() ?? ALL_PARTS).includes(part);
  }

  /** The rows this person can get: update notices go to admins only. */
  protected readonly categories = computed(() =>
    ALERT_CATEGORIES.filter((c) => !c.admins || this.session.isAdmin()),
  );
  protected readonly prefs = resource({ loader: () => this.api.preferences() });
  /** The settings as shown, replaced by each save's response. */
  protected readonly view = linkedSignal<PreferencesView | null>(() =>
    this.prefs.hasValue() ? this.prefs.value() : null,
  );
  /** The channels the server offers people. */
  protected readonly offered = computed(
    () => this.view()?.channels.filter((c) => !HIDDEN.has(c)) ?? [],
  );
  /**
   * The outside channels this server cannot send on, when it can send on
   * none of them: only the Inbox works (REQ-NOTIF-PREF-14). Null otherwise.
   */
  protected readonly inboxOnly = computed(() => {
    const outside = this.view()?.outside_channels ?? [];
    if (!outside.length || outside.some((c) => c.available)) return null;
    return outside;
  });
  /** Your Telegram link, read only when the grid could show a Telegram column. */
  private readonly telegramLink = resource({
    params: () =>
      this.show('channels') && this.offered().includes('telegram') ? { telegram: true } : undefined,
    loader: async () => {
      try {
        return await this.telegram.status();
      } catch {
        return null;
      }
    },
  });
  /** Email was ticked under More channels on this visit. */
  protected readonly emailAdded = signal(false);
  /** Email shows once added here or already on for an alert. */
  protected readonly emailShown = computed(
    () =>
      this.emailAdded() ||
      (this.view()?.preferences.some((p) => p.channel === 'email' && p.enabled) ?? false),
  );
  protected readonly hasEmail = computed(() => this.offered().includes('email'));
  /** The grid's columns: only the channels that are set up (FR-16). */
  protected readonly channels = computed(() =>
    this.offered().filter((c) => {
      if (c === 'telegram') {
        const link = this.telegramLink.hasValue() ? this.telegramLink.value() : null;
        return link?.linked === true;
      }
      if (c === 'webhook') return !!this.view()?.webhook;
      if (c === 'email') return this.emailShown();
      return true;
    }),
  );
  /** The quiet hours' time zone, named in each time's label. */
  protected readonly zone = computed(() => this.view()?.timezone || 'UTC');
  /** One switch per kind of upcoming-event alert (earnings, dividends, economic). */
  protected readonly eventAlerts = computed(() => this.view()?.event_alerts ?? []);
  /** Countries and importance threshold of economic release alerts. */
  protected readonly economic = computed(() => this.view()?.economic_alerts ?? null);
  protected readonly economicOn = computed(
    () => this.eventAlerts().find((e) => e.topic === 'economic')?.enabled ?? true,
  );
  /** The offered countries, plus any chosen code the list does not name. */
  protected readonly countryChoices = computed(() => {
    const econ = this.economic();
    if (!econ) return [];
    const chosen = new Set(econ.countries);
    const offered = (econ.country_options ?? []).map((o) => ({
      value: o.value,
      label: o.label,
      chosen: chosen.has(o.value),
    }));
    const known = new Set(offered.map((o) => o.value));
    const extra = econ.countries
      .filter((c) => !known.has(c))
      .map((c) => ({ value: c, label: c, chosen: true }));
    return [...offered, ...extra];
  });
  protected readonly chosenCount = computed(
    () => this.countryChoices().filter((c) => c.chosen).length,
  );
  protected readonly countryError = signal<string | null>(null);
  /** The stored quiet hours: the fields reset only when these change, not on every save. */
  private readonly storedStart = computed(() => this.view()?.quiet_start ?? '');
  private readonly storedEnd = computed(() => this.view()?.quiet_end ?? '');
  protected readonly quietStart = linkedSignal(() => this.storedStart());
  protected readonly quietEnd = linkedSignal(() => this.storedEnd());
  protected readonly quietError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly canManage = computed(() => this.session.can('notifications.manage'));
  /** Quiet hours touch only you, so every role may set them (REQ-NOTIF-ROLE-2). */
  protected readonly canSelf = computed(() => this.session.can('notifications.self'));
  /** Controls are off while a save runs, or for a user who may not change settings. */
  protected readonly locked = computed(() => this.saving() || !this.canManage());
  protected readonly selfLocked = computed(() => this.saving() || !this.canSelf());
  /** The webhook signing secret from the save that made it: shown once. */
  protected readonly newSecret = signal<string | null>(null);
  protected readonly hasWebhook = computed(
    () => this.view()?.channels.includes('webhook') ?? false,
  );
  /** Another alert address; it gets a link first (REQ-NOTIF-MAIL-8). */
  protected readonly alertEmail = signal('');
  protected readonly alertEmailError = signal<string | null>(null);
  /** Write-only: never filled from the server, cleared after each save. */
  protected readonly webhookUrl = signal('');
  protected readonly webhookError = signal<string | null>(null);

  protected readonly channelLabel = channelLabel;

  protected isOn(category: Category, channel: string): boolean {
    const found = this.view()?.preferences.find(
      (p) => p.category === category && p.channel === channel && !p.strategy_id,
    );
    if (found) return found.enabled;
    // Unset: the channel's own default, as the server delivers it (email
    // and webhooks are off until turned on).
    const fallback = this.view()?.channel_defaults?.find((d) => d.channel === channel);
    return fallback ? fallback.default_enabled : true;
  }

  protected async setPref(category: Category, channel: string, event: Event): Promise<void> {
    const box = event.target as HTMLInputElement;
    const enabled = box.checked;
    const saved = await this.save(() =>
      this.api.updatePreferences({ preferences: [{ category, channel, enabled }] }),
    );
    if (!saved) box.checked = !enabled;
  }

  protected async setEventAlert(topic: string, event: Event): Promise<void> {
    const box = event.target as HTMLInputElement;
    const enabled = box.checked;
    const saved = await this.save(() =>
      this.api.updatePreferences({ event_alerts: [{ topic, enabled }] }),
    );
    if (!saved) box.checked = !enabled;
  }

  protected async setHideAmounts(event: Event): Promise<void> {
    const box = event.target as HTMLInputElement;
    const hidden = box.checked;
    const saved = await this.save(() => this.api.setPrivacy({ hide_amounts: hidden }));
    if (!saved) box.checked = !hidden;
  }

  protected async setImportance(event: Event): Promise<void> {
    const select = event.target as HTMLSelectElement;
    const before = this.economic()?.min_importance ?? 'high';
    const value = select.value as typeof before;
    const saved = await this.save(() =>
      this.api.updatePreferences({ economic_alerts: { min_importance: value } }),
    );
    if (!saved) select.value = before;
  }

  protected async setCountry(code: string, event: Event): Promise<void> {
    const box = event.target as HTMLInputElement;
    const current = this.economic()?.countries ?? [];
    const next = box.checked ? [...current, code] : current.filter((c) => c !== code);
    if (next.length === 0) {
      box.checked = true;
      this.countryError.set(
        t('Keep at least one country, or turn off Economic releases coming up.'),
      );
      return;
    }
    this.countryError.set(null);
    const saved = await this.save(() =>
      this.api.updatePreferences({ economic_alerts: { countries: next } }),
    );
    if (!saved) box.checked = !box.checked;
  }

  protected async followPortfolios(): Promise<void> {
    this.countryError.set(null);
    const saved = await this.save(() =>
      this.api.updatePreferences({ economic_alerts: { default_countries: true } }),
    );
    if (saved) this.toasts.success(t('Economic alerts follow your portfolio currencies again.'));
  }

  protected async saveQuiet(): Promise<void> {
    const start = this.quietStart();
    const end = this.quietEnd();
    if (!start || !end) {
      this.quietError.set(t('Pick both times, or turn quiet hours off.'));
      return;
    }
    this.quietError.set(null);
    if (await this.save(() => this.api.setQuietHours({ start, end }))) {
      this.toasts.success(t('Quiet from {start} until {end}.', { start, end }));
    }
  }

  protected async clearQuiet(): Promise<void> {
    this.quietError.set(null);
    if (await this.save(() => this.api.setQuietHours({ start: null, end: null }))) {
      this.toasts.success(t('Quiet hours are off.'));
    }
  }

  protected async saveWebhook(): Promise<void> {
    const url = this.webhookUrl().trim();
    if (!/^https:\/\/[^/\s]+/i.test(url)) {
      this.webhookError.set(t('Enter an address that starts with https://'));
      this.formFocus.fail('webhook-url');
      return;
    }
    this.webhookError.set(null);
    let secret: string | null = null;
    const saved = await this.save(async () => {
      const view = await this.api.setWebhook(url);
      secret = view.webhook_signing_secret ?? null;
      return view;
    });
    if (saved) {
      this.webhookUrl.set('');
      this.newSecret.set(secret);
      this.toasts.success(t('Saved the webhook. Copy its signing secret now.'));
    }
  }

  protected async saveAlertEmail(): Promise<void> {
    const address = this.alertEmail().trim();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(address)) {
      this.alertEmailError.set(t('Enter an email address like name@example.com.'));
      this.formFocus.fail('alert-email');
      return;
    }
    this.alertEmailError.set(null);
    if (await this.save(() => this.api.setAlertEmail(address))) {
      this.alertEmail.set('');
      this.toasts.success(
        this.view()?.alert_email_pending
          ? t('Sent a link. Alerts go there once someone opens it.')
          : t('Alerts go to your account address.'),
      );
    }
  }

  protected async clearAlertEmail(): Promise<void> {
    this.alertEmailError.set(null);
    if (await this.save(() => this.api.clearAlertEmail())) {
      this.toasts.success(t('Alerts go to your account address.'));
    }
  }

  protected async rotateSecret(): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Make a new signing secret?'),
      message: t('The old secret stops working at once. Update your receiver with the new one.'),
      confirmLabel: t('New secret'),
    });
    if (!ok) return;
    this.saving.set(true);
    try {
      this.newSecret.set((await this.api.rotateWebhookSecret()).secret);
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.saving.set(false);
    }
  }

  protected async copySecret(secret: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(secret);
      this.toasts.success(t('Copied the signing secret.'));
    } catch {
      this.toasts.info(t('Select the secret and copy it.'));
    }
  }

  protected async removeWebhook(): Promise<void> {
    const ok = await this.confirm.confirm({
      title: t('Remove your webhook?'),
      message: t('Alerts stop going to it. You can add an address again at any time.'),
      confirmLabel: t('Remove webhook'),
      tone: 'danger',
    });
    if (!ok) return;
    this.webhookError.set(null);
    if (await this.save(() => this.api.setWebhook(null))) {
      this.newSecret.set(null);
      this.toasts.success(t('Removed the webhook.'));
    }
  }

  protected readonly testing = signal(false);

  protected async sendTest(): Promise<void> {
    this.testing.set(true);
    try {
      const sent = await this.api.sendTest();
      const names = sent.channels
        .filter((c) => !HIDDEN.has(c))
        .map((c) => this.channelLabel(c).toLowerCase());
      if (sent.deliveries > 0) {
        const count =
          sent.deliveries === 1 ? t('1 delivery') : t('{n} deliveries', { n: sent.deliveries });
        this.toasts.success(
          names.length
            ? t('Sent a test notification: {count} by {channels}. It arrives in seconds.', {
                count,
                channels: names.join(', '),
              })
            : t('Sent a test notification: {count}. It arrives in seconds.', { count }),
        );
      } else {
        this.toasts.info(
          t(
            'Sent a test notification to the app only. Turn on push on this device, or another channel, to get it elsewhere.',
          ),
        );
      }
    } catch (err) {
      // The call is silent, so every answer is worded here.
      if (err instanceof ApiError && err.status === 429) {
        this.toasts.info(t('One test a minute. Wait a moment, then send another.'));
      } else {
        this.toasts.error(
          err instanceof ApiError
            ? err.message
            : t('Could not send the test notification. Try again in a minute.'),
        );
      }
    } finally {
      this.testing.set(false);
    }
  }

  private async save(call: () => Promise<PreferencesView>): Promise<boolean> {
    this.saving.set(true);
    try {
      this.view.set(await call());
      return true;
    } catch {
      // The error interceptor already showed the API's message.
      return false;
    } finally {
      this.saving.set(false);
    }
  }
}
