import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { PortfoliosService } from '../../api/portfolios.service';
import { SessionService } from '../../core/auth/session.service';
import { PortfolioContextService } from '../../core/portfolio/portfolio-context.service';
import { book } from '../../../testing/portfolio-fixtures';
import { FollowStart, followedText } from './follow-start';

describe('FollowStart (U-13)', () => {
  const options = signal<ReturnType<typeof book>[]>([]);
  const state = signal('ready');
  const me = signal({ user_id: 'u1' });
  let trader: boolean;
  let start: FollowStart;

  beforeEach(() => {
    localStorage.clear();
    options.set([]);
    state.set('ready');
    me.set({ user_id: 'u1' });
    trader = true;
    TestBed.configureTestingModule({
      providers: [
        {
          provide: SessionService,
          useValue: { me, can: (p: string) => p === 'paper.manage' || trader },
        },
        {
          provide: PortfolioContextService,
          useValue: {
            options,
            state,
            askedBefore: signal(false),
            current: () => options()[0] ?? null,
          },
        },
        { provide: PortfoliosService, useValue: {} },
      ],
    });
    start = TestBed.inject(FollowStart);
  });

  afterEach(() => localStorage.clear());

  it('starts on Paper with no portfolio and on alerts with one', () => {
    expect(start.mode()).toBe('paper');
    options.set([book({ id: 'pf_1', name: 'Main' })]);
    expect(start.mode()).toBe('notify');
  });

  it('keeps the last choice after the first portfolio opens', () => {
    start.remember('paper');
    options.set([book({ id: 'pf_1', name: 'Main' })]);
    expect(start.mode()).toBe('paper');
  });

  it('keeps the choice of each person apart', () => {
    options.set([book({ id: 'pf_1', name: 'Main' })]);
    start.remember('paper');
    me.set({ user_id: 'u2' });
    expect(start.mode()).toBe('notify');
    me.set({ user_id: 'u1' });
    expect(start.mode()).toBe('paper');
  });

  it('waits for the portfolio list before it settles', () => {
    state.set('loading');
    expect(start.ready()).toBe(false);
    state.set('ready');
    expect(start.ready()).toBe(true);
  });

  it('offers a broker portfolio to traders only', () => {
    trader = false;
    options.set([
      book({ id: 'pf_b', name: 'Main', kind: 'broker' }),
      book({ id: 'pf_1', name: 'Main' }),
    ]);
    expect(start.books().map((p) => p.id)).toEqual(['pf_1']);
    expect(start.book()).toBe('pf_1');
  });

  it('says what the follow does in one set of words', () => {
    expect(followedText('Momentum', 'notify', null, 'shadow')).toBe(
      'You follow Momentum for alerts.',
    );
    expect(followedText('Momentum', 'paper', 'Main', 'active')).toBe(
      'You follow Momentum on Paper in Main.',
    );
    expect(followedText('Momentum', 'paper', 'Main', 'shadow')).toBe(
      'You follow Momentum on Paper in Main. It trades for you once it is approved.',
    );
  });
});
