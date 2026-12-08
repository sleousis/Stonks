import { DOCUMENT } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { STATUS_PORT } from '../contracts';
import { COPY } from '../shell/copy';
import { PanelSheet } from '../shell/panel-sheet';
import { AttachmentChipView } from './attachment-chip';
import { AttachmentStore } from './attachment-store';
import { ACCEPT } from './limits';
import { TranslatePipe } from '../../../core/i18n/translate.pipe';

/** "denied" when the browser says the camera is blocked; anything else lets the picker try. */
export async function cameraBlocked(
  nav: Navigator | undefined = globalThis.navigator,
): Promise<boolean> {
  try {
    const p = await nav?.permissions?.query({ name: 'camera' as PermissionName });
    return p?.state === 'denied';
  } catch {
    return false;
  }
}

/**
 * The + button and its menu (CHAT-PHONE-9): Camera, Photos, Files and Tools
 * on phones; Files and Tools on desktops. The limits line C-ATT-1 sits in
 * the menu (CHAT-ATT-5). A blocked camera says C-ATT-16 instead of opening
 * nothing. Chosen files go to the attachment store, which checks them
 * before any upload. Projected into the chat view's `[stkComposerTools]`.
 */
@Component({
  selector: 'app-attach-menu',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, PanelSheet],
  template: `
    <button
      type="button"
      class="plus"
      [attr.aria-label]="'Add files or tools' | t"
      aria-haspopup="dialog"
      [attr.aria-expanded]="open()"
      (click)="open.set(true)"
    >
      <svg viewBox="0 0 20 20" aria-hidden="true">
        <path
          d="M10 4v12M4 10h12"
          stroke="currentColor"
          stroke-width="1.8"
          stroke-linecap="round"
        />
      </svg>
    </button>
    <app-panel-sheet
      [open]="open()"
      [title]="'Add to your message' | t"
      (dismiss)="open.set(false)"
    >
      <p class="limits">{{ limitsText }}</p>
      @if (cameraDenied()) {
        <p class="callout" data-tone="warn" role="alert">{{ deniedText }}</p>
      }
      <ul class="rows">
        @if (phone()) {
          <li>
            <button type="button" class="row" (click)="pickCamera()">
              {{ 'Camera' | t }}
            </button>
          </li>
          <li>
            <button type="button" class="row" (click)="photosEl().nativeElement.click()">
              {{ 'Photos' | t }}
            </button>
          </li>
        }
        <li>
          <button type="button" class="row" (click)="filesEl().nativeElement.click()">
            {{ 'Files' | t }}
          </button>
        </li>
        <li>
          <button type="button" class="row" (click)="open.set(false); tools.emit()">
            {{ 'Tools' | t }}
          </button>
        </li>
      </ul>
    </app-panel-sheet>
    <input
      #cameraInput
      type="file"
      class="visually-hidden"
      tabindex="-1"
      aria-hidden="true"
      accept="image/jpeg,image/png,image/webp"
      capture="environment"
      (change)="take($event)"
    />
    <input
      #photosInput
      type="file"
      class="visually-hidden"
      tabindex="-1"
      aria-hidden="true"
      multiple
      accept="image/jpeg,image/png,image/webp,image/heic,image/heif,video/mp4,video/quicktime,video/webm"
      (change)="take($event)"
    />
    <input
      #filesInput
      type="file"
      class="visually-hidden"
      tabindex="-1"
      aria-hidden="true"
      multiple
      [attr.accept]="accept"
      (change)="take($event)"
    />
  `,
  styles: `
    :host {
      display: inline-flex;
    }
    .plus {
      display: grid;
      place-items: center;
      width: var(--touch-min);
      height: var(--touch-min);
      border: 1px solid var(--rule-control);
      border-radius: var(--r-pill);
      background: var(--raise);
      color: var(--ink);
      cursor: pointer;
    }
    .plus:hover {
      background: var(--sunk);
    }
    .plus svg {
      width: 18px;
      height: 18px;
    }
    .limits {
      margin-bottom: var(--space-3);
      color: var(--ink-2);
      font-size: var(--text-sm);
    }
    .callout {
      margin-bottom: var(--space-3);
    }
    .rows {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .row {
      display: flex;
      align-items: center;
      width: 100%;
      min-height: var(--touch-min);
      padding: 0 var(--space-2);
      border: 0;
      border-bottom: 1px solid var(--rule);
      background: transparent;
      color: var(--ink);
      font: inherit;
      text-align: left;
      cursor: pointer;
    }
    .row:hover {
      background: var(--sunk);
    }
  `,
})
export class AttachMenu {
  private readonly store = inject(AttachmentStore);
  private readonly win = inject(DOCUMENT).defaultView;

  /** The composer key the files belong to (the chat id, or "new"). */
  readonly composerKey = input.required<string>();
  readonly tools = output<void>();

  protected readonly open = signal(false);
  protected readonly cameraDenied = signal(false);
  protected readonly limitsText = COPY['C-ATT-1'];
  protected readonly deniedText = COPY['C-ATT-16'];
  protected readonly accept = ACCEPT;
  private readonly cameraEl = viewChild.required<ElementRef<HTMLInputElement>>('cameraInput');
  protected readonly photosEl = viewChild.required<ElementRef<HTMLInputElement>>('photosInput');
  protected readonly filesEl = viewChild.required<ElementRef<HTMLInputElement>>('filesInput');

  protected phone(): boolean {
    return this.win?.matchMedia?.('(max-width: 767px)').matches ?? false;
  }

  protected async pickCamera(): Promise<void> {
    if (await cameraBlocked(this.win?.navigator)) {
      this.cameraDenied.set(true);
      return;
    }
    this.cameraEl().nativeElement.click();
  }

  protected take(e: Event): void {
    const input = e.target as HTMLInputElement;
    const list = [...(input.files ?? [])];
    input.value = '';
    if (!list.length) return;
    this.store.addFiles(this.composerKey(), list);
    this.cameraDenied.set(false);
    this.open.set(false);
  }
}

/**
 * The tray above the message box (spec 9.10): one chip per file with its
 * state, the reason on a refusal, Retry, Remove, and Include again on
 * chips from earlier turns. Projected into `[stkComposerTray]`.
 */
@Component({
  selector: 'app-attachment-tray',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TranslatePipe, AttachmentChipView],
  template: `
    @if (store.chips(composerKey())(); as chips) {
      @if (chips.length) {
        <ul class="tray" [attr.aria-label]="'Attached files' | t">
          @for (c of chips; track c.id) {
            <li>
              <app-attachment-chip
                [chip]="c"
                [vision]="status.visionAvailable()"
                [visionModel]="visionModel()"
                (removed)="store.remove(composerKey(), c.id)"
                (retried)="store.retry(composerKey(), c.id)"
                (includeAgain)="store.restore(composerKey(), [c.attachmentId ?? c.id])"
              />
            </li>
          }
        </ul>
      }
    }
  `,
  styles: `
    .tray {
      display: flex;
      flex-wrap: wrap;
      gap: var(--space-2);
      margin: 0;
      padding: 0;
      list-style: none;
    }
  `,
})
export class AttachmentTray {
  protected readonly store = inject(AttachmentStore);
  protected readonly status = inject(STATUS_PORT);
  readonly composerKey = input.required<string>();
  /** An installed model that can see images, named on a refusal (CHAT-ATT-10). */
  readonly visionModel = input<string | null>(null);
}
