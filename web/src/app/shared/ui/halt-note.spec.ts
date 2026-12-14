import { provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { book } from '../../../testing/portfolio-fixtures';
import type { HaltView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { HaltStateService } from '../../core/halts/halt-state.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { HaltNote } from './halt-note';

const HALT = {
  id: 1,
  kind: 'kill',
  scope: 'portfolio',
  portfolio_id: 'pf_1',
  user_id: null,
  halt: 'all',
  active: true,
  reason: 'Odd fills.',
  tripped_by: 'user:usr_9',
  tripped_at: '2026-12-11T15:39:00Z',
} as HaltView;

describe('HaltNote (REQ-UX-STATE-4)', () => {
  function render(halts: HaltView[], portfolioId: string | null = null) {
    const options = signal([
      book({ id: 'pf_1', name: 'Main book', is_default: true }),
      book({ id: 'pf_2', name: 'Swing' }),
    ]);
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        ...provideApi(),
        provideHttpClientTesting(),
        {
          provide: PortfolioContextService,
          useValue: { options, current: () => options()[0], selectedId: () => null },
        },
      ],
    });
    for (const h of halts) TestBed.inject(HaltStateService).add(h);
    const fixture = TestBed.createComponent(HaltNote);
    fixture.componentRef.setInput('portfolioId', portfolioId);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says trading is stopped, who it covers, why, since when and who', () => {
    const el = render([HALT]);
    const text = el.querySelector('[role="status"]')!.textContent!;
    expect(text).toContain('Trading is stopped for Main book.');
    expect(text).toContain('Portfolio Main book: Stop trading. Reason: Odd fills.');
    expect(text).toContain('Another person');
    expect(text).toMatch(/Since .*11/);
    expect(el.querySelector('a')?.getAttribute('href')).toBe('/ops/halts');
  });

  it('names the stronger halt when two hold, and only buys when only buys stop', () => {
    const buys = { ...HALT, id: 2, kind: 'drawdown', halt: 'buys', reason: 'Down 20%' } as HaltView;
    expect(render([buys]).textContent).toContain('New buys are stopped for Main book.');
    TestBed.resetTestingModule();
    expect(render([buys, HALT]).textContent).toContain('Trading is stopped for Main book.');
  });

  it('stays away for another portfolio, unless the page acts on that one', () => {
    const other = { ...HALT, portfolio_id: 'pf_2' };
    expect(render([other]).textContent?.trim()).toBe('');
    TestBed.resetTestingModule();
    expect(render([other], 'pf_2').textContent).toContain('Trading is stopped for Swing.');
  });
});
