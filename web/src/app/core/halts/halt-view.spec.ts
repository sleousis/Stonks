import type { HaltView } from '../../api/models';
import { book } from '../../../testing/portfolio-fixtures';
import {
  haltCovers,
  haltIsLive,
  haltScopeText,
  haltSourceText,
  haltSummary,
  otherHaltsText,
} from './halt-view';

function halt(over: Partial<HaltView>): HaltView {
  return {
    id: 1,
    kind: 'kill',
    scope: 'global',
    portfolio_id: null,
    user_id: null,
    halt: 'all',
    active: true,
    ...over,
  } as HaltView;
}

describe('haltIsLive', () => {
  const PAPER = book({ id: 'pf_paper', name: 'Practice', is_default: true });
  const LIVE = book({ id: 'pf_live', name: 'Broker', trading: 'live' });
  const on = (portfolio_id: string, real_money?: boolean) =>
    halt({ scope: 'portfolio', portfolio_id, real_money });

  it("takes the server's word first", () => {
    expect(haltIsLive(on('pf_paper', true), [PAPER])).toBe(true);
    expect(haltIsLive(on('pf_someone_else', false), [PAPER])).toBe(false);
    expect(haltIsLive(halt({ real_money: true }), [])).toBe(true);
  });

  it("reads the halt's own portfolio, or any of yours for a wider halt", () => {
    expect(haltIsLive(on('pf_paper'), [PAPER, LIVE])).toBe(false);
    expect(haltIsLive(on('pf_live'), [PAPER, LIVE])).toBe(true);
    expect(haltIsLive(halt({ scope: 'user' }), [PAPER, LIVE])).toBe(true);
    expect(haltIsLive(halt({ scope: 'global' }), [PAPER])).toBe(false);
  });

  it('counts a portfolio nothing speaks for as real money', () => {
    expect(haltIsLive(on('pf_live'), [])).toBe(true);
    expect(haltIsLive(on('pf_someone_else'), [PAPER])).toBe(true);
  });
});

describe('haltSummary', () => {
  it('is null while trading is not halted', () => {
    expect(haltSummary([])).toBeNull();
    expect(haltSummary([halt({ active: false })])).toBeNull();
  });

  it('describes a kill switch with its scope and what still goes out', () => {
    expect(haltSummary([halt({ halt: 'buys' })])).toEqual({
      tone: 'kill',
      title: 'Trading stopped.',
      text: 'Every portfolio. New buys are stopped, sells still go out until someone resumes trading.',
    });
  });

  it('names where Stop trading was turned on outside the console (REQ-UX-XAREA-3)', () => {
    expect(haltSummary([halt({ source: 'telegram' })])!.title).toBe('Trading stopped in Telegram.');
    expect(haltSummary([halt({ source: 'cli' })])!.title).toBe('Trading stopped on the server.');
    expect(haltSummary([halt({ source: 'console' })])!.title).toBe('Trading stopped.');
    // Two places: no single source to name.
    expect(haltSummary([halt({ source: 'telegram' }), halt({ id: 2, source: 'cli' })])!.title).toBe(
      'Trading stopped.',
    );
    expect(haltSourceText(null)).toBeNull();
    expect(haltSourceText('system')).toBe('by Stonks');
  });

  it('describes a tripped circuit breaker', () => {
    expect(
      haltSummary([
        halt({ kind: 'drawdown', scope: 'portfolio', portfolio_id: 'pf_a', halt: 'buys' }),
      ]),
    ).toEqual({
      tone: 'halt',
      title: 'Trading halted.',
      text: 'One portfolio: drawdown breaker. New buys are stopped, sells still go out until it is cleared.',
    });
  });

  it('puts the kill switch first and says no orders go out when any halt stops all', () => {
    expect(
      haltSummary([
        halt({ kind: 'week_loss', halt: 'buys' }),
        halt({ id: 2, scope: 'portfolio', portfolio_id: 'pf_a', halt: 'all' }),
      ]),
    ).toEqual({
      tone: 'kill',
      title: 'Trading stopped.',
      text: 'One portfolio. No new orders go out until someone resumes trading.',
    });
  });

  it('banner never contains pf_ or usr_ (UX-17)', () => {
    const names = new Map([['pf_a', 'Main book']]);
    const scope = (h: Pick<HaltView, 'scope' | 'portfolio_id' | 'user_id'>) =>
      haltScopeText(h, names, 'usr_me');
    const summary = haltSummary(
      [
        halt({ scope: 'portfolio', portfolio_id: 'pf_a' }),
        halt({ id: 2, scope: 'portfolio', portfolio_id: 'pf_unknown' }),
        halt({ id: 3, scope: 'user', user_id: 'usr_me' }),
        halt({ id: 4, scope: 'user', user_id: 'usr_other' }),
      ],
      scope,
    )!;
    expect(summary.text).toContain('Portfolio Main book');
    expect(summary.text).toContain('One portfolio');
    expect(summary.text).toContain('Your portfolios');
    expect(summary.text).toContain("A trader's portfolios");
    expect(summary.text).not.toMatch(/pf_|usr_/);
    // Without names at all, still no ids.
    expect(haltSummary([halt({ scope: 'user', user_id: 'usr_x' })])!.text).not.toMatch(/usr_/);
  });
});

