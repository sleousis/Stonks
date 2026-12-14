import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { RealMoneyPathView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { LivePathCard, pathLink, pathTitle, pathTone } from './live-path-card';

const PATH: RealMoneyPathView = {
  portfolio_id: 'pf_b',
  stage: 'sim_paper',
  next_key: 'paper_days',
  ready: false,
  items: [
    {
      key: 'paper_days',
      title: 'Paper days',
      state: 'todo',
      detail: 'Paper days: 7 of 20.',
      action: 'Keep the follow on Paper. Stonks counts each session.',
      place: 'follows',
      value: 7,
      required: 20,
    },
    {
      key: 'broker',
      title: 'Broker connected',
      state: 'done',
      detail: 'The portfolio trades at a broker.',
      action: null,
      place: null,
    },
    {
      key: 'kill_switch_drill',
      title: 'Stop trading drill',
      state: 'waiting',
      detail: 'No passing Stop trading drill yet.',
      action: 'Your admin runs the Stop trading drill (stonks halts drill).',
      place: 'admin',
    },
    {
      key: 'stage_live_small',
      title: 'Real money stage (small)',
      state: 'later',
      detail: 'Comes after: Broker paper stage.',
      action: null,
      place: null,
    },
  ],
};

describe('path helpers', () => {
  it('maps each place to a console route, and an admin step to none', () => {
    expect(pathLink('follows', 'pf_b')).toEqual({ path: '/' });
    expect(pathLink('stage', 'pf_b')).toEqual({
      path: '/going-live',
      fragment: 'stage',
      query: { portfolio: 'pf_b' },
    });
    expect(pathLink('admin', 'pf_b')).toBeNull();
    expect(pathLink(null, 'pf_b')).toBeNull();
  });

  it('names a gate in console words, and an unknown one by the server title', () => {
    expect(pathTitle({ key: 'kill_switch_drill', title: 'Stop trading drill' })).toBe(
      'Stop trading tested',
    );
    expect(pathTitle({ key: 'new_gate', title: 'A new gate' })).toBe('A new gate');
  });

  it('gives each state its tone', () => {
    expect(pathTone('done')).toBe('positive');
    expect(pathTone('todo')).toBe('warn');
    expect(pathTone('later')).toBe('neutral');
  });
});

describe('LivePathCard', () => {
  let fixture: ComponentFixture<LivePathCard>;
  let http: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  async function render(view: RealMoneyPathView): Promise<HTMLElement> {
    fixture = TestBed.createComponent(LivePathCard);
    fixture.componentRef.setInput('portfolioId', 'pf_b');
    fixture.detectChanges();
    (await nextRequest(http, '/api/portfolios/pf_b/live/path')).flush(view);
    await tick();
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('lists every gate in order with its state and the action that clears it', async () => {
    const el = await render(PATH);
    const items = [...el.querySelectorAll('ol.gates > li')];
    expect(items.map((li) => li.getAttribute('data-testid'))).toEqual([
      'gate-paper_days',
      'gate-broker',
      'gate-kill_switch_drill',
      'gate-stage_live_small',
    ]);
    const first = items[0];
    expect(first.getAttribute('aria-current')).toBe('step');
    expect(first.textContent).toContain('7 of 20');
    expect(first.querySelector('a')!.getAttribute('href')).toBe('/');
    expect(items[1].querySelector('.action')).toBeNull();
    // An admin acts on the drill: the action is said, not linked.
    expect(items[2].textContent).toContain('Waiting for your admin');
    expect(items[2].querySelector('a')).toBeNull();
    expect(items[3].getAttribute('data-state')).toBe('later');
    expect(el.querySelector('.panel-head')!.textContent).toContain('1 of 4 passed');
  });

  it('says so when every gate is passed', async () => {
    const done = PATH.items.map((i) => ({ ...i, state: 'done' as const, action: null }));
    const el = await render({ ...PATH, ready: true, next_key: null, items: done });
    expect(el.querySelector('.panel-head')!.textContent).toContain('Every gate passed');
    expect(el.querySelector('[aria-current]')).toBeNull();
  });
});
