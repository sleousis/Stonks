import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import type { RiskLimitsView, RiskPolicy } from '../../api/models';
import { RiskService } from '../../api/risk.service';
import { SessionService } from '../../core/auth/session.service';
import { formatMoney, formatNumber, formatPercent } from '../../core/format/format';
import { FormFocusService } from '../../core/forms/form-focus.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ToastService } from '../../core/notify/toast.service';
import { PermissionNote } from './permission-note';
import { ErrorState, LoadingState } from './states';
import { BusyButton } from './busy-button';

export type LimitKey =
  'max_open_positions' | 'max_weight_per_ticker' | 'cash_buffer_fraction' | 'min_order_notional';

export interface LimitField {
  key: LimitKey;
  label: string;
  hint: string;
  /** How the value is typed: a count, a percent of value, or money. */
  unit: 'count' | 'percent' | 'money';
}

export const LIMIT_FIELDS: readonly LimitField[] = [
  {
    key: 'max_weight_per_ticker',
    label: msg('Largest holding'),
    hint: msg('Most of your portfolio one ticker may take, in %.'),
    unit: 'percent',
  },
  {
    key: 'max_open_positions',
    label: msg('Open positions'),
    hint: msg('Most tickers held at once.'),
    unit: 'count',
  },
  {
    key: 'cash_buffer_fraction',
    label: msg('Cash to keep'),
    hint: msg('Part of your portfolio that stays in cash after buys, in %.'),
    unit: 'percent',
  },
  {
    key: 'min_order_notional',
    label: msg('Smallest order'),
    hint: msg("Buys worth less than this, in each portfolio's own currency, are skipped."),
    unit: 'money',
  },
];

export type LimitDraft = Record<LimitKey, string>;

/** The typed form of your limits: percents as 0 to 100, blank for none. */
export function draftOf(mine: Record<string, unknown>): LimitDraft {
  const out = {} as LimitDraft;
  for (const f of LIMIT_FIELDS) {
    const v = mine[f.key];
    out[f.key] =
      typeof v === 'number' ? String(f.unit === 'percent' ? +(v * 100).toFixed(4) : v) : '';
  }
  return out;
}

/** The body to send, or the first problem to fix. Blank fields are left out. */
export function limitsOf(
  draft: LimitDraft,
):
  { limits: Record<string, number>; error: null } | { limits: null; error: string; key: LimitKey } {
  const limits: Record<string, number> = {};
  for (const f of LIMIT_FIELDS) {
    const raw = draft[f.key].trim();
    if (!raw) continue;
    const n = Number(raw);
    if (!Number.isFinite(n) || n < 0) {
      return {
        limits: null,
        error: t('{name} must be a number of 0 or more.', { name: t(f.label) }),
        key: f.key,
      };
    }
    if (f.unit === 'percent') {
      if (n > 100)
        return {
          limits: null,
          error: t('{name} is a percent, at most 100.', { name: t(f.label) }),
          key: f.key,
        };
      limits[f.key] = n / 100;
    } else if (f.unit === 'count') {
      if (!Number.isInteger(n))
        return {
          limits: null,
          error: t('{name} must be a whole number.', { name: t(f.label) }),
          key: f.key,
        };
      limits[f.key] = n;
    } else {
      limits[f.key] = n;
    }
  }
  return { limits, error: null };
}

/**
 * A policy value for display ("No limit" for none). An amount holds in each
 * portfolio's own currency, so it names one only when all share it.
 */
export function shown(policy: RiskPolicy, f: LimitField, currency: string | null): string {
  const v = policy[f.key];
  if (v === null || v === undefined) return t('No limit');
  if (f.unit === 'percent') return formatPercent(v as number, { digits: 1 });
  if (f.unit === 'money') return formatMoney(v as number, { currency });
  return formatNumber(v as number);
}

/**
 * Your own risk limits: they tighten the system policy on every portfolio
 * you own, and can never loosen it. Each field shows the system limit and
 * what your portfolios follow.
 */
