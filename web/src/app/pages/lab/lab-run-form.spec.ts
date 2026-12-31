import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { TRADER } from '../../../testing/auth-fixtures';
import { setTickers, submitButton } from '../../../testing/ticker-field';
import { nextRequest, tick } from '../../../testing/http';
import { CATALOG, MOMENTUM, lockboxView } from '../../../testing/lab-fixtures';
import type { LabRunRequest, MeView, SurvivalPresetInfo, UniverseView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { SessionService } from '../../core/auth/session.service';
import { LabRunFormView } from './lab-run-form';
import { LAB_OBJECTIVES, LAB_TUNERS, SURVIVAL_TEST_CATALOG } from './lab-test-fixtures';

describe('LabRunFormView', () => {
  let fixture: ComponentFixture<LabRunFormView>;
  let controller: HttpTestingController;
  let el: HTMLElement;
  let emitted: LabRunRequest[];

  beforeEach(() => {
    emitted = [];
    TestBed.configureTestingModule({
      imports: [LabRunFormView],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
  });

  afterEach(() => controller.verify());

  let presets: SurvivalPresetInfo[] = [];

  async function create(me: MeView = TRADER, catalogStatus = 200): Promise<void> {
    const loading = TestBed.inject(SessionService).load();
    (await nextRequest(controller, '/api/auth/me')).flush(me);
    await loading;
    fixture = TestBed.createComponent(LabRunFormView);
    fixture.componentRef.setInput('classes', CATALOG);
    fixture.componentInstance.submitted.subscribe((r) => emitted.push(r));
    el = fixture.nativeElement;
    fixture.detectChanges();
    const req = await nextRequest(controller, '/api/lab/survival-tests');
    if (catalogStatus === 200) req.flush(SURVIVAL_TEST_CATALOG);
    else
      req.flush({ title: 'x', status: catalogStatus }, { status: catalogStatus, statusText: 'x' });
    (await nextRequest(controller, '/api/lab/survival-presets')).flush(presets);
    (await nextRequest(controller, '/api/lab/objectives')).flush(LAB_OBJECTIVES);
    (await nextRequest(controller, '/api/lab/tuners')).flush(LAB_TUNERS);
    (await nextRequest(controller, '/api/lab/lockbox')).flush(lockboxView());
    await tick();
    fixture.detectChanges();
  }

  function type(selector: string, value: string): void {
    const node = el.querySelector<HTMLInputElement>(selector)!;
    node.value = value;
    node.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function fillBasics(): void {
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    setTickers(fixture, 'lr-tickers', ['SPY.US']);
  }

  function submit(): void {
    submitButton(el).click();
    fixture.detectChanges();
  }

  it('renders option fields from the API catalog with defaults as placeholders', async () => {
    await create();
    // The quick suite runs oos: its fields come from the stubbed schema.
    const psr = el.querySelector<HTMLInputElement>('#lr-opt-oos-min_psr')!;
    expect(psr.placeholder).toBe('0.95');
    expect(el.querySelector('label[for="lr-opt-oos-min_psr"]')?.textContent).toContain('Min PSR');
    expect(el.querySelector('#lr-opt-oos-min_psr-hint')?.textContent).toContain(
      'Above 0 and below 1.',
    );
    const mode = el.querySelector<HTMLSelectElement>('#lr-opt-oos-mode')!;
    // Plain words for the choice, never "PSR" (ux-ease copy rules).
    expect([...mode.options].map((o) => o.textContent!.trim())).toEqual([
      'Default: probability the Sharpe ratio is real',
      'Probability the Sharpe ratio is real',
      'Sharpe',
    ]);
  });

  it('shows each test hint on tap, in place, never only in a title (ux-ease flow 4)', async () => {
    await create();
    expect(el.querySelector('.suite-list [title]')).toBeNull();
    const chips = [...el.querySelectorAll<HTMLButtonElement>('.suite-list button.chip')];
    expect(chips.map((c) => c.textContent!.trim())).toEqual([
      'Out of sample',
      'No peeking ahead',
      'Period stability',
    ]);
    expect(chips[0].getAttribute('aria-expanded')).toBe('false');
    expect(el.querySelector('.chip-hint')).toBeNull();
    chips[0].click();
    fixture.detectChanges();
    expect(chips[0].getAttribute('aria-expanded')).toBe('true');
    const hint = el.querySelector('.chip-hint')!;
    expect(hint.textContent).toContain('Guards against settings that only fit the past');
    expect(chips[0].getAttribute('aria-controls')).toBe(hint.id);
    // A second tap closes it; another chip swaps it.
    chips[2].click();
    fixture.detectChanges();
    expect(el.querySelector('.chip-hint')!.textContent).toContain('one lucky stretch');
    chips[2].click();
    fixture.detectChanges();
    expect(el.querySelector('.chip-hint')).toBeNull();
  });

  it('names the shuffle test fields in plain words', async () => {
    await create();
    el.querySelector<HTMLInputElement>('input[name="lr-suite"][value="promotion"]')!.click();
    fixture.detectChanges();
    expect(el.querySelector('label[for="lr-mcpt-n"]')!.textContent!.trim()).toBe(
      'Number of reshuffles',
    );
    expect(el.querySelector('label[for="lr-mcpt-p"]')!.textContent!.trim()).toBe(
      'Chance it is luck, at most',
    );
    expect(el.textContent).not.toContain('p-value');
    expect(el.textContent).not.toContain('Shuffles');
  });

  it('sends only the filled options', async () => {
    await create();
    fillBasics();
    type('#lr-opt-oos-min_trades', '30');
    submit();
    expect(emitted).toHaveLength(1);
    expect(emitted[0].test_options).toEqual({ oos: { min_trades: 30 } });
    expect(emitted[0].preset).toBe('quick');
  });

  it('shows a field error next to the field and opens the panel', async () => {
    await create();
    fillBasics();
    type('#lr-opt-oos-min_psr', '2');
    submit();
    expect(emitted).toEqual([]);
    expect(el.querySelector<HTMLDetailsElement>('details.advanced')!.open).toBe(true);
    expect(el.querySelector('#lr-opt-oos-min_psr-hint')?.textContent).toContain(
      'Must be above 0 and below 1.',
    );
  });

  it('shows a catalog load failure inside the panel with Retry', async () => {
    await create(TRADER, 500);
    expect(el.querySelector('details.advanced')?.textContent).toContain(
      'Could not load the test options',
    );
    [...el.querySelectorAll<HTMLButtonElement>('details.advanced button')]
      .find((b) => b.textContent!.includes('Try again'))!
      .click();
    (await nextRequest(controller, '/api/lab/survival-tests')).flush(SURVIVAL_TEST_CATALOG);
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#lr-opt-oos-min_psr')).not.toBeNull();
  });

  it("lists the server's tests for a named suite", async () => {
    presets = [{ name: 'quick', tests: ['oos', 'drift'], options: {} }];
    await create();
    presets = [];
    expect(el.querySelector('.suite-tests')?.textContent ?? el.textContent).toContain(
      'Drift in the data',
    );
  });

  it('offers all 28 robustness tests for a custom suite, each with what it guards against', async () => {
    await create();
    el.querySelector<HTMLInputElement>('input[name="lr-suite"][value="custom"]')!.click();
    fixture.detectChanges();
    const items = [...el.querySelectorAll('ul.tests > li')];
    expect(items).toHaveLength(28);
    for (const li of items)
      expect(li.querySelector('.check-hint')!.textContent).toMatch(
        /Guards against|For information/,
      );
    const text = items.map((li) => li.textContent).join(' ');
    for (const name of [
      'Many data splits',
      'Past crises',
      'After each signal',
      'Adds something new',
      'No peeking ahead',
      'Beats the plain average of its factors',
    ])
      expect(text).toContain(name);
    // No code ids anywhere.
    expect(text).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
  });

  it('runs on a stored universe and can fetch missing data first', async () => {
    const universe: UniverseView = { id: 'sp500', kind: 'index', name: 'S&P 500', spec: {} };
    await create();
    fixture.componentRef.setInput('universes', [universe]);
    fixture.detectChanges();
    expect(el.querySelector('#lr-ensure-hint')).toBeNull();
    const pick = el.querySelector<HTMLSelectElement>('#lr-universe')!;
    pick.value = 'sp500';
    pick.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    // The typed tickers step aside for the universe.
    expect(el.querySelector('#lr-tickers-input')).toBeNull();
    // A stored universe may hold coins, so their fees can be chosen.
    (await nextRequest(controller, '/api/lab/crypto-exchanges')).flush([]);
    await tick();
    fixture.detectChanges();
    expect(el.querySelector('#lr-coin-fees')).not.toBeNull();
    // The picked universe links to its page.
    expect(el.querySelector('a[href="/universes/sp500"]')?.textContent).toContain(
      'See its members',
    );
    el.querySelector<HTMLInputElement>('input[aria-describedby="lr-ensure-hint"]')!.click();
    fixture.detectChanges();
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    submit();
    expect(emitted).toHaveLength(1);
    expect(emitted[0]).toMatchObject({ universe_id: 'sp500', ensure_data: true });
    expect(emitted[0]).not.toHaveProperty('universe');
  });

  it('says who reads the reasons before anyone writes them (REQ-LAB-ROLE-9)', async () => {
    await create();
    const text = el.textContent!;
    const note = text.indexOf('Every trader here can read this run in the Lab history');
    expect(note).toBeGreaterThan(-1);
    expect(note).toBeLessThan(text.indexOf('Hypothesis'));
  });

  it('warns when the strategy tunes more settings than the limit (REQ-LAB-TUNE-9)', async () => {
    const knobs = Array.from({ length: 6 }, (_, i) => ({
      name: `knob_${i}`,
      kind: 'float' as const,
      default: 0.5,
      bounds: [0, 1],
      tunable: true,
      description: '',
    }));
    const many = { ...MOMENTUM, class_path: 'x.many:Many', title: 'Many', parameters: knobs };
    await create();
    fixture.componentRef.setInput('classes', [...CATALOG, many]);
    fixture.detectChanges();
    el.querySelector<HTMLInputElement>(`input[value="${MOMENTUM.class_path}"]`)!.click();
    fixture.detectChanges();
    expect(el.querySelector('.free-params')).toBeNull(); // three tuned: within the limit
    // the picker lists a few strategies first: pick it as a search would
    fixture.componentInstance['patch']({ classPath: 'x.many:Many' });
    fixture.detectChanges();
    const note = el.querySelector('.free-params');
    expect(note?.getAttribute('role')).toBe('note');
    expect(note?.textContent).toContain('This strategy tunes 6 settings, more than 5.');
  });

  it('points to the Universes page when none is stored', async () => {
    await create();
    expect(el.querySelector('#lr-universe')).toBeNull();
    expect(el.querySelector('a[href="/universes"]')?.textContent).toContain('Make a universe');
  });

  it('uses plain labels for the search settings', async () => {
    await create();
    const text = el.textContent!;
    for (const label of [
      'Share used for tuning',
      'Gap before testing',
      'Random seed',
      'Settings to try',
    ])
      expect(text).toContain(label);
    for (const jargon of ['Embargo bars', 'Train share', 'Budget'])
      expect(text).not.toContain(jargon);
  });

  it('offers Optuna with its sampler and early stopping, and a heatmap', async () => {
    await create();
    fillBasics();
    expect(el.querySelector('#lr-sampler')).toBeNull();
    const tuner = el.querySelector<HTMLSelectElement>('#lr-tuner')!;
    tuner.value = 'optuna';
    tuner.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(el.querySelector('#lr-sampler')).not.toBeNull();
    el.querySelector<HTMLInputElement>('input[aria-describedby="lr-prune-hint"]')!.click();
    const objective = el.querySelector<HTMLSelectElement>('#lr-objective')!;
    expect([...objective.options].map((o) => o.value)).toContain('sharpe_dd');
    objective.value = 'calmar';
    objective.dispatchEvent(new Event('change'));
    el.querySelector<HTMLInputElement>('input[aria-describedby="lr-heatmap-hint"]')!.click();
    fixture.detectChanges();
    const x = el.querySelector<HTMLSelectElement>('#lr-heat-x')!;
    // Tunable parameters only: long_only and ticker are fixed.
    expect([...x.options].map((o) => o.value)).toEqual(['', 'lookback_days', 'threshold', 'mode']);
    x.value = 'lookback_days';
    x.dispatchEvent(new Event('change'));
    type('#lr-heat-grid', '5');
    submit();
    expect(emitted).toHaveLength(1);
    expect(emitted[0]).toMatchObject({
      tuner: 'optuna',
      tuner_options: { sampler: 'tpe', prune: true },
      objective: 'calmar',
      heatmap: { x: 'lookback_days', y: null, grid_size: 5, fast: true },
    });
  });

  it("lists the server's tuners and objectives with their labels", async () => {
    await create();
    const tuner = el.querySelector<HTMLSelectElement>('#lr-tuner')!;
    expect([...tuner.options].map((o) => o.value)).toEqual([
      'grid',
      'optuna',
      'prescreen',
      'random',
    ]);
    expect(tuner.selectedOptions[0].value).toBe('random');
    const objective = el.querySelector<HTMLSelectElement>('#lr-objective')!;
    expect([...objective.options].map((o) => o.textContent!.trim())).toContain(
      'Sharpe on purged folds',
    );
    tuner.value = 'prescreen';
    tuner.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    fillBasics();
    submit();
    expect(emitted[0]).toMatchObject({ tuner: 'prescreen' });
    expect(emitted[0]).not.toHaveProperty('tuner_options');
  });

  it('opens Advanced for a bad heatmap grid', async () => {
    await create();
    fillBasics();
    el.querySelector<HTMLInputElement>('input[aria-describedby="lr-heatmap-hint"]')!.click();
    fixture.detectChanges();
    type('#lr-heat-grid', '30');
    submit();
    expect(emitted).toHaveLength(0);
    expect(el.querySelector<HTMLDetailsElement>('details.advanced')!.open).toBe(true);
    expect(el.querySelector('#lr-heat-grid-hint')?.textContent).toContain('Between 2 and 15');
  });

  describe('the Advanced fold (UX-30)', () => {
    const advanced = () => el.querySelector<HTMLDetailsElement>('details.advanced')!;

    it('seed, embargo and objective sit in a closed details, an error opens it', async () => {
      await create();
      expect(advanced().open).toBe(false);
      for (const id of ['#lr-seed', '#lr-embargo', '#lr-objective', '#lr-budget', '#lr-tuner'])
        expect(advanced().querySelector(id)).not.toBeNull();
      // The trader's own choices stay in view.
      for (const id of ['#lr-tickers', '#lr-hypothesis', '#lr-register', 'input[name="lr-suite"]'])
        expect(advanced().querySelector(id)).toBeNull();

      fillBasics();
      type('#lr-embargo', '-3');
      submit();
      expect(emitted).toEqual([]);
      expect(advanced().open).toBe(true);
      expect(advanced().querySelector('summary')?.textContent).toContain('1 to fix');
    });

    it('stays closed when only a visible field is wrong', async () => {
      await create();
      submit();
      expect(emitted).toEqual([]);
      expect(advanced().open).toBe(false);
    });
  });

  describe('on trial choice', () => {
    it('says it in trader words and picks the Full suite', async () => {
      await create();
      const label = el.querySelector('#lr-register')!.closest('label')!;
      expect(label.textContent).toContain('Put it on trial if it passes');
      el.querySelector<HTMLInputElement>('#lr-register')!.click();
      fixture.detectChanges();
      fillBasics();
      type('#lr-hypothesis', 'Slow money chases winners.');
      type('#lr-premortem', 'Chop.');
      submit();
      expect(emitted[0]).toMatchObject({ preset: 'promotion', register_if_passes: true });
    });

    it('puts it on trial whatever the verdict only from Advanced', async () => {
      await create();
      el.querySelector<HTMLInputElement>('#lr-register-always')!.click();
      fixture.detectChanges();
      expect(el.querySelector<HTMLInputElement>('#lr-register')!.checked).toBe(true);
      fillBasics();
      type('#lr-hypothesis', 'Slow money chases winners.');
      type('#lr-premortem', 'Chop.');
      submit();
      expect(emitted[0].register_strategy).toBe(true);
      expect(emitted[0].register_if_passes).toBeUndefined();
    });
  });

  it('starts from a prefill: a re-run or ?preset=promotion (UX-22, UX-28)', async () => {
    await create();
    fixture.componentRef.setInput('prefill', {
      classPath: MOMENTUM.class_path,
      tickers: 'NVDA.US',
      suite: 'promotion',
    });
    fixture.detectChanges();
    expect(
      el.querySelector<HTMLInputElement>('input[name="lr-suite"][value="promotion"]')!.checked,
    ).toBe(true);
    submit();
    expect(emitted[0]).toMatchObject({ universe: ['NVDA.US'], preset: 'promotion' });
  });

  it('says before the start when a run will be long, with a rough length (REQ-LAB-UI-8)', async () => {
    await create();
    fillBasics();
    expect(el.querySelector('#lr-long-run')).toBeNull();
    el.querySelector<HTMLInputElement>('input[name="lr-suite"][value="promotion"]')!.click();
    fixture.detectChanges();
    expect(el.querySelector('#lr-long-run')!.textContent).toContain('A long run: the Full tests.');
    expect(el.querySelector('#lr-long-run')!.textContent).toContain(
      'A rough guess is about 4 minutes.',
    );
    type('#lr-budget', '200');
    expect(el.querySelector('#lr-long-run')!.textContent).toContain(
      'A long run: the Full tests, more than 100 settings to try.',
    );
    // The hint sits with the start button, never in place of it.
    expect(submitButton(el)).not.toBeNull();
  });

  it('shows a note instead of Start to someone without lab access', async () => {
    await create({ ...TRADER, role: 'viewer', scopes: ['read'] });
    fillBasics();
    expect(() => submitButton(el)).toThrow('No submit button');
    expect(el.querySelector('.permission-note')?.textContent).toContain(
      'This needs the Trader role. Ask an admin to give it to you.',
    );
    // Enter in a field can still send the form: nothing goes out.
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    expect(emitted).toEqual([]);
  });
});
