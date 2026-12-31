import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { nextRequest, tick } from '../../../testing/http';
import type { ConnectionView, ExchangeStateView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { connection, exchangeState } from './connections.fixtures';
import { ExchangePanel } from './exchange-panel';
import { exchangeChecks, exchangeStop } from './exchange-view';

const states = (s: ExchangeStateView) => exchangeChecks(s, 'Kraken').map((c) => c.state);

describe('crypto exchange checks in words', () => {
  it('passes a key that cannot withdraw at a listed company', () => {
    expect(states(exchangeState())).toEqual(['passed', 'passed']);
    expect(exchangeStop(exchangeState())).toBeNull();
  });

  it('names what to take off a key that can withdraw', () => {
    const s = exchangeState({
      key_outcome: 'withdraw',
      remove: ['Funds permissions: Withdraw'],
      stopped: 'all',
    });
    expect(states(s)[0]).toBe('failed');
    expect(exchangeChecks(s, 'Kraken')[0].detail).toBe(
      'Take this off the key at Kraken: Funds permissions: Withdraw.',
    );
    expect(exchangeStop(s)).toContain('no new orders');
    // No answer later never turns the failed check into an open question.
    expect(states({ ...s, key_outcome: 'unanswered' })[0]).toBe('failed');
  });

  it('keeps sells open when the company left the list', () => {
    const s = exchangeState({ register_outcome: 'left', stopped: 'buys' });
    expect(states(s)).toEqual(['passed', 'failed']);
    expect(exchangeStop(s)).toBe('Stonks sends no new buys here. Sells still go out.');
  });

  it('says when nobody answered or nothing was read yet', () => {
    const none = exchangeState({ key_outcome: null, register_outcome: null });
    expect(states(none)).toEqual(['not_run', 'not_run']);
    const quiet = exchangeState({ key_outcome: 'unanswered', register_outcome: 'unread' });
    expect(exchangeChecks(quiet, 'Kraken').map((c) => c.label)).toEqual(['No answer', 'No answer']);
  });
});

describe('ExchangePanel', () => {
  let fixture: ComponentFixture<ExchangePanel>;
  let http: HttpTestingController;
  let el: HTMLElement;
  let confirm: ReturnType<typeof vi.spyOn>;
  let changed: ConnectionView[];

  function render(state: ExchangeStateView): void {
    TestBed.configureTestingModule({ providers: [...provideApi(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    const session = TestBed.inject(SessionService);
    vi.spyOn(session, 'can').mockReturnValue(true);
    vi.spyOn(session, 'whyNot').mockReturnValue(null);
    confirm = vi.spyOn(TestBed.inject(ConfirmService), 'confirm').mockResolvedValue(true);
    changed = [];
    fixture = TestBed.createComponent(ExchangePanel);
    fixture.componentRef.setInput('connectionId', 'con_1');
    fixture.componentRef.setInput('name', 'Kraken');
    fixture.componentRef.setInput('exchange', state);
    fixture.componentInstance.changed.subscribe((c) => changed.push(c));
    el = fixture.nativeElement;
    fixture.detectChanges();
  }

  function button(text: string): HTMLButtonElement | undefined {
    return [...el.querySelectorAll('button')].find((b) => b.textContent!.trim() === text);
  }

  afterEach(() => http.verify());

  it('asks the exchange again and passes the new state on', async () => {
    render(exchangeState({ key_outcome: 'withdraw', stopped: 'all' }));
    expect(el.querySelector('[role="alert"]')!.textContent).toContain('no new orders');
    expect(button('Confirm that withdrawal is off')).toBeUndefined();
    button('Check again')!.click();
    const now = connection({ provider: 'kraken', exchange: exchangeState() });
    (await nextRequest(http, '/api/connections/con_1/key-check', 'POST')).flush(now);
    await tick();
    expect(changed).toEqual([now]);
  });

  it('takes the written word when the exchange cannot be asked', async () => {
    render(
      exchangeState({ key_outcome: 'undocumented', needs_confirmation: true, stopped: 'all' }),
    );
    button('Confirm that withdrawal is off')!.click();
    const req = await nextRequest(http, '/api/connections/con_1/withdrawal-off', 'POST');
    expect(req.request.body).toEqual({ statement: 'WITHDRAWAL IS OFF' });
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ typedConfirmation: 'WITHDRAWAL IS OFF' }),
    );
    req.flush(connection({ provider: 'kraken', exchange: exchangeState() }));
    await tick();
    expect(changed.length).toBe(1);
  });
});
