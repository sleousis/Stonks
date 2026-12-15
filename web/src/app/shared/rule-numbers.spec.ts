import { ruleNumbersText } from './rule-numbers';

describe('ruleNumbersText (REQ-EXEC-SAFE-15)', () => {
  it('names the limit and what the rule measured', () => {
    expect(ruleNumbersText({ limit: 0.1, observed: 0.1534 })).toBe('Limit 0.1, measured 0.1534');
    expect(ruleNumbersText({ limit: 500, observed: 600 })).toBe('Limit 500, measured 600');
  });

  it('says nothing without a number of its own', () => {
    expect(ruleNumbersText({ limit: null, observed: 3 })).toBeNull();
    // a yes or no rule keeps the quantities, which the line beside it says
    expect(
      ruleNumbersText({ limit: 0, observed: 7, original_quantity: 7, adjusted_quantity: 0 }),
    ).toBeNull();
  });
});
