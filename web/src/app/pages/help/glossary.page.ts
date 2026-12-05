import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  type ElementRef,
  afterNextRender,
  afterRenderEffect,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';

import { GLOSSARY, GLOSSARY_GROUPS } from '../../core/help/glossary';
import { PageHeader } from '../../shared/ui/page-header';

/** One "How do I" answer: the question, two lines and the page that does it. */
export interface HelpTask {
  id: string;
  question: string;
  answer: string;
  action: string;
  link: string;
  query?: Record<string, string>;
}

export const HELP_TASKS: readonly HelpTask[] = [
  {
    id: 'stop',
    question: 'Stop trading at once',
    answer:
      'Tap Stop in the bar at the top of any page. New orders stop at once and nothing starts again until someone resumes.',
    action: 'Open Stop and resume',
    link: '/ops/halts',
  },
  {
    id: 'approve',
    question: 'Approve or reject a trade',
    answer:
      'Portfolios on Approve each trade make a ticket for every order. Tickets wait under Orders, Approvals, with a count on Orders.',
    action: 'Open Approvals',
    link: '/orders',
    query: { tab: 'approvals' },
  },
  {
    id: 'halt',
    question: 'Read a halt and resume',
    answer:
      'A halt turns the bar red and says why. Resume checks your broker first and asks you to confirm.',
    action: 'See halts',
    link: '/ops/halts',
  },
  {
    id: 'follow',
    question: 'Follow a strategy',
    answer:
      'Open a strategy and pick how to follow it: alerts only, on paper, approve each trade or automatic.',
    action: 'Open Strategies',
    link: '/strategies',
  },
  {
    id: 'live',
    question: 'Trade with real money',
    answer:
      'After enough paper days, link a broker and pass each stage check. Going live lists every step and what it asks.',
    action: 'Open Going live',
    link: '/going-live',
  },
  {
    id: 'alerts',
    question: 'Get alerts on my phone',
    answer: 'Turn on alerts on this device, or link Telegram or email, in Notifications, Delivery.',
    action: 'Set up alerts',
    link: '/notifications/settings',
  },
];

/**
 * Every term the console explains, in one list with an anchor per term
 * (`/help/glossary#sharpe`). Help tips link here. Built from
 * `core/help/glossary.ts`, so a new metric shows up without touching this page.
 * From 1100px a sticky contents column sits on the left: the sections, the
 * one in view marked and opened to its terms. Narrower screens get the
 * section pills instead, pinned under the header with the one in view marked.
 */
