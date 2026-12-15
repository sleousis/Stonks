import { ChangeDetectionStrategy, Component, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { ParameterInfo } from '../../api/models';
import { scatterPanels } from './trial-scatter';
import type { TrialRow, TrialsData } from './trial-settings';
import { TrialsTable, metaLine } from './trials-table';

const PARAMS: ParameterInfo[] = [
  {
    name: 'setups',
    kind: 'categorical',
    tunable: false,
    description: 'Branches to run.',
    group: 'Setups',
    default: 'breakout,range_breakout',
  },
  {
    name: 'base_bars',
    kind: 'int',
    tunable: true,
    bounds: [15, 65],
    description: 'Sessions in the base.',
    group: 'Breakout',
    unit: 'sessions',
    default: 35,
  },
  {
    name: 'max_extension',
    kind: 'float',
    tunable: true,
    bounds: [0.01, 0.1],
    description: 'Highest close above the pivot.',
    group: 'Breakout',
    unit: 'fraction',
    default: 0.05,
  },
  {
    name: 'require_rs_high',
    kind: 'bool',
    tunable: false,
    description: 'Needs the RS line at its high.',
    group: 'Breakout',
    default: true,
  },
];

function trial(i: number, score: number | null, base: number, ext: number, trades = 4): TrialRow {
  return {
    trial_index: i,
    params: {
      setups: 'breakout,range_breakout',
      base_bars: base,
      max_extension: ext,
      require_rs_high: true,
    },
    score,
    n_trades: score === null ? null : trades,
    status: score === null ? 'failed' : 'ok',
  };
}

function data(trials: TrialRow[], over: Partial<TrialsData> = {}): TrialsData {
  return {
    trials,
    best_index: null,
    objective: 'sharpe',
    objective_label: 'Sharpe',
    parameters: PARAMS,
    tuned: ['base_bars', 'max_extension'],
    fixed: { setups: 'breakout,range_breakout', require_rs_high: true },
    score_note: null,
    ...over,
  };
}

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [TrialsTable],
  template: `<app-trials-table [data]="data()" [live]="live()" />`,
})
class Host {
  readonly data = signal<TrialsData>(
    data([trial(0, 0.4, 20, 0.0136436), trial(1, 1.42, 37, 0.05), trial(2, null, 60, 0.09)]),
  );
  readonly live = signal(true);
}

