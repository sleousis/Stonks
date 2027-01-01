import OPENAPI from '../../../../openapi.json';
import { REASON_MAX, REASON_MIN, reasonLongEnough } from './reason';

interface Text {
  minLength?: number;
  maxLength?: number;
}

/** The bodies whose reason a shared form asks for. */
const ASKED = [
  'BackfillReasonBody',
  'BackfillRetryBody',
  'BackfillStartBody',
  'ClearHaltRequest',
  'DeclineAccessRequest',
  'DeployCommandBody',
  'EngineControlRequest',
  'ManualOrderChange',
  'ManualOrderRequest',
  'OrderCancelRequest',
  'OrderOverrideRequest',
  'PlanConfirm',
  'PortfolioLimitsUpdate',
  'ResumeRequest',
  'RollbackBody',
  'RunNowRequest',
  'StatementFlagReviewRequest',
  'StopEngineBookRequest',
  'StrategyStopRequest',
  'SymbolChangeCreate',
  'SymbolChangeDelete',
  'SystemSettingChange',
  'SystemSettingReset',
  'TicketRejection',
  'TradingScopeUpdate',
] as const;

describe('the rule for a reason', () => {
  it.each(ASKED)('is never looser than the server for %s', (name) => {
    const { reason } = OPENAPI.components.schemas[name].properties as { reason: Text };
    expect(REASON_MIN).toBeGreaterThanOrEqual(reason.minLength ?? 0);
    expect(REASON_MAX).toBeLessThanOrEqual(reason.maxLength ?? Infinity);
  });

  it('counts what is left after the spaces around it', () => {
    expect(reasonLongEnough(' ok ')).toBe(false);
    expect(reasonLongEnough(' why ')).toBe(true);
    expect(reasonLongEnough('long enough', 20)).toBe(false);
  });
});
