import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { ReturnLineView, ReturnLinesView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, page, tick } from '../../../testing/http';
import { CompareWith, compareLines, compareStorageKey, missingWords } from './compare-with';

const LINE: ReturnLineView = {
  kind: 'strategy',
  id: 'mom',
  name: 'Momentum',
  total_return: 0.1,
  points: [
    { day: '2026-03-02', growth: 1 },
    { day: '2026-03-20', growth: 1.1 },
  ],
};
const KEY = compareStorageKey('none');

describe('compareLines', () => {
  it('draws returns in percent, or the same money from the same start', () => {
    expect(compareLines([LINE])[0].points.at(-1)!.value).toBeCloseTo(0.1);
    const [money] = compareLines([LINE], { start: 5000, currency: 'EUR' });
    expect(money).toMatchObject({ format: 'money', currency: 'EUR' });
    expect(money.points.at(-1)!.value).toBeCloseTo(5500);
  });

  it('tells four lines apart by colour and dash, and never borrows brass', () => {
    const lines = compareLines([LINE, LINE, LINE, LINE]);
    expect(new Set(lines.map((l) => `${l.color}${l.dashed}`)).size).toBe(4);
    expect(lines.some((l) => l.color === 'brass')).toBe(false);
  });
});

describe('missingWords', () => {
  it('says why a line is not drawn', () => {
    const late = {
      kind: 'ticker',
      id: 'NEW.US',
      name: 'New Corp',
      first_day: '2026-03-10',
    } as const;
    expect(missingWords({ ...late, reason: 'starts_later' })).toContain('New Corp starts on');
    expect(missingWords({ ...late, reason: 'unknown' })).toContain('not there any more');
  });
});

describe('CompareWith', () => {
  let fixture: ComponentFixture<CompareWith>;
  let http: HttpTestingController;
  let sent: (readonly ReturnLineView[])[];

  beforeEach(() => {
    localStorage.removeItem(KEY);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    sent = [];
  });
  afterEach(() => localStorage.removeItem(KEY));

  function render(): HTMLElement {
    fixture = TestBed.createComponent(CompareWith);
    fixture.componentRef.setInput('start', '2026-03-02');
    fixture.componentRef.setInput('end', '2026-03-20');
    fixture.componentRef.setInput('own', 'mine');
    fixture.componentInstance.linesChange.subscribe((lines) => sent.push(lines));
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
    await tick();
    fixture.detectChanges();
  }

  const strategies = page([
    { id: 'mine', name: 'Mine' },
    { id: 'mom', name: 'Momentum' },
  ]);
  const answer: ReturnLinesView = {
    start: '2026-03-02',
    end: '2026-03-20',
    lines: [LINE],
    missing: [],
  };

  it('asks for nothing until something is chosen', async () => {
    const el = render();
    await settle();
    http.expectNone((r) => r.url.includes('/api/charts/returns'));
    expect(el.querySelector('.results')).toBeNull();
  });

  it('adds a strategy, sends its line and remembers it for the person', async () => {
    const el = render();
    const details = el.querySelector('details')!;
    details.open = true;
    details.dispatchEvent(new Event('toggle'));
    fixture.detectChanges();
    (await nextRequest(http, '/api/strategies')).flush(strategies);
    await settle();
    const select = el.querySelector('select')!;
    // the chart's own strategy is on it already
    expect([...select.options].map((o) => o.value)).toEqual(['', 'mom']);
    select.value = 'mom';
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const asked = await nextRequest(http, '/api/charts/returns');
    expect(asked.request.urlWithParams).toContain('strategies=mom');
    asked.flush(answer);
    await settle();
    expect(sent.at(-1)).toEqual([LINE]);
    expect(JSON.parse(localStorage.getItem(KEY)!)).toEqual([{ kind: 'strategy', id: 'mom' }]);
    expect(el.querySelector('.results')!.textContent).toContain('+10.00%');
  });

  it('starts with the remembered choice, names a missing one and forgets a removed one', async () => {
    localStorage.setItem(
      KEY,
      JSON.stringify([
        { kind: 'ticker', id: 'NEW.US' },
        { kind: 'nonsense', id: 'x' },
      ]),
    );
    const el = render();
    (await nextRequest(http, '/api/charts/returns')).flush({
      ...answer,
      lines: [],
      missing: [
        {
          kind: 'ticker',
          id: 'NEW.US',
          name: 'New Corp',
          reason: 'starts_later',
          first_day: '2026-03-10',
        },
      ],
    });
    await settle();
    expect(el.querySelector('.missing')!.textContent).toContain('New Corp');
    expect(sent.at(-1)).toEqual([]);
  });
});
