import type { EvidenceStepView, OptionRunView } from '../app/api/models';

/** The three steps before real money, none done yet. */
export const EVIDENCE: EvidenceStepView[] = [
  { id: 'backtest', done: false, code: 'missing', text: 'no backtest', have: null, need: null },
  { id: 'paper_days', done: false, code: 'waiting', text: '3 of 20 days', have: 3, need: 20 },
  { id: 'expiry', done: false, code: 'waiting', text: 'next expiry', on: '2026-04-17' },
];

/** The same three steps, all done. */
export const EVIDENCE_DONE: EvidenceStepView[] = [
  { id: 'backtest', done: true, code: 'done', text: 'passed', on: '2026-03-02' },
  { id: 'paper_days', done: true, code: 'done', text: '20 of 20 days', have: 20, need: 20 },
  { id: 'expiry', done: true, code: 'done', text: 'one expiry', on: '2026-04-17' },
];

/** An options strategy that has run on paper for a few days. */
export function optionRun(over: Partial<OptionRunView> = {}): OptionRunView {
  return {
    id: 'osr_1',
    portfolio_id: 'pf_opt',
    portfolio_name: 'Options on paper',
    paper: true,
    currency: 'USD',
    strategy: 'cash_secured_put',
    params: { delta: 0.3 },
    underlyings: ['AAPL.US'],
    status: 'running',
    started_at: '2026-03-02T09:00:00Z',
    reason: null,
    stopped_at: null,
    stop_reason: null,
    starting_cash: 100000,
    days: [
      {
        as_of: '2026-03-05',
        status: 'ok',
        orders: 1,
        filled: 2,
        equity: 100250,
        currency: 'USD',
        dropped: [],
      },
      {
        as_of: '2026-03-04',
        status: 'no_quotes',
        orders: 0,
        filled: 0,
        equity: null,
        currency: 'USD',
      },
    ],
    orders: [
      {
        combo_id: 'cmb_1',
        decided_on: '2026-03-05',
        effect: 'open',
        structure: 'cash_secured_put',
        underlying: 'AAPL.US',
        first_expiry: '2026-04-17',
        max_loss: 180,
        max_loss_currency: 'USD',
        max_loss_eur: 163.64,
        covered_by: 'cash',
        status: 'filled',
      },
    ],
    evidence: EVIDENCE,
    ready_for_real_money: false,
    ...over,
  };
}
