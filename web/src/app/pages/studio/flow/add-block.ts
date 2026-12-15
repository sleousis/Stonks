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
import { Sheet } from '../../../shared/ui/sheet';
import { type Lane, say } from './flow-model';

const SEARCH_MS = 250;

/**
 * The Add list: the blocks of one lane grouped by the question each answers,
 * with a search in English or Greek that the server runs (REQ-FLOW-BLOCK-17).
 */
@Component({
  selector: 'app-add-block',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Sheet, TranslatePipe],
  template: `
    <app-sheet [open]="open()" labelledBy="add-title" [wide]="true" (dismiss)="cancelled.emit()">
      <div class="sheet-form add">
        <div class="add-head">
          <h2 id="add-title">{{ title() }}</h2>
          <button type="button" class="btn btn-ghost btn-compact" (click)="cancelled.emit()">
            {{ 'Cancel' | t }}
          </button>
        </div>
        <div class="field">
          <label for="add-search">{{ 'Search' | t }}</label>
          <input
            id="add-search"
            class="input"
            type="search"
            autocomplete="off"
            [placeholder]="'For example: average, fell, profit' | t"
            [value]="query()"
            (input)="query.set($any($event.target).value)"
          />
        </div>
        <div class="groups" aria-live="polite">
          @for (g of groups(); track g.question) {
            <section class="group" [attr.aria-labelledby]="'q-' + g.question">
              <h3 class="question" [id]="'q-' + g.question">{{ g.text }}</h3>
              <ul class="choices">
                @for (b of g.blocks; track b.kind) {
                  <li>
                    <button type="button" class="choice" (click)="picked.emit(b)">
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
      </div>
    </app-sheet>
  `,
  styleUrl: './add-block.scss',
})
export class AddBlock {
  private readonly studio = inject(StudioService);

  readonly open = input(false);
  readonly lane = input.required<Lane>();
  /** The whole catalogue, for the list before any search. */
  readonly catalogue = input.required<BlockCatalogue | null>();
  readonly title = input('');
  readonly picked = output<CatalogueBlock>();
  readonly cancelled = output<void>();

  protected readonly say = say;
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
    const offered = (source?.blocks ?? []).filter((b) => b.offered && b.lane === this.lane());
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
