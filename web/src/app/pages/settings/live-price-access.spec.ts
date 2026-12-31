import { TestBed } from '@angular/core/testing';

import { LivePricesApi } from '../../api/live-prices.service';
import type { LivePriceAccessView } from '../../api/models';
import { ToastService } from '../../core/notify/toast.service';
import { tick } from '../../../testing/http';
import { LivePriceAccess } from './live-price-access';

const CLOSED: LivePriceAccessView = {
  source: 'eodhd',
  key_holder: 'Ada',
  answer: null,
  everyone: false,
  can_be_shared: true,
};

describe('LivePriceAccess (REQ-LEAD-LIVE-9)', () => {
  const record = vi.fn();

  async function render(view: LivePriceAccessView) {
    record.mockReset();
    TestBed.configureTestingModule({
      providers: [
        { provide: LivePricesApi, useValue: { access: async () => view, record } },
        { provide: ToastService, useValue: { success: vi.fn() } },
      ],
    });
    const fixture = TestBed.createComponent(LivePriceAccess);
    const settle = async () => {
      fixture.detectChanges();
      await tick(2);
      fixture.detectChanges();
    };
    await settle();
    return { el: fixture.nativeElement as HTMLElement, settle };
  }

  function type(el: HTMLElement, id: string, value: string) {
    const input = el.querySelector<HTMLInputElement>(`#${id}`)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  it('names the holder of the key while nobody agreed', async () => {
    const { el } = await render(CLOSED);
    expect(el.querySelector('.who')!.textContent).toContain('Only Ada');
    expect(el.textContent).toContain('EODHD has not agreed in writing');
  });

  it('records a written agreement with its date and place', async () => {
    const { el, settle } = await render(CLOSED);
    el.querySelector<HTMLButtonElement>('button')!.click();
    await settle();
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    await settle();
    expect(el.querySelector('[role=alert]')!.textContent).toContain('Enter the date');
    type(el, 'lpa-day', '2026-03-03');
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    await settle();
    expect(el.querySelector('[role=alert]')!.textContent).toContain('where you keep');
    expect(record).not.toHaveBeenCalled();
    type(el, 'lpa-note', ' Email of 3 March ');
    const answer = {
      answer: 'agreed',
      answered_on: '2026-03-03',
      note: 'Email of 3 March',
      recorded_at: '2026-03-04T10:00:00Z',
    } as const;
    record.mockResolvedValue({ ...CLOSED, everyone: true, answer });
    el.querySelector('form')!.dispatchEvent(new Event('submit'));
    await settle();
    expect(record).toHaveBeenCalledWith({
      answer: 'agreed',
      answered_on: '2026-03-03',
      note: 'Email of 3 March',
    });
    expect(el.querySelector('.who')!.textContent).toContain('Everyone who signs in');
    expect(el.querySelector('form')).toBeNull();
  });

  it('never offers to share the prices of a broker login', async () => {
    const { el } = await render({ ...CLOSED, source: 'ibkr', can_be_shared: false });
    expect(el.querySelector('button')).toBeNull();
    expect(el.textContent).toContain('never shared');
  });
});
