import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { StatementPresetView } from '../../api/models';
import { StatementImportsService } from '../../api/statement-imports.service';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/** One broker and the exports Stonks reads from it. */
export interface BrokerExports {
  broker: string;
  presets: StatementPresetView[];
}

/** What each export holds, and the order to import them: trades first. */
const PRESET_STEPS: Record<string, { rank: number; text: string }> = {
  degiro_transactions: { rank: 0, text: msg('Transactions (your trades)') },
  degiro_account: {
    rank: 1,
    text: msg('Account statement (dividends, fees, cash in and out)'),
  },
  degiro_portfolio: { rank: 2, text: msg("Portfolio (optional, today's holdings)") },
};

/** The words for one export step. */
export function presetStep(p: StatementPresetView): string {
  return t(PRESET_STEPS[p.id]?.text ?? p.label);
}

/** The presets grouped by broker, each in the order to import them. */
export function groupByBroker(presets: readonly StatementPresetView[]): BrokerExports[] {
  const out = new Map<string, StatementPresetView[]>();
  for (const p of presets) out.set(p.broker, [...(out.get(p.broker) ?? []), p]);
  const rank = (p: StatementPresetView) => PRESET_STEPS[p.id]?.rank ?? 99;
  return [...out].map(([broker, list]) => ({
    broker,
    presets: [...list].sort((a, b) => rank(a) - rank(b)),
  }));
}

/**
 * The files of one broker export, in the order to import them, with how to
 * export each (PB-14). Shown on the import page once that broker's file is
 * picked (F95), never before anyone picks it.
 */
@Component({
  selector: 'app-export-steps',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe],
  template: `
    <p class="lead">
      {{ 'Export these {broker} files, in this order:' | t: { broker: brokerName() } }}
    </p>
    <ol class="exports">
      @for (p of presets(); track p.id) {
        <li [class.current]="p.id === current()">
          <strong>{{ step(p) }}</strong>
          <span class="muted">{{ p.how_to_export | t }}</span>
        </li>
      }
    </ol>
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    .lead {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .muted {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    /* The steps on a rail, numbered in mono. */
    .exports {
      display: grid;
      gap: var(--space-3);
      max-width: var(--measure);
      margin: 0;
      padding: 0;
      list-style: none;
      counter-reset: step;
    }
    .exports li {
      position: relative;
      display: grid;
      gap: 2px;
      min-width: 0;
      padding-left: var(--space-8);
      overflow-wrap: anywhere;
      counter-increment: step;
    }
    .exports li::before {
      content: counter(step);
      position: absolute;
      top: 0;
      left: 0;
      display: grid;
      place-items: center;
      width: 22px;
      height: 22px;
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      color: var(--ink-2);
      font-family: var(--font-mono);
      font-size: var(--text-2xs);
      font-weight: var(--weight-semibold);
    }
    /* The file picked now: its number filled. */
    .exports li.current::before {
      border-color: var(--accent);
      background: var(--accent);
      color: var(--on-accent);
    }
    .exports li strong {
      font-size: var(--text-md);
      font-weight: var(--weight-semibold);
    }
  `,
})
export class ExportSteps {
  readonly brokerName = input.required<string>();
  readonly presets = input.required<readonly StatementPresetView[]>();
  /** The preset picked now, marked in the list. */
  readonly current = input<string | null>(null);
  protected readonly step = presetStep;
}

/**
 * Importing from a file, the one way in for brokers Stonks cannot connect
 * to, such as DEGIRO: no API it may use, so their accounts come in from the
 * files the trader exports. One row per broker with a button that starts
 * with its first file, and one for any other broker's CSV (F95). The steps
 * of each export show on the import page.
 */
@Component({
  selector: 'app-broker-exports-panel',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, ErrorState, LoadingState, TranslatePipe],
  template: `
    <section class="page-section" aria-labelledby="exports-title">
      <div class="section-head">
        <h2 id="exports-title">{{ 'Brokers without a connection' | t }}</h2>
      </div>
      <p class="intro">
        {{
          'Some brokers offer no connection Stonks may use, so Stonks never asks for your password there. Export a CSV file from the broker and import it. Stonks only reads it.'
            | t
        }}
      </p>
      @if (presets.error(); as err) {
        <app-error-state
          [title]="'Could not load the broker exports' | t"
          [error]="err"
          (retry)="presets.reload()"
        />
      } @else if (!presets.hasValue()) {
        <app-loading-state [label]="'Loading broker exports' | t" [rows]="1" />
      } @else {
        <ul class="brokers">
          @for (b of brokers(); track b.broker) {
            <li class="broker">
              <span class="mark" aria-hidden="true">{{ b.broker.charAt(0) }}</span>
              <div class="broker-text">
                <h3>{{ b.broker }}</h3>
                <p class="muted">
                  {{
                    b.presets.length === 1
                      ? ('Reads only, from 1 file you export. No column mapping.' | t)
                      : ('Reads only, from {n} files you export. No column mapping.'
                        | t: { n: b.presets.length })
                  }}
                </p>
              </div>
              @if (b.presets[0]; as first) {
                <a
                  class="btn"
                  routerLink="/connections/import"
                  [queryParams]="{ preset: first.id }"
                  >{{ 'Import {broker} files' | t: { broker: b.broker } }}</a
                >
              }
            </li>
          }
          <li class="broker">
            <span class="mark" aria-hidden="true">
              <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5">
                <path d="M4 1.8h5.2L12.5 5v9.2H4z" stroke-linejoin="round" />
                <path d="M9 1.8V5h3.5" stroke-linejoin="round" />
              </svg>
            </span>
            <div class="broker-text">
              <h3>{{ 'Any other broker' | t }}</h3>
              <p class="muted">
                {{
                  'Reads trades, dividends and cash from its CSV. You say which column is which.'
                    | t
                }}
              </p>
            </div>
            <a class="btn" routerLink="/connections/import">{{ 'Import a CSV statement' | t }}</a>
          </li>
        </ul>
      }
    </section>
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
      min-width: 0;
    }
    ul {
      list-style: none;
      margin: 0;
      padding: 0;
    }
    .intro {
      margin: var(--space-4) 0 var(--space-2);
      max-width: var(--measure);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .muted {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .broker {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr) auto;
      align-items: center;
      gap: var(--space-3) var(--space-4);
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    .broker:last-child {
      border-bottom: 0;
    }
    .mark {
      display: grid;
      place-items: center;
      width: 36px;
      height: 36px;
      border-radius: var(--r-sheet);
      background: var(--sunk);
      color: var(--ink-2);
      font-weight: var(--weight-bold);

      svg {
        width: 16px;
        height: 16px;
      }
    }
    .broker-text {
      display: grid;
      gap: 2px;
      min-width: 0;
    }
    .broker h3 {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
      letter-spacing: 0;
    }
    @include bp.phone {
      .broker {
        grid-template-columns: auto minmax(0, 1fr);
      }
      .broker .btn {
        grid-column: 1 / -1;
        width: 100%;
      }
    }
  `,
})
export class BrokerExportsPanel {
  private readonly api = inject(StatementImportsService);

  protected readonly presets = resource({ loader: () => this.api.presets() });
  protected readonly brokers = computed(() =>
    this.presets.hasValue() ? groupByBroker(this.presets.value()) : [],
  );
}
