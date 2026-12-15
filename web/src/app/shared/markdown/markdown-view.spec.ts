import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';

import { ConfirmService } from '../../core/confirm/confirm.service';
import { MarkdownView } from './markdown-view';

@Component({
  imports: [MarkdownView],
  template: `<app-markdown [markdown]="text" />`,
})
class Host {
  text = 'See [the filing](https://www.sec.gov/x?y=1) and [your book](/portfolios/pf_1).';
}

describe('MarkdownView links', () => {
  let confirm: ReturnType<typeof vi.fn>;
  let open: ReturnType<typeof vi.fn>;

  function render(): HTMLElement {
    confirm = vi.fn(async () => true);
    open = vi.fn();
    vi.stubGlobal('open', open);
    TestBed.configureTestingModule({
      providers: [provideRouter([]), { provide: ConfirmService, useValue: { confirm } }],
    });
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  afterEach(() => vi.unstubAllGlobals());

  function click(el: Element): MouseEvent {
    const event = new MouseEvent('click', { bubbles: true, cancelable: true });
    el.dispatchEvent(event);
    return event;
  }

  it('CHAT-SAFE-16: an answer link to another site opens only after one confirm', async () => {
    const el = render();
    const link = el.querySelector('a[href^="https://www.sec.gov"]')!;
    expect(link.textContent).toContain('the filing');
    expect(el.textContent).toContain('www.sec.gov');
    const event = click(link);
    expect(event.defaultPrevented).toBe(true);
    await vi.waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(confirm.mock.calls[0][0].message).toContain('https://www.sec.gov/x?y=1');
    expect(open).toHaveBeenCalledWith('https://www.sec.gov/x?y=1', '_blank', 'noopener,noreferrer');
  });

  it('CHAT-SAFE-15: an in-app answer link goes through the router, never a page load', async () => {
    const el = render();
    const nav = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
    const event = click(el.querySelector('a[href="/portfolios/pf_1"]')!);
    expect(event.defaultPrevented).toBe(true);
    await Promise.resolve();
    expect(nav).toHaveBeenCalledWith('/portfolios/pf_1');
    expect(confirm).not.toHaveBeenCalled();
  });
});
