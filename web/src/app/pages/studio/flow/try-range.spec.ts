import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { provideApi } from '../../../api/provide-api';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { CATALOGUE, dipFlow } from '../../../../testing/block-fixtures';
import { FlowEditor } from './flow-editor';
import { type FlowEdit, blocksOf } from './flow-model';
import { TriesNote } from './tries-note';
import { type RangeChange, TryRange } from './try-range';

describe('TryRange (REQ-STRAT-STUDIO-20)', () => {
  let fixture: ComponentFixture<TryRange>;
  let el: HTMLElement;
  let sent: FlowEdit[];

  function open(id: string, tries: Record<string, Record<string, [number, number]>> = {}): void {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting(), FlowEditor],
    });
    const flow = dipFlow();
    for (const b of blocksOf(flow.document)) if (tries[b.id]) b.try = tries[b.id];
    TestBed.inject(FlowEditor).show(flow, CATALOGUE);
    fixture = TestBed.createComponent(TryRange);
    fixture.componentRef.setInput(
      'block',
      blocksOf(flow.document).find((b) => b.id === id)!,
    );
    sent = [];
    fixture.componentInstance.changed.subscribe((c: RangeChange) => sent.push(c.edit));
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  const buttons = () => [...el.querySelectorAll<HTMLButtonElement>('button')];
  const inputs = () => [...el.querySelectorAll<HTMLInputElement>('input')];
  function type(field: HTMLInputElement, value: string): void {
    field.value = value;
    field.dispatchEvent(new Event('change'));
  }

  it('starts a range around the value with one tap, named for a screen reader', () => {
    open('rsi14');
    expect(el.textContent).toContain('now 14 days');
    expect(el.textContent).toContain('0 of 3 ranges used in this strategy.');
    expect(buttons()[0].getAttribute('aria-label')).toMatch(/^Try a range for “/);
    buttons()[0].click();
    expect(sent).toEqual([{ op: 'set_try', id: 'rsi14', field: 'period', low: 7, high: 21 }]);
  });

  it('changes one end, refuses an empty one and stops', () => {
    open('rsi14', { rsi14: { period: [7, 21] } });
    const [low, high] = inputs();
    expect([low.value, high.value]).toEqual(['7', '21']);
    type(high, '30');
    type(low, '');
    expect(low.value).toBe('7');
    buttons()
      .find((b) => b.textContent!.trim() === 'Stop trying')!
      .click();
    expect(sent).toEqual([
      { op: 'set_try', id: 'rsi14', field: 'period', low: 7, high: 30 },
      { op: 'set_try', id: 'rsi14', field: 'period', low: null, high: null },
    ]);
  });

  it('writes a share as a percent', () => {
    open('hold', { hold: { stop_loss: [0.04, 0.12] } });
    expect(inputs().map((i) => i.value)).toEqual(['4', '12']);
    type(inputs()[0], '5');
    expect(sent[0]).toMatchObject({ field: 'stop_loss', low: 0.05, high: 0.12 });
  });

  it('says when every range is used, and offers no more', () => {
    open('rsi14', {
      sma50: { period: [20, 80] },
      buy: { 'all[0]': [20, 35] },
      hold: { stop_loss: [0.04, 0.12] },
    });
    expect(buttons()[0].disabled).toBe(true);
    expect(el.textContent).toContain('All 3 ranges of this strategy are used.');
  });

  it('is not there for a block with nothing to try', () => {
    open(blocksOf(dipFlow().document).find((b) => b.kind === 'names.daily_run')!.id);
    expect(el.querySelector('fieldset')).toBeNull();
  });

  it('the Test tab says what a lab run will try, or that it tries nothing', () => {
    open('rsi14', { rsi14: { period: [7, 21] } });
    const note = TestBed.createComponent(TriesNote);
    note.detectChanges();
    const text = (note.nativeElement as HTMLElement).textContent!;
    expect(text).toContain('This run tries:');
    expect(text).toContain('7 to 21 days');
    TestBed.inject(FlowEditor).show(dipFlow(), CATALOGUE);
    note.detectChanges();
    expect((note.nativeElement as HTMLElement).textContent).toContain('as it is');
  });
});
