import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import type { AttachmentChip } from '../contracts';
import { COPY, copy, fileSize } from '../shell/copy';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';
import { t } from '../../../core/i18n/translate';

/** The plain sentence for a chip's reason code (C-ATT-2 to C-ATT-20). */
export function reasonText(reason: string | undefined, chip: AttachmentChip): string {
  // A code may carry one value after a colon: "video_too_long:74".
  const [code, value] = (reason ?? '').split(':');
  switch (code) {
    case 'too_large':
      return copy.tooLarge(fileSize(chip.sizeBytes));
    case 'too_many':
      return COPY['C-ATT-3'];
    case 'video_too_long':
      return copy.videoTooLong(Number(value) || 61);
    case 'disk_low':
      return COPY['C-ATT-6'];
    case 'scan_unreadable':
      return COPY['C-ATT-15'];
    case 'pdf_locked':
      return COPY['C-ATT-19'];
    case 'bad_encoding':
      return COPY['C-ATT-20'];
    case 'heic_unsupported':
      return COPY['C-ATT-11'];
    case 'video_unreadable':
      return COPY['C-ATT-10'];
    case 'video_reload':
      return COPY['C-ATT-18'];
    case 'upload_failed':
      return COPY['C-ATT-8'];
    default:
      return COPY['C-ATT-5'];
  }
}

/**
 * One attachment chip in the composer tray (spec 9.10): the thumbnail or a
 * kind glyph, the name, the size in mono, the state and one action. The
 * reason for a refusal sits on the chip itself (CHAT-ATT-9); the rest of
 * the message can still be sent.
 */
