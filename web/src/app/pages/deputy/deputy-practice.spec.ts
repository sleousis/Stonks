import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { DeputyPracticeService } from '../../api/deputy-practice.service';
import type { DeputyPracticeState } from '../../api/models';
import { DeputyPractice } from './deputy-practice';

describe('DeputyPractice (REQ-OPS-ABS-6)', () => {
  const api = {
    current: vi.fn(),
    start: vi.fn(),
    stop: vi.fn(),
    finish: vi.fn(),
  };
  let fixture: ComponentFixture<DeputyPractice>;
  let el: HTMLElement;

  async function settle(): Promise<void> {
    await fixture.whenStable();
    fixture.detectChanges();
  }

  async function render(status: DeputyPracticeState['status']): Promise<void> {
    api.current.mockResolvedValue({ status });
    fixture = TestBed.createComponent(DeputyPractice);
    el = fixture.nativeElement;
    fixture.detectChanges();
    await settle();
  }

  async function press(): Promise<void> {
    el.querySelector<HTMLButtonElement>('button')!.click();
    await settle();
  }

  beforeEach(() => {
    vi.resetAllMocks();
    TestBed.configureTestingModule({
      providers: [{ provide: DeputyPracticeService, useValue: api }],
    });
  });

  it('shows nothing while no practice waits or the read fails', async () => {
    await render(null);
    expect(el.textContent!.trim()).toBe('');
    api.current.mockRejectedValue(new Error('down'));
    fixture = TestBed.createComponent(DeputyPractice);
    fixture.detectChanges();
    await settle();
    expect(fixture.nativeElement.textContent.trim()).toBe('');
  });

  it('walks from the start to what was unclear, one button at a time', async () => {
    await render('arranged');
    expect(el.textContent).toContain('no real money is involved');
    api.start.mockResolvedValue({ status: 'started' });
    await press();
    expect(api.stop).not.toHaveBeenCalled();
    api.stop.mockResolvedValue({ status: 'stopped', seconds: 42 });
    expect(el.querySelector('button')!.textContent).toContain('Stop the paper portfolio');
    await press();
    expect(el.textContent).toContain('It took you 42 s.');

    const box = el.querySelector<HTMLTextAreaElement>('textarea')!;
    expect(el.querySelector(`label[for=${box.id}]`)).not.toBeNull();
    box.value = ' Which button? ';
    box.dispatchEvent(new Event('input'));
    api.finish.mockResolvedValue({ status: 'done' });
    await press();
    expect(api.finish).toHaveBeenCalledWith('Which button?');
    expect(el.textContent).toContain('The practice is finished');
    expect(el.querySelector('button')).toBeNull();
  });

  it('never says the portfolio is stopped when the server refused', async () => {
    await render('started');
    api.stop.mockRejectedValue(new Error('no'));
    await press();
    expect(el.querySelector('[role=alert]')).not.toBeNull();
    expect(el.textContent).not.toContain('is stopped');
    expect(el.querySelector('button')!.disabled).toBe(false);
  });
});
