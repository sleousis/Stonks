import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  resource,
  signal,
} from '@angular/core';

import { JournalService } from '../../api/journal.service';
import type { PlaybookView } from '../../api/models';
import { SessionService } from '../../core/auth/session.service';
import { errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { WriteError } from '../../shared/ui/figure-notes';
import { PermissionNote } from '../../shared/ui/permission-note';
import { EmptyState, ErrorState, LoadingState } from '../../shared/ui/states';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

/**
 * Your playbooks: the setups you trade and the rules you mean to follow.
 * Pick one on a trade when you review it, then compare results by playbook.
 */
@Component({
  selector: 'app-journal-playbooks',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PermissionNote, EmptyState, ErrorState, LoadingState, WriteError],
  styleUrl: './journal.scss',
  template: `
    <section class="page-section" aria-labelledby="pb-title">
      <header class="section-head">
        <h2 id="pb-title">
          {{ 'Playbooks' | t }}
          @if (playbooks.hasValue()) {
            <span class="count num">{{ playbooks.value().length }}</span>
          }
        </h2>
      </header>
      <p class="lead">
        {{
          'A playbook is a setup you trade, such as a breakout or an earnings gap, with the rules you mean to follow. Archived playbooks keep their trades.'
            | t
        }}
      </p>

      <div class="pb-layout">
        <div class="pb-list">
          @if (playbooks.error(); as err) {
            <app-error-state
              [title]="'Could not load your playbooks' | t"
              [error]="err"
              (retry)="playbooks.reload()"
            />
          } @else if (!playbooks.hasValue()) {
            <app-loading-state [label]="'Loading your playbooks' | t" [rows]="3" />
          } @else if (playbooks.value().length === 0) {
            <app-empty-state
              [title]="'No playbooks yet' | t"
              [message]="'Add the setups you trade, then pick one when you review a trade.' | t"
            />
          } @else {
            <app-write-error [message]="toggleFailed()" />
            <ul class="playbooks">
              @for (p of playbooks.value(); track p.id) {
                <li [class.archived]="p.archived">
                  <div class="pb-text">
                    <p class="pb-name">
                      <span class="pb-chip">{{ p.name }}</span>
                      @if (p.archived) {
                        <span class="muted">{{ 'Archived' | t }}</span>
                      }
                    </p>
                    @if (p.description) {
                      <p class="muted pb-rules">{{ p.description }}</p>
                    }
                  </div>
                  @if (canWrite()) {
                    <button
                      type="button"
                      class="btn btn-compact"
                      [disabled]="busy()"
                      (click)="toggle(p)"
                      [attr.aria-label]="
                        (p.archived ? 'Restore {name}' : 'Archive {name}') | t: { name: p.name }
                      "
                    >
                      {{ p.archived ? ('Restore' | t) : ('Archive' | t) }}
                    </button>
                  }
                </li>
              }
            </ul>
          }
        </div>

        @if (canWrite()) {
          <form class="pb-form sheet-box" (submit)="$event.preventDefault(); add()">
            <h3 class="form-title">{{ 'New playbook' | t }}</h3>
            <div class="field">
              <label for="pb-name">{{ 'Name' | t }}</label>
              <input
                id="pb-name"
                class="input"
                maxlength="60"
                [value]="name()"
                (input)="name.set($any($event.target).value)"
              />
            </div>
            <div class="field">
              <label for="pb-rules">{{ 'Rules' | t }}</label>
              <textarea
                id="pb-rules"
                class="input"
                rows="3"
                maxlength="2000"
                [value]="rules()"
                (input)="rules.set($any($event.target).value)"
              ></textarea>
            </div>
            <button type="submit" class="btn btn-primary" [disabled]="busy() || !name().trim()">
              {{ 'Add playbook' | t }}
            </button>
            <app-write-error [message]="addFailed()" />
          </form>
        } @else {
          <app-permission-note permission="portfolio.manage" />
        }
      </div>
    </section>
  `,
})
export class JournalPlaybooks {
  private readonly journal = inject(JournalService);
  private readonly toasts = inject(ToastService);
  private readonly session = inject(SessionService);

  protected readonly canWrite = computed(() => this.session.can('portfolio.manage'));
  protected readonly name = signal('');
  protected readonly rules = signal('');
  protected readonly busy = signal(false);
  /** Why the last write failed, beside its own control (REQ-BOOKS-ST-5). */
  protected readonly addFailed = signal<string | null>(null);
  protected readonly toggleFailed = signal<string | null>(null);

  protected readonly playbooks = resource({
    loader: () => this.journal.playbooks(true),
  });

  protected async add(): Promise<void> {
    const name = this.name().trim();
    if (!name) return;
    this.addFailed.set(null);
    this.busy.set(true);
    try {
      await this.journal.createPlaybook({ name, description: this.rules().trim() || null });
      this.name.set('');
      this.rules.set('');
      this.toasts.success(t('Added the playbook {name}.', { name }));
      this.playbooks.reload();
    } catch (err) {
      this.addFailed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  protected async toggle(p: PlaybookView): Promise<void> {
    this.toggleFailed.set(null);
    this.busy.set(true);
    try {
      await this.journal.updatePlaybook(p.id, { archived: !p.archived });
      this.toasts.success(
        p.archived
          ? t('Restored the playbook {name}.', { name: p.name })
          : t('Archived the playbook {name}.', { name: p.name }),
      );
      this.playbooks.reload();
    } catch (err) {
      this.toggleFailed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }
}
