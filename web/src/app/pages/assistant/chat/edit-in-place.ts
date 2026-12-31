import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  afterNextRender,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { BusyButton } from '../../../shared/ui/busy-button';
import { COPY } from './copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/**
 * Edit a sent message where it stands (CHAT-QUEUE-6): Send edit reruns from
 * that point as a new version; Cancel or Escape leaves it as it was.
 */
@Component({
  imports: [BusyButton, TranslatePipe],
  selector: 'app-edit-in-place',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <form class="edit" (submit)="$event.preventDefault(); send()">
      <label class="visually-hidden" [for]="id">{{ 'Edit your message' | t }}</label>
      <textarea
        #box
        [id]="id"
        dir="auto"
        rows="2"
        [value]="text()"
        (input)="text.set($any($event.target).value)"
        (keydown)="onKey($event)"
      ></textarea>
      <div class="row">
        <button type="button" class="btn" (click)="cancelEdit.emit()">{{ cancelWord }}</button>
        <button type="submit" class="btn primary" [disabled]="!text().trim()" [appBusy]="busy()">
          {{ sendWord }}
        </button>
      </div>
    </form>
  `,
  styles: `
    .edit {
      display: grid;
      gap: var(--space-2);
      width: 100%;
    }
    textarea {
      width: 100%;
      min-height: 4rem;
      max-height: 40vh;
      padding: var(--space-2) var(--space-3);
      border: 1px solid var(--accent);
      border-radius: var(--r-sheet);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      line-height: 1.5;
      resize: vertical;
      field-sizing: content;
    }
    .row {
      display: flex;
      justify-content: flex-end;
      gap: var(--space-2);
    }
    .btn {
      min-height: 32px;
      padding: 0 var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
      color: var(--ink);
      font: inherit;
      font-size: var(--text-sm);
      cursor: pointer;
    }
    .btn.primary {
      border-color: var(--ink);
      background: var(--ink);
      color: var(--bg);
    }
    .btn:disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }
    .btn:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .btn {
        min-height: var(--touch-min);
      }
      textarea {
        font-size: var(--text-lg);
      }
    }
  `,
})
export class EditInPlace {
  readonly initial = input.required<string>();
  readonly busy = input(false);
  readonly sendEdit = output<string>();
  readonly cancelEdit = output<void>();
  private readonly box = viewChild<ElementRef<HTMLTextAreaElement>>('box');

  protected readonly id = `edit-${Math.random().toString(36).slice(2, 8)}`;
  protected readonly sendWord = COPY['C-EDIT-1-send'];
  protected readonly cancelWord = COPY['C-EDIT-1-cancel'];
  readonly text = signal('');

  constructor() {
    queueMicrotask(() => this.text.set(this.initial()));
    afterNextRender(() => {
      const el = this.box()?.nativeElement;
      if (!el) return;
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    });
  }

  send(): void {
    const t = this.text().trim();
    if (t) this.sendEdit.emit(t);
  }

  protected onKey(e: KeyboardEvent): void {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      this.cancelEdit.emit();
    } else if (
      e.key === 'Enter' &&
      (e.ctrlKey || e.metaKey || (!e.shiftKey && !matchMedia?.('(pointer: coarse)').matches))
    ) {
      e.preventDefault();
      this.send();
    }
  }
}
