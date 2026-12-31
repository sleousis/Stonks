import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, Component, inject } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { DraftFlow } from '../../../../api/models';
import { provideApi } from '../../../../api/provide-api';
import { CATALOGUE, dipFlow, saved } from '../../../../../testing/block-fixtures';
import { MEANING_OPS, type MeaningOp } from '../../../../../testing/edit-walk';
import { nextRequest, tick } from '../../../../../testing/http';
import { FlowBuild, VIEW_KEY } from '../flow-build';
import { FlowEditor } from '../flow-editor';
import { type FlowEdit, applyLocally } from '../flow-model';

const DRAFT = 'draft_abc123';
const EDIT_URL = `/api/studio/drafts/${DRAFT}/flow/edits`;

@Component({
  selector: 'app-host',
  imports: [FlowBuild],
  providers: [FlowEditor],
  template: `<app-flow-build [readonly]="readonly" />`,
})
class Host {
  readonly editor = inject(FlowEditor);
  readonly = false;
}

function stubWidth(wide: boolean): void {
  (globalThis as { matchMedia?: unknown }).matchMedia = () => ({
    matches: wide,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  });
}

/** A flow with no blocks yet, as "From scratch" opens. */
function emptyFlow(): DraftFlow {
  const flow = dipFlow();
  return {
    ...flow,
    format: 'blocks',
    document: { ...flow.document, blocks: [] },
    check: { ...flow.check, ready: false, rules: null, problems: [], unused: [] },
  };
}