@Component({
  selector: 'app-glossary-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [PageHeader, RouterLink],
  template: `
    <app-page-header title="Help" [description]="standfirst" />

    <!-- Task help first (F23): the things people come here to do, each one tap into the console. -->
    <section class="page-section tasks" aria-labelledby="tasks-title">
      <div class="section-head">
        <h2 id="tasks-title">How do I</h2>
      </div>
      <ul class="task-list">
        @for (t of tasks; track t.id) {
          <li class="task" [attr.data-task]="t.id">
            <h3>{{ t.question }}</h3>
            <p>{{ t.answer }}</p>
            <a class="text-link" [routerLink]="t.link" [queryParams]="t.query ?? null">{{
              t.action
            }}</a>
          </li>
        }
      </ul>
    </section>

    <!-- The product in five sentences (F21), in the words of docs/design/vocabulary.md. -->
    <section class="page-section intro" aria-labelledby="how-title">
      <div class="section-head">
        <h2 id="how-title">Stonks in five steps</h2>
      </div>
      <ol class="steps">
        <li>
          Stonks runs <strong>strategies</strong>: rules that read prices after each close and
          decide what to buy and sell.
        </li>
        <li>
          You <strong>follow</strong> a strategy in one of your <strong>portfolios</strong>, first
          as alerts only or on paper, so you see how it does without risk.
        </li>
        <li>
          After enough paper days you may let it trade <strong>real money</strong> at your broker,
          approving each trade yourself or letting it trade automatically, always within the amount
          you set.
        </li>
        <li>
          <strong>Today</strong> shows what your money is doing, what your strategies want next and
          anything waiting for you.
        </li>
        <li>
          If anything looks wrong, <strong>Stop trading</strong> at the top of every page stops new
          orders at once, and nothing starts again until you say so.
        </li>
      </ol>
    </section>

    <!-- The glossary: search on top filters it as you type. -->
    <div class="section-head words-head">
      <h2 id="words-title">Words and figures</h2>
    </div>
    <div class="finder">
      <div class="field search">
        <label for="glossary-filter">Find a term</label>
        <div class="search-box">
          <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <circle cx="7" cy="7" r="4.5" stroke="currentColor" stroke-width="1.6" />
            <path
              d="m10.5 10.5 3 3"
              stroke="currentColor"
              stroke-width="1.6"
              stroke-linecap="round"
            />
          </svg>
          <input
            id="glossary-filter"
            class="input"
            type="search"
            autocomplete="off"
            placeholder="Sharpe, paper, drawdown"
            [value]="query()"
            (input)="query.set($any($event.target).value)"
          />
        </div>
      </div>
      <p class="count muted" role="status">
        <span class="num">{{ entries().length }}</span>
        {{ entries().length === 1 ? 'term' : 'terms' }}
      </p>
    </div>

    @if (entries().length === 0) {
      <p class="empty callout" data-tone="neutral">
        No term matches "{{ query() }}". Try a shorter word.
      </p>
    } @else {
      <nav #pills class="filter-pills jump" aria-label="Glossary sections">
        @for (g of groups(); track g.title; let gi = $index) {
          <a
            class="filter-pill"
            [class.on]="gi === active()"
            [attr.aria-current]="gi === active() ? 'true' : null"
            [href]="'/help/glossary#glossary-' + gi"
            (click)="jump($event, 'glossary-' + gi)"
            >{{ g.title }} <span class="count num">{{ g.entries.length }}</span></a
          >
        }
      </nav>
      <div class="layout">
        <nav class="toc" aria-label="Glossary contents">
          <ol>
            @for (g of groups(); track g.title; let gi = $index) {
              <li [class.current]="gi === active()">
                <a
                  class="toc-group"
                  [href]="'/help/glossary#glossary-' + gi"
                  [attr.aria-current]="gi === active() ? 'true' : null"
                  (click)="jump($event, 'glossary-' + gi)"
                  >{{ g.title }} <span class="num toc-count">{{ g.entries.length }}</span></a
                >
                @if (gi === active()) {
                  <ol class="toc-terms">
                    @for (e of g.entries; track e.key) {
                      <li>
                        <a [href]="'/help/glossary#' + e.key" (click)="jump($event, e.key)">{{
                          e.term
                        }}</a>
                      </li>
                    }
                  </ol>
                }
              </li>
            }
          </ol>
        </nav>
        <div #list class="groups">
          @for (g of groups(); track g.title) {
            <section class="group page-section" [attr.aria-labelledby]="'glossary-' + $index">
              <div class="section-head">
                <h2 [id]="'glossary-' + $index" tabindex="-1">
                  {{ g.title }} <span class="count num">{{ g.entries.length }}</span>
                </h2>
              </div>
              <dl class="terms">
                @for (e of g.entries; track e.key) {
                  <div class="term" [id]="e.key" tabindex="-1" [class.target]="e.key === target()">
                    <dt>{{ e.term }}</dt>
                    <dd>{{ e.short }}</dd>
                    @if (e.example) {
                      <dd class="example">For example: {{ e.example }}</dd>
                    }
                    @if (e.aliases.length) {
                      <dd class="aliases">Also shown as {{ e.aliases.join(', ') }}</dd>
                    }
                  </div>
                }
              </dl>
            </section>
          }
        </div>
      </div>
    }
  `,
  styles: `
    @use 'breakpoints' as bp;
    :host {
      display: block;
    }
    .finder {
      display: flex;
      flex-wrap: wrap;
      align-items: flex-end;
      justify-content: space-between;
      gap: var(--space-3) var(--space-6);
      margin-bottom: var(--section-gap);
    }
    .search {
      flex: 1 1 22rem;
      max-width: 36rem;
    }
    .search-box {
      position: relative;
    }
    .search-box svg {
      position: absolute;
      top: 50%;
      left: var(--space-3);
      width: 16px;
      height: 16px;
      color: var(--muted);
      transform: translateY(-50%);
      pointer-events: none;
    }
    .search-box .input {
      min-height: 44px;
      padding-left: 36px;
      font-size: var(--text-body);
    }
    .count {
      margin: 0 0 var(--space-3);
      font-size: var(--text-sm);
    }
    .intro,
    .tasks {
      margin-bottom: var(--section-gap);
    }
    /* How do I: question, two lines of answer, one link into the console.
       Hairline rows, two columns from tablet, never boxes. */
    .task-list {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      column-gap: var(--column-gap);
      margin: 0;
      padding: 0;
      list-style: none;
      @include bp.from-tablet {
        grid-template-columns: repeat(2, minmax(0, 1fr));
      }
      @include bp.from-desktop {
        grid-template-columns: repeat(3, minmax(0, 1fr));
      }
    }
    .task {
      display: grid;
      align-content: start;
      gap: var(--space-1);
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
    }
    .task h3 {
      margin: 0;
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    .task p {
      margin: 0 0 var(--space-1);
      color: var(--ink-2);
      font-size: var(--text-md);
      line-height: var(--leading-body);
    }
    .task .text-link {
      justify-self: start;
    }
    .words-head {
      margin-bottom: var(--space-4);
    }
    /* Five sentences on a numbered strip, hairlines between them. */
    .steps {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr));
      margin: 0;
      padding: 0;
      list-style: none;
      counter-reset: step;
      overflow: hidden;
    }
    .steps li {
      margin: -1px 0 0 -1px;
      padding: var(--space-4) var(--space-5) var(--space-4) var(--space-4);
      border-top: 1px solid var(--rule);
      border-left: 1px solid var(--rule);
      color: var(--ink-2);
      font-size: var(--text-md);
      counter-increment: step;
    }
    .steps li::before {
      content: counter(step);
      display: block;
      margin-bottom: var(--space-2);
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: var(--text-xs);
      font-weight: var(--weight-semibold);
    }
    .steps strong {
      color: var(--ink);
    }
    .empty {
      margin: 0;
    }
    /* Below 1100px the section pills stay pinned under the header, one
       sideways-scrolling row, so any section is one tap away deep in the list. */
    .jump {
      position: sticky;
      top: var(--header-h);
      z-index: var(--z-sticky);
      flex-wrap: nowrap;
      margin: 0 calc(-1 * var(--gutter)) var(--space-6);
      padding: var(--space-2) var(--gutter);
      overflow-x: auto;
      overscroll-behavior-x: contain;
      border-bottom: 1px solid var(--rule);
      background: var(--bg);
      scrollbar-width: none;
    }
    @include bp.coarse {
      .jump .filter-pill {
        min-height: var(--touch-min);
      }
    }
    .groups {
      display: grid;
      gap: var(--section-gap);
      min-width: 0;
    }
    /* The contents column: wide screens only, the pills stand in below. */
    .toc {
      display: none;
    }
    @include bp.from-desktop {
      .jump {
        display: none;
      }
      .layout {
        display: grid;
        grid-template-columns: 220px minmax(0, 1fr);
        gap: var(--space-8);
        align-items: start;
      }
      .toc {
        position: sticky;
        top: calc(var(--header-h) + var(--space-4));
        display: block;
        max-height: calc(100dvh - var(--header-h) - var(--space-8));
        overflow-y: auto;
        padding-top: var(--space-2);
        border-top: 2px solid var(--rule-strong);
        overscroll-behavior: contain;
      }
    }
    .toc ol {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .toc a {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: var(--space-2);
      min-height: 32px;
      padding: 6px var(--space-2) 6px var(--space-3);
      border-radius: var(--r-ctl);
      color: var(--ink-2);
      font-size: var(--text-sm);
      text-decoration: none;
    }
    .toc a:hover {
      background: var(--hover);
      color: var(--ink);
    }
    .toc-group {
      font-weight: var(--weight-medium);
    }
    /* The section in view: an accent tint, never a bar down one side. */
    .toc li.current > .toc-group {
      background: var(--accent-soft);
      color: var(--ink);
      font-weight: var(--weight-semibold);
    }
    .toc-count {
      color: var(--muted);
      font-size: var(--text-xs);
    }
    .toc-terms {
      padding-bottom: var(--space-2);
    }
    .toc-terms a {
      min-height: 28px;
      padding-left: var(--space-5);
      color: var(--muted);
    }
    /* Clear the header and, below 1100px, the pinned pill row. */
    .group h2 {
      outline: none;
      scroll-margin-top: calc(var(--header-h) + var(--jump-h) + var(--space-4));
    }
    :host {
      --jump-h: calc(var(--touch-min) + 2 * var(--space-2) + 1px);
    }
    @include bp.from-desktop {
      :host {
        --jump-h: 0px;
      }
    }
    /* Two columns: the term on the left, what it means on the right. */
    .terms {
      margin: 0;
    }
    .term {
      display: grid;
      gap: var(--space-1) var(--space-8);
      padding: var(--space-4) 0;
      border-bottom: 1px solid var(--rule);
      scroll-margin-top: calc(var(--header-h) + var(--jump-h) + var(--space-4));
    }
    @include bp.from-tablet {
      .term {
        grid-template-columns: minmax(0, 15rem) minmax(0, 1fr);
      }
      .term dt {
        grid-row: 1 / span 3;
      }
      .term dd {
        grid-column: 2;
      }
    }
    .term:last-child {
      border-bottom: 0;
    }
    /* The term a link pointed at: the soft accent fill with an accent hairline all round. */
    .term.target {
      padding-inline: var(--space-4);
      border: 1px solid var(--accent-line);
      border-radius: var(--r-sheet);
      background: var(--accent-soft);
    }
    .term:focus-visible {
      outline-offset: -2px;
    }
    dt {
      font-size: var(--text-body);
      font-weight: var(--weight-semibold);
    }
    dd {
      max-width: 68ch;
      margin: 0;
      color: var(--ink-2);
      font-size: var(--text-md);
      overflow-wrap: anywhere;
    }
    .example {
      font-size: var(--text-sm);
    }
    .aliases {
      color: var(--muted);
      font-size: var(--text-sm);
    }
  `,
})
export class GlossaryPage {
  private readonly route = inject(ActivatedRoute);
  private readonly list = viewChild<ElementRef<HTMLElement>>('list');
  private readonly pills = viewChild<ElementRef<HTMLElement>>('pills');

