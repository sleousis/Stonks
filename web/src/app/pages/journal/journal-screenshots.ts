import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  computed,
  inject,
  input,
  resource,
  signal,
} from '@angular/core';

import { JournalService } from '../../api/journal.service';
import { SessionService } from '../../core/auth/session.service';
import { errorMessage } from '../../core/http/api-error';
import { ToastService } from '../../core/notify/toast.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BusyButton } from '../../shared/ui/busy-button';
import { WriteError } from '../../shared/ui/figure-notes';
import { PermissionNote } from '../../shared/ui/permission-note';
import { ErrorState, LoadingState } from '../../shared/ui/states';

export const MAX_SHOTS = 3;
export const MAX_SHOT_BYTES = 5 * 1024 * 1024;

/** PNG or JPEG by the first bytes: a file's name and type can be wrong. */
export async function isPngOrJpeg(file: Blob): Promise<boolean> {
  const head = new Uint8Array(await file.slice(0, 8).arrayBuffer());
  const starts = (magic: number[]) => magic.every((b, i) => head[i] === b);
  return starts([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]) || starts([0xff, 0xd8, 0xff]);
}

/** A file's bytes as base64, without the data URL prefix. */
export async function toBase64(file: Blob): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(binary);
}

/**
 * Chart screenshots kept with a trade's review (REQ-BOOKS-JRN-19): up to 3,
 * each a PNG or JPEG of at most 5 MB, seen only by the owner. A file that is
 * too big or no PNG or JPEG is refused before it is sent (REQ-BOOKS-LIM-4).
 */
@Component({
  selector: 'app-journal-screenshots',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [BusyButton, PermissionNote, TranslatePipe, ErrorState, LoadingState, WriteError],
  template: `
    <section class="panel" aria-labelledby="shots-title">
      <div class="panel-head">
        <h2 id="shots-title">{{ 'Screenshots' | t }}</h2>
        <span class="muted">{{ '{count} of {max}' | t: { count: count(), max: max } }}</span>
      </div>
      <div class="panel-body">
        @if (shots.error(); as err) {
          <app-error-state
            [title]="'Could not load the screenshots' | t"
            [error]="err"
            (retry)="shots.reload()"
          />
        } @else if (!shots.hasValue()) {
          <app-loading-state [label]="'Loading the screenshots' | t" [rows]="1" />
        } @else if (urls().length > 0) {
          <ul class="shots">
            @for (s of urls(); track s.id) {
              <li>
                <img [src]="s.url" [alt]="'Chart screenshot of this trade' | t" loading="lazy" />
                @if (canWrite()) {
                  <button
                    type="button"
                    class="btn btn-ghost"
                    [appBusy]="busy()"
                    (click)="remove(s.id)"
                  >
                    {{ 'Remove' | t }}
                  </button>
                }
              </li>
            }
          </ul>
        } @else {
          <p class="muted">{{ 'No screenshots yet.' | t }}</p>
        }
        <app-write-error [message]="failed()" />
        @if (canWrite() && shots.hasValue() && count() < max) {
          <label class="btn add">
            {{ 'Add a screenshot' | t }}
            <input
              type="file"
              class="visually-hidden"
              accept="image/png,image/jpeg"
              [disabled]="busy()"
              (change)="add($any($event.target))"
            />
          </label>
          <p class="hint">{{ 'PNG or JPEG, at most 5 MB. Only you can see them.' | t }}</p>
        }
        <app-permission-note permission="portfolio.manage" />
      </div>
    </section>
  `,
  styles: `
    .shots {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(9rem, 1fr));
      gap: var(--space-2);
      list-style: none;
      margin: 0 0 var(--space-3);
      padding: 0;
    }
    .shots img {
      width: 100%;
      height: auto;
      border: 1px solid var(--rule);
      border-radius: var(--radius-sm, 4px);
    }
    .add,
    .shots .btn {
      min-height: 44px;
    }
    .hint {
      font-size: var(--text-xs);
      color: var(--muted);
    }
  `,
})
export class JournalScreenshots {
  readonly tradeId = input.required<number>();

  private readonly journal = inject(JournalService);
  private readonly ctx = inject(PortfolioContextService);
  private readonly session = inject(SessionService);
  private readonly toasts = inject(ToastService);

  protected readonly max = MAX_SHOTS;
  protected readonly canWrite = computed(() => this.session.can('portfolio.manage'));
  protected readonly busy = signal(false);
  /** Why the last change failed (REQ-BOOKS-ST-5). */
  protected readonly failed = signal<string | null>(null);
  private made: string[] = [];

  constructor() {
    inject(DestroyRef).onDestroy(() => this.revoke());
  }

  protected readonly shots = resource({
    params: () => ({ id: this.tradeId(), portfolio: this.ctx.selectedId() }),
    loader: async ({ params }) => {
      const list = await this.journal.images(params.id);
      const out = [];
      for (const image of list) {
        const blob = await this.journal.imageBlob(image.id);
        out.push({ id: image.id, url: URL.createObjectURL(blob) });
      }
      this.revoke();
      this.made = out.map((s) => s.url);
      return out;
    },
  });
  protected readonly urls = computed(() => (this.shots.hasValue() ? this.shots.value() : []));
  protected readonly count = computed(() => this.urls().length);

  protected async add(target: HTMLInputElement): Promise<void> {
    const file = target.files?.[0];
    target.value = '';
    if (!file) return;
    this.failed.set(null);
    if (file.size > MAX_SHOT_BYTES) {
      this.failed.set(t('A screenshot is at most 5 MB.'));
      return;
    }
    if (!(await isPngOrJpeg(file))) {
      this.failed.set(t('Pick a PNG or JPEG image.'));
      return;
    }
    this.busy.set(true);
    try {
      await this.journal.addImage(this.tradeId(), await toBase64(file));
      this.toasts.success(t('Added the screenshot.'));
      this.shots.reload();
    } catch (err) {
      this.failed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  protected async remove(id: string): Promise<void> {
    this.failed.set(null);
    this.busy.set(true);
    try {
      await this.journal.deleteImage(id);
      this.toasts.success(t('Removed the screenshot.'));
      this.shots.reload();
    } catch (err) {
      this.failed.set(errorMessage(err));
    } finally {
      this.busy.set(false);
    }
  }

  private revoke(): void {
    for (const url of this.made) URL.revokeObjectURL(url);
    this.made = [];
  }
}
