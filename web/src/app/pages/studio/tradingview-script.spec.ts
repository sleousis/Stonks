import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import type { TradingViewScript } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { nextRequest, tick } from '../../../testing/http';
import { TradingViewScriptPanel } from './tradingview-script';

const DRAFT_URL = '/api/studio/drafts/draft_1/tradingview';
const SCRIPT = '//@version=6\n// Strategy: <b>Dip</b>\nstrategy("Dip")\n';

const note = (id: string, en: string) => ({ id, text: { en, el: `${en} (el)` } });

function view(over: Partial<TradingViewScript> = {}): TradingViewScript {
  return {
    name: 'Dip',
    version: 'draft, version 3',
    made_on: '2026-12-28',
    pine_version: 6,
    filename: 'dip-v3.pine',
    script: SCRIPT,
    refused: [],
    missing: [note('ranking', 'Choosing between stocks.')],
    different: [note('costs', 'The costs.')],
    ...over,
  };
}

describe('TradingViewScriptPanel', () => {
  let fixture: ComponentFixture<TradingViewScriptPanel>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  function setup(inputs: Record<string, unknown> = {}): void {
    TestBed.configureTestingModule({
      imports: [TradingViewScriptPanel],
      providers: [...provideApi(), provideHttpClientTesting(), provideRouter([])],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(TradingViewScriptPanel);
    const all = { from: 'draft', itemId: 'draft_1', version: 3, ...inputs };
    for (const [key, value] of Object.entries(all)) fixture.componentRef.setInput(key, value);
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  const button = (name: string) =>
    [...el.querySelectorAll('button')].find((b) => b.textContent?.trim().startsWith(name));

  async function settle(): Promise<void> {
    await tick();
    fixture.detectChanges();
  }

  async function ask(): Promise<void> {
    button('Make the script')!.click();
    await settle();
  }

  afterEach(() => controller.verify());

  it('makes nothing until it is asked', () => {
    setup();
    expect(button('Make the script')).toBeTruthy();
    expect(el.textContent).toContain('Stonks sends nothing to TradingView');
  });

  it('shows the file, what is missing and what differs', async () => {
    setup();
    await ask();
    (await nextRequest(controller, DRAFT_URL)).flush(view());
    await settle();
    expect(el.textContent).toContain('dip-v3.pine');
    expect(el.textContent).toContain('Version 3 of the draft');
    expect(el.textContent).toContain('Choosing between stocks.');
    expect(el.textContent).toContain('The costs.');
    expect(el.textContent).toContain('cannot run the script on TradingView');
    // the script is text, never markup
    expect(el.querySelector('pre')!.textContent).toBe(SCRIPT);
    expect(el.querySelector('pre b')).toBeNull();
  });

  it('keeps the keyboard in the section when the button goes away', async () => {
    setup();
    document.body.append(el);
    button('Make the script')!.focus();
    await ask();
    (await nextRequest(controller, DRAFT_URL)).flush(view());
    await settle();
    expect(button('Make the script')).toBeUndefined();
    expect(document.activeElement).toBe(el.querySelector('h2'));
    el.remove();
  });

  it('downloads the script under its own name', async () => {
    setup();
    await ask();
    (await nextRequest(controller, DRAFT_URL)).flush(view());
    await settle();
    const made: { name: string; blob: Blob }[] = [];
    let blob: Blob | null = null;
    const create = vi.fn((b: Blob) => ((blob = b), 'blob:x'));
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      made.push({ name: this.download, blob: blob! });
    });
    button('Download the script')!.click();
    expect(made[0].name).toBe('dip-v3.pine');
    expect(await made[0].blob.text()).toBe(SCRIPT);
    click.mockRestore();
    vi.unstubAllGlobals();
  });

  it('says why there is no script and offers no file', async () => {
    setup();
    await ask();
    (await nextRequest(controller, DRAFT_URL)).flush(
      view({ script: null, refused: [note('company_figure', 'It reads a report.')], missing: [] }),
    );
    await settle();
    expect(el.textContent).toContain('These rules cannot become a TradingView script');
    expect(el.textContent).toContain('It reads a report.');
    expect(button('Download the script')).toBeUndefined();
    expect(button('Copy')).toBeUndefined();
  });

  it('shows a failure with a way to try again', async () => {
    setup();
    await ask();
    (await nextRequest(controller, DRAFT_URL)).flush(
      { title: 'Not finished', detail: 'The buy rule is empty.', status: 422 },
      { status: 422, statusText: 'x' },
    );
    await settle();
    expect(el.textContent).toContain('The buy rule is empty.');
    button('Try again')!.click();
    await settle();
    (await nextRequest(controller, DRAFT_URL)).flush(view());
    await settle();
    expect(el.textContent).toContain('dip-v3.pine');
  });

  it('saves first and stays put when the save fails', async () => {
    const ready = vi.fn().mockResolvedValue(false);
    setup({ ready });
    await ask();
    expect(ready).toHaveBeenCalledOnce();
    expect(button('Make the script')).toBeTruthy();
  });

  it('makes the script again after the draft was changed', async () => {
    setup();
    await ask();
    (await nextRequest(controller, DRAFT_URL)).flush(view());
    await settle();
    fixture.componentRef.setInput('version', 4);
    fixture.detectChanges();
    (await nextRequest(controller, DRAFT_URL)).flush(view({ filename: 'dip-v4.pine' }));
    await settle();
    expect(el.textContent).toContain('dip-v4.pine');
    expect(el.textContent).toContain('Version 4 of the draft');
  });

  it('exports a registered strategy too', async () => {
    setup({ from: 'strategy', itemId: 'trend_1a2b', version: null });
    await ask();
    (await nextRequest(controller, '/api/studio/strategies/trend_1a2b/tradingview')).flush(view());
    await settle();
    expect(el.textContent).toContain('The rules this strategy trades');
  });
});
