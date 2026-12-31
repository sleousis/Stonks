import { signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { MarketService } from '../../../api/market.service';
import type { InstrumentView, WatchlistView } from '../../../api/models';
import { SearchService } from '../../../api/search.service';
import { UniversesService } from '../../../api/universes.service';
import { WatchlistsService } from '../../../api/watchlists.service';
import { SessionService } from '../../../core/auth/session.service';
import { JobsService } from '../../../core/jobs/jobs.service';
import { WatchlistContextService } from '../../../core/watchlists/watchlist-context.service';
import { tick } from '../../../../testing/http';
import { CHIP_LIMIT, SUGGEST_DEBOUNCE_MS, TickerInput } from './ticker-input';

/** A tiny lake: what the ranked search would return for a query. */
const LAKE: InstrumentView[] = [
  inst('AAPL.US', 'Apple Inc', 'US'),
  inst('AAPL.MX', 'Apple Inc', 'MX'),
  inst('MSFT.US', 'Microsoft Corp', 'US'),
  inst('NVDA.US', 'NVIDIA Corp', 'US'),
  inst('OLD.US', 'Old Corp', 'US', true),
];

function inst(id: string, name: string, exchange: string, delisted = false): InstrumentView {
  return {
    id,
    name,
    exchange,
    is_delisted: delisted,
    asset_class: 'equity',
    currency: 'USD',
    industry: null,
    sector: null,
  };
}

/** Ranked like the server: exact id, exact code, id prefix, name prefix, substring. */
function rank(q: string): InstrumentView[] {
  const u = q.toUpperCase();
  const score = (i: InstrumentView) =>
    i.id === u
      ? 0
      : i.id.split('.')[0] === u
        ? 1
        : i.id.startsWith(u)
          ? 2
          : (i.name ?? '').toUpperCase().startsWith(u)
            ? 3
            : i.id.includes(u) || (i.name ?? '').toUpperCase().includes(u)
              ? 4
              : 9;
  return LAKE.filter((i) => score(i) < 9).sort((a, b) => score(a) - score(b));
}

function watchlist(
  id: string,
  name: string,
  tickers: string[],
  created = '2026-01-01',
): WatchlistView {
  return { id, name, tickers, created_at: created, updated_at: created };
}

interface Setup {
  fixture: ComponentFixture<TickerInput>;
  el: HTMLElement;
  input: HTMLInputElement;
  changes: string[][];
  unresolved: string[][];
  search: { instruments: ReturnType<typeof vi.fn> };
  watchlists: { create: ReturnType<typeof vi.fn>; update: ReturnType<typeof vi.fn> };
  market: Record<'indices' | 'indexMembers' | 'fetchIndex', ReturnType<typeof vi.fn>>;
  track: ReturnType<typeof vi.fn>;
  universes: { list: ReturnType<typeof vi.fn>; members: ReturnType<typeof vi.fn> };
  lists: ReturnType<typeof signal<WatchlistView[]>>;
  loadLists: ReturnType<typeof vi.fn>;
}

async function setup(
  inputs: Record<string, unknown> = {},
  opts: { can?: (p: string) => boolean; lists?: WatchlistView[] } = {},
): Promise<Setup> {
  const search = {
    instruments: vi.fn(async (q: string, limit: number) => {
      const items = rank(q).slice(0, limit);
      return { items, total: items.length, limit, offset: 0 };
    }),
  };
  const watchlists = {
    create: vi.fn(async (body: { name: string; tickers: string[] }) =>
      watchlist('wl_new', body.name, body.tickers),
    ),
    update: vi.fn(async (id: string, body: { tickers: string[] }) =>
      watchlist(id, 'x', body.tickers),
    ),
  };
  const market = {
    indices: vi.fn(async () => [
      {
        id: 'ftse100',
        name: 'FTSE 100',
        source: 'eodhd',
        members: null,
        as_of: null,
        stored: false,
      },
      {
        id: 'sp500',
        name: 'S&P 500',
        source: 'stored',
        members: 3,
        as_of: '2026-12-05',
        stored: true,
      },
    ]),
    fetchIndex: vi.fn(async () => ({ id: 'j1', kind: 'index_fetch', status: 'queued' })),
    indexMembers: vi.fn(async (id: string) => ({
      index_id: id,
      name: 'S&P 500',
      as_of: '2026-12-05',
      tickers: ['AAPL.US', 'MSFT.US', 'NVDA.US'],
      source: 'stored',
    })),
  };
  const universes = {
    list: vi.fn(async () => [
      { id: 'u_tech', name: 'Tech', kind: 'list', member_count: 2, spec: {} },
    ]),
    members: vi.fn(async () => ({
      universe_id: 'u_tech',
      as_of: '2026-12-05',
      count: 2,
      tickers: ['MSFT.US', 'GOOGL.US'],
    })),
  };
  const track = vi.fn();
  const lists = signal<WatchlistView[]>(opts.lists ?? []);
  const loadLists = vi.fn(async () => undefined);
  const can = opts.can ?? (() => true);

  TestBed.configureTestingModule({
    providers: [
      provideRouter([]),
      { provide: SearchService, useValue: search },
      { provide: WatchlistsService, useValue: watchlists },
      { provide: MarketService, useValue: market },
      { provide: JobsService, useValue: { track } },
      { provide: UniversesService, useValue: universes },
      {
        provide: SessionService,
        useValue: {
          can,
          me: () => null,
          whyNot: (p: string) => (can(p) ? null : 'Traders and admins only.'),
        },
      },
      {
        provide: WatchlistContextService,
        useValue: { lists, state: signal('ready'), load: loadLists },
      },
    ],
  });
  const fixture = TestBed.createComponent(TickerInput);
  for (const [k, v] of Object.entries({ idPrefix: 't', ...inputs }))
    fixture.componentRef.setInput(k, v);
  const changes: string[][] = [];
  const unresolved: string[][] = [];
  fixture.componentInstance.tickersChange.subscribe((v) => {
    changes.push(v);
    fixture.componentRef.setInput('tickers', v);
  });
  fixture.componentInstance.unresolvedChange.subscribe((v) => unresolved.push(v));
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  return {
    fixture,
    el,
    input: el.querySelector('input[role="combobox"]')!,
    changes,
    unresolved,
    search,
    watchlists,
    market,
    track,
    universes,
    lists,
    loadLists,
  };
}

async function settle(s: Setup, ms = 0) {
  await tick(ms);
  await tick();
  s.fixture.detectChanges();
  await s.fixture.whenStable();
  s.fixture.detectChanges();
}

async function type(s: Setup, text: string) {
  s.input.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
  s.input.value = text;
  s.input.dispatchEvent(new Event('input'));
  s.fixture.detectChanges();
  await settle(s, SUGGEST_DEBOUNCE_MS + 5);
}

function key(s: Setup, k: string) {
  const ev = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true });
  s.input.dispatchEvent(ev);
  s.fixture.detectChanges();
  return ev;
}

