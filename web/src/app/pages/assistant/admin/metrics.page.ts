import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';

import { AssistantService } from '../../../api/assistant.service';
import { PageHeader } from '../../../shared/ui/page-header';
import { EmptyState, ErrorState, LoadingState } from '../../../shared/ui/states';
import type { AssistantMetrics } from '../shell/models';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/** "12.5%", or a dash when there is nothing to divide. */
export function pct(v: number | null): string {
  return v === null ? '–' : `${(v * 100).toFixed(1)}%`;
}

export function secs(v: number | null): string {
  return v === null ? '–' : `${v.toFixed(1)} s`;
}

/**
 * How the assistant is doing, for admins (CHAT-OBS-5): by model and prompt
 * version, every usage figure sits next to the thumbs-down rate and the
 * share of unverified figures, so a faster model that answers worse shows
 * at once. Aggregates only; no chat text.
 */
@Component({
  selector: 'app-assistant-metrics-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PageHeader, LoadingState, ErrorState, EmptyState],
  template: `
    <app-page-header
      [title]="'Assistant quality' | t"
      backPath="/assistant"
      [backLabel]="'Assistant' | t"
      [description]="
        'Speed and use next to how often answers were marked wrong or unchecked. No chat text is shown.'
          | t
      "
    />
    @if (error(); as err) {
      <app-error-state [title]="'Could not load the figures' | t" [error]="err" (retry)="load()" />
    } @else if (!metrics()) {
      <app-loading-state [label]="'Loading the figures' | t" [rows]="4" />
    } @else if (!metrics()!.rows.length) {
      <app-empty-state
        [title]="'No answers yet' | t"
        [message]="'Figures appear after the first answers.' | t"
      />
    } @else {
      <div class="table-wrap">
        <table class="table">
          <caption class="visually-hidden">
            {{
              'Assistant figures by model and prompt version' | t
            }}
          </caption>
          <thead>
            <tr>
              <th scope="col">{{ 'Model' | t }}</th>
              <th scope="col">{{ 'Prompt' | t }}</th>
              <th scope="col" class="num">{{ 'Answers' | t }}</th>
              <th scope="col" class="num">{{ 'First words' | t }}</th>
              <th scope="col" class="num">{{ 'Words per second' | t }}</th>
              <th scope="col" class="num">{{ 'Thumbs down' | t }}</th>
              <th scope="col" class="num">{{ 'Unverified' | t }}</th>
            </tr>
          </thead>
          <tbody>
            @for (r of metrics()!.rows; track r.model + r.promptVersion) {
              <tr>
                <th scope="row" class="num">{{ r.model }}</th>
                <td class="num">{{ r.promptVersion }}</td>
                <td class="num">{{ r.turns }}</td>
                <td class="num">{{ secs(r.medianTtftS) }}</td>
                <td class="num">{{ r.tokensPerS === null ? '–' : r.tokensPerS.toFixed(1) }}</td>
                <td class="num">{{ pct(r.thumbsDownRate) }}</td>
                <td class="num">{{ pct(r.unverifiedShare) }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    }
    @if (people().length) {
      <section class="page-section people" aria-labelledby="people-title">
        <div class="section-head">
          <h2 id="people-title">{{ 'Use by person' | t }}</h2>
        </div>
        <p class="lead">
          {{
            'Counts from the last 30 days. Chat text is never shown here. An answer reaches you only when its owner shares it for review.'
              | t
          }}
        </p>
        <div class="table-wrap">
          <table class="table">
            <caption class="visually-hidden">
              {{
                'Assistant use by person, counts only' | t
              }}
            </caption>
            <thead>
              <tr>
                <th scope="col">{{ 'Person' | t }}</th>
                <th scope="col" class="num">{{ 'Tool calls' | t }}</th>
                <th scope="col" class="num">{{ 'Changes made' | t }}</th>
                <th scope="col" class="num">{{ 'Refused calls' | t }}</th>
                <th scope="col" class="num">{{ 'Planted instructions' | t }}</th>
                <th scope="col" class="num">{{ 'Freezes' | t }}</th>
                <th scope="col" class="num">{{ 'Shared for review' | t }}</th>
              </tr>
            </thead>
            <tbody>
              @for (p of people(); track p.userId) {
                <tr>
                  <th scope="row">{{ p.name }}</th>
                  <td class="num">{{ p.toolCalls }}</td>
                  <td class="num">{{ p.writes }}</td>
                  <td class="num">{{ p.refused }}</td>
                  <td class="num" [class.flagged]="p.injectionFlags > 0">
                    {{ p.injectionFlags }}
                  </td>
                  <td class="num" [class.flagged]="p.freezes > 0">{{ p.freezes }}</td>
                  <td class="num">{{ p.sharedCases }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      </section>
    }
  `,
  styles: `
    .table-wrap {
      overflow-x: auto;
    }
    .people {
      display: grid;
      gap: var(--space-2);
      margin-top: var(--space-8);
    }
    .lead {
      max-width: 68ch;
      color: var(--ink-2);
    }
    .flagged {
      color: var(--warn);
      font-weight: var(--weight-bold);
    }
  `,
})
export class AssistantMetricsPage {
  private readonly api = inject(AssistantService);
  protected readonly metrics = signal<AssistantMetrics | null>(null);
  protected readonly error = signal<unknown>(null);
  protected readonly people = computed(() => this.metrics()?.people ?? []);
  protected readonly pct = pct;
  protected readonly secs = secs;

  constructor() {
    void this.load();
  }

  async load(): Promise<void> {
    this.error.set(null);
    try {
      this.metrics.set(await this.api.metrics());
    } catch (err) {
      this.error.set(err);
    }
  }
}
