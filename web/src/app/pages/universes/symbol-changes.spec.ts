import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import type { SymbolChangeView } from '../../api/models';
import { provideApi } from '../../api/provide-api';
import { ConfirmService } from '../../core/confirm/confirm.service';
import { nextRequest, page, tick } from '../../../testing/http';
import { SymbolChanges } from './symbol-changes';

const STORED: SymbolChangeView = {
  old_symbol: 'OLDCO.US',
  new_symbol: 'NEWCO.US',
  valid_to: '2024-03-04',
  source: 'operator',
  note: 'renamed on the exchange',
  added_by: 'user:ada',
  removable: true,
};
const BUNDLED: SymbolChangeView = {
  old_symbol: 'FB.US',
  new_symbol: 'META.US',
  valid_to: '2022-06-09',
  source: 'bundled',
  removable: false,
};

describe('SymbolChanges', () => {
  let fixture: ComponentFixture<SymbolChanges>;
  let http: HttpTestingController;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    for (let i = 0; i < 3; i++) {
      await tick();
      fixture.detectChanges();
    }
  }

  function type(selector: string, value: string): void {
    const input = el.querySelector<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function button(text: string): HTMLButtonElement {
    return [...el.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!;
  }

  async function load(rows: SymbolChangeView[]): Promise<void> {
    fixture.detectChanges();
    (await nextRequest(http, '/api/symbol-changes')).flush(page(rows));
    await settle();
  }

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [...provideApi(), provideHttpClientTesting()],
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(SymbolChanges);
    el = fixture.nativeElement;
  });

  afterEach(() => http.verify());

  it('lists stored rows with who added them and keeps bundled rows read only', async () => {
    await load([STORED, BUNDLED]);
    const stored = el.querySelectorAll('.changes')[0];
    expect(stored.textContent).toContain('OLDCO.US → NEWCO.US');
    expect(stored.textContent).toContain('user:ada');
    expect(stored.textContent).toContain('renamed on the exchange');
    expect(stored.querySelectorAll('button').length).toBe(1);
    const bundled = el.querySelector('.bundled')!;
    expect(bundled.textContent).toContain('FB.US → META.US');
    expect(bundled.querySelectorAll('button').length).toBe(0);
  });

  it('asks for a reason before it adds a row', async () => {
    await load([]);
    type('#sc-old', 'OLDCO.US');
    type('#sc-new', 'NEWCO.US');
    type('#sc-to', '2024-03-04');
    button('Add symbol change').click();
    fixture.detectChanges();
    expect(el.textContent).toContain('Say why in a few words.');
    http.expectNone((req) => req.method === 'POST');

    type('#sc-reason', 'renamed on the exchange');
    button('Add symbol change').click();
    const post = await nextRequest(http, '/api/symbol-changes', 'POST');
    expect(post.request.body).toEqual({
      old_symbol: 'OLDCO.US',
      new_symbol: 'NEWCO.US',
      valid_from: null,
      valid_to: '2024-03-04',
      reason: 'renamed on the exchange',
    });
    post.flush(STORED);
    await settle();
    (await nextRequest(http, '/api/symbol-changes')).flush(page([STORED]));
    await settle();
    expect(el.textContent).toContain('OLDCO.US → NEWCO.US');
  });

  it('removes a stored row with the reason typed in the dialog', async () => {
    const confirm = TestBed.inject(ConfirmService);
    vi.spyOn(confirm, 'confirmWithReason').mockResolvedValue('typed the wrong day');
    await load([STORED]);
    button('Remove').click();
    const del = await nextRequest(http, '/api/symbol-changes', 'DELETE');
    expect(del.request.body).toEqual({
      old_symbol: 'OLDCO.US',
      valid_to: '2024-03-04',
      source: 'operator',
      reason: 'typed the wrong day',
    });
    del.flush(STORED);
    await settle();
    (await nextRequest(http, '/api/symbol-changes')).flush(page([]));
    await settle();
    expect(el.textContent).toContain('No stored symbol changes');
  });
});
