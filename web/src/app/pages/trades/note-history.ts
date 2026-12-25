import { ChangeDetectionStrategy, Component, inject, input, resource, signal } from '@angular/core';

import { TcaService } from '../../api/tca.service';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { PrivateTextPipe } from '../../core/privacy/private-text.pipe';
import { DateTimePipe } from '../../shared/format.pipes';

/**
 * The earlier texts of an order note (REQ-BOOKS-TCA-12): an edit adds a
 * version and the original stays readable. They load when opened, and again
 * after another edit. Amounts in them are masked while money is hidden.
 */
@Component({
  selector: 'app-note-history',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, DateTimePipe, PrivateTextPipe],
  template: `
    <details (toggle)="open.set($any($event.target).open)">
      <summary>{{ 'Earlier versions' | t }}</summary>
      @if (history.error()) {
        <p class="muted">
          {{ 'Could not load the earlier versions. Reload the page to try again.' | t }}
        </p>
      } @else if (history.hasValue()) {
        <ol>
          @for (v of history.value(); track v.version) {
            <li>
              <p class="meta">
                <strong>{{ 'Version {n}' | t: { n: v.version } }}</strong>
                <span class="num">{{ v.saved_at | dateTime }}</span>
              </p>
              <p class="text">{{ v.note | privateText }}</p>
            </li>
          }
        </ol>
      } @else if (open()) {
        <p class="muted">{{ 'Loading the earlier versions' | t }}</p>
      }
    </details>
  `,
  styles: `
    summary {
      display: inline-flex;
      align-items: center;
      min-height: 44px;
      color: var(--ink-2);
      font-size: var(--text-sm);
      cursor: pointer;
    }
    ol {
      display: grid;
      gap: var(--space-3);
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .meta {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .text {
      color: var(--ink-2);
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }
  `,
})
export class NoteHistory {
  readonly noteId = input.required<number>();
  /** How many versions there are: a new edit reads the list again. */
  readonly versions = input.required<number>();

  private readonly tca = inject(TcaService);

  protected readonly open = signal(false);
  protected readonly history = resource({
    params: () => (this.open() ? { id: this.noteId(), versions: this.versions() } : undefined),
    loader: ({ params }) => this.tca.noteHistory(params.id),
  });
}