  protected readonly query = signal('');
  protected readonly target = signal<string | null>(this.route.snapshot.fragment);

  private readonly all = GLOSSARY_GROUPS.map((g) => ({
    // The five-step intro is "Stonks in five steps"; its words are the core ones (F105).
    title: g.title === 'How Stonks works' ? 'Core words' : g.title,
    entries: [...g.keys]
      .map((key) => ({
        key,
        term: GLOSSARY[key].term,
        short: GLOSSARY[key].short,
        example: GLOSSARY[key].example ?? null,
        aliases: (GLOSSARY[key].aliases ?? []).filter((a) => /\s|[A-Z]/.test(a)),
      }))
      .sort((a, b) => a.term.localeCompare(b.term)),
  }));

  /** The sections with the terms that match the filter; empty sections drop out. */
  protected readonly groups = computed(() => {
    const q = this.query().trim().toLowerCase();
    if (!q) return this.all;
    return this.all
      .map((g) => ({
        title: g.title,
        entries: g.entries.filter((e) =>
          [e.term, e.short, ...e.aliases].some((t) => t.toLowerCase().includes(q)),
        ),
      }))
      .filter((g) => g.entries.length > 0);
  });

  protected readonly entries = computed(() => this.groups().flatMap((g) => g.entries));

  /** The section in view, for the contents column (scroll-spy). */
  protected readonly active = signal(0);

