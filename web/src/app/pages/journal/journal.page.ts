import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  linkedSignal,
} from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';

import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { ExportButton } from '../../shared/ui/export-button';
import { NoBook, bookState } from '../../shared/ui/no-book';
import { PageHeader } from '../../shared/ui/page-header';
import { type PageTab, PageTabs } from '../../shared/ui/page-tabs';
import { LoadingState } from '../../shared/ui/states';
import { ExecutionQuality } from '../trades/execution-quality';
import { TcaSummary } from '../trades/tca-summary';
import { TradeJournal } from '../trades/trade-journal';
import { JournalCalendar } from './journal-calendar';
import { JournalMistakes } from './journal-mistakes';
import { JournalNotes } from './journal-notes';
import { JournalPlaybooks } from './journal-playbooks';
import { JournalResults } from './journal-results';
import { JournalTrades } from './journal-trades';
import { msg, t } from '../../core/i18n/translate';
import { TranslatePipe } from '../../core/i18n/translate.pipe';
import { BookStamp } from '../../shared/ui/book-stamp';

export type JournalView = 'trades' | 'calendar' | 'results' | 'playbooks' | 'notes' | 'costs';

const VIEWS: readonly { value: JournalView; label: string }[] = [
  { value: 'trades', label: msg('Trades') },
  // Not "Calendar": the market calendar is a page of its own (F29).
  { value: 'calendar', label: msg('P&L calendar') },
  { value: 'results', label: msg('Results') },
  { value: 'playbooks', label: msg('Playbooks') },
  // Answers saved from the assistant, on a ticker or a playbook (CHAT-MSG-10).
  { value: 'notes', label: msg('Notes') },
  // What trading cost, folded in from the old Trade costs page (F16).
  { value: 'costs', label: msg('Costs') },
];

/** The views as the page's tab row. */
const VIEW_TABS: readonly PageTab[] = VIEWS.map((v) => ({ id: v.value, label: v.label }));

const STANDFIRST: Record<JournalView, string> = {
  trades:
    'Every trade from entry to exit, how far it went for and against you, and what you learned.',
  calendar: msg('What each day made or lost, from the trades that closed on it.'),
  results: msg('Your results split by plan, tag and mistake.'),
  playbooks: msg('The setups you trade, and how each one does.'),
  notes: msg('What you saved from the assistant about a ticker or a playbook.'),
  costs: msg('What your orders cost against the price when they were decided.'),
};

/**
 * The journal (roadmap 23.3): round trips built from fills, the P&L
 * calendar, results split by what you wrote about each trade, your
 * playbooks, notes saved from the assistant (CHAT-MSG-10), and what
 * trading cost (the old Trade costs page, F16). The view is kept in
 * `?tab=`; the older `?view=` still opens one.
 */
@Component({
  selector: 'app-journal-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [
    BookStamp,
    TranslatePipe,
    PageHeader,
    PageTabs,
    NoBook,
    LoadingState,
    ExportButton,
    JournalMistakes,
    JournalTrades,
    JournalCalendar,
    JournalResults,
    JournalPlaybooks,
    ExecutionQuality,
    JournalNotes,
    TcaSummary,
    TradeJournal,
  ],
  styles: `
    /* A window tall from the start: a tab that fills in would push the footer
       out of sight (REQ-UX-PAGE-8). */
    :host {
      display: block;
      min-height: calc(100dvh - var(--chrome-h) - var(--rail-h) - 1px - 28px);
    }
    .view {
      display: block;
      margin-top: var(--space-6);
    }
  `,
  template: `
    <app-page-header [title]="'Journal' | t" [description]="standfirst()">
      <app-book-stamp stamp />
      @if (book() === 'ready' && shown() === 'costs') {
        <app-export-button actions kind="journal" [label]="'Costs CSV' | t" [ghost]="true" />
      } @else if (book() === 'ready' && shown() === 'trades') {
        <!-- Every leg with R, excursions and the review (REQ-BOOKS-JRN-16). -->
        <app-export-button actions kind="round-trips" [label]="'Trades CSV' | t" [ghost]="true" />
      }
    </app-page-header>
    @switch (book()) {
      @case ('ready') {
        <app-page-tabs
          #viewBar
          idPrefix="journal"
          [label]="'Journal view' | t"
          [tabs]="viewTabs()"
          [selected]="shown()"
          (selectedChange)="pickView($event)"
        />
        <div
          class="view"
          role="tabpanel"
          [id]="viewBar.panelId(shown())"
          [attr.aria-labelledby]="viewBar.tabId(shown())"
        >
          @if (shown() === 'trades' || shown() === 'results') {
            <app-journal-mistakes />
          }
          @switch (shown()) {
            @case ('trades') {
              <app-journal-trades />
            }
            @case ('calendar') {
              <app-journal-calendar />
            }
            @case ('results') {
              <app-journal-results />
            }
            @case ('playbooks') {
              <app-journal-playbooks />
            }
            @case ('notes') {
              <!-- deferred: the notes' markdown stays out of the journal's chunk (CHAT-PERF-11) -->
              @defer {
                <app-journal-notes />
              } @placeholder {
                <app-loading-state [label]="'Loading your notes' | t" [rows]="3" />
              }
            }
            @case ('costs') {
              <div class="section-stack">
                <app-tca-summary #summary />
                @if (!summary.noTrades()) {
                  <app-execution-quality />
                  <app-trade-journal />
                }
              </div>
            }
          }
        </div>
      }
      @case ('none') {
        <!-- Notes are yours, not a portfolio's: they open without one (CHAT-MSG-10). -->
        @if (shown() === 'notes') {
          <div class="view">
            @defer {
              <app-journal-notes />
            } @placeholder {
              <app-loading-state [label]="'Loading your notes' | t" [rows]="3" />
            }
          </div>
        } @else {
          <app-no-book
            importCsv
            [message]="'Your journal fills in once you have a portfolio and it has traded.' | t"
          />
        }
      }
      @default {
        <app-loading-state [label]="'Loading your portfolios' | t" [rows]="4" />
      }
    }
  `,
})
export class JournalPage {
  private readonly portfolioCtx = inject(PortfolioContextService);
  protected readonly book = computed(() => bookState(this.portfolioCtx));
  protected readonly viewTabs = computed(() =>
    VIEW_TABS.map((tab) => ({ ...tab, label: t(tab.label) })),
  );
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  /** `?tab=` so a view, such as Costs, can be linked to (/trades lands on `tab=costs`). */
  readonly tab = input<string | undefined>(undefined);
  /** The older `?view=`, still read so saved links keep working. */
  readonly view = input<string | undefined>(undefined);
  protected readonly shown = linkedSignal<JournalView>(() =>
    journalView(this.tab() ?? this.view()),
  );
  protected readonly standfirst = computed(() => t(STANDFIRST[this.shown()]));

  protected pickView(id: string | null): void {
    this.setView(journalView(id));
  }

  protected setView(view: JournalView): void {
    this.shown.set(view);
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { tab: view === 'trades' ? null : view, view: null },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }
}

/** The view a `?tab=` (or `?view=`) names, or Trades. */
export function journalView(param: string | null | undefined): JournalView {
  return VIEWS.some((v) => v.value === param) ? (param as JournalView) : 'trades';
}