describe('haltScopeText', () => {
  it('says every portfolio, your portfolios or the portfolio name', () => {
    const names = new Map([['pf_default', 'Main']]);
    expect(haltScopeText({ scope: 'global', portfolio_id: null, user_id: null })).toBe(
      'Every portfolio',
    );
    expect(
      haltScopeText({ scope: 'portfolio', portfolio_id: 'pf_default', user_id: null }, names),
    ).toBe('Portfolio Main');
    expect(
      haltScopeText({ scope: 'user', portfolio_id: null, user_id: 'usr_a' }, names, 'usr_a'),
    ).toBe('Your portfolios');
  });
});

describe('haltCovers and otherHaltsText (ux-ease, Halt scope)', () => {
  const picked = { id: 'pf_main' };
  const mine = new Set(['pf_main', 'pf_side']);
  const ctx = { picked, mine, meId: 'usr_me', known: true };

  it('covers the picked portfolio, its owner (me) and every portfolio', () => {
    expect(haltCovers(halt({ scope: 'global' }), ctx)).toBe(true);
    expect(haltCovers(halt({ scope: 'user', user_id: 'usr_me' }), ctx)).toBe(true);
    expect(haltCovers(halt({ scope: 'portfolio', portfolio_id: 'pf_main' }), ctx)).toBe(true);
  });

  it('does not cover another portfolio, nor another trader', () => {
    expect(haltCovers(halt({ scope: 'portfolio', portfolio_id: 'pf_side' }), ctx)).toBe(false);
    expect(haltCovers(halt({ scope: 'portfolio', portfolio_id: 'pf_theirs' }), ctx)).toBe(false);
    expect(haltCovers(halt({ scope: 'user', user_id: 'usr_other' }), ctx)).toBe(false);
  });

  it('covers every halt while the portfolio list is unknown, so no stop hides', () => {
    const unknown = { picked: null, mine: new Set<string>(), meId: 'usr_me', known: false };
    expect(haltCovers(halt({ scope: 'portfolio', portfolio_id: 'pf_x' }), unknown)).toBe(true);
  });

  it('with no portfolio picked, covers a halt on any of mine', () => {
    const none = { ...ctx, picked: null };
    expect(haltCovers(halt({ scope: 'portfolio', portfolio_id: 'pf_side' }), none)).toBe(true);
    expect(haltCovers(halt({ scope: 'portfolio', portfolio_id: 'pf_theirs' }), none)).toBe(false);
  });

  it('counts other portfolios once each, with the plural following the number', () => {
    expect(otherHaltsText([])).toBeNull();
    const a = halt({ id: 1, scope: 'portfolio', portfolio_id: 'pf_a' });
    const a2 = halt({ id: 2, kind: 'drawdown', scope: 'portfolio', portfolio_id: 'pf_a' });
    const b = halt({ id: 3, scope: 'portfolio', portfolio_id: 'pf_b' });
    expect(otherHaltsText([a, a2])).toBe('1 other portfolio stopped');
    expect(otherHaltsText([a, b])).toBe('2 other portfolios stopped');
    expect(otherHaltsText([halt({ active: false, portfolio_id: 'pf_a' })])).toBeNull();
  });
});
