import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
  resource,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { StrategyVersions } from '../../api/models';
import { StrategiesService } from '../../api/strategies.service';
import { SessionService } from '../../core/auth/session.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { ToastService } from '../../core/notify/toast.service';
import { statusWord } from '../../shared/governance-labels';

let nextId = 0;

/**
 * Which strategy this one is a newer version of, and its own newest version
 * (REQ-LEAD-LIB-7). Its author picks the older one here, on the strategy's
 * page and in the Studio right after it goes on trial. People who follow the
 * older one are told once, and nobody is moved. Nothing shows for a strategy
 * with no versions and no reader who could link one.
 */
@Component({
  selector: 'app-version-links',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (shown(); as v) {
      @if (v.newer; as newer) {
        <p>
          {{ 'It has a newer version' | t }}:
          <a class="text-link" [routerLink]="['/strategies', newer.strategy_id]">{{
            newer.strategy_name
          }}</a>
        </p>
      }
      @if (v.older; as older) {
        <p>
          {{ 'It is a newer version of' | t }}
          <a class="text-link" [routerLink]="['/strategies', older.strategy_id]">{{
            older.strategy_name
          }}</a>
          @if (canLink()) {
            <button
              type="button"
              class="btn btn-ghost btn-compact"
              [disabled]="busy()"
              [attr.aria-label]="'Undo the link to {name}' | t: { name: older.strategy_name }"
              (click)="unlink()"
            >
              {{ 'Undo' | t }}
            </button>
          }
        </p>
      } @else if (canLink() && v.candidates?.length) {
        <details [open]="!!v.suggested">
          <summary>{{ 'Is it a newer version of another strategy of yours?' | t }}</summary>
          <form (submit)="$event.preventDefault(); link()" novalidate>
            <div class="field">
              <label [for]="id">{{ 'The older version' | t }}</label>
              <select
                class="input"
                [id]="id"
                [attr.aria-describedby]="id + '-hint'"
                (change)="picked.set($any($event.target).value)"
              >
                <option value="" [selected]="!picked()">{{ 'Choose a strategy' | t }}</option>
                @for (c of v.candidates; track c.strategy_id) {
                  <option [value]="c.strategy_id" [selected]="picked() === c.strategy_id">
                    {{ c.strategy_name }} ({{ status(c.status) }})
                  </option>
                }
              </select>
              <span class="hint" [id]="id + '-hint'">{{
                'People who follow the older one are told once and see what changed. Nobody is moved.'
                  | t
              }}</span>
            </div>
            <button
              type="submit"
              class="btn"
              [disabled]="busy() || !picked()"
              [attr.aria-busy]="busy()"
            >
              {{ busy() ? ('Working…' | t) : ('Link the versions' | t) }}
            </button>
          </form>
        </details>
      }
    }
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-2);
      min-width: 0;
    }
    :host:empty {
      display: none;
    }
    p {
      margin: 0;
      max-width: 70ch;
      color: var(--ink-2);
      font-size: var(--text-sm);
      overflow-wrap: anywhere;
    }
    summary {
      display: list-item;
      width: fit-content;
      max-width: 100%;
      padding-block: var(--space-2);
      color: var(--ink-2);
      font-size: var(--text-sm);
      cursor: pointer;
    }
    summary:hover {
      color: var(--ink);
    }
    @media (pointer: coarse) {
      summary {
        padding-block: 0.875rem;
      }
    }
    form {
      display: grid;
      justify-items: start;
      gap: var(--space-3);
      max-width: 32rem;
      padding-top: var(--space-1);
    }
    .field {
      width: 100%;
      min-width: 0;
    }
    select {
      width: 100%;
    }
  `,
})
export class VersionLinks {
  readonly strategyId = input.required<string>();

  private readonly api = inject(StrategiesService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  protected readonly id = `older-version-${nextId++}`;
  private readonly read = resource({
    params: () => ({ id: this.strategyId() }),
    loader: ({ params }) => this.api.versionLinks(params.id),
  });
  /** As read, or as the last change answered. A failed read shows nothing: it is an extra. */
  protected readonly shown = linkedSignal<StrategyVersions | null>(() =>
    this.read.hasValue() ? this.read.value() : null,
  );
  protected readonly canLink = computed(
    () => !!this.shown()?.can_link && this.session.can('strategy.trial'),
  );
  protected readonly picked = linkedSignal(() => this.shown()?.suggested ?? '');
  protected readonly busy = signal(false);

  protected status(status: string): string {
    return t(statusWord(status));
  }

  protected link(): Promise<void> {
    const older = this.picked();
    if (!older) return Promise.resolve();
    return this.change(
      () => this.api.linkOlderVersion(this.strategyId(), older),
      () => t('Linked. People who follow the older one are told.'),
    );
  }

  protected unlink(): Promise<void> {
    return this.change(
      () => this.api.unlinkOlderVersion(this.strategyId()),
      () => t('The link is gone. Follows that moved stay where they are.'),
    );
  }

  private async change(run: () => Promise<StrategyVersions>, said: () => string): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      this.shown.set(await run());
      this.toasts.success(said());
    } catch {
      // The error interceptor already showed the API's message.
    } finally {
      this.busy.set(false);
    }
  }
}