@Component({
  imports: [TranslatePipe],
  selector: 'app-attachment-chip',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="chip" [attr.data-state]="chip().state" [attr.data-kind]="chip().kind">
      @if (chip().thumbnailUrl; as src) {
        <img class="thumb" [src]="src" alt="" width="36" height="36" />
      } @else {
        <span class="glyph" aria-hidden="true">
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
            @if (chip().kind === 'video') {
              <path d="M3 5.5h10v9H3zM13 9l4-2.5v7L13 11" stroke-linejoin="round" />
            } @else if (chip().kind === 'image') {
              <path d="M3 4h14v12H3zM3 13l4-4 3 3 2-2 5 5" stroke-linejoin="round" />
            } @else {
              <path d="M5 2.5h7l3 3v12H5zM8 9h5M8 12h5" stroke-linejoin="round" />
            }
          </svg>
        </span>
      }
      <span class="body">
        <span class="line">
          <span class="name" [title]="chip().name">{{ chip().name }}</span>
          <span class="size num">{{ size() }}</span>
        </span>
        @if (status(); as s) {
          <span class="status" [class.bad]="bad()">
            @if (bad()) {
              <span class="mark" aria-hidden="true">!</span>
            }
            {{ s }}
          </span>
        }
        @if (note(); as n) {
          <span class="note">{{ n }}</span>
        }
        @if (busy()) {
          <span
            class="bar"
            role="progressbar"
            [attr.aria-label]="'Progress for {name}' | t: { name: chip().name }"
            aria-valuemin="0"
            aria-valuemax="100"
            [attr.aria-valuenow]="pct()"
            ><span class="fill" [style.transform]="'scaleX(' + pct() / 100 + ')'"></span
          ></span>
        }
      </span>
      @if (chip().state === 'failed') {
        <button type="button" class="btn btn-ghost act" (click)="retried.emit()">
          {{ 'Retry' | t }}
        </button>
      }
      @if (!chip().seenByModel && chip().state === 'ready') {
        <button type="button" class="btn btn-ghost act" (click)="includeAgain.emit()">
          {{ includeLabel }}
        </button>
      }
      @if (chip().state === 'reading' && chip().kind === 'video') {
        <button type="button" class="btn btn-ghost act" (click)="removed.emit()">
          {{ 'Cancel' | t }}
        </button>
      } @else {
        <button
          type="button"
          class="remove"
          [attr.aria-label]="'Remove {name}' | t: { name: chip().name }"
          (click)="removed.emit()"
        >
          <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <path d="m4.5 4.5 7 7m0-7-7 7" stroke="currentColor" stroke-width="1.6" />
          </svg>
        </button>
      }
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
      max-width: 100%;
    }
    .chip {
      display: flex;
      align-items: center;
      gap: var(--space-2);
      min-height: 44px;
      max-width: min(100%, 320px);
      padding: 4px 4px 4px 6px;
      border: 1px solid var(--rule);
      border-radius: var(--r-ctl);
      background: var(--raise);
    }
    .chip[data-state='refused'],
    .chip[data-state='failed'] {
      border-color: color-mix(in srgb, var(--down) 45%, transparent);
      background: var(--down-soft);
    }
    .thumb,
    .glyph {
      flex: none;
      width: 36px;
      height: 36px;
      border-radius: var(--r-tag);
      object-fit: cover;
      background: var(--sunk);
    }
    .glyph {
      display: grid;
      place-items: center;
      color: var(--ink-2);
    }
    .glyph svg {
      width: 18px;
      height: 18px;
    }
    .body {
      display: grid;
      gap: 2px;
      min-width: 0;
      flex: 1;
    }
    .line {
      display: flex;
      gap: var(--space-2);
      align-items: baseline;
      min-width: 0;
    }
    .name {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      font-size: var(--text-sm);
      font-weight: var(--weight-medium);
      min-width: 0;
    }
    .size {
      flex: none;
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .status,
    .note {
      color: var(--ink-2);
      font-size: var(--text-xs);
      overflow-wrap: anywhere;
    }
    .status.bad {
      color: var(--down);
    }
    .mark {
      display: inline-grid;
      place-items: center;
      width: 12px;
      height: 12px;
      margin-inline-end: 2px;
      border-radius: 50%;
      background: var(--down);
      color: var(--raise);
      font-size: var(--text-2xs);
      font-weight: var(--weight-bold);
      line-height: 1;
    }
    .bar {
      display: block;
      height: 2px;
      overflow: hidden;
      border-radius: 1px;
      background: var(--sunk);
    }
    .fill {
      display: block;
      height: 100%;
      background: var(--accent);
      transform-origin: left;
      transition: transform var(--dur-fast, 150ms) var(--ease-out);
    }
    .act {
      flex: none;
    }
    .remove {
      flex: none;
      display: grid;
      place-items: center;
      width: 32px;
      height: 32px;
      border: 0;
      border-radius: var(--r-ctl);
      background: transparent;
      color: var(--ink-2);
      cursor: pointer;
    }
    .remove:hover {
      background: var(--sunk);
    }
    .remove svg {
      width: 16px;
      height: 16px;
    }
    @media (pointer: coarse) {
      .remove {
        width: 44px;
        height: 44px;
      }
    }
    @media (prefers-reduced-motion: reduce) {
      .fill {
        transition: none;
      }
    }
  `,
})
export class AttachmentChipView {
  readonly chip = input.required<AttachmentChip>();
  /** The model sees images (status capabilities.vision). */
  readonly vision = input(true);
  /** An installed model that can see, for C-ATT-7. */
  readonly visionModel = input<string | null>(null);
  readonly removed = output<void>();
  readonly retried = output<void>();
  readonly includeAgain = output<void>();

  protected readonly includeLabel = COPY['C-ATT-12-BUTTON'];
  protected readonly size = computed(() => fileSize(this.chip().sizeBytes));
  protected readonly pct = computed(() => Math.round((this.chip().progress ?? 0) * 100));
  protected readonly busy = computed(() => ['reading', 'uploading'].includes(this.chip().state));
  protected readonly bad = computed(() => ['refused', 'failed'].includes(this.chip().state));
  protected readonly status = computed(() => {
    const c = this.chip();
    switch (c.state) {
      case 'refused':
      case 'failed':
        return reasonText(c.reasonCode, c);
      case 'reading':
        return c.kind === 'video' ? copy.readingVideo(this.pct()) : null;
      case 'uploading':
        return t('Uploading, {pct}%.', { pct: this.pct() });
      case 'waiting_online':
        return COPY['C-ATT-17'];
      default:
        return !c.seenByModel ? COPY['C-ATT-12'] : null;
    }
  });
  protected readonly note = computed(() => {
    const c = this.chip();
    if (this.vision() || this.bad() || c.kind === 'text') return null;
    const base = c.kind === 'video' ? COPY['C-ATT-14'] : COPY['C-ATT-7'];
    const model = this.visionModel();
    return model ? `${base} ${copy.visionModel(model)}` : base;
  });
}
