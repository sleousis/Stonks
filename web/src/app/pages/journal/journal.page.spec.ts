import { Component, computed, signal } from '@angular/core';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { DeferBlockState, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { TcaSummary } from '../trades/tca-summary';
import { TradeJournal } from '../trades/trade-journal';
import { JournalCalendar } from './journal-calendar';
import { JournalNotes } from './journal-notes';
import { JournalPlaybooks } from './journal-playbooks';
import { JournalResults } from './journal-results';
import { JournalTrades } from './journal-trades';
import { JournalPage, journalView } from './journal.page';

@Component({ selector: 'app-journal-trades', template: 'trades view' })
class TradesStub {}
@Component({ selector: 'app-journal-calendar', template: 'calendar view' })
class CalendarStub {}
@Component({ selector: 'app-journal-results', template: 'results view' })
class ResultsStub {}
@Component({ selector: 'app-journal-playbooks', template: 'playbooks view' })
class PlaybooksStub {}
@Component({ selector: 'app-journal-notes', template: 'notes view' })
class NotesStub {}
@Component({ selector: 'app-tca-summary', template: 'cost totals', exportAs: 'tcaSummary' })
class SummaryStub {
  readonly noTrades = signal(false);
}
@Component({ selector: 'app-trade-journal', template: 'cost per order' })
class CostsStub {}

describe('JournalPage', () => {
  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: {
            state: () => 'ready',
            noBook: () => false,
            selectedId: computed(() => 'pf_1'),
            current: () => ({ id: 'pf_1', name: 'Main', kind: 'simulated', trading: 'paper' }),
            query: () => ({}),
          },
        },
      ],
    });
    TestBed.overrideComponent(JournalPage, {
      remove: {
        imports: [
          JournalTrades,
          JournalCalendar,
          JournalResults,
          JournalPlaybooks,
          TcaSummary,
          TradeJournal,
        ],
      },
      add: {
        imports: [TradesStub, CalendarStub, ResultsStub, PlaybooksStub, SummaryStub, CostsStub],
      },
    });
    await TestBed.compileComponents();
  });

  function render(query: Record<string, string> = {}): HTMLElement {
    const fixture = TestBed.createComponent(JournalPage);
    for (const [k, v] of Object.entries(query)) fixture.componentRef.setInput(k, v);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('names the P&L calendar apart from the market calendar, and has a Costs tab (F29, F16)', () => {
    const el = render();
    const tabs = [...el.querySelectorAll('[role="tab"]')].map((t) => t.textContent?.trim());
    expect(tabs).toEqual(['Trades', 'P&L calendar', 'Results', 'Playbooks', 'Notes', 'Costs']);
    // BOOKS-X-1: the portfolio's PAPER or LIVE stamp sits next to the title.
    expect(el.querySelector('app-page-header .title-row app-book-stamp')).not.toBeNull();
  });

  it('opens Costs from ?tab=costs, where the old Trade costs page lands', () => {
    const el = render({ tab: 'costs' });
    expect(el.textContent).toContain('cost totals');
    expect(el.textContent).toContain('cost per order');
    expect(el.textContent).toContain('Costs CSV');
    expect(el.querySelector('[role="tab"][aria-selected="true"]')?.textContent?.trim()).toBe(
      'Costs',
    );
  });

  it('still opens a view from the older ?view= link', () => {
    const el = render({ view: 'playbooks' });
    expect(el.textContent).toContain('playbooks view');
    expect(el.textContent).not.toContain('Costs CSV');
    expect(journalView('costs')).toBe('costs');
  });

  it('offers the round trips as CSV on the Trades tab (REQ-BOOKS-JRN-16)', () => {
    const el = render();
    expect(el.textContent).toContain('trades view');
    expect(el.textContent).toContain('Trades CSV');
    expect(el.textContent).not.toContain('Costs CSV');
  });
});

describe('JournalPage without a portfolio', () => {
  beforeEach(async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: {
            state: () => 'ready',
            noBook: () => true,
            selectedId: computed(() => null),
            current: () => null,
            query: () => ({}),
          },
        },
      ],
    });
    TestBed.overrideComponent(JournalPage, {
      remove: { imports: [JournalNotes] },
      add: { imports: [NotesStub] },
    });
    await TestBed.compileComponents();
  });

  it('CHAT-MSG-10: still opens your notes, which belong to you and not a portfolio', async () => {
    const fixture = TestBed.createComponent(JournalPage);
    fixture.componentRef.setInput('tab', 'notes');
    fixture.detectChanges();
    // the notes load with @defer, so their markdown stays out of the page (CHAT-PERF-11)
    const [notes] = await fixture.getDeferBlocks();
    await notes.render(DeferBlockState.Complete);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('notes view');
    expect(el.querySelector('app-no-book')).toBeNull();
  });

  it('shows the way to a portfolio on the other views', () => {
    const fixture = TestBed.createComponent(JournalPage);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('app-no-book')).not.toBeNull();
    expect(el.textContent).not.toContain('notes view');
  });
});
