import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  input,
  signal,
  viewChild,
} from '@angular/core';

import { Router } from '@angular/router';

import { findGlossary, glossaryUrl } from '../../core/help/glossary';
import { TranslatePipe } from '../../core/i18n/translate.pipe';

let nextId = 0;

/**
 * A small "?" button that explains a metric in one plain sentence, with a
 * link to the term on the in-app glossary page. `term` is a glossary key or a visible label
 * ("Max drawdown", "max_drawdown"); unknown terms render nothing, so it is
 * safe to drop next to any label.
 *
 *   <dt>{{ m.label }} <app-help-tip [term]="m.key" /></dt>
 *
 * `text` (with an optional `heading`) gives the help in place instead, for a
 * label no glossary entry covers (a strategy's own setting); it has no
 * glossary link.
 *
 *   <app-help-tip heading="Base bars" text="Sessions in the base. Searched 15 to 65." />
 *
 * Opens on click or tap (never on hover alone), closes on Escape, outside
 * click, a second click or when the page scrolls (it would drift away from
 * its button otherwise). Uses the native popover so it sits in the top
 * layer above tables and sticky headers. The text renders only while open,
 * so labels' text content stays just the label.
 */
@Component({
  selector: 'app-help-tip',
  imports: [TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.empty]': '!match()' },
  template: `
    @if (match(); as m) {
      <button
        #trigger
        type="button"
        class="trigger"
        [attr.popovertarget]="id"
        [attr.aria-label]="ask() || ('What is {term}?' | t: { term: m.entry.term | t })"
      >
        <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
          <circle cx="8" cy="8" r="6.6" fill="none" stroke="currentColor" stroke-width="1.3" />
          <path
            d="M6.3 6.2a1.8 1.8 0 1 1 2.5 1.7c-.5.2-.8.6-.8 1.1v.4"
            fill="none"
            stroke="currentColor"
            stroke-width="1.3"
            stroke-linecap="round"
          />
          <circle cx="8" cy="11.5" r=".8" fill="currentColor" />
        </svg>
      </button>
      <span
        #panel
        class="panel-tip"
        popover
        role="dialog"
        [id]="id"
        [attr.aria-label]="m.entry.term | t"
        (toggle)="onToggle($event)"
      >
        @if (open()) {
          <span class="term">{{ m.entry.term | t }}</span>
          <span class="text">{{ m.entry.short | t }}</span>
          @if (m.key) {
            <a class="more" [href]="href()" (click)="openGlossary($event)">{{
              'More in the glossary' | t
            }}</a>
          }
        }
      </span>
    }
  `,
  styles: `
    :host {
      display: inline-flex;
      vertical-align: middle;
    }
    :host(.empty) {
      display: none;
    }
    .trigger {
      position: relative;
      display: inline-grid;
      place-items: center;
      /* 24px: the WCAG 2.2 minimum target on fine pointers. */
      width: 24px;
      height: 24px;
      margin: -3px 0;
      padding: 0;
      border: 0;
      border-radius: 50%;
      background: none;
      color: var(--muted);
      cursor: help;
    }
    /* Phones and touch screens: padding grows the hit box to 44px (M12)
       around the same 24px box, and negative margins give the space back so
       the line keeps its height. */
    @media (pointer: coarse), (max-width: 767.98px) {
      .trigger {
        box-sizing: content-box;
        padding: 10px;
        margin: -13px -10px;
      }
    }
    .trigger:hover,
    .trigger[aria-expanded='true'] {
      color: var(--ink);
    }
    .panel-tip:popover-open {
      display: block;
    }
    .panel-tip {
      position: fixed;
      z-index: var(--z-sheet);
      inset: auto;
      margin: 0;
      width: min(300px, calc(100vw - 32px));
      padding: var(--space-3) var(--space-4);
      border: 1px solid var(--rule-control);
      border-radius: var(--radius-md);
      background: var(--raise);
      color: var(--ink);
      box-shadow: var(--shadow-overlay);
      font-size: var(--text-sm);
      font-weight: var(--weight-regular);
      line-height: var(--leading-body);
      text-align: start;
      white-space: normal;
    }
    .term,
    .text {
      display: block;
    }
    .term {
      font-weight: var(--weight-semibold);
    }
    .text {
      margin-top: var(--space-1);
      color: var(--ink-2);
    }
    .more {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      margin-top: var(--space-1);
      color: var(--accent);
    }
    @media (pointer: coarse), (max-width: 767.98px) {
      .more {
        min-height: var(--touch-min);
        margin-bottom: calc(-1 * var(--space-2));
      }
    }
  `,
})
export class HelpTip {
  /** Glossary key or visible label. */
  readonly term = input<string | null | undefined>(null);
  /** The help itself, when no glossary entry fits; wins over `term`. */
  readonly text = input<string | null | undefined>(null);
  /** The name the `text` explains. */
  readonly heading = input<string | null | undefined>(null);
  /** The button's question, when "What is ...?" is the wrong one. */
  readonly ask = input<string | null | undefined>(null);

  protected readonly match = computed<{
    key: string | null;
    entry: { term: string; short: string };
  } | null>(() => {
    const text = this.text();
    if (text) return { key: null, entry: { term: this.heading() ?? '', short: text } };
    return findGlossary(this.term());
  });
  protected readonly id = `help-tip-${nextId++}`;
  protected readonly href = computed(() => glossaryUrl(this.match()?.key ?? undefined));

  protected readonly open = signal(false);

  private readonly injector = inject(Injector);
  private readonly trigger = viewChild<ElementRef<HTMLButtonElement>>('trigger');
  private readonly panel = viewChild<ElementRef<HTMLElement>>('panel');
  private readonly router = inject(Router, { optional: true });
  private readonly onScroll = () => this.close();

  protected onToggle(event: Event): void {
    const open = (event as Event & { newState?: string }).newState === 'open';
    this.open.set(open);
    const view = this.trigger()?.nativeElement.ownerDocument.defaultView;
    if (open) {
      afterNextRender(() => this.place(), { injector: this.injector });
      view?.addEventListener('scroll', this.onScroll, { capture: true, passive: true, once: true });
    } else {
      view?.removeEventListener('scroll', this.onScroll, { capture: true });
    }
  }

  /** In-app navigation, so the page does not reload. Modified clicks open a tab as usual. */
  protected openGlossary(event: MouseEvent): void {
    if (!this.router || event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    this.close();
    void this.router.navigateByUrl(this.href());
  }

  private close(): void {
    const panel = this.panel()?.nativeElement as
      (HTMLElement & { hidePopover?: () => void }) | undefined;
    try {
      panel?.hidePopover?.();
    } catch {
      // Already closed.
    }
    this.open.set(false);
  }

  /** Place the panel under the button (above if no room), inside the viewport. */
  private place(): void {
    const button = this.trigger()?.nativeElement;
    const panel = this.panel()?.nativeElement;
    const view = button?.ownerDocument.defaultView;
    if (!button || !panel || !view) return;
    const gap = 6;
    const edge = 16;
    const b = button.getBoundingClientRect();
    const p = panel.getBoundingClientRect();
    const left = Math.min(
      Math.max(edge, b.left + b.width / 2 - p.width / 2),
      view.innerWidth - p.width - edge,
    );
    const below = b.bottom + gap;
    const top =
      below + p.height > view.innerHeight - edge ? Math.max(edge, b.top - gap - p.height) : below;
    panel.style.left = `${Math.round(left)}px`;
    panel.style.top = `${Math.round(top)}px`;
  }
}
