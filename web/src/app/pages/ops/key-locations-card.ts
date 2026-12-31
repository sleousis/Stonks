import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { KeyLocationsService } from '../../api/key-locations.service';
import type { KeyLocationsView, KeyLocationView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { formatDate } from '../../core/format/format';
import { ApiError } from '../../core/http/api-error';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { BusyButton } from '../../shared/ui/busy-button';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { StatusPill } from '../../shared/ui/status-pill';

/** The one page to print for the person who helps. On GitHub, so it opens while Stonks is down. */
export const OWNER_AWAY_URL =
  'https://github.com/sleousis/Stonks/blob/main/docs/runbooks/owner-away.md';

type KeyName = KeyLocationView['key'];
type Part = 'place' | 'who_else';
type Places = Record<KeyName, Record<Part, string>>;

const LABELS: Record<KeyName, string> = {
  backup_keys: msg('Backup key'),
  secret_keys: msg("The app's secret keys"),
  bucket_access: msg('Sign-in for the backups off the machine'),
};

function placesOf(view: KeyLocationsView | undefined): Places {
  const of = (key: KeyName) => {
    const row = view?.keys.find((k) => k.key === key);
    return { place: row?.place ?? '', who_else: row?.who_else ?? '' };
  };
  return {
    backup_keys: of('backup_keys'),
    secret_keys: of('secret_keys'),
    bucket_access: of('bucket_access'),
  };
}

/**
 * Where the keys a restore needs are kept (REQ-OPS-ABS-4), for admins: a
 * place and who else can reach it, never the key. Saving also confirms that
 * every place is true today. The health report asks again once a year.
 */
@Component({
  selector: 'app-key-locations-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, StatusPill, LoadingState, ErrorState, PermissionNote, TranslatePipe],
  template: `
    <section class="page-section" aria-labelledby="keys-title">
      <div class="section-head">
        <h2 id="keys-title">{{ 'Where the keys are kept' | t }}</h2>
        @if (saved.hasValue()) {
          @if (saved.value().due) {
            <app-status-pill status="warn" tone="warn" [label]="'Due' | t" />
          } @else {
            <app-status-pill status="pass" tone="positive" [label]="'Confirmed' | t" />
          }
        }
      </div>
      <p class="intro">
        {{
          'Someone must be able to restore Stonks when you cannot. Write where each key is kept and who else can reach it. Write the place, never the key or a password.'
            | t
        }}
        <a [href]="runbookUrl" target="_blank" rel="noopener">{{
          'Page to print for the person who helps' | t
        }}</a>
      </p>
      @if (saved.error(); as err) {
        <app-error-state
          [title]="'Could not load where the keys are kept' | t"
          [error]="err"
          (retry)="saved.reload()"
        />
      } @else if (!saved.hasValue()) {
        <app-loading-state [label]="'Loading where the keys are kept' | t" [rows]="3" />
      } @else {
        @if (saved.value().confirm_by; as by) {
          <p class="muted">
            @if (saved.value().due) {
              {{ 'Confirm again. It was due {date}.' | t: { date: day(by) } }}
            } @else {
              {{ 'Confirm again by {date}.' | t: { date: day(by) } }}
            }
          </p>
        }
        <form class="keys-form" novalidate (submit)="$event.preventDefault(); confirm()">
          @for (key of keys; track key) {
            <fieldset>
              <legend>{{ labels[key] | t }}</legend>
              @for (part of parts; track part) {
                @let id = key + '-' + part;
                @let problem = problems()[key + '.' + part];
                <div class="field">
                  <label [for]="id">{{
                    part === 'place' ? ('Where it is kept' | t) : ('Who else can reach it' | t)
                  }}</label>
                  <input
                    class="input"
                    maxlength="200"
                    autocomplete="off"
                    [id]="id"
                    [value]="places()[key][part]"
                    [attr.aria-invalid]="!!problem"
                    [attr.aria-describedby]="problem ? id + '-error' : 'keys-hint'"
                    (input)="edit(key, part, $any($event.target).value)"
                  />
                  @if (problem) {
                    <p class="error" role="alert" [id]="id + '-error'">{{ problem }}</p>
                  }
                </div>
              }
            </fieldset>
          }
          <p id="keys-hint" class="hint">
            {{
              'If nobody else can reach it, write "nobody". If this install does not use it, write "not used".'
                | t
            }}
          </p>
          <div class="keys-actions">
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="!session.can('operations.run')"
              [appBusy]="busy()"
            >
              {{ 'Save and confirm' | t }}
            </button>
            <app-permission-note permission="operations.run" />
          </div>
        </form>
      }
    </section>
  `,
  styles: `
    .intro {
      max-width: var(--measure);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .keys-form {
      display: grid;
      gap: var(--space-4);
      max-width: 48rem;
      margin-top: var(--space-3);
    }
    fieldset {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
      gap: var(--space-2) var(--space-3);
      min-width: 0;
      margin: 0;
      padding: 0;
      border: 0;
    }
    legend {
      padding: 0;
      margin-bottom: var(--space-1);
      font-weight: var(--weight-medium);
    }
    .hint {
      margin: 0;
    }
    .keys-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
    .keys-actions .btn {
      min-height: var(--touch-min);
    }
  `,
})
export class KeyLocationsCard {
  private readonly api = inject(KeyLocationsService);
  private readonly toasts = inject(ToastService);
  protected readonly session = inject(SessionService);

  protected readonly saved = resource({ loader: () => this.api.get() });
  /** What the person typed over the saved words, kept when a save fails. */
  private readonly edits = signal<Partial<Record<string, string>>>({});
  protected readonly places = computed<Places>(() => {
    const places = placesOf(this.saved.hasValue() ? this.saved.value() : undefined);
    const edits = this.edits();
    for (const key of this.keys) {
      for (const part of this.parts) {
        places[key][part] = edits[`${key}.${part}`] ?? places[key][part];
      }
    }
    return places;
  });
  protected readonly problems = signal<Partial<Record<string, string>>>({});
  protected readonly busy = signal(false);
  protected readonly keys: readonly KeyName[] = ['backup_keys', 'secret_keys', 'bucket_access'];
  protected readonly parts: readonly Part[] = ['place', 'who_else'];
  protected readonly labels = LABELS;
  protected readonly runbookUrl = OWNER_AWAY_URL;

  protected day(iso: string): string {
    return formatDate(iso);
  }

  protected edit(key: KeyName, part: Part, value: string): void {
    const field = `${key}.${part}`;
    this.edits.update((e) => ({ ...e, [field]: value }));
    this.problems.update((p) => ({ ...p, [field]: undefined }));
  }

  async confirm(): Promise<void> {
    if (this.busy()) return;
    const places = this.places();
    const empty: Record<string, string> = {};
    for (const key of this.keys) {
      for (const part of this.parts) {
        if (!places[key][part].trim()) empty[`${key}.${part}`] = t('Fill this in.');
      }
    }
    this.problems.set(empty);
    if (Object.keys(empty).length) return;
    this.busy.set(true);
    try {
      this.saved.set(await this.api.confirm(places));
      this.edits.set({});
      this.toasts.success(t('Saved. Stonks asks again in a year.'));
    } catch (error) {
      // The error interceptor already showed the API's message: mark the field too.
      if (error instanceof ApiError) {
        this.problems.set(
          Object.fromEntries(
            error.fieldErrors.map((e) => [
              e.field,
              t('This looks like a key. Write only where it is kept, in words.'),
            ]),
          ),
        );
      }
    } finally {
      this.busy.set(false);
    }
  }
}
