import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  resource,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Widget } from '../../../../api/assistant-events';
import type { FlowProposal, Text } from '../../../../api/models';
import { StudioService } from '../../../../api/studio.service';
import { activeLanguage } from '../../../../core/i18n/language';
import { msg } from '../../../../core/i18n/translate';
import { TranslatePipe } from '../../../../core/i18n/translate.pipe';
import { WIDGET_STYLES } from './widget-styles';

interface FlowSuggestionData {
  id: string;
  name: string;
  isNew: boolean;
  saidBack: string;
  missing: boolean;
}

/** Changes named on the card. The page has all of them. */
const MOST_CHANGES = 5;

const STATE: Record<FlowProposal['status'], string> = {
  open: msg('Waiting for you'),
  accepted: msg('Accepted'),
  rejected: msg('Turned down'),
  replaced: msg('Replaced by a newer one'),
};

function asSuggestion(raw: unknown): FlowSuggestionData | null {
  if (!raw || typeof raw !== 'object') return null;
  const d = raw as Partial<FlowSuggestionData>;
  return typeof d.id === 'string' && /^prop_\w+$/.test(d.id) && typeof d.saidBack === 'string'
    ? {
        id: d.id,
        name: typeof d.name === 'string' ? d.name : '',
        isNew: d.isNew === true,
        saidBack: d.saidBack,
        missing: d.missing === true,
      }
    : null;
}

/**
 * A strategy or a change the assistant suggested (REQ-FLOW-AI-1). It reads
 * the suggestion by its id, so an old chat shows whether it was answered.
 * There is no Accept here: the person accepts where the change is drawn.
 */
@Component({
  selector: 'app-flow-suggestion-widget',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (data(); as d) {
      <section class="card" [attr.aria-label]="'Suggested strategy' | t">
        <header class="head">
          <span class="name">{{ d.name }}</span>
          @if (state(); as s) {
            <span class="state">{{ s | t }}</span>
          }
        </header>
        <p class="line">{{ d.saidBack }}</p>
        @if (missing().length) {
          <p class="line lead">{{ 'No block can do this yet' | t }}</p>
          <ul>
            @for (m of missing(); track $index) {
              <li>{{ m }}</li>
            }
          </ul>
        } @else {
          @if (changes().length) {
            <ul>
              @for (c of changes(); track $index) {
                <li>{{ c }}</li>
              }
            </ul>
          }
          @if (more(); as n) {
            <p class="line muted">{{ 'And {n} more' | t: { n } }}</p>
          }
          <a class="ghost" [routerLink]="['/studio/suggestion', d.id]">
            {{ (d.isNew ? 'See it on the map' : 'See it before and after') | t }}
          </a>
        }
      </section>
    }
  `,
  styles: [
    WIDGET_STYLES,
    `
      .card {
        padding: var(--space-3) var(--space-4);
        border: 1px solid var(--rule);
        border-radius: var(--r-sheet);
        background: var(--raise);
      }
      .head {
        display: flex;
        flex-wrap: wrap;
        justify-content: space-between;
        gap: var(--space-2);
      }
      .name {
        font-weight: var(--weight-title);
        overflow-wrap: anywhere;
      }
      .state {
        color: var(--ink-2);
        font-size: var(--text-xs);
      }
      .line {
        margin: var(--space-1) 0 0;
        font-size: var(--text-sm);
        overflow-wrap: anywhere;
      }
      .lead {
        font-weight: var(--weight-semibold);
      }
      .muted {
        color: var(--muted);
      }
      ul {
        display: grid;
        gap: var(--space-1);
        margin: var(--space-2) 0;
        padding-left: var(--space-4);
        font-size: var(--text-sm);
        overflow-wrap: anywhere;
      }
      a.ghost {
        display: inline-flex;
        align-items: center;
        text-decoration: none;
      }
    `,
  ],
})
export class FlowSuggestionWidget {
  readonly widget = input.required<Widget>();
  private readonly studio = inject(StudioService);

  protected readonly data = computed(() => asSuggestion(this.widget().data));
  private readonly read = resource({
    params: () => {
      const d = this.data();
      return d ? { id: d.id } : undefined;
    },
    loader: async ({ params }) => {
      try {
        return await this.studio.suggestion(params.id);
      } catch {
        return null; // Gone or offline: the card keeps what the answer said.
      }
    },
  });
  private readonly suggestion = computed(() => (this.read.hasValue() ? this.read.value() : null));
  protected readonly state = computed(() => {
    const p = this.suggestion();
    return p && !p.missing.length ? STATE[p.status] : '';
  });
  protected readonly changes = computed(() =>
    (this.suggestion()?.changes ?? []).slice(0, MOST_CHANGES).map((c) => words(c.text)),
  );
  protected readonly more = computed(() =>
    Math.max(0, (this.suggestion()?.changes.length ?? 0) - MOST_CHANGES),
  );
  protected readonly missing = computed(() => (this.suggestion()?.missing ?? []).map(words));
}

function words(text: Text): string {
  return activeLanguage() === 'el' ? text.el || text.en : text.en;
}

export function acceptsFlowSuggestion(w: Widget): boolean {
  return asSuggestion(w.data) !== null;
}
