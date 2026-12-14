import { ChangeDetectionStrategy, Component, ErrorHandler, signal, viewChild } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ConsoleErrorHandler } from '../../core/errors/console-error-handler';
import { ToastService } from '../../core/notify/toast.service';
import { GuardedSection } from './guarded-section';

@Component({
  selector: 'app-fragile',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<p>{{ text() }}</p>`,
})
class Fragile {
  protected readonly text = () => {
    if (broken()) throw new Error('boom');
    return 'fragile part';
  };
}

const broken = signal(false);

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [Fragile, GuardedSection],
  template: `
    <section class="one" *appSection><app-fragile /></section>
    <section class="two" *appSection #two>count {{ count() }} {{ read() }}</section>
    <p class="after">{{ count() }}</p>
  `,
})
class Page {
  readonly count = signal(0);
  readonly inline = signal(false);
  readonly two = viewChild('two');
  protected read(): string {
    if (this.inline()) throw new Error('inline boom');
    return '';
  }
}

describe('GuardedSection (REQ-UX-RESIL-3)', () => {
  let log: ReturnType<typeof vi.fn<(...parts: unknown[]) => void>>;

  beforeEach(() => {
    broken.set(false);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ErrorHandler, useExisting: ConsoleErrorHandler }],
    });
    log = vi.fn();
    TestBed.inject(ConsoleErrorHandler).log = log;
  });

  async function page() {
    const fixture = TestBed.createComponent(Page);
    await fixture.whenStable();
    const el = fixture.nativeElement as HTMLElement;
    return { fixture, el };
  }

  it('adds no element, and the section still follows the page', async () => {
    const { fixture, el } = await page();
    expect([...el.children].map((c) => c.className)).toEqual(['one', 'two', 'after']);
    fixture.componentInstance.count.set(3);
    await fixture.whenStable();
    expect(el.querySelector('.two')!.textContent).toContain('count 3');
    expect(fixture.componentInstance.two()).toBeTruthy();
  });

  it('shows the error in the broken section only, and the others go on', async () => {
    const { fixture, el } = await page();
    broken.set(true);
    fixture.componentInstance.count.set(5);
    await fixture.whenStable();
    expect(el.querySelector('.one')).toBeNull();
    expect(el.querySelector('app-section-error')!.textContent).toContain(
      'This part of the page stopped working',
    );
    expect(el.querySelector('.two')!.textContent).toContain('count 5');
    expect(el.querySelector('.after')!.textContent).toBe('5');
    expect(log).toHaveBeenCalled();
    // The section already says it: no toast on top.
    expect(TestBed.inject(ToastService).toasts()).toEqual([]);

    broken.set(false);
    el.querySelector<HTMLButtonElement>('app-section-error .btn')!.click();
    await fixture.whenStable();
    expect(el.querySelector('.one')!.textContent).toContain('fragile part');
    expect(el.querySelector('app-section-error')).toBeNull();
  });

  it("catches an error in the page's own template for that section", async () => {
    const { fixture, el } = await page();
    fixture.componentInstance.inline.set(true);
    await fixture.whenStable();
    expect(el.querySelector('.two')).toBeNull();
    expect(el.querySelector('.one')!.textContent).toContain('fragile part');
    expect(el.querySelector('.after')).not.toBeNull();
  });

  it('catches a section that is broken from the start', async () => {
    broken.set(true);
    const { el } = await page();
    expect(el.querySelector('app-section-error')).not.toBeNull();
    expect(el.querySelector('.two')).not.toBeNull();
  });
});