@Component({
  selector: 'app-risk-limits-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, PermissionNote, LoadingState, ErrorState, TranslatePipe],
  template: `
    <section class="panel" aria-labelledby="limits-title">
      <div class="panel-head">
        <h2 id="limits-title">{{ 'My limits' | t }}</h2>
      </div>
      @if (limits.error(); as err) {
        <app-error-state
          [title]="'Could not load your limits' | t"
          [error]="err"
          (retry)="limits.reload()"
        />
      } @else if (!limits.hasValue()) {
        <app-loading-state [label]="'Loading your limits' | t" [rows]="4" />
      } @else {
        @let v = limits.value();
        <form class="panel-body" (submit)="save($event, v)">
          <p class="lead">
            {{
              'Stricter than the System risk policy an admin sets, on every portfolio you own. Leave a field blank to follow the system limit.'
                | t
            }}
          </p>
          <div class="fields">
            @for (f of fields; track f.key) {
              <div class="field">
                <label [for]="'limit-' + f.key">{{ f.label | t }}</label>
                <input
                  class="input num"
                  inputmode="decimal"
                  [id]="'limit-' + f.key"
                  [attr.aria-describedby]="'limit-' + f.key + '-hint'"
                  [disabled]="!canEdit()"
                  [placeholder]="'{limit} (system)' | t: { limit: systemText(v, f) }"
                  [value]="draft()[f.key]"
                  (input)="patch(f.key, $any($event.target).value)"
                />
                <span class="hint" [id]="'limit-' + f.key + '-hint'">
                  {{ f.hint | t }} {{ 'You follow' | t }}
                  <span [class.num]="isSet(v.effective, f)">{{ effectiveText(v, f) }}</span>.
                </span>
              </div>
            }
          </div>
          <div class="field">
            <label for="limits-reason">{{ 'Reason' | t }}</label>
            <input
              id="limits-reason"
              class="input"
              autocomplete="off"
              maxlength="500"
              aria-describedby="limits-reason-hint"
              [disabled]="!canEdit()"
              [value]="reason()"
              (input)="reason.set($any($event.target).value)"
            />
            <span class="hint" id="limits-reason-hint">
              {{ 'Say why. It goes in the audit log.' | t }}
            </span>
          </div>
          @if (ignoredText(v); as text) {
            <p class="note callout" data-tone="warn" role="status">{{ text }}</p>
          }
          @if (error(); as e) {
            <p class="error" role="alert">{{ e }}</p>
          }
          <div class="actions">
            <button
              type="submit"
              class="btn btn-primary"
              [disabled]="!canEdit()"
              [appBusy]="saving()"
            >
              {{ 'Save limits' | t }}
            </button>
            <app-permission-note permission="portfolio.manage" />
          </div>
        </form>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    .panel-body {
      display: grid;
      gap: var(--space-3);
    }
    .lead {
      color: var(--ink-2);
      max-width: var(--measure);
    }
    .fields {
      display: grid;
      gap: var(--space-4);
      grid-template-columns: minmax(0, 1fr);

      @include bp.from-tablet {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
    }
    /* A limit is a short figure: the field stops at a readable width, and
       every input sits at the same height whatever its hint (F141). */
    .field {
      display: grid;
      grid-template-rows: auto var(--input-h) auto;
      align-content: start;
      max-width: 32rem;
    }
    .error {
      color: var(--down);
      font-size: var(--text-sm);
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
    }
  `,
})
export class RiskLimitsPanel {
  private readonly api = inject(RiskService);
  private readonly toasts = inject(ToastService);
  private readonly formFocus = inject(FormFocusService);
  private readonly session = inject(SessionService);

  private readonly books = inject(PortfolioContextService);
  /** The currency all your portfolios share, or null when they differ. */
  private readonly currency = computed(() => {
    const found = new Set(this.books.options().map((p) => p.base_currency));
    return found.size === 1 ? [...found][0] : null;
  });

  protected readonly fields = LIMIT_FIELDS;
  protected readonly canEdit = computed(() => this.session.can('portfolio.manage'));
  protected readonly limits = resource({ loader: () => this.api.myLimits() });
  protected readonly draft = linkedSignal<RiskLimitsView | undefined, LimitDraft>({
    source: () => (this.limits.hasValue() ? this.limits.value() : undefined),
    computation: (v) => draftOf(v?.mine ?? {}),
  });
  protected readonly reason = signal('');
  protected readonly error = signal<string | null>(null);
  protected readonly saving = signal(false);

  protected patch(key: LimitKey, value: string): void {
    this.draft.update((d) => ({ ...d, [key]: value }));
  }

  /** Figures are mono; the words "No limit" stay in the text face. */
  protected isSet(policy: RiskPolicy, f: LimitField): boolean {
    return policy[f.key] !== null && policy[f.key] !== undefined;
  }

  protected systemText(v: RiskLimitsView, f: LimitField): string {
    return shown(v.system, f, this.currency());
  }

  protected effectiveText(v: RiskLimitsView, f: LimitField): string {
    return shown(v.effective, f, this.currency());
  }

  protected ignoredText(v: RiskLimitsView): string | null {
    const names = LIMIT_FIELDS.filter((f) => v.ignored.includes(f.key)).map((f) => t(f.label));
    return names.length
      ? t('Looser than the system limit, so it changes nothing: {names}.', {
          names: names.join(', '),
        })
      : null;
  }

  protected async save(event: Event, current: RiskLimitsView): Promise<void> {
    event.preventDefault();
    const parsed = limitsOf(this.draft());
    if (parsed.error !== null) {
      this.error.set(parsed.error);
      this.formFocus.fail(`limit-${parsed.key}`);
      return;
    }
    const reason = this.reason().trim();
    if (!reason) {
      this.error.set(t('Say why. It goes in the audit log.'));
      this.formFocus.fail('limits-reason');
      return;
    }
    // Keep limits this form does not show (set elsewhere) as they are.
    const others = Object.fromEntries(
      Object.entries(current.mine).filter(([k]) => !LIMIT_FIELDS.some((f) => f.key === k)),
    );
    this.saving.set(true);
    this.error.set(null);
    try {
      this.limits.set(await this.api.setMyLimits({ ...others, ...parsed.limits }, reason));
      this.reason.set('');
      this.toasts.success(t('Saved your risk limits.'));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.saving.set(false);
    }
  }
}
