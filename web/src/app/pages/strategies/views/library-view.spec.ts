import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import type { LibraryEntry, LibraryView as Library } from '../../../api/models';
import { provideApi } from '../../../api/provide-api';
import { SessionService } from '../../../core/auth/session.service';
import { nextRequest, tick } from '../../../../testing/http';
import { LEVELS, LibraryView, libraryStandfirst } from './library-view';

const URL = '/api/strategies/library';

function entry(id: string, extra: Partial<LibraryEntry> = {}): LibraryEntry {
  return {
    id,
    kind: 'strategy',
    name: id,
    summary: 'Buys what went up.',
    idea: 'Winners keep winning',
    family: 'trend',
    asset_classes: ['equity'],
    rhythm: 'daily',
    tickers: [],
    n_tickers: 0,
    author: 'member',
    status: 'shadow',
    level: 'idea',
    level_words: 'Idea only',
    days_on_paper: 0,
    fell_short_on: null,
    failed_tests: [],
    copying: 'rules',
    lab_strategy: null,
    unavailable: false,
    ...extra,
  };
}

/** As the server orders them. */
const ENTRIES = [
  entry('Calm holder', { level: 'paper', days_on_paper: 80, author: 'you' }),
  entry('Slipped', { level: 'lockbox', fell_short_on: '2026-10-05', status: 'active' }),
  entry('Coin rider', {
    level: 'tested',
    asset_classes: ['crypto'],
    rhythm: 'intraday',
    failed_tests: ['oos'],
    tickers: ['BTC-USD.CC'],
    n_tickers: 5,
  }),
  entry('Secret code', { copying: 'private_code', days_on_paper: 1 }),
  entry('hold_the_market', {
    kind: 'idea',
    name: 'Hold the market',
    author: 'stonks',
    status: null,
    family: 'benchmark',
    rhythm: 'once',
    copying: 'built_in',
    lab_strategy: 'buy_and_hold',
    tickers: ['SPY.US'],
    n_tickers: 1,
  }),
];

const LIBRARY = { entries: ENTRIES, levels: [], total: ENTRIES.length } satisfies Library;

