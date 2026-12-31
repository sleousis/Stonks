import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { DeputyPracticeService } from '../../api/deputy-practice.service';
import type { DeputyPracticeView } from '../../api/models';
import { type PortfolioRef, PortfoliosService } from '../../api/portfolios.service';
import { SessionService } from '../../core/auth/session.service';
import { DeputyPracticeCard } from './deputy-practice-card';

const book = (id: string, over: Partial<PortfolioRef> = {}) =>
  ({ id, name: `Book ${id}`, trading: 'paper', status: 'active', ...over }) as PortfolioRef;

const practice = (over: Partial<DeputyPracticeView> = {}): DeputyPracticeView => ({
  id: 1,
  status: 'done',
  portfolio_name: 'Book a',
  arranged_at: '2026-12-01T10:00:00Z',
  stopped_at: '2026-12-02T10:01:00Z',
  seconds: 75,
  unclear: '',
  finished_at: '2026-12-02T10:02:00Z',
  ...over,
});

describe('DeputyPracticeCard (REQ-OPS-ABS-6)', () => {
  const api = { history: vi.fn(), arrange: vi.fn(), callOff: vi.fn() };
  let fixture: ComponentFixture<DeputyPracticeCard>;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    await fixture.whenStable();
    fixture.detectChanges();
  }

  async function render(items: DeputyPracticeView[], books: PortfolioRef[]): Promise<void> {
    api.history.mockResolvedValue({ items });
    TestBed.configureTestingModule({
      providers: [
        { provide: DeputyPracticeService, useValue: api },
        { provide: PortfoliosService, useValue: { list: () => Promise.resolve(books) } },
        { provide: SessionService, useValue: { can: () => true, whyNot: () => null } },
      ],
    });
    fixture = TestBed.createComponent(DeputyPracticeCard);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await settle();
  }

  beforeEach(() => vi.resetAllMocks());

  it('offers paper portfolios only and asks for the picked one', async () => {
    await render(
      [],
      [
        book('live', { trading: 'live' }),
        book('a'),
        book('b'),
        book('old', { status: 'archived' }),
      ],
    );
    const select = el.querySelector('select')!;
    expect([...select.options].map((o) => o.value)).toEqual(['a', 'b']);
    select.value = 'b';
    select.dispatchEvent(new Event('change'));
    api.arrange.mockResolvedValue({ items: [practice({ status: 'arranged' })] });
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    await settle();
    expect(api.arrange).toHaveBeenCalledWith('b');
    expect(el.querySelector('[role=status]')!.textContent).toContain('has not started yet');
    expect(el.querySelector('form')).toBeNull();
  });

  it('says a paper portfolio is needed first', async () => {
    await render([], [book('live', { trading: 'live' })]);
    expect(el.querySelector('form')).toBeNull();
    expect(el.textContent).toContain('You need a paper portfolio first.');
  });

  it('calls a waiting practice off', async () => {
    await render([practice({ status: 'started' })], [book('a')]);
    api.callOff.mockResolvedValue({ items: [practice({ status: 'called_off' })] });
    el.querySelector<HTMLButtonElement>('button')!.click();
    await settle();
    expect(api.callOff).toHaveBeenCalled();
    expect(el.querySelector('form')).not.toBeNull();
  });

  it('lists each finished practice with its time and what was unclear', async () => {
    await render([practice({ id: 2, unclear: 'Which button?' }), practice()], [book('a')]);
    const rows = [...el.querySelectorAll('.past li')].map((li) => li.textContent);
    expect(rows[0]).toContain('Which button?');
    expect(rows[1]).toContain('Time to stop: 1 min');
    expect(rows[1]).toContain('Nothing was unclear.');
  });
});
