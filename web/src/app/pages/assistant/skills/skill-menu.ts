import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import { COPY } from '../shell/copy';
import type { SkillSummary } from '../shell/models';
import { PanelSheet } from '../shell/panel-sheet';
import { SkillStore, groupSkills } from './skill-store';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/**
 * The skill menu (CHAT-SKILL-8): from the Skill chip or "/" at the start of
 * an empty message box. Built-in first, then My skills, filtered as you
 * type, each with its argument hint. With a skill pinned it offers Remove
 * and Edit (CHAT-LIST-5). With no skills of your own it says C-SKILL-1 with
 * New skill.
 */
@Component({
  selector: 'app-skill-menu',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PanelSheet],
  template: `
    <app-panel-sheet [open]="open()" [title]="'Skills' | t" (dismiss)="dismiss.emit()">
      @if (current(); as cur) {
        <div class="current">
          <span
            >{{ 'Using' | t }} <strong>{{ cur.name }}</strong></span
          >
          <span class="acts">
            <button type="button" class="btn btn-compact" (click)="edit.emit(cur)">
              {{ 'Edit' | t }}
            </button>
            <button type="button" class="btn btn-compact" (click)="removed.emit()">
              {{ 'Remove skill' | t }}
            </button>
          </span>
        </div>
      }
      <label class="visually-hidden" for="skill-filter">{{ 'Filter skills' | t }}</label>
      <input
        id="skill-filter"
        class="input filter"
        type="search"
        [placeholder]="'Filter skills' | t"
        autocomplete="off"
        [value]="query()"
        (input)="query.set($any($event.target).value)"
        (keydown.enter)="pickFirst($event)"
      />
      @if (store.state() === 'loading') {
        <p class="muted" role="status">{{ 'Loading skills' | t }}</p>
      } @else if (store.state() === 'error') {
        <div class="callout" data-tone="loss" role="alert">
          <p>{{ 'Cannot load skills.' | t }}</p>
          <button type="button" class="btn btn-compact" (click)="store.load(true)">
            {{ 'Retry' | t }}
          </button>
        </div>
      } @else {
        @for (g of sections(); track g.label) {
          <section [attr.aria-labelledby]="'sk-' + $index">
            <h3 class="group" [id]="'sk-' + $index">{{ g.label }}</h3>
            @if (g.items.length) {
              <ul class="rows">
                @for (s of g.items; track s.id) {
                  <li>
                    <button
                      type="button"
                      class="row"
                      [attr.aria-current]="s.id === current()?.id ? 'true' : null"
                      (click)="picked.emit(s)"
                    >
                      <span class="name"
                        >{{ s.name }}
                        @if (s.argumentHint) {
                          <span class="hint num">{{ s.argumentHint }}</span>
                        }
                      </span>
                      <span class="about">{{ s.description }}</span>
                    </button>
                  </li>
                }
              </ul>
            } @else if (g.mine && !query()) {
              <p class="muted">{{ none }}</p>
            } @else {
              <p class="muted">{{ 'No skills match.' | t }}</p>
            }
          </section>
        }
      }
      <button type="button" class="btn" (click)="create.emit()">{{ newLabel }}</button>
    </app-panel-sheet>
  `,
  styles: `
    .current {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-2);
      margin-bottom: var(--space-3);
      padding: var(--space-3);
      border-radius: var(--r-sheet);
      background: var(--accent-soft);
    }
    .acts {
      display: inline-flex;
      gap: var(--space-2);
    }
    .filter {
      width: 100%;
      margin-bottom: var(--space-2);
    }
    .group {
      padding: var(--space-3) 0 var(--space-1);
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: var(--weight-label);
    }
    .rows {
      margin: 0 0 var(--space-2);
      padding: 0;
      list-style: none;
    }
    .row {
      display: grid;
      gap: 2px;
      width: 100%;
      min-height: var(--row-h);
      padding: var(--space-2) var(--space-1);
      border: 0;
      border-bottom: 1px solid var(--rule);
      background: transparent;
      color: var(--ink);
      font: inherit;
      text-align: left;
      cursor: pointer;
    }
    .row:hover,
    .row[aria-current] {
      background: var(--sunk);
    }
    .name {
      font-weight: var(--weight-medium);
    }
    .hint {
      margin-left: var(--space-2);
      color: var(--muted);
      font-size: var(--text-xs);
      font-weight: normal;
    }
    .about,
    .muted {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .muted {
      margin-bottom: var(--space-3);
    }
  `,
})
export class SkillMenu {
  protected readonly store = inject(SkillStore);
  readonly open = input(false);
  /** Text typed after "/" when the menu opened from the composer. */
  readonly initialQuery = input('');
  readonly current = input<{ id: string; name: string } | null>(null);
  readonly picked = output<SkillSummary>();
  readonly removed = output<void>();
  readonly edit = output<{ id: string; name: string }>();
  readonly create = output<void>();
  readonly dismiss = output<void>();

  protected readonly none = COPY['C-SKILL-1'];
  protected readonly newLabel = COPY['C-SKILL-1-BUTTON'];
  protected readonly query = signal('');
  private readonly groups = computed(() => groupSkills(this.store.skills(), this.query()));
  protected readonly sections = computed(() => [
    { label: COPY['C-SKILL-2'][0], items: this.groups().builtin, mine: false },
    { label: COPY['C-SKILL-2'][1], items: this.groups().mine, mine: true },
  ]);

  constructor() {
    effect(() => {
      if (!this.open()) return;
      const q = this.initialQuery();
      untracked(() => {
        this.query.set(q);
        void this.store.load();
      });
    });
  }

  protected pickFirst(e: Event): void {
    e.preventDefault();
    const first = this.groups().builtin[0] ?? this.groups().mine[0];
    if (first) this.picked.emit(first);
  }
}