describe('LibraryView (Strategies > Library)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<LibraryView>;
  let el: HTMLElement;
  let may = true;

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
  }

  async function open(answer: Library = LIBRARY): Promise<void> {
    fixture = TestBed.createComponent(LibraryView);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, URL)).flush(answer);
    await settle();
  }

  beforeEach(() => {
    may = true;
    TestBed.configureTestingModule({
      providers: [provideRouter([]), ...provideApi(), provideHttpClientTesting()],
    });
    vi.spyOn(TestBed.inject(SessionService), 'can').mockImplementation(() => may);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  const names = () => [...el.querySelectorAll('.name > :first-child')].map((n) => n.textContent);
  const row = (name: string) =>
    [...el.querySelectorAll<HTMLElement>('li')].find((li) => li.textContent?.includes(name))!;
  const pick = async (id: string, value: string) => {
    const select = el.querySelector<HTMLSelectElement>(`#library-${id}`)!;
    select.value = value;
    select.dispatchEvent(new Event('change'));
    await settle();
  };
  const type = async (text: string) => {
    const input = el.querySelector<HTMLInputElement>('#library-search')!;
    input.value = text;
    input.dispatchEvent(new Event('input'));
    await settle();
  };

  it('groups the entries by level, best first, and says what each level means', async () => {
    await open();
    expect([...el.querySelectorAll('h3')].map((h) => h.textContent)).toEqual([
      'Held up on paper',
      'Held up in its lockbox',
      'Tested on past years',
      'Idea only',
    ]);
    expect(names()).toEqual(ENTRIES.map((e) => e.name));
    expect(el.textContent).toContain('It was tested on past prices.');
    expect(el.textContent).toContain('A level is no promise of a profit.');
    expect(LEVELS.map((l) => l.id)).toEqual(['paper', 'lockbox', 'robust', 'tested', 'idea']);
  });

  it('offers no order and shows no return or Sharpe ratio (REQ-LEAD-LIB-3)', async () => {
    await open();
    expect(el.textContent).not.toMatch(/sharpe|sort|rank by/i);
    expect(el.textContent).not.toContain('%');
  });

  it('says since when a strategy falls short, and which tests failed (REQ-LEAD-LIB-4)', async () => {
    await open();
    expect(row('Slipped').textContent).toMatch(/Fell short of its test on .*2026/);
    expect(row('Calm holder').textContent).toContain('80 days on paper');
    expect(row('Secret code').textContent).toContain('1 day on paper');
    expect(row('Coin rider').textContent).toContain('Did not hold up: Out of sample');
  });

  it('searches names, tickers and ideas, and filters', async () => {
    await open();
    await type('spy.us');
    expect(names()).toEqual(['Hold the market']);
    await type('winners coin');
    expect(names()).toEqual(['Coin rider']);
    await type('');
    await pick('rhythm', 'intraday');
    expect(names()).toEqual(['Coin rider']);
    await pick('author', 'you');
    expect(names()).toEqual([]);
    el.querySelector<HTMLButtonElement>('app-empty-state button')!.click();
    await settle();
    expect(names().length).toBe(5);
    await pick('family', 'benchmark');
    expect(names()).toEqual(['Hold the market']);
    await pick('family', '');
    await pick('asset', 'crypto');
    expect(names()).toEqual(['Coin rider']);
    expect(el.querySelector('.more')?.textContent).toContain('1');
  });

  it('shows one level at a time, with counts that follow the search', async () => {
    await open();
    const pill = (word: string) =>
      [...el.querySelectorAll<HTMLButtonElement>('.filter-pill')].find((b) =>
        b.textContent?.includes(word),
      )!;
    expect(pill('Idea only').textContent).toContain('2');
    expect(pill('Passed the robustness tests').textContent).toContain('0');
    pill('Tested on past years').click();
    await settle();
    expect(names()).toEqual(['Coin rider']);
    expect(pill('Tested').getAttribute('aria-pressed')).toBe('true');
    expect(el.querySelector('.count-line')?.textContent).toContain('1 of 5 shown');
  });

  it('folds the ones that are almost the same under the first (REQ-LEAD-LIB-8)', async () => {
    const twin = (id: string, level: LibraryEntry['level']) =>
      entry(id, { level, almost_same_as: { strategy_id: 'Calm holder', reason: 'same_rules' } });
    await open({ ...LIBRARY, entries: [...ENTRIES, twin('Calm copy', 'idea')] });
    expect(names()).not.toContain('Calm copy');
    const lead = row('Calm holder');
    expect(lead.querySelector('summary')?.textContent).toContain('1 more is almost the same');
    expect(lead.querySelector('.twins')?.textContent).toContain('Calm copy');
    expect(el.querySelector('.count-line')?.textContent).toContain('6 of 6 shown');
    await type('calm copy');
    expect(names()).toEqual(['Calm copy']);
    expect(row('Calm copy').textContent).toContain('Almost the same as Calm holder');
  });

  it('names the newer version of an entry (REQ-LEAD-LIB-7)', async () => {
    const old = entry('Calm holder one', { newer_version: 'Calm holder' });
    await open({ ...LIBRARY, entries: [...ENTRIES, old] });
    expect(row('Calm holder one').textContent).toContain('It has a newer version');
    expect(row('Calm holder').textContent).not.toContain('It has a newer version');
  });

  it('says how often a test told the truth, with no share below ten (REQ-LEAD-LIB-9)', async () => {
    await open({
      ...LIBRARY,
      track_record: { finished: 4, held_up: null, shown: false, min_shown: 10 },
    });
    expect(el.querySelector('.intro')?.textContent).toContain(
      'once 10 have finished their paper period. So far: 4.',
    );
    fixture.destroy();
    await open({
      ...LIBRARY,
      track_record: { finished: 12, held_up: 7, shown: true, min_shown: 10 },
    });
    expect(el.querySelector('.intro')?.textContent).toContain('7 of 12 strategies');
  });

  it('copies rules into a draft in one action and opens it (REQ-LEAD-LIB-6)', async () => {
    await open();
    const go = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    row('Coin rider').querySelector<HTMLButtonElement>('button')!.click();
    const req = await nextRequest(http, '/api/studio/drafts/from-strategy/Coin%20rider', 'POST');
    req.flush({ id: 'drf_1', name: 'Copy of Coin rider' });
    await settle();
    expect(go).toHaveBeenCalledWith(['/studio', 'drf_1']);
  });

  it('says a code strategy is private in place of the button', async () => {
    await open();
    expect(row('Secret code').querySelector('button, a.btn')).toBeNull();
    expect(row('Secret code').textContent).toContain('Its code is private');
  });

  it('takes a built-in idea to the lab with its names', async () => {
    await open();
    const link = row('Hold the market').querySelector('a.btn')!;
    expect(link.getAttribute('href')).toBe('/lab?strategy=buy_and_hold&tickers=SPY.US');
  });

  it('gives a viewer the reason and no button', async () => {
    may = false;
    await open();
    expect(el.querySelector('li button, li a.btn')).toBeNull();
    expect(el.querySelector('app-permission-note')).not.toBeNull();
  });

  it('marks an entry that could not be read', async () => {
    await open({ ...LIBRARY, entries: [entry('Broken', { unavailable: true })] });
    expect(row('Broken').textContent).toContain('It could not be read');
  });

  it('offers a retry when the library never loaded', async () => {
    fixture = TestBed.createComponent(LibraryView);
    el = fixture.nativeElement;
    fixture.detectChanges();
    (await nextRequest(http, URL)).flush(
      { title: 'x', status: 503 },
      { status: 503, statusText: 'x' },
    );
    await settle();
    el.querySelector<HTMLButtonElement>('app-error-state button')!.click();
    (await nextRequest(http, URL)).flush(LIBRARY);
    await settle();
    expect(names().length).toBe(5);
  });

  it('builds its standfirst from the library', () => {
    expect(libraryStandfirst(LIBRARY)).toBe('2 of 5 passed the robustness tests.');
    expect(libraryStandfirst({ entries: ENTRIES.slice(2) })).toContain('None has passed');
  });
});
