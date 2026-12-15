import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { AuditEntryView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { TRADER } from '../../../testing/auth-fixtures';
import { nextRequest, tick } from '../../../testing/http';
import { ChangeHistory } from './change-history';
import { changeDetails, changeLabel, changeWhat } from './change-words';

function entry(over: Partial<AuditEntryView> = {}): AuditEntryView {
  return {
    id: 1,
    created_at: '2026-04-01T20:00:00Z',
    actor: `user:${TRADER.user_id}`,
    actor_name: 'Tess',
    action: 'portfolio.rename',
    target_kind: 'portfolio',
    target_id: 'pf_1',
    target_name: 'Core',
    portfolio_id: 'pf_1',
    portfolio_name: 'Core',
    ip: null,
    credential_kind: 'session',
    credential_id: null,
    details: '{"from": "Growth", "to": "Core"}',
    ...over,
  };
}

describe('ChangeHistory (REQ-UX-AUDIT-1)', () => {
  let fixture: ComponentFixture<ChangeHistory>;
  let http: HttpTestingController;

  beforeEach(async () => {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    const loading = session.load();
    (await nextRequest(http, '/api/auth/me')).flush(TRADER);
    await loading;
    fixture = TestBed.createComponent(ChangeHistory);
    fixture.componentRef.setInput('portfolioId', 'pf_1');
    fixture.detectChanges();
  });

  afterEach(() => http.verify());

  async function answer(items: AuditEntryView[], total = items.length) {
    const req = await nextRequest(http, '/api/audit/portfolios/pf_1');
    req.flush({ items, total, limit: 20, offset: 0 });
    await tick();
    fixture.detectChanges();
    return req;
  }

  it('says what changed, who did it, when and why, newest first', async () => {
    await answer([
      entry({
        id: 3,
        actor: 'user:usr_other',
        actor_name: null,
        action: 'live.stage_promoted',
        details: '{"from_stage": "broker_paper", "to_stage": "live_small", "reason": "20 days"}',
      }),
      entry({
        id: 2,
        actor: 'service:system',
        actor_name: null,
        action: 'subscription.create',
        target_kind: 'subscription',
        target_name: 'Momentum',
        details: '{"mode": "paper", "reason": "default_book"}',
      }),
      entry(),
    ]);
    const rows = [...fixture.nativeElement.querySelectorAll('li')].map((li: HTMLElement) =>
      // Each part is its own element: read them with a space between.
      [...li.querySelectorAll('time, strong, span, .why, .who')]
        .map((part) => part.textContent!.trim())
        .join(' '),
    );
    expect(rows[0]).toContain('Moved up a live stage');
    expect(rows[0]).toContain('broker paper to live small');
    expect(rows[0]).toContain('20 days');
    expect(rows[0]).toContain('By Another person');
    expect(rows[1]).toContain('Strategy followed Momentum');
    expect(rows[1]).toContain('This portfolio follows every strategy that goes active.');
    expect(rows[1]).toContain('By Stonks');
    expect(rows[2]).toContain('Portfolio renamed Growth to Core');
    expect(rows[2]).toContain('No reason given.');
    expect(rows[2]).toContain('By You');
    // Never a raw id.
    expect(fixture.nativeElement.textContent).not.toContain('usr_');
  });

  it('pages back through older changes', async () => {
    await answer([entry()], 25);
    const older = [...fixture.nativeElement.querySelectorAll('button')].find(
      (b: HTMLElement) => b.textContent!.trim() === 'Older',
    ) as HTMLButtonElement;
    older.click();
    fixture.detectChanges();
    const req = await answer([entry({ id: 9 })], 25);
    expect(req.request.urlWithParams).toContain('offset=20');
  });

  it('says so when nothing changed yet', async () => {
    await answer([]);
    expect(fixture.nativeElement.textContent).toContain('No changes yet');
  });
});

describe('change words', () => {
  it('reads an action with no words as plain text, and bad details as none', () => {
    expect(changeLabel('new_thing.made')).toBe('New thing made');
    expect(changeDetails({ details: 'not json' })).toEqual({});
  });

  it('names the order a change was about', () => {
    expect(changeWhat({ ticker: 'AAPL.US', side: 'sell', quantity: 10 })).toBe('Sell 10 AAPL.US');
    expect(changeWhat({ old: {}, new: {} })).toBe('');
  });
});