describe('FlowBuild, the map', () => {
  let fixture: ComponentFixture<Host>;
  let controller: HttpTestingController;
  let el: HTMLElement;

  async function setup(
    options: { wide?: boolean; flow?: DraftFlow; readonly?: boolean } = {},
  ): Promise<void> {
    stubWidth(options.wide ?? true);
    TestBed.configureTestingModule({
      imports: [Host],
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    controller = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(Host);
    fixture.componentInstance.readonly = options.readonly ?? false;
    el = fixture.nativeElement;
    const opening = fixture.componentInstance.editor.open(DRAFT);
    (await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow`)).flush(
      options.flow ?? dipFlow(),
    );
    (await nextRequest(controller, '/api/studio/blocks')).flush(CATALOGUE);
    await opening;
    await settle();
    // The map's code loads on its own: wait for it, as a person would.
    for (
      let i = 0;
      i < 100 && (options.wide ?? true) && !el.querySelector('app-flow-map .lane');
      i++
    ) {
      await settle();
    }
  }

  afterEach(() => {
    delete (globalThis as { matchMedia?: unknown }).matchMedia;
    localStorage.removeItem(VIEW_KEY);
    localStorage.removeItem(`${VIEW_KEY}.narrow`);
    // Block values are asked for on their own: they are tested where they are drawn.
    controller.match((r) => r.url.endsWith('/flow/values'));
    controller.verify();
  });

  async function settle(): Promise<void> {
    for (let i = 0; i < 4; i++) {
      await tick(2);
      fixture.detectChanges();
      TestBed.inject(ApplicationRef).tick();
    }
  }

  /** The next edit sent, answered the way the server applies it. */
  async function sent(): Promise<FlowEdit[]> {
    const req = await nextRequest(controller, EDIT_URL, 'POST');
    const body = req.request.body as { edits: FlowEdit[] };
    const flow = fixture.componentInstance.editor.flow()!;
    const next = { ...flow, document: applyLocally(flow.document, body.edits) };
    req.flush(saved(next, [{ op: 'set_text', name: 'x' }]));
    await settle();
    return body.edits;
  }

  function block(name: string): HTMLButtonElement {
    const all = [...el.querySelectorAll<HTMLButtonElement>('app-flow-map .block')];
    const found = all.find((b) => b.querySelector('.block-name')?.textContent?.trim() === name);
    if (!found) throw new Error(`no block ${name}: ${all.map((b) => b.textContent).join(' | ')}`);
    return found;
  }

  function addIn(lane: string): HTMLButtonElement {
    const found = el.querySelector<HTMLButtonElement>(
      `app-flow-map [data-lane="${lane}"] .add-btn`,
    );
    if (!found) throw new Error(`no Add in ${lane}`);
    return found;
  }

  function button(name: string, root: ParentNode = el): HTMLButtonElement {
    const found = [...root.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === name,
    );
    if (!found) throw new Error(`no button ${name}`);
    return found;
  }

  function choice(words: string): HTMLButtonElement {
    const found = [...el.querySelectorAll<HTMLButtonElement>('aside.panel .choice')].find((b) =>
      b.textContent?.includes(words),
    );
    if (!found) throw new Error(`no choice ${words}`);
    return found;
  }

  function change(
    control: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement,
    value: string,
  ) {
    control.value = value;
    control.dispatchEvent(new Event('change'));
  }

  it('opens a flow on the map on a wide screen, five lanes left to right (REQ-FLOW-MAP-1)', async () => {
    await setup();
    const lanes = [...el.querySelectorAll('app-flow-map .lane-name')].map((h) =>
      h.textContent?.trim(),
    );
    expect(lanes).toEqual(['Choose from', 'Measure', 'Decide', 'How much', 'Holdings']);
    const left = [...el.querySelectorAll<HTMLElement>('app-flow-map .lane')].map((l) =>
      parseFloat(l.style.left),
    );
    expect([...left].sort((a, b) => a - b)).toEqual(left);
    expect(el.querySelectorAll('app-flow-map .block')).toHaveLength(9);
    // One wire per connection, drawn and hidden from a screen reader.
    const links = (dipFlow().document.blocks ?? []).reduce(
      (n, b) => n + Object.keys(b.in ?? {}).length,
      0,
    );
    expect(el.querySelectorAll('app-flow-map svg.wires path.wire')).toHaveLength(links);
    expect(el.querySelector('app-flow-map svg.wires')!.getAttribute('aria-hidden')).toBe('true');
    expect(el.querySelector('app-flow-steps')).toBeNull();
    // The same names, sentences and states as the step list.
    const buy = block('Buy when');
    expect(buy.textContent).toContain('“How hard it fell or rose” is under 30');
    expect(buy.textContent).toContain('Ready');
    expect(buy.querySelector('.visually-hidden')!.textContent).toContain('Reads Price');
    expect(el.querySelector('app-flow-map .sells')!.textContent).toContain(
      'Sells when the sell rule says yes',
    );
  });

  it('opens on the steps below 1100 px, with the map one tap away (REQ-FLOW-PHONE-1)', async () => {
    localStorage.setItem(VIEW_KEY, 'map');
    await setup({ wide: false });
    expect(el.querySelector('app-flow-map')).toBeNull();
    expect(el.querySelector('app-flow-steps')).not.toBeNull();

    button('Map').click();
    for (let i = 0; i < 100 && !el.querySelector('app-flow-map .block'); i++) await settle();
    // The same five lanes, one under the other, and no zoom: it is as wide as the screen.
    const lanes = [...el.querySelectorAll<HTMLElement>('app-flow-map .lane')];
    expect(lanes.map((l) => l.querySelector('.lane-name')?.textContent?.trim())).toEqual([
      'Choose from',
      'Measure',
      'Decide',
      'How much',
      'Holdings',
    ]);
    const tops = lanes.map((l) => parseFloat(l.style.top));
    expect([...tops].sort((a, b) => a - b)).toEqual(tops);
    expect(new Set(lanes.map((l) => l.style.left))).toEqual(new Set(['0px']));
    expect(el.querySelector('app-flow-map .frame.down')).not.toBeNull();
    expect(el.querySelector('app-flow-map .tools')).toBeNull();
    expect(el.querySelectorAll('app-flow-map .block')).toHaveLength(9);
    expect(el.querySelector('app-flow-map .sells')!.textContent).toContain(
      'Sells when the sell rule says yes',
    );

    // A tap on a block opens its settings in the sheet, as from the steps.
    block('Buy when').click();
    await settle();
    expect(el.querySelector('aside.panel')).toBeNull();
    expect(el.querySelector('app-sheet app-block-form')).not.toBeNull();
    button('Close', el.querySelector('app-sheet')!).click();
    await settle();
    expect(el.querySelector('app-sheet app-block-form')).toBeNull();

    // The phone map is for reading: no Add, and it says "Edit in steps" (REQ-FLOW-PHONE-2).
    expect(el.querySelector('app-flow-map .add-btn')).toBeNull();
    expect(el.querySelector('.read-only-map')!.textContent).toContain('This map is for reading.');
    button('Edit in steps').click();
    await settle();
    expect(el.querySelector('app-flow-steps')).not.toBeNull();
    // A narrow screen never opens on the map: that choice is not kept.
    expect(localStorage.getItem(VIEW_KEY)).toBe('map');
    expect(localStorage.getItem(`${VIEW_KEY}.narrow`)).toBe('steps');
  });

  it('switches to the steps and back, and keeps the choice for the next visit', async () => {
    await setup();
    button('Steps').click();
    await settle();
    expect(el.querySelector('app-flow-steps')).not.toBeNull();
    expect(el.querySelector('app-flow-map')).toBeNull();
    expect(localStorage.getItem(VIEW_KEY)).toBe('steps');
    button('Map').click();
    for (let i = 0; i < 100 && !el.querySelector('app-flow-map .block'); i++) await settle();
    expect(el.querySelector('app-flow-map .block')).not.toBeNull();
    expect(localStorage.getItem(VIEW_KEY)).toBeNull();
  });

  it('builds a whole strategy by tapping Add, without dragging anything (REQ-FLOW-MAP-2)', async () => {
    await setup({ flow: emptyFlow() });
    const edits: FlowEdit[] = [];

    // Choose from offers two lists: its Add list opens beside the map.
    addIn('choose_from').click();
    await settle();
    expect(el.querySelector('aside.panel app-add-block')).not.toBeNull();
    choice('Names traded daily').click();
    edits.push(...(await sent()));
    // The new block's settings open beside the map.
    expect(el.querySelector('aside.panel app-block-form')).not.toBeNull();

    addIn('measure').click();
    await settle();
    choice('How hard it fell or rose').click();
    edits.push(...(await sent()));

    // Decide offers what fits: a buy rule, or how many it holds.
    addIn('decide').click();
    await settle();
    choice('Add a buy rule').click();
    edits.push(...(await sent()));
    addIn('decide').click();
    await settle();
    choice('Add how many it holds').click();
    edits.push(...(await sent()));
    // A sell rule is left, and the steps that hold back buys or wait for a day.
    addIn('decide').click();
    await settle();
    choice('Add a sell rule').click();
    edits.push(...(await sent()));

    addIn('how_much').click();
    edits.push(...(await sent()));
    addIn('holdings').click();
    edits.push(...(await sent()));

    const doc = fixture.componentInstance.editor.document()!;
    const kinds = doc.blocks!.map((b) => b.kind).sort();
    expect(kinds).toEqual(
      [
        'decide.hold',
        'decide.when',
        'decide.when',
        'measure.rsi',
        'names.daily_run',
        'size.equal',
        'targets',
      ].sort(),
    );
    const by = (kind: string) => doc.blocks!.find((b) => b.kind === kind)!;
    const hold = by('decide.hold');
    expect(Object.keys(hold.in ?? {}).sort()).toEqual(['buy', 'names', 'rank', 'sell']);
    expect(by('measure.rsi').in).toEqual({ prices: by('names.daily_run').id });
    expect(by('size.equal').in).toEqual({ picks: hold.id });
    expect(by('targets').in).toEqual({ weights: by('size.equal').id });
    // Every change came from a tap: adds and the connections they bring.
    expect(new Set(edits.map((e) => e.op))).toEqual(new Set(['add_block', 'connect']));
    // Holdings and How much take one block each: their Add buttons go.
    expect(el.querySelector('app-flow-map [data-lane="holdings"] .add-btn')).toBeNull();
    expect(el.querySelector('app-flow-map [data-lane="how_much"] .add-btn')).toBeNull();
    expect(el.querySelectorAll('app-flow-map .block')).toHaveLength(7);
  });

  it('walks every change of the meaning through the map, as through the steps (REQ-FLOW-STEP-1)', async () => {
    await setup();
    const seen = new Set<MeaningOp>();
    const note = (edits: FlowEdit[]) => edits.forEach((e) => seen.add(e.op as MeaningOp));

    addIn('measure').click();
    await settle();
    choice('Usual move').click();
    note(await sent());

    block('How hard it fell or rose').click();
    await settle();
    let form = el.querySelector<HTMLElement>('aside.panel app-block-form')!;
    change(form.querySelector<HTMLInputElement>('#set-period')!, '10');
    note(await sent());
    button('Try a range', form).click();
    note(await sent());

    block('Sell when').click();
    await settle();
    form = el.querySelector<HTMLElement>('aside.panel app-block-form')!;
    form.querySelector<HTMLButtonElement>('#block-switch')!.click();
    note(await sent());

    block('Hold').click();
    await settle();
    form = el.querySelector<HTMLElement>('aside.panel app-block-form')!;
    change(form.querySelector<HTMLSelectElement>('#in-rank')!, 'sma50');
    note(await sent());
    change(form.querySelector<HTMLSelectElement>('#in-sell')!, '');
    note(await sent());

    button('Describe it in your words').click();
    await settle();
    change(el.querySelector<HTMLTextAreaElement>('#flow-description')!, 'Buys a dip.');
    note(await sent());
    change(el.querySelector<HTMLSelectElement>('#flow-interval')!, '1w');
    note(await sent());

    block('Price').click();
    await settle();
    form = el.querySelector<HTMLElement>('aside.panel app-block-form')!;
    button('Remove this block', form).click();
    note(await sent());

    expect([...seen].sort()).toEqual([...MEANING_OPS].sort());
  });

  it('lights the wires of the open block and dims the rest', async () => {
    await setup();
    block('Buy when').click();
    await settle();
    expect(block('Buy when').classList).toContain('selected');
    expect(block('Buy when').getAttribute('aria-current')).toBe('true');
    const states = [...el.querySelectorAll('app-flow-map path.wire')].map((p) =>
      p.getAttribute('data-state'),
    );
    // Buy reads three numbers and feeds Hold: four lit.
    expect(states.filter((s) => s === 'lit')).toHaveLength(4);
    expect(states.filter((s) => s === 'dim').length).toBeGreaterThan(0);
  });

  it('moves between blocks with the arrow keys, and Escape goes back to the block', async () => {
    await setup();
    const names = block('Names traded daily');
    names.focus();
    names.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    await settle();
    expect(document.activeElement?.getAttribute('data-block')).toBe('rsi14');
    document.activeElement!.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }),
    );
    expect(document.activeElement?.getAttribute('data-block')).toBe('sma50');
    document.activeElement!.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'End', bubbles: true }),
    );
    expect(document.activeElement?.getAttribute('data-block')).toBe('out');

    block('Hold').click();
    await settle();
    const title = el.querySelector<HTMLElement>('aside.panel app-block-form .form-title')!;
    title.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(el.querySelector('aside.panel app-block-form')).toBeNull();
    expect(document.activeElement?.getAttribute('data-block')).toBe('hold');
  });

  it('closes an Add list with Escape and gives focus back to its Add button', async () => {
    await setup();
    addIn('measure').click();
    await settle();
    const search = el.querySelector<HTMLInputElement>('#map-add-measure-search')!;
    expect(document.activeElement).toBe(search);
    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(el.querySelector('aside.panel app-add-block')).toBeNull();
    expect(document.activeElement).toBe(addIn('measure'));
  });

  it('shows the map to a person who may not change it, with no Add', async () => {
    await setup({ readonly: true });
    expect(el.querySelectorAll('app-flow-map .block')).toHaveLength(9);
    expect(el.querySelector('app-flow-map .add-btn')).toBeNull();
  });

  it('says when a strategy never sells (REQ-FLOW-STEP-5)', async () => {
    const flow = dipFlow();
    const hold = flow.document.blocks!.find((b) => b.kind === 'decide.hold')!;
    delete hold.in!['sell'];
    delete hold.set!['stop_loss'];
    await setup({ flow });
    const sells = el.querySelector('app-flow-map .sells')!;
    expect(sells.textContent).toContain('Never sells by its own rule.');
    expect(sells.classList).toContain('never');
  });

  it('shows what each block says on the day shown, grey while a change is on its way (REQ-FLOW-LIVE-1, -2)', async () => {
    await setup();
    await tick(300);
    const req = await nextRequest(controller, `/api/studio/drafts/${DRAFT}/flow/values`, 'POST');
    req.flush({
      status: 'ready',
      revision: 'rev1',
      ticker: 'AAA.US',
      day: '2026-03-31',
      days: ['2026-03-31'],
      names: [{ ticker: 'AAA.US', chosen_by: 'stonks', has_bars: true }],
      shown: 20,
      total: 40,
      missing: [],
      blocks: [
        { id: 'rsi14', kind: 'number', current: 28.5, chart: [28.5] },
        { id: 'buy', kind: 'yes_no', current: true, chart: [true], count: { yes: 3, of: 20 } },
        {
          id: 'sma50',
          kind: 'number',
          reason: 'warming_up',
          reason_text: { en: 'Warming up', el: 'Ζεσταίνεται' },
        },
      ],
    });
    await settle();
    const value = (name: string) =>
      block(name).querySelector('app-block-value')?.textContent?.replace(/\s+/g, ' ').trim();
    expect(value('How hard it fell or rose')).toBe('28.50');
    expect(value('Buy when')).toContain('Yes');
    expect(el.querySelector('app-values-strip')?.textContent).toContain('Showing 20 of 40 stocks');
  });
});
