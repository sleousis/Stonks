import {
  ChangeDetectionStrategy,
  Component,
  computed,
  ElementRef,
  inject,
  input,
  resource,
  signal,
  viewChild,
} from '@angular/core';

import { StudioService } from '../../api/studio.service';
import { t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { CopyButton, downloadText } from '../../shared/ui/copy-button';
import { ErrorState, LoadingState } from '../../shared/ui/states';
import { say } from './flow/flow-model';

/**
 * A rule strategy as a TradingView script (REQ-FLOW-SHARE-4, -6): made when
 * asked, then the file to download or copy with everything it leaves out
 * beside it, or the reason there is none. The person takes the file to
 * TradingView: nothing here talks to it.
 *
 *   <app-tradingview-script from="draft" [itemId]="d.id" [version]="d.revision" [ready]="ensureSaved" />
 *   <app-tradingview-script from="strategy" [itemId]="s.id" />
 */
@Component({
  selector: 'app-tradingview-script',
  imports: [TranslatePipe, CopyButton, ErrorState, LoadingState],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './tradingview-script.html',
  styleUrl: './tradingview-script.scss',
})
export class TradingViewScriptPanel {
  private readonly studio = inject(StudioService);

  readonly from = input.required<'draft' | 'strategy'>();
  readonly itemId = input.required<string>();
  /** The saved version of a draft. A newer one makes the script again. */
  readonly version = input<number | null>(null);
  /** Saves what is on screen first. False when it could not be saved. */
  readonly ready = input<() => Promise<boolean>>(() => Promise.resolve(true));

  /** The strategy the person asked a script of. */
  private readonly asked = signal<string | null>(null);
  protected readonly preparing = signal(false);
  private readonly title = viewChild.required<ElementRef<HTMLElement>>('title');

  protected readonly result = resource({
    params: () =>
      this.asked() === this.itemId()
        ? { from: this.from(), id: this.itemId(), version: this.version() }
        : undefined,
    loader: ({ params }) =>
      params.from === 'draft'
        ? this.studio.draftTradingView(params.id)
        : this.studio.strategyTradingView(params.id),
  });
  protected readonly wasAsked = computed(() => this.asked() === this.itemId());
  protected readonly lines = computed(() =>
    this.result.hasValue() ? (this.result.value().script ?? '').trimEnd().split('\n') : [],
  );
  /** Which rules the file holds, in the console's language. */
  protected readonly which = computed(() =>
    this.from() === 'draft'
      ? t('Version {n} of the draft', { n: this.version() })
      : t('The rules this strategy trades'),
  );
  protected readonly say = say;

  protected async make(): Promise<void> {
    if (this.preparing()) return;
    this.preparing.set(true);
    try {
      if (await this.ready()()) {
        // the button goes away, so the keyboard and the screen reader move to
        // the heading instead of the top of the page
        this.title().nativeElement.focus({ preventScroll: true });
        this.asked.set(this.itemId());
      }
    } finally {
      this.preparing.set(false);
    }
  }

  protected download(filename: string, script: string): void {
    downloadText(filename, script);
  }
}
