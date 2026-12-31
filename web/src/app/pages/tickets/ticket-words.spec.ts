import type { HaltView } from '../../api/models';
import type { TicketView } from '../../api/tickets.service';
import { activeFormat, browserFormat } from '../../core/format/format';
import { activeLanguage } from '../../core/i18n/language';
import { loadGreek } from '../../core/i18n/translate';
import {
  deciderWords,
  destinationWords,
  fromPlan,
  holdWords,
  planCostText,
  sharedTicketDetail,
  ticketSourceWords,
  ticketStatusDetail,
  ticketStatusLook,
} from './ticket-words';

describe('holdWords', () => {
  it('says why a ticket waits, live option orders included', () => {
    expect(holdWords('options')).toContain('every option order waits for your approval');
    expect(holdWords('hard_to_borrow')).toContain('hard to borrow');
    expect(holdWords(null)).toBeNull();
  });
});

describe('a ticket a plan made', () => {
  const plan = { reason: { plan_id: 'pln_1' } } as unknown as TicketView;
  const strategy = { reason: {} } as unknown as TicketView;

  it('names the plan, never a strategy', () => {
    expect(fromPlan(plan)).toBe(true);
    expect(holdWords('approve_mode', true)).toBe('You approve each buy of this plan.');
    expect(holdWords('approve_mode')).toBe('You approve each trade of this strategy.');
  });

  it('says where the tickets come from', () => {
    expect(ticketSourceWords([strategy])).toBe('From strategies you follow');
    expect(ticketSourceWords([plan])).toBe('From your plans');
    expect(ticketSourceWords([plan, strategy])).toBe('From your strategies and plans');
  });
});

describe('what a plan ticket costs (REQ-LEAD-COST-1)', () => {
  const cost = { currency: 'EUR', commission: 1.25, conversion: 0, share: 0.005, warn: false };

  it('gives the money and the share of the buy, and the part for changing money', () => {
    expect(planCostText({ plan_cost: null })).toBeNull();
    expect(planCostText({ plan_cost: cost })).toMatch(
      /^Costs about .*1\.25, 0\.50% of this buy\.$/,
    );
    const both = planCostText({
      plan_cost: { ...cost, conversion: 1.75, share: 0.012, warn: true },
    })!;
    expect(both).toMatch(/3\.00, 1\.20% of this buy\. .*1\.75 of it is for changing money\./);
    expect(both).toContain('That is above 1%.');
  });
});