function paste(s: Setup, text: string) {
  const ev = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent;
  Object.defineProperty(ev, 'clipboardData', { value: { getData: () => text } });
  s.input.dispatchEvent(ev);
  return ev;
}

const options = (el: HTMLElement) =>
  [...el.querySelectorAll('[role="option"]')].map((o) =>
    o.querySelector('.ti-opt-id')!.textContent!.trim(),
  );
const chips = (el: HTMLElement) =>
  [...el.querySelectorAll('.ti-chip:not(.ti-chip-unknown) .ti-chip-id')].map((c) =>
    c.textContent!.trim(),
  );
const notice = (el: HTMLElement) =>
  el.querySelector('.ti-notice')!.textContent!.replace(/\s+/g, ' ').trim();
const button = (el: HTMLElement, text: string) =>
  [...el.querySelectorAll('button')].find((b) =>
    b.textContent!.trim().startsWith(text),
  ) as HTMLButtonElement;

describe('TickerInput', () => {
  afterEach(() => TestBed.resetTestingModule());

  it('keeps the placeholder short and says the rest under the field', async () => {
    const s = await setup();
    const input = s.el.querySelector<HTMLInputElement>('input.ti-input')!;
    expect(input.placeholder).toBe('Ticker or name');
    const hint = s.el.querySelector('p.hint')!;
    expect(hint.textContent).toContain('You can also paste a list.');
    expect(input.getAttribute('aria-describedby')).toContain(hint.id);
  });

  it('leaves the words of the page under the field, and one ticker has no list', async () => {
    const own = await setup({ hint: 'US listings only.' });
    expect(own.el.querySelector('p.hint')!.textContent).toContain('US listings only.');
    TestBed.resetTestingModule();
    const one = await setup({ single: true });
    expect(one.el.querySelector('p.hint')).toBeNull();
  });

  it('labels a combobox tied to its listbox', async () => {
    const s = await setup({ label: 'Universe tickers' });
    const label = s.el.querySelector('label')!;
    expect(label.textContent!.trim()).toBe('Universe tickers');
    expect(label.getAttribute('for')).toBe(s.input.id);
    expect(s.input.getAttribute('aria-controls')).toBe(s.el.querySelector('[role="listbox"]')!.id);
    expect(s.input.getAttribute('aria-expanded')).toBe('false');
  });

  it('shows ranked suggestions after a short pause, with id, name and exchange', async () => {
    const s = await setup({ assetClass: 'equity' });
    await type(s, 'aapl');
    expect(s.search.instruments).toHaveBeenCalledWith('aapl', 8, 'equity');
    expect(options(s.el)).toEqual(['AAPL.US', 'AAPL.MX']);
    const first = s.el.querySelector('[role="option"]')!;
    expect(first.textContent).toContain('Apple Inc');
    expect(first.textContent).toContain('US');
    expect(s.input.getAttribute('aria-expanded')).toBe('true');
    expect(s.input.getAttribute('aria-activedescendant')).toBe(first.id);
  });

  it('marks delisted suggestions', async () => {
    const s = await setup();
    await type(s, 'old');
    expect(s.el.querySelector('[role="option"]')!.textContent).toContain('Delisted');
  });

  it('moves through suggestions with the arrows and adds the active one with Enter', async () => {
    const s = await setup();
    await type(s, 'aapl');
    key(s, 'ArrowDown');
    expect(s.el.querySelectorAll('[role="option"]')[1].getAttribute('aria-selected')).toBe('true');
    key(s, 'ArrowDown'); // wraps
    key(s, 'ArrowUp'); // wraps back to the last
    key(s, 'Enter');
    await settle(s);
    expect(s.changes.at(-1)).toEqual(['AAPL.MX']);
    expect(s.input.value).toBe('');
    expect(s.input.getAttribute('aria-expanded')).toBe('false');
  });

  it('closes the list with Escape and keeps the text', async () => {
    const s = await setup();
    await type(s, 'ms');
    expect(options(s.el).length).toBeGreaterThan(0);
    const ev = key(s, 'Escape');
    expect(ev.defaultPrevented).toBe(true);
    expect(s.input.getAttribute('aria-expanded')).toBe('false');
    expect(s.input.value).toBe('ms');
  });

  it('adds a suggestion on click and says when one is already in', async () => {
    const s = await setup({ tickers: ['MSFT.US'] });
    await type(s, 'msft');
    expect(s.el.querySelector('[role="option"]')!.textContent).toContain('Added');
    (s.el.querySelector('[role="option"]') as HTMLElement).click();
    await settle(s);
    expect(s.changes).toEqual([]);
    expect(notice(s.el)).toBe('Nothing new added, 1 already in the list.');
  });

  it('removes the last chip with Backspace in an empty field', async () => {
    const s = await setup({ tickers: ['AAPL.US', 'MSFT.US'] });
    key(s, 'Backspace');
    expect(s.changes.at(-1)).toEqual(['AAPL.US']);
  });

  it('removes one chip with its button', async () => {
    const s = await setup({ tickers: ['AAPL.US', 'MSFT.US'] });
    (s.el.querySelector('[aria-label="Remove AAPL.US"]') as HTMLButtonElement).click();
    expect(s.changes.at(-1)).toEqual(['MSFT.US']);
  });

  it('resolves a pasted list, bare codes to the top exact-code match, and dedupes', async () => {
    const s = await setup({ tickers: ['NVDA.US'] });
    const ev = paste(s, 'aapl, MSFT.US;nvda.us\nmsft');
    expect(ev.defaultPrevented).toBe(true);
    await settle(s, 5);
    expect(s.changes.at(-1)).toEqual(['NVDA.US', 'AAPL.US', 'MSFT.US']);
    expect(notice(s.el)).toBe('Added 2, 2 already in the list.');
  });

  it('flags codes that match nothing as removable chips, never dropping them', async () => {
    const s = await setup();
    paste(s, 'aapl zzzz appl');
    await settle(s, 5);
    expect(s.changes.at(-1)).toEqual(['AAPL.US']);
    const flagged = [...s.el.querySelectorAll('.ti-chip-unknown .ti-chip-id')].map((c) =>
      c.textContent!.trim(),
    );
    expect(flagged).toEqual(['ZZZZ', 'APPL']);
    expect(s.unresolved.at(-1)).toEqual(['ZZZZ', 'APPL']);
    expect(s.el.querySelector('.ti-unknown-note')!.textContent).toContain('2 codes');
    (s.el.querySelector('[aria-label="Remove ZZZZ, not found"]') as HTMLButtonElement).click();
    s.fixture.detectChanges();
    expect(s.unresolved.at(-1)).toEqual(['APPL']);
  });

  it('commits typed tokens at a comma and keeps the rest for searching', async () => {
    const s = await setup();
    await type(s, 'aapl, ms');
    await settle(s, 5);
    expect(s.changes.at(-1)).toEqual(['AAPL.US']);
    expect(s.input.value).toBe('ms');
  });

  it('empties the box when a typed list ends in a comma', async () => {
    const s = await setup();
    await type(s, 'aapl, msft,');
    await settle(s, 5);
    expect(s.changes.at(-1)).toEqual(['AAPL.US', 'MSFT.US']);
    expect(s.input.value).toBe('');
  });

  it('adds text left in the box when focus leaves the field, never losing it', async () => {
    const s = await setup();
    await type(s, 'aapl');
    s.input.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: null }));
    await settle(s, 5);
    expect(s.changes.at(-1)).toEqual(['AAPL.US']);
    expect(s.input.value).toBe('');
  });

  it('adds a typed list with Enter when nothing is suggested', async () => {
    const s = await setup();
    await type(s, 'aapl nvda');
    expect(options(s.el)).toEqual([]);
    key(s, 'Enter');
    await settle(s, 5);
    expect(s.changes.at(-1)).toEqual(['AAPL.US', 'NVDA.US']);
  });

  it('lets a one-word paste land in the field to search', async () => {
    const s = await setup();
    const ev = paste(s, 'apple');
    expect(ev.defaultPrevented).toBe(false);
  });

  it('single mode keeps one ticker, replaces it, and hides the list actions', async () => {
    const s = await setup({ single: true, tickers: ['AAPL.US'] });
    expect(button(s.el, 'Add a list or index')).toBeUndefined();
    expect(button(s.el, 'Save as list')).toBeUndefined();
    await type(s, 'msft');
    key(s, 'Enter');
    await settle(s);
    expect(s.changes.at(-1)).toEqual(['MSFT.US']);
    paste(s, 'nvda aapl');
    await settle(s, 5);
    expect(s.changes.at(-1)).toEqual(['NVDA.US']);
  });

  it('respects max with a plain message', async () => {
    const s = await setup({ max: 2, tickers: ['AAPL.US'] });
    paste(s, 'msft nvda');
    await settle(s, 5);
    expect(s.changes.at(-1)).toEqual(['AAPL.US', 'MSFT.US']);
    expect(notice(s.el)).toBe('Added 1. 1 left out: this field takes at most 2 tickers.');
    expect(s.el.textContent).toContain('This field takes at most 2 tickers.');
  });

  it('collapses a long list to a count with Show all', async () => {
    const many = Array.from({ length: 30 }, (_, i) => `T${i}.US`);
    const s = await setup({ tickers: many });
    expect(chips(s.el).length).toBe(CHIP_LIMIT);
    const more = button(s.el, '+6');
    expect(more.textContent).toContain('Show all');
    more.click();
    s.fixture.detectChanges();
    expect(chips(s.el).length).toBe(30);
  });

  it('clears all with an undo', async () => {
    const s = await setup({ tickers: ['AAPL.US', 'MSFT.US', 'NVDA.US'] });
    button(s.el, 'Clear all').click();
    s.fixture.detectChanges();
    expect(s.changes.at(-1)).toEqual([]);
    expect(notice(s.el)).toContain('Cleared 3 tickers.');
    button(s.el, 'Undo').click();
    s.fixture.detectChanges();
    expect(s.changes.at(-1)).toEqual(['AAPL.US', 'MSFT.US', 'NVDA.US']);
    expect(button(s.el, 'Undo')).toBeUndefined();
  });

  it('adds a whole stored index from the picker and reports the merge', async () => {
    const s = await setup({ tickers: ['AAPL.US'] });
    button(s.el, 'Add a list or index').click();
    s.fixture.detectChanges();
    button(s.el, 'Index').click();
    await settle(s, 5);
    const rows = [...s.el.querySelectorAll('.src-row')].map((r) =>
      r.textContent!.replace(/\s+/g, ' ').trim(),
    );
    // Stored first, with the count shown before adding.
    expect(rows[0]).toContain('S&P 500');
    expect(rows[0]).toContain('3 tickers');
    expect(rows[1]).toContain('Not stored yet');
    (s.el.querySelector('.src-row') as HTMLButtonElement).click();
    s.fixture.detectChanges();
    button(s.el, 'Add 3 tickers').click();
    await settle(s, 5);
    expect(s.market.indexMembers).toHaveBeenCalledWith('sp500');
    expect(s.changes.at(-1)).toEqual(['AAPL.US', 'MSFT.US', 'NVDA.US']);
    expect(notice(s.el)).toBe('Added 2 from S&P 500, 1 already in the list.');
  });

  it('notes the vendor calls before fetching an index that is not stored', async () => {
    const s = await setup();
    button(s.el, 'Add a list or index').click();
    s.fixture.detectChanges();
    button(s.el, 'Index').click();
    await settle(s, 5);
    (s.el.querySelectorAll('.src-row')[1] as HTMLButtonElement).click();
    s.fixture.detectChanges();
    expect(s.el.textContent).toContain('uses data calls');
    expect(button(s.el, 'Fetch and add FTSE 100').disabled).toBe(false);
  });

  it.each([
    ['succeeded', null],
    ['failed', 'The data vendor said no.'],
  ])('fetches an unstored index as a job first (%s)', async (status, error) => {
    const s = await setup();
    s.track.mockReturnValue({
      finished: Promise.resolve({ job_id: 'j1', status }),
      error: () => error,
    });
    button(s.el, 'Add a list or index').click();
    s.fixture.detectChanges();
    button(s.el, 'Index').click();
    await settle(s, 5);
    (s.el.querySelectorAll('.src-row')[1] as HTMLButtonElement).click();
    s.fixture.detectChanges();
    button(s.el, 'Fetch and add FTSE 100').click();
    await settle(s, 5);
    expect(s.market.fetchIndex).toHaveBeenCalledWith('ftse100');
    expect(s.track).toHaveBeenCalledWith('j1', expect.anything());
    if (error) {
      expect(s.market.indexMembers).not.toHaveBeenCalled();
      expect(s.el.querySelector('[role=alert]')!.textContent).toContain(error);
    } else {
      expect(s.changes.at(-1)).toEqual(['AAPL.US', 'MSFT.US', 'NVDA.US']);
    }
  });

  it('blocks fetching an index without lab rights, saying why', async () => {
    const s = await setup({}, { can: (p) => p !== 'lab.run' });
    button(s.el, 'Add a list or index').click();
    s.fixture.detectChanges();
    button(s.el, 'Index').click();
    await settle(s, 5);
    (s.el.querySelectorAll('.src-row')[1] as HTMLButtonElement).click();
    s.fixture.detectChanges();
    expect(s.el.textContent).toContain('needs lab rights');
    expect(button(s.el, 'Fetch and add FTSE 100').disabled).toBe(true);
  });

  it('shows a vendor failure in plain words', async () => {
    const s = await setup();
    s.market.indexMembers.mockRejectedValueOnce(
      Object.assign(new Error('The data vendor did not answer.'), { status: 502 }),
    );
    button(s.el, 'Add a list or index').click();
    s.fixture.detectChanges();
    button(s.el, 'Index').click();
    await settle(s, 5);
    (s.el.querySelector('.src-row') as HTMLButtonElement).click();
    s.fixture.detectChanges();
    button(s.el, 'Add 3 tickers').click();
    await settle(s, 5);
    expect(s.el.querySelector('[role="alert"]')!.textContent).toContain('did not answer');
    expect(s.changes).toEqual([]);
  });

  it('lists my lists newest first and adds one', async () => {
    const s = await setup(
      {},
      {
        lists: [
          watchlist('wl_old', 'Old ideas', ['NVDA.US'], '2026-01-01'),
          watchlist('wl_new', 'Growth leaders', ['AAPL.US', 'MSFT.US'], '2026-11-01'),
        ],
      },
    );
    button(s.el, 'Add a list or index').click();
    await settle(s);
    expect(s.loadLists).toHaveBeenCalled();
    const rows = [...s.el.querySelectorAll('.src-row .src-name')].map((r) => r.textContent!.trim());
    expect(rows).toEqual(['Growth leaders', 'Old ideas']);
    expect(s.el.querySelector('a[href="/watchlists"]')!.textContent).toContain('New list');
    (s.el.querySelector('.src-row') as HTMLButtonElement).click();
    s.fixture.detectChanges();
    button(s.el, 'Add 2 tickers').click();
    await settle(s);
    expect(s.changes.at(-1)).toEqual(['AAPL.US', 'MSFT.US']);
  });

  it('adds a universe from the picker', async () => {
    const s = await setup();
    button(s.el, 'Add a list or index').click();
    s.fixture.detectChanges();
    button(s.el, 'Universe').click();
    await settle(s, 5);
    (s.el.querySelector('.src-row') as HTMLButtonElement).click();
    s.fixture.detectChanges();
    button(s.el, 'Add 2 tickers').click();
    await settle(s, 5);
    expect(s.universes.members).toHaveBeenCalledWith('u_tech');
    expect(s.changes.at(-1)).toEqual(['MSFT.US', 'GOOGL.US']);
  });

  it('saves the field as a new list inline and refreshes my lists', async () => {
    const s = await setup({ tickers: ['AAPL.US', 'MSFT.US'] });
    button(s.el, 'Save as list').click();
    s.fixture.detectChanges();
    const name = s.el.querySelector('#t-save-name') as HTMLInputElement;
    name.value = 'Growth leaders';
    name.dispatchEvent(new Event('input'));
    s.fixture.detectChanges();
    button(s.el, 'Save 2 tickers').click();
    await settle(s);
    expect(s.watchlists.create).toHaveBeenCalledWith({
      name: 'Growth leaders',
      tickers: ['AAPL.US', 'MSFT.US'],
    });
    expect(s.loadLists).toHaveBeenCalledWith(true);
    expect(notice(s.el)).toBe('Saved 2 tickers to Growth leaders.');
  });

  it('adds the field to an existing list', async () => {
    const s = await setup(
      { tickers: ['AAPL.US', 'MSFT.US'] },
      { lists: [watchlist('wl_1', 'Growth leaders', ['MSFT.US'])] },
    );
    button(s.el, 'Save as list').click();
    s.fixture.detectChanges();
    (s.el.querySelectorAll('input[type="radio"]')[1] as HTMLInputElement).click();
    s.fixture.detectChanges();
    button(s.el, 'Add 2 tickers').click();
    await settle(s);
    expect(s.watchlists.update).toHaveBeenCalledWith('wl_1', { tickers: ['MSFT.US', 'AAPL.US'] });
    expect(notice(s.el)).toBe('Added 1 ticker to Growth leaders, 1 already there.');
  });

  it('hides Save as list from people who may not make lists, and for one ticker', async () => {
    const viewer = await setup({ tickers: ['AAPL.US', 'MSFT.US'] }, { can: () => false });
    expect(button(viewer.el, 'Save as list')).toBeUndefined();
    TestBed.resetTestingModule();
    const one = await setup({ tickers: ['AAPL.US'] });
    expect(button(one.el, 'Save as list')).toBeUndefined();
  });

  it('says what is wrong inside the phone search, and reads it out once', async () => {
    const s = await setup({ error: 'Name a ticker.' });
    const shown = s.el.querySelector('.ti-combo .ti-sheet-error')!;
    expect(shown.textContent).toBe('Name a ticker.');
    expect(shown.getAttribute('aria-hidden')).toBe('true');
    expect(s.el.querySelectorAll('[role=alert]')).toHaveLength(1);
  });
});
