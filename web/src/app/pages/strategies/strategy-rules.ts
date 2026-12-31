import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';

import { StudioService } from '../../api/studio.service';
import { msg } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { type SegmentOption, Segmented } from '../../shared/ui/segmented';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { type FlowView, WIDE_QUERY } from '../studio/flow/flow-view';
import { FlowEditor } from '../studio/flow/flow-editor';
import { kinds, nameOf, notesOf, roleOf, say, sentenceOf } from '../studio/flow/flow-model';
import { FlowSteps } from '../studio/flow/flow-steps';
import { FlowWords } from '../studio/flow/flow-words';
import { FlowMap } from '../studio/flow/map/flow-map';

const VIEWS: readonly SegmentOption<FlowView>[] = [
  { value: 'map', label: msg('Map') },
  { value: 'steps', label: msg('Steps') },
  { value: 'words', label: msg('In words') },
];

/**
 * The rules a registered strategy runs, as the Studio's map, steps or words,
 * to read and never to change (REQ-FLOW-MIG-3). It draws with the same parts
 * as the Studio, over an editor that holds no draft, so nothing here can
 * send a change. The strategy keeps its class, its files and its numbers.
 */
@Component({
  selector: 'app-strategy-rules',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, Segmented, ErrorState, LoadingState, FlowSteps, FlowWords, FlowMap],
  providers: [FlowEditor],
  template: `
    @if (rules.error(); as err) {
      <app-error-state
        [title]="'Could not load its rules' | t"
        [error]="err"
        (retry)="rules.reload()"
      />
    } @else if (!editor.flow()) {
      <app-loading-state [label]="'Loading its rules' | t" [rows]="6" />
    } @else {
      <div class="head">
        <p class="lead">
          {{
            'You can only read the rules here. To try something else, copy the strategy into a new draft.'
              | t
          }}
        </p>
        <app-segmented
          [label]="'Show the strategy as' | t"
          [options]="views"
          [value]="view()"
          (valueChange)="view.set($any($event))"
        />
      </div>
      @switch (view()) {
        @case ('map') {
          @defer (on immediate) {
            <app-flow-map
              [direction]="wide() ? 'across' : 'down'"
              [selected]="open()"
              [readonly]="true"
              (opened)="open.set($event)"
            />
          } @placeholder {
            <app-loading-state [label]="'Loading the map' | t" [rows]="6" />
          } @error {
            <p class="callout" role="status">
              {{ 'The map could not load, so here are the same blocks as steps.' | t }}
            </p>
            <app-flow-steps [selected]="open()" [readonly]="true" (opened)="open.set($event)" />
          }
          <div class="block" aria-live="polite">
            @if (picked(); as p) {
              <h3>{{ p.name }}</h3>
              <p>{{ p.sentence }}</p>
              @for (note of p.notes; track $index) {
                <p class="note">{{ note }}</p>
              }
              <p class="about">{{ p.about }}</p>
            } @else {
              <p class="about">{{ 'Pick a block to read all of it here.' | t }}</p>
            }
          </div>
        }
        @case ('words') {
          <app-flow-words [selected]="open()" (opened)="open.set($event)" />
        }
        @default {
          <app-flow-steps [selected]="open()" [readonly]="true" (opened)="open.set($event)" />
        }
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-4);
      min-width: 0;
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3) var(--space-5);
    }
    .lead {
      flex: 1 1 20rem;
      max-width: var(--measure);
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .block {
      display: grid;
      gap: var(--space-1);
      max-width: var(--measure);
      min-height: 5.5rem;
      align-content: start;
      padding-top: var(--space-3);
      border-top: 1px solid var(--rule);
      p,
      h3 {
        margin: 0;
      }
      h3 {
        font-size: var(--text-md);
        font-weight: var(--weight-semibold);
      }
    }
    .about {
      color: var(--muted);
      font-size: var(--text-sm);
    }
    .note {
      color: var(--warn);
      font-size: var(--text-sm);
    }
  `,
})
export class StrategyRules {
  private readonly studio = inject(StudioService);
  protected readonly editor = inject(FlowEditor);

  readonly strategyId = input.required<string>();

  protected readonly views = VIEWS;
  protected readonly wide = signal(true);
  /** The map leads on a wide screen, the steps on a phone, as in the Studio. */
  protected readonly view = linkedSignal<FlowView>(() => (this.wide() ? 'map' : 'steps'));
  protected readonly open = signal<string | null>(null);

  protected readonly rules = resource({
    params: () => this.strategyId(),
    loader: async ({ params }) => {
      const [rules, catalogue] = await Promise.all([
        this.studio.strategyFlow(params),
        this.studio.catalogue(),
      ]);
      this.editor.show(rules, catalogue);
      return rules;
    },
  });

  protected readonly picked = computed(() => {
    const doc = this.editor.document();
    const catalogue = this.editor.catalogue();
    const block = doc?.blocks?.find((b) => b.id === this.open());
    if (!block) return null;
    const kind = kinds(catalogue).get(block.kind) ?? null;
    return {
      name: nameOf({ block, kind, role: roleOf(doc, block.id) }),
      sentence: sentenceOf(block, doc, catalogue),
      about: say(kind?.sentence),
      notes: notesOf(this.editor.flow()?.notes).get(block.id) ?? [],
    };
  });

  constructor() {
    const query = globalThis.matchMedia?.(WIDE_QUERY);
    if (!query) return;
    const read = (): void => this.wide.set(query.matches);
    read();
    query.addEventListener('change', read);
    inject(DestroyRef).onDestroy(() => query.removeEventListener('change', read));
  }
}
