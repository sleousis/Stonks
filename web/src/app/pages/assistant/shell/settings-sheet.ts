import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  effect,
  inject,
  input,
  output,
  signal,
  untracked,
} from '@angular/core';

import { AssistantPrefsService } from '../../../api/assistant-prefs.service';
import { errorMessage } from '../../../core/http/api-error';
import { ToastService } from '../../../core/notify/toast.service';
import { BusyButton } from '../../../shared/ui/busy-button';
import { saveFile } from '../../../shared/ui/export-button';
import type { Prefs } from './models';
import { MemoryList } from './memory-list';
import { PanelSheet } from './panel-sheet';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { msg, t } from '../../../core/i18n/translate';

export const INSTRUCTIONS_MAX = 4000;
export const RETENTION_CHOICES: readonly { value: number | null; label: string }[] = [
  { value: null, label: msg('Admin default') },
  { value: 30, label: msg('30 days') },
  { value: 90, label: msg('90 days') },
  { value: 365, label: msg('1 year') },
  { value: 0, label: msg('Keep forever') },
];

/**
 * Assistant settings (spec 9.10): custom instructions saved as a version
 * (CHAT-MEM-11), your saved memories (CHAT-MEM-12), the single-key shortcuts switch (CHAT-KEY-3), notify when
 * an answer is ready (off by default, CHAT-PHONE-10), how long chats are
 * kept (CHAT-PRIV-7) and Export all (CHAT-PRIV-8). A save another tab made
 * first comes back as 409 and the sheet loads it instead of overwriting.
 */
@Component({
  selector: 'app-settings-sheet',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, TranslatePipe, PanelSheet, MemoryList],
  template: `
    <app-panel-sheet [open]="open()" [title]="'Assistant settings' | t" (dismiss)="dismiss.emit()">
      @if (prefs(); as p) {
        <form class="form" (submit)="$event.preventDefault(); saveInstructions()">
          <div class="field">
            <label for="custom-instructions">{{ 'Custom instructions' | t }}</label>
            <textarea
              id="custom-instructions"
              class="input"
              rows="5"
              aria-describedby="instr-hint"
              [attr.maxlength]="max"
              [value]="draft()"
              (input)="draft.set($any($event.target).value)"
            ></textarea>
            <span id="instr-hint" class="hint">
              <span class="num">{{ draft().length }}</span>
              {{ 'of {max} characters. Every chat reads these.' | t: { max } }}
              @if (p.customInstructionsVersion) {
                {{ 'Version' | t }} <span class="num">{{ p.customInstructionsVersion }}</span>.
              }
            </span>
          </div>
          <button
            type="submit"
            class="btn btn-primary"
            [disabled]="draft() === p.customInstructions"
            [appBusy]="busy()"
          >
            {{ 'Save instructions' | t }}
          </button>
        </form>

        <app-memory-list [open]="open()" />

        <ul class="rows">
          <li class="row">
            <div class="what">
              <span class="name">{{ 'Single-key shortcuts' | t }}</span>
              <span class="about">{{
                'Keys like / and ? work when you are not typing. Turn off if they get in your way.'
                  | t
              }}</span>
            </div>
            <button
              type="button"
              class="switch-control"
              role="switch"
              [attr.aria-label]="'Single-key shortcuts' | t"
              [attr.aria-checked]="p.singleKeyShortcuts"
              (click)="save({ singleKeyShortcuts: !p.singleKeyShortcuts })"
            >
              <span class="track"><span class="thumb"></span></span>
            </button>
          </li>
          <li class="row">
            <div class="what">
              <span class="name">{{ 'Notify me when an answer is ready' | t }}</span>
              <span class="about">{{ 'Only while the chat is in the background.' | t }}</span>
            </div>
            <button
              type="button"
              class="switch-control"
              role="switch"
              [attr.aria-label]="'Notify me when an answer is ready' | t"
              [attr.aria-checked]="p.notifyOnReady"
              (click)="save({ notifyOnReady: !p.notifyOnReady })"
            >
              <span class="track"><span class="thumb"></span></span>
            </button>
          </li>
          <li class="row">
            <label class="name" for="retention">{{ 'Keep chats for' | t }}</label>
            <select
              id="retention"
              class="input"
              (change)="saveRetention($any($event.target).value)"
            >
              @for (r of retention; track r.label) {
                <option [value]="r.value ?? ''" [selected]="r.value === p.retentionDays">
                  {{ r.label | t }}
                </option>
              }
            </select>
          </li>
        </ul>
        <button
          type="button"
          class="btn"
          [disabled]="exporting()"
          [attr.aria-busy]="exporting()"
          (click)="exportAll()"
        >
          {{ 'Export all my chats' | t }}
        </button>
      } @else if (failed()) {
        <div class="callout" data-tone="loss" role="alert">
          <p>{{ failed() }}</p>
          <button type="button" class="btn btn-compact" (click)="load()">
            {{ 'Retry' | t }}
          </button>
        </div>
      } @else {
        <p class="hint" role="status">{{ 'Loading settings' | t }}</p>
      }
    </app-panel-sheet>
  `,
  styles: `
    .form {
      display: grid;
      justify-items: start;
      gap: var(--space-2);
      margin-bottom: var(--space-4);
    }
    .field {
      width: 100%;
    }
    textarea {
      width: 100%;
      resize: vertical;
    }
    .hint,
    .about {
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .rows {
      margin: 0 0 var(--space-4);
      padding: 0;
      list-style: none;
    }
    .row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: var(--space-3);
      min-height: var(--row-h);
      padding: var(--space-2) 0;
      border-bottom: 1px solid var(--rule);
    }
    .what {
      display: grid;
      gap: 2px;
    }
    .name {
      font-weight: var(--weight-medium);
    }
  `,
})
export class SettingsSheet {
  private readonly api = inject(AssistantPrefsService);
  private readonly toasts = inject(ToastService);
  private readonly doc = inject(DOCUMENT);

