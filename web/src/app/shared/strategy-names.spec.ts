import { rowStrategyName, strategyDisplayName, strategyKindName } from './strategy-names';

describe('strategyDisplayName (UX-27)', () => {
  it('prefers the draft name', () => {
    expect(strategyDisplayName('my_breakout_1a2b3c4d', { draftName: 'My breakout' })).toBe(
      'My breakout',
    );
  });

  it("shows a starter strategy's own title", () => {
    const starter = { title: 'Buy and hold the market', summary: 'Holds one ticker.' };
    expect(strategyDisplayName('starter_buy_and_hold', { starter })).toBe(
      'Buy and hold the market',
    );
    expect(strategyDisplayName('starter_buy_and_hold', { starter: null })).toBe(
      'Starter buy and hold',
    );
  });

  it("shows the API's strategy_name as the title", () => {
    expect(strategyDisplayName('starter_trend', { name: 'Starter: trend following' })).toBe(
      'Starter: trend following',
    );
    expect(strategyDisplayName('momentum_0a1b2c3d', { name: null })).toBe('Momentum 0a1b');
  });

  it('names a row from its strategy_id and strategy_name', () => {
    expect(rowStrategyName({ strategy_id: 'starter_trend', strategy_name: 'Starter: trend' })).toBe(
      'Starter: trend',
    );
    expect(rowStrategyName({ strategy_id: 'momentum_0a1b2c3d', strategy_name: null })).toBe(
      'Momentum 0a1b',
    );
    expect(rowStrategyName({ strategy_id: null, strategy_name: null })).toBeNull();
  });

  it('turns a registered id into a name with a short suffix', () => {
    expect(strategyDisplayName('stocks_on_the_move_3fa9c21b')).toBe('Stocks on the move 3fa9');
    expect(strategyDisplayName('momentum_0a1b2c3d')).toBe('Momentum 0a1b');
  });

  it('turns any snake_case id into words (NB-03)', () => {
    expect(strategyDisplayName('etf_trend')).toBe('ETF trend');
    expect(strategyDisplayName('stock_momentum')).toBe('Stock momentum');
    expect(strategyDisplayName('starter_trend')).toBe('Starter trend');
    expect(strategyDisplayName('rsi_mean_reversion_1a2b3c4d')).toBe('RSI mean reversion 1a2b');
  });

  it('drops the hex suffix when the draft name is known', () => {
    expect(
      strategyDisplayName('admin_trend_rule_e3001234', { draftName: 'Admin trend rule' }),
    ).toBe('Admin trend rule');
  });

  it('keeps an id that is not snake_case', () => {
    expect(strategyDisplayName('momentum-v3')).toBe('momentum-v3');
    expect(strategyDisplayName('')).toBe('');
  });

  it('reads a ticker inside a snake_case id in capitals', () => {
    expect(strategyDisplayName('bah_btc-usd')).toBe('Bah BTC-USD');
    expect(strategyDisplayName('bah_btc-usd_0a1b2c3d')).toBe('Bah BTC-USD 0a1b');
  });
});

describe('strategyKindName', () => {
  it('turns a class path into a readable name', () => {
    expect(strategyKindName('stonks.strategies.momentum.MomentumStrategy')).toBe(
      'Momentum strategy',
    );
    expect(strategyKindName('BuyAndHold')).toBe('Buy and hold');
    expect(strategyKindName('x.RSIMeanReversion')).toBe('RSI mean reversion');
    // The registry stores entry-point paths: module, a colon, then the class.
    expect(strategyKindName('stonks.strategies.examples.buy_and_hold:BuyAndHold')).toBe(
      'Buy and hold',
    );
    // A built-in class reads by the title the lab uses, never its class words.
    expect(strategyKindName('stonks.strategies.examples.rsi2_reversion:Rsi2Reversion')).toBe(
      'Short dip buying',
    );
    expect(strategyKindName('acme.plugin:Thing', 'Weekend effect')).toBe('Weekend effect');
    expect(strategyKindName('x.TSMOM')).toBe('TSMOM');
  });
});