  /** One sentence, counted from the glossary. */
  protected readonly standfirst = `How to do the common things, and what each of the ${this.all.reduce(
    (n, g) => n + g.entries.length,
    0,
  )} words and figures in the console means.`;

  /** The tasks people come to Help for (F23), each with the page that does it. */
  protected readonly tasks = HELP_TASKS;

  /** Jump to a glossary section or term and put focus on it. */
  protected jump(event: Event, id: string): void {
    event.preventDefault();
    const heading = this.list()?.nativeElement.querySelector<HTMLElement>(
      `[id="${CSS.escape(id)}"]`,
    );
    if (!heading) return;
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    heading.scrollIntoView?.({ behavior: still ? 'auto' : 'smooth', block: 'start' });
    heading.focus({ preventScroll: true });
  }

  constructor() {
    this.watchSections();
    // Bring the linked term into view and focus it, so keyboard and screen
    // reader users land on it too.
    afterNextRender(() => {
      const key = this.target();
      if (!key) return;
      const el = this.list()?.nativeElement.querySelector<HTMLElement>(`[id="${CSS.escape(key)}"]`);
      el?.scrollIntoView?.({ block: 'start' });
      el?.focus({ preventScroll: true });
    });
  }

  /**
   * Marks the section in view: the last heading above 30% of the screen.
   * An IntersectionObserver on the sections says when to look again.
   */
  private watchSections(): void {
    if (typeof IntersectionObserver === 'undefined') return;
    const pick = () => {
      const root = this.list()?.nativeElement;
      if (!root) return;
      const line = window.innerHeight * 0.3;
      let at = 0;
      root.querySelectorAll<HTMLElement>('.group h2').forEach((h, i) => {
        if (h.getBoundingClientRect().top <= line) at = i;
      });
      if (at !== this.active()) this.active.set(at);
    };
    const observer = new IntersectionObserver(pick, {
      rootMargin: '0px 0px -70% 0px',
      threshold: [0, 1],
    });
    inject(DestroyRef).onDestroy(() => observer.disconnect());
    // Keep the pinned pill of the section in view inside its row, sideways
    // only, so the page itself never jumps.
    afterRenderEffect(() => {
      const at = this.active();
      const strip = this.pills()?.nativeElement;
      const pill = strip?.children.item(at) as HTMLElement | null | undefined;
      if (!strip || !pill || strip.scrollWidth <= strip.clientWidth) return;
      const left = pill.offsetLeft - (strip.clientWidth - pill.offsetWidth) / 2;
      strip.scrollTo?.({ left: Math.max(0, left) });
    });
    afterRenderEffect(() => {
      this.groups();
      const root = this.list()?.nativeElement;
      observer.disconnect();
      if (!root) return;
      root.querySelectorAll('.group').forEach((el) => observer.observe(el));
      pick();
    });
  }
}