  readonly open = input(false);
  readonly dismiss = output<void>();
  /** Every saved change, so the page and the status port follow at once. */
  readonly saved = output<Prefs>();

  protected readonly max = INSTRUCTIONS_MAX;
  protected readonly retention = RETENTION_CHOICES;
  readonly prefs = signal<Prefs | null>(null);
  protected readonly draft = signal('');
  protected readonly busy = signal(false);
  protected readonly exporting = signal(false);
  protected readonly failed = signal<string | null>(null);

  constructor() {
    effect(() => {
      if (this.open()) untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    this.failed.set(null);
    try {
      const p = await this.api.get();
      this.prefs.set(p);
      this.draft.set(p.customInstructions);
    } catch (err) {
      this.failed.set(errorMessage(err));
    }
  }

  async save(change: Partial<Prefs>): Promise<void> {
    const before = this.prefs();
    if (!before) return;
    this.prefs.set({ ...before, ...change });
    try {
      const p = await this.api.update(change);
      this.prefs.set(p);
      this.saved.emit(p);
    } catch (err) {
      this.prefs.set(before);
      this.toasts.error(errorMessage(err), t('Could not save the setting'));
    }
  }

  protected saveRetention(raw: string): void {
    void this.save({ retentionDays: raw === '' ? null : Number(raw) });
  }

  async saveInstructions(): Promise<void> {
    const p = this.prefs();
    if (!p || this.busy()) return;
    this.busy.set(true);
    try {
      const next = await this.api.update(
        { customInstructions: this.draft() },
        p.customInstructionsVersion,
      );
      this.prefs.set(next);
      this.saved.emit(next);
      this.toasts.success(
        t('Saved your instructions, version {v}.', { v: next.customInstructionsVersion }),
      );
    } catch (err) {
      const status = (err as { status?: number }).status;
      if (status === 409) {
        this.toasts.error(
          t(
            'Your instructions changed in another tab. Loaded that version; your text is still in the box.',
          ),
        );
        const kept = this.draft();
        await this.load();
        this.draft.set(kept);
      } else {
        this.toasts.error(errorMessage(err), t('Could not save your instructions'));
      }
    } finally {
      this.busy.set(false);
    }
  }

  async exportAll(): Promise<void> {
    this.exporting.set(true);
    try {
      const blob = await this.api.exportAll();
      saveFile(this.doc, { blob, filename: 'stonks-assistant-export.zip' });
    } catch (err) {
      this.toasts.error(errorMessage(err), t('Could not export your chats'));
    } finally {
      this.exporting.set(false);
    }
  }
}
