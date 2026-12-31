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
import { say } from './flow/flow-model';
import { VersionCompare } from './version-compare';

/** How many revisions the list shows. */
const PAGE = 50;
/** Changes said in a row before "and 4 more". */
const SAID = 3;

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

/** What a version changed against the one before it, in whole sentences (REQ-FLOW-VER-1). */
export function changeWords(r: DraftRevision, most = SAID): string[] {
  const all = (r.changes ?? []).map(say);
  // A rename, a copy and a step back say themselves better than their changes do.
  if (!all.length || r.change === 'restored' || r.change === 'duplicated')
    return [revisionWords(r)];
  if (all.length <= most) return all;
  const rest = all.length - most + 1;
  return [...all.slice(0, most - 1), t('And {n} more.', { n: rest })];
}

/**
 * A draft's saved versions (REQ-STRAT-STUDIO-18), folded away under the
 * Check panel. It loads when opened. Going back to a version saves it as a
 * new one, so nothing is lost.
 */
@Component({
  selector: 'app-draft-history',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [AgoPipe, ErrorState, LoadingState, TranslatePipe, VersionCompare],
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
          {{
            'Changes made within 10 minutes count as one version. After 90 days one version a week stays, and every version you tested or put on trial stays for good.'
              | t
          }}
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
                  @for (line of words(r); track $index) {
                    <span class="v-what">{{ line }}</span>
                  }
                  <time class="v-when muted" [attr.datetime]="r.updated_at" [title]="when(r)">
                    {{ r.updated_at | ago }}
                  </time>
                  @if (r.tested || r.on_trial || r.after_lockbox) {
                    <span class="v-marks">
                      @if (r.on_trial) {
                        <span class="v-mark">{{ 'On trial' | t }}</span>
                      }
                      @if (r.tested) {
                        <span class="v-mark">{{ 'Tested' | t }}</span>
                      }
                      @if (r.after_lockbox) {
                        <span class="v-mark looked">{{ 'Made after you looked' | t }}</span>
                      }
                    </span>
                  }
                </span>
                @if (r.number === page()!.current) {
                  <span class="v-now muted">{{ 'Now' | t }}</span>
                } @else {
                  <span class="v-actions">
                    @if (draft().kind === 'rule') {
                      <button
                        type="button"
                        class="btn btn-ghost btn-compact"
                        [attr.aria-expanded]="comparing() === r.number"
                        [attr.aria-label]="'Compare version {n} with another' | t: { n: r.number }"
                        (click)="compare(r)"
                      >
                        {{ 'Compare' | t }}
                      </button>
                    }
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
                  </span>
                }
                @if (comparing() === r.number) {
                  <div class="v-compare">
                    <div class="field">
                      <label [for]="'v-with-' + r.number">{{
                        'Compare version {n} with' | t: { n: r.number }
                      }}</label>
                      <select
                        class="input"
                        [id]="'v-with-' + r.number"
                        (change)="other.set(+$any($event.target).value)"
                      >
                        @for (o of page()!.items; track o.number) {
                          @if (o.number !== r.number) {
                            <option [value]="o.number" [selected]="o.number === against()">
                              {{ optionText(o) }}
                            </option>
                          }
                        }
                      </select>
                    </div>
                    <app-version-compare
                      [draftId]="draft().id"
                      [first]="r.number"
                      [second]="against()"
                      [stamp]="draft().updated_at"
                    />
                  </div>
                }
              </li>
            }
          </ol>
        }
      </div>
    </details>
  `,
  styles: `
    @use 'breakpoints' as bp;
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
      grid-template-columns: minmax(0, 1fr);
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
      align-items: start;
      gap: var(--space-1) var(--space-3);
      min-height: var(--touch-min);
      padding: var(--space-2) 0;
      border-top: 1px solid var(--rule);
      &:first-child {
        border-top: 0;
      }
      @include bp.phone {
        grid-template-columns: 2rem minmax(0, 1fr);
        > .v-actions,
        > .v-now {
          grid-column: 2;
        }
      }
    }
    .v-actions {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1);
      @include bp.phone {
        margin-left: calc(-1 * var(--space-2));
      }
    }
    .v-marks {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-1);
      margin-top: var(--space-1);
    }
    .v-mark {
      padding: 0 var(--space-2);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      font-size: var(--text-xs);
      line-height: 1.6;
      color: var(--ink-2);
    }
    .v-mark.looked {
      border-style: dashed;
    }
    .v-compare {
      grid-column: 1 / -1;
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: var(--space-4);
      padding: var(--space-4);
      margin: var(--space-2) 0;
      border-radius: var(--r-ctl);
      background: var(--sunk);
      .field {
        min-width: 0;
        max-width: 26rem;
      }
      select {
        width: 100%;
        min-width: 0;
        text-overflow: ellipsis;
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

  protected words = changeWords;

  /** The version whose comparison is open, and the one picked to set beside it. */
  protected readonly comparing = signal<number | null>(null);
  protected readonly other = signal<number | null>(null);
  /** Against the version it has now, until another one is picked. */
  protected readonly against = computed(
    () => this.other() ?? this.page()?.current ?? this.comparing() ?? 1,
  );
  protected compare(r: DraftRevision): void {
    this.other.set(null);
    this.comparing.update((n) => (n === r.number ? null : r.number));
  }
  protected optionText(r: DraftRevision): string {
    return r.number === this.page()?.current
      ? t('Version {n}, now', { n: r.number })
      : t('Version {n}, {when}', { n: r.number, when: formatDateTime(r.updated_at) });
  }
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
