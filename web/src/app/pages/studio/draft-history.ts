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

import type { Draft, DraftRevision } from '../../api/models';
import { StudioService } from '../../api/studio.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { formatDateTime } from '../../core/format/format';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { AgoPipe } from '../../shared/format.pipes';
import { ErrorState, LoadingState } from '../../shared/ui/states';

/** How many revisions the list shows. */
const PAGE = 50;

/** What made a revision, in words. */
export function revisionWords(r: DraftRevision): string {
  switch (r.change) {
    case 'created':
      return t('Created');
    case 'edited':
      return t('Rules changed');
    case 'renamed':
      return t('Renamed to {name}', { name: r.name });
    case 'restored':
      return r.restored_from
        ? t('Went back to version {n}', { n: r.restored_from })
        : t('Went back to an earlier version');
    case 'duplicated':
      return t('Copied from another draft');
  }
}

/**
 * A draft's saved versions (REQ-STRAT-STUDIO-18), folded away under the
 * Check panel. It loads when opened. Going back to a version saves it as a
 * new one, so nothing is lost.
 */
@Component({
  selector: 'app-draft-history',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [AgoPipe, ErrorState, LoadingState, TranslatePipe],
  template: `
    <details class="history" (toggle)="opened.set($any($event.target).open)">
      <summary class="history-head">
        <span class="disclosure-chev" aria-hidden="true"></span>
        <h2>{{ 'Versions' | t }}</h2>
        @if (page(); as p) {
          <span class="muted num-text">{{ countText() }}</span>
        }
      </summary>
      <div class="history-body">
        <p class="hint">
          {{ 'Each save is kept. Changes made within 10 minutes count as one version.' | t }}
        </p>
        @if (list.error(); as err) {
          <app-error-state
            [title]="'Could not load the versions' | t"
            [error]="err"
            (retry)="list.reload()"
          />
        } @else if (!page()) {
          <app-loading-state [label]="'Loading the versions' | t" [rows]="3" />
        } @else {
          <ol class="versions">
            @for (r of page()!.items; track r.number) {
              <li class="version" [class.current]="r.number === page()!.current">
                <span class="v-num num">{{ r.number }}</span>
                <span class="v-main">
                  <span class="v-what">{{ words(r) }}</span>
                  <time class="v-when muted" [attr.datetime]="r.updated_at" [title]="when(r)">
                    {{ r.updated_at | ago }}
                  </time>
                </span>
                @if (r.number === page()!.current) {
                  <span class="v-now muted">{{ 'Now' | t }}</span>
                } @else {
                  <button
                    type="button"
                    class="btn btn-ghost btn-compact"
                    [disabled]="!canEdit() || restoring() !== null"
                    [attr.aria-busy]="restoring() === r.number"
                    [attr.aria-label]="'Go back to version {n}' | t: { n: r.number }"
                    (click)="restore(r)"
                  >
                    {{ restoring() === r.number ? ('Going back…' | t) : ('Go back' | t) }}
                  </button>
                }
              </li>
            }
          </ol>
        }
      </div>
    </details>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .history {
      border-top: 2px solid var(--rule-strong);
    }
    .history-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-height: var(--touch-min);
      list-style: none;
      cursor: pointer;
      &::-webkit-details-marker {
        display: none;
      }
      h2 {
        font-size: var(--text-section);
      }
      .muted {
        margin-left: auto;
        font-size: var(--text-sm);
      }
    }
    .history-body {
      display: grid;
      gap: var(--space-3);
      padding-top: var(--space-3);
    }
    .hint {
      margin: 0;
      font-size: var(--text-sm);
      color: var(--muted);
    }
    .versions {
      list-style: none;
      margin: 0;
      padding: 0;
    }
    .version {
      display: grid;
      grid-template-columns: 2.5rem minmax(0, 1fr) auto;
      align-items: center;
      gap: var(--space-3);
      min-height: var(--touch-min);
      padding: var(--space-1) 0;
      border-top: 1px solid var(--rule);
      &:first-child {
        border-top: 0;
      }
    }
    .v-num {
      font-family: var(--font-mono);
      font-variant-numeric: tabular-nums;
      color: var(--muted);
    }
    .current .v-num {
      color: var(--accent);
    }
    .v-main {
      display: grid;
      min-width: 0;
    }
    .v-what {
      overflow-wrap: anywhere;
    }
    .v-when,
    .v-now {
      font-size: var(--text-sm);
    }
  `,
})
export class DraftHistory {
  private readonly studio = inject(StudioService);
  private readonly confirm = inject(ConfirmService);
  private readonly toasts = inject(ToastService);

  readonly draft = input.required<Draft>();
  /** Saving and going back need `lab.run`. */
  readonly canEdit = input(false);
  /** Changes with every saved change the draft itself does not show, such as a block edit. */
  readonly stamp = input<string | null>(null);
  /** Saves what is pending first, so going back never drops an edit. */
  readonly ensureSaved = input<() => Promise<boolean>>(() => Promise.resolve(true));
  /** The draft after going back to a version. */
  readonly restored = output<Draft>();

  protected readonly opened = signal(false);
  protected readonly restoring = signal<number | null>(null);

  protected readonly list = resource({
    // Loads once opened, and again after every save of the draft.
    params: () =>
      this.opened()
        ? { id: this.draft().id, at: this.draft().updated_at, stamp: this.stamp() }
        : undefined,
    loader: ({ params }) => this.studio.revisions(params.id, { limit: PAGE }),
  });
  protected readonly page = computed(() => (this.list.hasValue() ? this.list.value() : null));
  protected readonly countText = computed(() => {
    const n = this.page()?.total ?? 0;
    return n === 1 ? t('1 version') : t('{n} versions', { n });
  });

  protected words = revisionWords;
  protected when(r: DraftRevision): string {
    return formatDateTime(r.updated_at);
  }

  protected async restore(r: DraftRevision): Promise<void> {
    if (!this.canEdit() || this.restoring() !== null) return;
    const ok = await this.confirm.confirm({
      title: t('Go back to version {n}?', { n: r.number }),
      message: t(
        'The draft gets the name and rules of version {n}. What it has now stays in the list as a version, so you can come back to it.',
        { n: r.number },
      ),
      confirmLabel: t('Go back'),
    });
    if (!ok) return;
    this.restoring.set(r.number);
    try {
      if (!(await this.ensureSaved()())) return;
      const next = await this.studio.restoreRevision(this.draft().id, r.number);
      this.restored.emit(next);
      this.toasts.success(t('Went back to version {n}.', { n: r.number }));
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.restoring.set(null);
    }
  }
}
