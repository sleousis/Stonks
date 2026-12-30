import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  resource,
  signal,
} from '@angular/core';

import type { BlockCatalogue, CatalogueBlock } from '../../../api/models';
import { StudioService } from '../../../api/studio.service';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { CarryBlock, FlowDrag } from './flow-drag';
import { type Lane, type RuleRole, say } from './flow-model';

const SEARCH_MS = 250;

/**
 * The Add list: the blocks of one lane grouped by the question each answers,
 * with a search in English or Greek that the server runs (REQ-FLOW-BLOCK-17).
 * It opens in place, under the lane's Add button, never as a dialog.
 */
@Component({
  selector: 'app-add-block',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, CarryBlock],
  host: { '(keydown.escape)': 'onEscape($event)', '[class.plain]': 'plain()' },
  template: `
    <section class="add" [attr.aria-labelledby]="id() + '-title'">
      <div class="add-head">
        <h3 class="add-title" [id]="id() + '-title'">{{ title() }}</h3>
        <button type="button" class="btn btn-ghost btn-compact" (click)="cancelled.emit()">
          {{ 'Cancel' | t }}
        </button>
      </div>
      <div class="field">
        <label [for]="id() + '-search'">{{ 'Search' | t }}</label>
        <input
          class="input"
          type="search"
          autocomplete="off"
          [id]="id() + '-search'"
          [placeholder]="'For example: average, fell, profit' | t"
          [value]="query()"
          (input)="query.set($any($event.target).value)"
        />
      </div>
      @if (drag?.ready()) {
        <p class="carry-hint">{{ 'Tap to add it, or drag it onto the map.' | t }}</p>
      }
      <div class="groups" aria-live="polite">
        @for (g of groups(); track g.question) {
          <section class="group" [attr.aria-labelledby]="id() + '-q-' + g.question">
            <h4 class="question" [id]="id() + '-q-' + g.question">{{ g.text }}</h4>
            <ul class="choices">
              @for (b of g.blocks; track b.kind) {
                <li>
                  <button
                    type="button"
                    class="choice"
                    [appCarryBlock]="b"
                    [carryRole]="roles()?.get(b.kind) ?? null"
                    (click)="picked.emit(b)"
                  >
                    <span class="choice-name">
                      {{ say(b.name) }}
                      @if (say(b.trade_name) !== say(b.name)) {
                        <span class="choice-trade">{{ say(b.trade_name) }}</span>
                      }
                    </span>
                    <span class="choice-sentence">{{ say(b.sentence) }}</span>
                  </button>
                </li>
              }
            </ul>
          </section>
        } @empty {
          @if (results.isLoading()) {
            <p class="hint">{{ 'Looking…' | t }}</p>
          } @else {
            <p class="hint">{{ 'No block matches. Try another word.' | t }}</p>
          }
        }
      </div>
    </section>
  `,
  styleUrl: './add-block.scss',
})
export class AddBlock {
  private readonly studio = inject(StudioService);

  /** Prefix of the ids inside, one per lane. */
  readonly id = input('add');
  /** One lane, or null for every lane. */
  readonly lane = input.required<Lane | null>();
  /** Only these kinds, for the list over every lane. */
  readonly only = input<ReadonlySet<string> | null>(null);
  /** What a new rule of a kind feeds, when it is dragged onto the map. */
  readonly roles = input<ReadonlyMap<string, RuleRole | undefined> | null>(null);
  /** The whole catalogue, for the list before any search. */
  readonly catalogue = input.required<BlockCatalogue | null>();
  readonly title = input('');
  /** Without its own sunk ground, inside a panel that already has one edge. */
  readonly plain = input(false);
  readonly picked = output<CatalogueBlock>();
  readonly cancelled = output<void>();

  protected readonly say = say;
  protected readonly drag = inject(FlowDrag, { optional: true });

  protected onEscape(event: Event): void {
    event.preventDefault();
    this.cancelled.emit();
  }
  protected readonly query = signal('');

  /** The server's search, a moment after typing stops. */
  protected readonly results = resource({
    params: () => {
      const q = this.query().trim();
      return q ? { q } : undefined;
    },
    loader: async ({ params, abortSignal }) => {
      await new Promise<void>((resolve, reject) => {
        const timer = setTimeout(resolve, SEARCH_MS);
        abortSignal.addEventListener('abort', () => {
          clearTimeout(timer);
          reject(abortSignal.reason);
        });
      });
      return this.studio.catalogue(params.q);
    },
  });

  protected readonly groups = computed(() => {
    const searched = this.query().trim();
    const source: BlockCatalogue | null = searched
      ? this.results.hasValue()
        ? this.results.value()
        : null
      : this.catalogue();
    const questions = this.catalogue()?.questions ?? [];
    const lane = this.lane();
    const only = this.only();
    const offered = (source?.blocks ?? []).filter(
      (b) => b.offered && (!lane || b.lane === lane) && (!only || only.has(b.kind)),
    );
    const order = questions.map((q) => q.id);
    // A search keeps the server's best match first, the full list its question order.
    const ids = [...new Set(offered.map((b) => b.question))];
    if (!searched) ids.sort((a, b) => order.indexOf(a) - order.indexOf(b));
    return ids.map((id) => ({
      question: id,
      text: say(questions.find((q) => q.id === id)?.text),
      blocks: offered.filter((b) => b.question === id),
    }));
  });
}