describe('ticket status in words (REQ-EXEC-TKT-15)', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-GB', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  const ticket = (over: Partial<TicketView>): TicketView =>
    ({
      id: 'tk_1',
      portfolio_id: 'pf_main',
      side: 'buy',
      status: 'awaiting_approval',
      hold: 'approve_mode',
      decided_by: null,
      decision_reason: null,
      status_reason: null,
      sends_to: 'broker',
      submit_after: '2026-01-05T14:10:00Z',
      expires_at: '2026-01-05T14:30:00Z',
      submitted_at: null,
      ...over,
    }) as TicketView;
  const kill = {
    id: 3,
    kind: 'kill',
    scope: 'portfolio',
    portfolio_id: 'pf_main',
    user_id: null,
    halt: 'all',
    active: true,
  } as HaltView;

  it('waiting: says it waits for you and why', () => {
    expect(ticketStatusLook('awaiting_approval').label).toBe('Waiting for you');
    expect(ticketStatusDetail(ticket({}))).toBe('You approve each trade of this strategy.');
  });

  it('approved: goes to the broker before the open', () => {
    expect(ticketStatusDetail(ticket({ status: 'approved' }))).toBe(
      'Approved. It goes to your broker before 2026-01-05 14:30.',
    );
  });

  it('paused market: says why it waits and, once expired, why nothing went out (REQ-LEAD-COIN-10)', () => {
    const why = 'The exchange is down for maintenance. Nothing was sent.';
    const waiting = ticket({ status: 'approved', status_reason: why });
    expect(ticketStatusDetail(waiting)).toContain(`${why} Stonks tries again until `);
    expect(ticketStatusDetail(waiting, [kill])).toContain('Held by Stop trading.');
    const over = { status: 'expired', decided_by: 'user:usr_1' } as const;
    expect(ticketStatusDetail(ticket({ ...over, status_reason: why }))).toContain(why);
    expect(
      ticketStatusDetail(ticket({ ...over, status_reason: 'not sent by the submit deadline' })),
    ).not.toContain('submit deadline');
  });

  it('held: names the halt that holds an approved ticket', () => {
    const t = ticket({ status: 'approved' });
    expect(ticketStatusLook('approved', true).label).toBe('Held');
    expect(ticketStatusDetail(t, [kill])).toBe(
      'Held by Stop trading. Nothing is sent until it ends.',
    );
    // A buys-only breaker does not hold a sell.
    const buys = { ...kill, kind: 'drawdown', halt: 'buys' } as HaltView;
    expect(ticketStatusDetail(ticket({ status: 'approved', side: 'sell' }), [buys])).toBe(
      'Approved. It goes to your broker before 2026-01-05 14:30.',
    );
    // A halt on another portfolio does not hold it.
    const other = { ...kill, portfolio_id: 'pf_side' } as HaltView;
    expect(ticketStatusDetail(t, [other])).toBe(
      'Approved. It goes to your broker before 2026-01-05 14:30.',
    );
  });

  it('sent: says when it went to the broker', () => {
    expect(ticketStatusLook('submitted').label).toBe('Sent');
    expect(
      ticketStatusDetail(ticket({ status: 'submitted', submitted_at: '2026-01-05T14:00:00Z' })),
    ).toContain('Sent to your broker');
  });

  it('expired: says nothing was sent', () => {
    expect(ticketStatusDetail(ticket({ status: 'expired' }))).toContain('Nothing was sent.');
  });

  it('rejected: gives the reason and who rejected it', () => {
    expect(
      ticketStatusDetail(
        ticket({ status: 'rejected', decided_by: 'user:usr_1', decision_reason: 'Too big' }),
      ),
    ).toBe('Rejected by you: Too big. Nothing was sent.');
    expect(ticketStatusDetail(ticket({ status: 'rejected', decided_by: 'service:tick' }))).toBe(
      'Rejected automatically: no reason given. Nothing was sent.',
    );
  });

  it('names where a decision was made outside the console (REQ-UX-XAREA-3)', () => {
    expect(
      ticketStatusDetail(
        ticket({ status: 'approved', decided_by: 'user:usr_1', decided_source: 'telegram' }),
      ),
    ).toBe('Approved in Telegram. It goes to your broker before 2026-01-05 14:30.');
    expect(
      ticketStatusDetail(
        ticket({ status: 'approved', decided_by: 'user:usr_1', decided_source: 'console' }),
      ),
    ).toBe('Approved. It goes to your broker before 2026-01-05 14:30.');
    expect(
      ticketStatusDetail(
        ticket({
          status: 'rejected',
          decided_by: 'user:usr_1',
          decision_reason: 'Too big',
          decided_source: 'cli',
        }),
      ),
    ).toBe('Rejected by you on the server: Too big. Nothing was sent.');
    expect(deciderWords('user:usr_1', 'telegram')).toBe('You, in Telegram');
    expect(deciderWords('user:usr_1', 'console')).toBe('You');
    expect(deciderWords('service:tick', 'system')).toBe('Automatic');
  });

  it('refused by the broker: gives the broker reason', () => {
    expect(
      ticketStatusDetail(ticket({ status: 'failed', status_reason: 'Insufficient margin' })),
    ).toBe('Refused by the broker: Insufficient margin');
  });

  it('gives the broker reason in the console language (REQ-LEAD-BRK-9)', async () => {
    await loadGreek();
    activeLanguage.set('el');
    const status_reason = 'The broker does not offer this.';
    expect(ticketStatusDetail(ticket({ status: 'failed', status_reason }))).toBe(
      'Ο χρηματιστής την αρνήθηκε: Ο χρηματιστής δεν το προσφέρει.',
    );
    activeLanguage.set('en');
  });
});

describe('where an approved ticket goes (REQ-EXEC-TKT-20)', () => {
  beforeEach(() => activeFormat.set({ locale: 'en-GB', timeZone: 'UTC', dateStyle: 'iso' }));
  afterEach(() => activeFormat.set(browserFormat()));

  const at = (sends_to: TicketView['sends_to'], over: Partial<TicketView> = {}): TicketView =>
    ({
      status: 'approved',
      sends_to,
      submit_after: '2026-01-05T14:10:00Z',
      expires_at: '2026-01-05T14:30:00Z',
      decided_by: 'user:usr_1',
      ...over,
    }) as TicketView;
  const before = Date.parse('2026-01-05T09:00:00Z');

  it('names the place and the time', () => {
    expect(destinationWords(at('broker'), before)).toBe(
      'It goes to your broker around 2026-01-05 14:10.',
    );
    expect(destinationWords(at('broker_paper'), before)).toBe(
      "It goes to your broker's paper account around 2026-01-05 14:10.",
    );
    expect(destinationWords(at('none'), before)).toBe(
      'This portfolio has no broker connected, so nothing is sent unless you connect one before 2026-01-05 14:30.',
    );
  });

  it('never says a ticket goes to a broker that will not get it', () => {
    for (const status of ['approved', 'expired'] as const) {
      const words = [
        ticketStatusDetail(at('none', { status })) ?? '',
        sharedTicketDetail(at('none', { status })),
      ];
      for (const w of words) expect(w).not.toMatch(/goes to (your|the) broker/);
    }
  });

  it('says an approved ticket that ran out was approved', () => {
    expect(ticketStatusDetail(at('none', { status: 'expired' }))).toBe(
      'Approved, but not sent by 2026-01-05 14:30, so it expired. Nothing was sent.',
    );
  });
});
