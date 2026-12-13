import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { provideApi } from '../../api/provide-api';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { nextRequest, tick } from '../../../testing/http';
import { JournalMistakes } from './journal-mistakes';

describe('JournalMistakes (REQ-BOOKS-JRN-20)', () => {
  let fixture: ComponentFixture<JournalMistakes>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: { selectedId: () => 'pf_1', query: () => ({ portfolio_id: 'pf_1' }) },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(JournalMistakes);
    fixture.detectChanges();
  });

  async function answer(flags: object[]): Promise<HTMLElement> {
    (await nextRequest(http, '/api/journal/mistakes')).flush({
      portfolio_id: 'pf_1',
      base_currency: 'USD',
      since: '2026-03-01',
      until: '2026-03-30',
      flags,
      unconverted: 0,
    });
    await tick(5);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('states what a mistake cost, with no suggestion', async () => {
    const el = await answer([
      { mistake: 'chased', losing_trades: 3, trades: 4, lost: -120, statement: 'x' },
    ]);
    expect(el.querySelector('li')!.textContent).toBe(
      '"chased" was on 3 losing trades, which lost $120.00 together.',
    );
  });

  it('shows nothing when no mistake repeats', async () => {
    const el = await answer([]);
    expect(el.textContent?.trim()).toBe('');
  });
});