describe('TrialsTable', () => {
  let fixture: ComponentFixture<Host>;
  let el: HTMLElement;

  beforeEach(async () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    await fixture.whenStable();
    el = fixture.nativeElement;
  });

  const rowNames = () =>
    [...el.querySelectorAll('tbody tr.trial th')].map((th) =>
      th.querySelector('.num-text')!.textContent!.trim(),
    );

  it('gives only the tuned settings a column, with the objective under Score', () => {
    const heads = [...el.querySelectorAll('thead th')].map((th) => th.textContent!.trim());
    expect(heads[1]).toContain('Score');
    expect(heads[1]).toContain('Sharpe');
    expect(heads.some((h) => h.startsWith('Base bars'))).toBe(true);
    expect(heads.some((h) => h.startsWith('Max extension'))).toBe(true);
    expect(heads.some((h) => h.startsWith('Setups'))).toBe(false);
  });

  it('shows the shared settings once, closed, in words', () => {
    const details = el.querySelector('details.fixed')!;
    expect(details.hasAttribute('open')).toBe(false);
    expect(details.querySelector('summary')!.textContent).toContain(
      'Same for every trial: 2 settings',
    );
    const text = details.textContent!;
    expect(text).toContain('Range breakout');
    expect(text).toContain('On');
  });

  it('sorts best first, failed last, and tags the best while the run goes', () => {
    expect(rowNames()).toEqual(['Trial 2', 'Trial 1', 'Trial 3']);
    expect(el.querySelector('tbody tr.trial .best-tag')!.textContent!.trim()).toBe('Best so far');
    fixture.componentInstance.live.set(false);
    fixture.detectChanges();
    expect(el.querySelector('tbody tr.trial .best-tag')!.textContent!.trim()).toBe('Best');
  });

  it('keeps the best pinned when sorted by trial', () => {
    const button = el.querySelector<HTMLButtonElement>('thead th.c-trial button')!;
    button.click();
    fixture.detectChanges();
    expect(rowNames()).toEqual(['Trial 2', 'Trial 1', 'Trial 3']);
    expect(el.querySelector('thead th.c-trial')!.getAttribute('aria-sort')).toBe('ascending');
  });

  it('formats values and says where each sits in its range', () => {
    const best = el.querySelector('tbody tr.trial')!;
    const cells = best.querySelectorAll('td.c-set');
    expect(cells[0].textContent).toContain('37');
    expect(cells[0].textContent).toContain('mid range');
    expect(cells[1].textContent).toContain('5%');
    const first = [...el.querySelectorAll('tbody tr.trial')].find((tr) =>
      tr.textContent!.includes('Trial 1'),
    )!;
    expect(first.querySelectorAll('td.c-set')[1].textContent).toContain('1.4%');
    expect(first.querySelectorAll('td.c-set')[1].textContent).toContain('near the low end');
    expect(best.querySelector('.mark')!.getAttribute('aria-hidden')).toBe('true');
  });

  it('shows the en dash for a failed trial score and Error as its outcome', () => {
    const failed = el.querySelectorAll('tbody tr.trial')[2];
    expect(failed.querySelector('.c-score .figure')!.textContent!.trim()).toBe('–');
    expect(failed.querySelector('.c-outcome')!.textContent!.trim()).toBe('Error');
  });

  it('opens one row at a time and closes it with Escape', () => {
    const toggles = el.querySelectorAll<HTMLButtonElement>('button.toggle');
    expect(toggles[0].getAttribute('aria-label')).toBe('All settings for trial 2');
    toggles[0].click();
    fixture.detectChanges();
    expect(toggles[0].getAttribute('aria-expanded')).toBe('true');
    const detail = el.querySelector('tr.detail')!;
    expect(detail.id).toBe(toggles[0].getAttribute('aria-controls'));
    expect(detail.textContent).toContain('Trial 2 settings');
    expect(detail.querySelector('.tuned')!.textContent).toContain('Base bars');
    toggles[1].click();
    fixture.detectChanges();
    expect(el.querySelectorAll('tr.detail').length).toBe(1);
    toggles[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    fixture.detectChanges();
    expect(el.querySelector('tr.detail')).toBeNull();
    expect(document.activeElement).toBe(toggles[1]);
  });

  it('explains when no trial traded', () => {
    fixture.componentInstance.data.set(
      data([trial(0, 0, 20, 0.02, 0), trial(1, 0, 30, 0.03, 0)], { score_note: 'no_trades' }),
    );
    fixture.detectChanges();
    const note = el.querySelector('.note')!;
    expect(note.getAttribute('data-tone')).toBe('warn');
    expect(note.getAttribute('role')).toBe('note');
    expect(note.textContent).toContain('No trades in the train window');
    expect(note.querySelector('a')!.getAttribute('href')).toBe('/help/glossary#is_score');
  });

  it('offers the By setting view only with five scored trials that differ', () => {
    expect(el.querySelector('app-segmented')).toBeNull();
    fixture.componentInstance.data.set(
      data([0, 1, 2, 3, 4].map((i) => trial(i, 0.1 * i, 20 + i * 5, 0.02 + i * 0.01))),
    );
    fixture.detectChanges();
    const radios = el.querySelectorAll<HTMLButtonElement>('app-segmented [role="radio"]');
    expect([...radios].map((r) => r.textContent!.trim())).toEqual(['Table', 'By setting']);
    radios[1].click();
    fixture.detectChanges();
    expect(el.querySelector('table')).toBeNull();
    const svgs = el.querySelectorAll('app-trial-scatter svg');
    expect(svgs.length).toBe(2);
    expect(svgs[0].getAttribute('aria-label')).toContain(
      'Score against base bars, 5 trials from 0.00 to 0.40',
    );
    el.querySelector<HTMLButtonElement>('app-trial-scatter .foot button')!.click();
    fixture.detectChanges();
    expect(el.querySelector('table')).not.toBeNull();
  });

  it('pages runs of more than 20 trials by 10', () => {
    fixture.componentInstance.data.set(
      data(Array.from({ length: 25 }, (_, i) => trial(i, i / 10, 20, 0.02))),
    );
    fixture.detectChanges();
    expect(el.querySelectorAll('tbody tr.trial').length).toBe(10);
    expect(el.querySelector('.pager .range')!.textContent).toContain('1–10 of 25');
  });
});

describe('metaLine', () => {
  it('reads the trades and the outcome', () => {
    expect(metaLine(trial(0, 1, 20, 0.02, 18))).toBe('18 trades, Done');
    expect(metaLine(trial(0, 1, 20, 0.02, 1))).toBe('1 trade, Done');
    expect(metaLine({ ...trial(0, 1, 20, 0.02), n_trades: null })).toBe('Done');
    expect(metaLine(trial(0, null, 20, 0.02))).toBe('Error');
  });
});

describe('scatterPanels', () => {
  const columns = [
    { name: 'base_bars', label: 'Base bars', param: PARAMS[1] },
    { name: 'setups', label: 'Setups', param: PARAMS[0] },
  ];

  it('plots each scored trial on the spec range, with a shared score axis', () => {
    const trials = [trial(0, 0, 15, 0.02), trial(1, 1, 65, 0.02), trial(2, null, 40, 0.02)];
    const view = scatterPanels(trials, columns, 1);
    expect(view.panels.length).toBe(1); // no bounds on setups
    const [panel] = view.panels;
    expect(panel.title).toBe('Base bars, searched 15 to 65');
    expect(panel.dots.length).toBe(2);
    expect(panel.dots.at(-1)!.best).toBe(true); // drawn last, on top
    expect(panel.summary).toBe('Score against base bars, 2 trials from 0.00 to 1.00, best at 65.');
    expect(view.bottom).toBe('0.00');
    expect(view.top).toBe('1.00');
  });
});
