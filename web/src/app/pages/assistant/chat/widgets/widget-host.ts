import { NgComponentOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  Injector,
  computed,
  inject,
  input,
} from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Widget } from '../../../../api/assistant-events';
import { MarkdownView } from '../../../../shared/markdown/markdown-view';
import { ModeStamp } from '../../../../shared/ui/mode-stamp';
import { isAppPath } from '../../../../shared/markdown/sanitize';
import { COPY } from '../copy';
import { dayMonth } from '../message-time';
import { widgetEntry } from './widget-registry';
import { t } from '../../../../core/i18n/translate';
import { personZone, wordsLocale } from '../../../../core/format/format';
import { PortfolioContextService } from '../../../../core/portfolio/portfolio-context.service';

/** Caption words: as-of, model forecast or backtest labels (CHAT-GENUI-2, CHAT-GRND labels). */
export function widgetCaption(w: Widget, timeZone: string): string[] {
  const out: string[] = [];
  if (w.caption?.label === 'model_forecast') out.push(COPY['C-GRND-forecast']);
  if (w.caption?.label === 'backtest') out.push(COPY['C-GRND-backtest']);
  if (w.caption?.asOf)
    out.push(t('As of {time}', { time: dayMonth(w.caption.asOf, timeZone, wordsLocale(), true) }));
  if (w.shownRows !== undefined && w.totalRows !== undefined && w.totalRows > w.shownRows) {
    out.push(COPY['C-TOOL-13'](w.shownRows, w.totalRows));
  }
  return out;
}

/**
 * Draws one widget by kind from the registry, inside a frame with the PAPER or
 * LIVE stamp (CHAT-GENUI-7), captions, and Open in Stonks. Unknown kinds and
 * data that does not fit render the event's markdown, so a card is never
 * blank (CHAT-GENUI-3). Widgets run no foreign code (CHAT-GENUI-16).
 */
@Component({
  selector: 'app-widget-host',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [NgComponentOutlet, MarkdownView, ModeStamp, RouterLink],
  template: `
    @let w = widget();
    <figure class="widget" [attr.data-kind]="w.kind">
      @if (w.mode || captions().length) {
        <figcaption class="cap">
          @if (w.mode) {
            <app-mode-stamp [live]="w.mode === 'LIVE'" size="sm" />
          }
          @for (c of captions(); track c) {
            <span>{{ c }}</span>
          }
        </figcaption>
      }
      @if (entry(); as e) {
        <ng-container *ngComponentOutlet="e.component; inputs: { widget: w }" />
      } @else {
        <app-markdown class="fallback" [markdown]="fallback()" />
      }
      @if (openLink(); as l) {
        <a class="open" [routerLink]="l.path" [queryParams]="l.query" (click)="pickBook()">{{
          openWord
        }}</a>
      }
    </figure>
  `,
  styles: `
    :host {
      display: block;
      margin: var(--space-3) 0;
      min-width: 0;
      max-width: 100%;
    }
    .widget {
      margin: 0;
      min-width: 0;
    }
    .cap {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-1) var(--space-3);
      margin-bottom: var(--space-2);
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .fallback {
      display: block;
      padding: var(--space-3);
      border: 1px solid var(--rule);
      border-radius: var(--r-sheet);
    }
    .open {
      display: inline-flex;
      align-items: center;
      min-height: 32px;
      margin-top: var(--space-1);
      color: var(--accent);
      font-size: var(--text-sm);
    }
    .open:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }
    @media (pointer: coarse) {
      .open {
        min-height: var(--touch-min);
      }
    }
  `,
})
export class WidgetHost {
  readonly widget = input.required<Widget>();
  readonly timeZone = input(personZone());
  protected readonly openWord = COPY['C-TOOL-17'];
  protected readonly entry = computed(() => widgetEntry(this.widget()));
  protected readonly captions = computed(() => widgetCaption(this.widget(), this.timeZone()));
  protected readonly fallback = computed(() => this.widget().fallbackMarkdown || COPY['C-TOOL-16']);
  protected readonly openLink = computed(() => {
    const o = this.widget().openInStonks;
    return o && isAppPath(o.path) ? { path: o.path, query: o.query ?? {} } : null;
  });
  private readonly injector = inject(Injector);

  /**
   * The page shows the portfolio picked in the console, not one in its URL:
   * the widget's book is picked first, so the page has the same parameters
   * as the result (CHAT-GENUI-6).
   */
  protected pickBook(): void {
    const id = this.widget().openInStonks?.portfolio;
    // Read on click only: the chat needs no portfolio list until then.
    if (id) this.injector.get(PortfolioContextService, null)?.select(id);
  }
}
